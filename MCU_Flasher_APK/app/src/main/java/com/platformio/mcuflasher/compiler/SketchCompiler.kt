package com.platformio.mcuflasher.compiler

import kotlinx.coroutines.sync.withPermit
import kotlinx.coroutines.sync.Semaphore
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.async
import java.util.concurrent.atomic.AtomicInteger
import java.io.File
import java.io.IOException
import java.security.MessageDigest
import java.util.UUID
import com.platformio.mcuflasher.sketches.SketchFile
import com.platformio.mcuflasher.sketches.SketchLayout

/** The name a build gives the Secret Keys header it forces into every sketch source, as the desktop does. */
internal const val SECRET_KEYS_HEADER = "mcu_secret_keys.h"

/**
 * A sketch's compiled files by path and text, its main .ino or .c first; [folder] keeps its saved builds. A file named
 * [SECRET_KEYS_HEADER] holds the Secret Keys the sketch uses: it is never written into the sketch, only forced in.
 */
internal data class SketchSource(val document: Any, val files: List<Pair<String, String>>, val folder: File? = null) {
    val fileName: String get() = files.first().first
    /** A MicroPython sketch: its files go to the board as they are, over the REPL. */
    val python: Boolean get() = SketchLayout.isPythonMain(fileName)
    /** The sketch's own folder, beside its saved builds: it keeps the sketch's Flavour. */
    val sketchFolder: File? get() = folder?.parentFile
}

internal class CompiledSketch(
    val source: SketchSource,
    val board: SketchBoard,
    val images: List<BoardImage>,
    /** The sketch's Flavour this firmware was built with: its upload speed, flash size and the like. */
    val tuning: BoardTuning = BoardTuning.of(board),
    /** A MicroPython sketch's files by path, in the order the board gets them: it has no [images] of its own. */
    val program: List<Pair<String, ByteArray>> = emptyList(),
) {
    fun matches(document: Any, files: List<Pair<String, String>>, board: SketchBoard?, flavour: Map<String, String> = emptyMap()): Boolean =
        source.document === document && source.files == files && this.board == board && tuning.choices == flavour
}

internal class BoardImage(val offset: Int, val bytes: ByteArray)

/** Builds the selected board's Arduino recipe from a snapshot in a private workspace. */
internal class SketchCompiler(
    private val cache: File,
    private val toolchain: File,
    private val run: suspend (List<String>, File, (String) -> Unit) -> Int,
    /** How many compilers may run at once; read at the start of each build. */
    private val jobs: () -> Int = { 1 },
) {
    private val printing = Any()

    suspend fun build(
        source: SketchSource,
        board: SketchBoard,
        platform: File,
        sdk: File?,
        toolVersion: String,
        status: (String) -> Unit,
        log: (String) -> Unit,
        installedLibraries: List<LibrarySource> = emptyList(),
        /** The sketch's Flavour; the board as the app defines it when none is chosen. */
        tuning: BoardTuning = BoardTuning.of(board),
    ): CompiledSketch {
        val directory = File(cache, "sketch-${UUID.randomUUID()}")
        if ((!cache.isDirectory && !cache.mkdirs()) || !directory.mkdir()) {
            throw IOException("Could not create the build workspace.")
        }
        try {
            val coreName = when {
                board.isAvr -> "arduino"
                board.isEsp8266 -> "esp8266"
                else -> "esp32"
            }
            val core = File(platform, "cores/$coreName")
            val variant = File(platform, "variants/${board.variant}")
            if (!core.isDirectory || !variant.isDirectory) throw IOException("The selected board package is incomplete.")
            val tuned = tuning.esp
            if (tuned != null && !board.isEsp8266 && sdk != null) {
                if (!File(sdk, "bin/bootloader_${tuned.bootMode}_${tuned.bootFrequency}.elf").isFile ||
                    !File(sdk, tuned.memoryType).isDirectory) {
                    throw IOException("This sketch's Flavour (Flash Mode or PSRAM) is not in the ${board.title} SDK. " +
                        "Choose another in Flavour, or Restore to default.")
                }
            }
            // Arduino's layout: the .ino files join one unit in tab order; .c and .cpp files build
            // on their own beside the headers, which the sketch folder's include path finds.
            val sketchFolder = File(directory, "sketch")
            if (!sketchFolder.mkdir()) throw IOException("Could not create the build workspace.")
            val secrets = source.files.firstOrNull { it.first == SECRET_KEYS_HEADER }?.second
            val files = source.files.filter { it.first != SECRET_KEYS_HEADER }
            val mains = SketchLayout.mainFiles(files.map { SketchFile(it.first, it.second) })
            if (mains.size > 1) {
                throw IOException("This sketch has two main files, ${mains.joinToString(" and ")}. Only one main can stay: " +
                    "delete one of them, then compile again.")
            }
            // A PLC sketch is AVR assembly: its global main in the root .S replaces the core's, as Arduino C's main() does.
            if (SketchLayout.isAsmMain(source.fileName) && !board.isAvr) {
                throw IOException("PLC sketches run on AVR boards (Uno, Nano, Mega). Select one in Controls.")
            }
            val cMain = SketchLayout.isCMain(source.fileName)
            if (cMain && !board.isAvr) {
                throw IOException("${source.fileName} is an Arduino C sketch with its own main(), which builds for AVR boards only. " +
                    "Choose an AVR board, or use a main .ino for ${board.title}.")
            }
            // The root .ino files join one unit in tab order; any .ino below src is not part of the sketch's build.
            val (inoFiles, otherFiles) = files.partition { SketchLayout.isRoot(it.first) && it.first.endsWith(".ino", ignoreCase = true) }
            otherFiles.forEach { (name, text) ->
                val file = File(sketchFolder, name)
                if (!file.canonicalPath.startsWith(sketchFolder.canonicalPath + File.separator)) throw IOException("Invalid sketch file $name.")
                file.parentFile?.mkdirs()
                file.writeText(text)
            }
            // An Arduino C sketch is plain C: its main() replaces the core's, and no .ino is preprocessed.
            val sketch = File(directory, source.fileName + ".cpp").takeIf { inoFiles.isNotEmpty() }
            sketch?.writeText(InoPreprocessor.process(inoFiles))
            val sketchUnits = listOfNotNull(sketch) +
                otherFiles.filter { SketchLayout.isCompiled(it.first) }.map { File(sketchFolder, it.first) }.filter(::isUnit)
            if (sketchUnits.isEmpty()) throw IOException("${source.fileName} has nothing to compile.")
            val forced = secrets?.let { text -> File(directory, SECRET_KEYS_HEADER).apply { writeText(text) } }
            val includes = listOf(core, variant, sketchFolder)
            val lanes = jobs().coerceAtLeast(1)
            log(if (lanes == 1) "Compiling one file at a time." else "Compiling up to $lanes files at once.")
            status("Resolving libraries…")
            val libraries = librariesFor(
                File(platform, "libraries"), installedLibraries, includes, files.joinToString("\n") { it.second },
            )
            if (libraries.isEmpty()) log("Libraries used: none")
            else libraries.forEach { log("Library: ${it.label}") }
            val recipe = Recipe(board, sdk, platform, tuning)
            val coreVersion = when {
                board.isAvr -> toolVersion
                board.isEsp8266 -> "$toolVersion-esp8266-${Esp32Platform.ESP8266_VERSION}"
                else -> "$toolVersion-esp32-${Esp32Platform.VERSION}"
            }
            // Keyed by the core's own compile commands, so an app update that changes a flag never links an older archive.
            val coreCommands = listOf("c", "cpp", "S").map { recipe.compile(File(core, "unit.$it"), File("unit.o"), listOf(core, variant), true) }
            val coreKey = MessageDigest.getInstance("SHA-256").digest((coreVersion + coreCommands).toByteArray())
                .take(12).joinToString("") { "%02x".format(it) }
            val archive = File(cache, "core-${board.name}-$coreKey.a")
            if (!archive.isFile || archive.length() == 0L) {
                val units = unitsIn(core)
                if (units.isEmpty()) throw IOException("The Arduino core has no source files.")
                log("Building the Arduino core (${units.size} sources).")
                val objects = compileUnits(units, "Arduino core", recipe, includes, directory, lanes, status, log, inCore = true)
                val stagedCore = File(directory, "core.a")
                val archiver = if (board.isAvr) {
                    // gcc-ar resolves its own symlink before it searches for the LTO plugin.
                    listOf(recipe.program("gcc-ar"), "-B${File(toolchain, "avr/avr/bin").path}")
                } else {
                    listOf(recipe.program("ar"))
                }
                command(
                    archiver + listOf("rcs", stagedCore.path) + objects.map(File::getPath),
                    directory, "Archiving the Arduino core", log,
                )
                if (!stagedCore.isFile || !stagedCore.renameTo(archive)) throw IOException("Could not cache the Arduino core.")
                cache.listFiles { old -> old.name.endsWith(".a") && old != archive &&
                    (old.name.startsWith("core-v") || old.name.startsWith("core-${board.name}-")) }?.forEach(File::delete)
            } else {
                log("Reusing the cached Arduino core.")
            }

            val allIncludes = includes + libraries.flatMap { it.includes }
            log("Building the sketch and its libraries.")
            val objects = compileUnits(
                sketchUnits + libraries.flatMap { it.units }, source.fileName,
                recipe, allIncludes, directory, lanes, status, log,
                // The Secret Keys header goes into the sketch's own sources only, never a library's.
                forced = forced?.let { header -> sketchUnits.associateWith { header } }.orEmpty(),
            )
            status("Linking ${source.fileName}…")
            val elf = File(directory, "sketch.elf")
            if (board.isEsp8266) {
                recipe.esp8266LinkerScripts(directory).forEach { args ->
                    command(args, directory, "Preparing the ESP8266 linker layout", log)
                }
            }
            command(recipe.link(objects, archive, elf), directory, "Linking the sketch", log)
            val images = when {
                board.isAvr -> {
                    val binary = File(directory, "sketch.bin")
                    command(
                        listOf(recipe.program("objcopy"), "-O", "binary", "-j", ".text", "-j", ".data", elf.path, binary.path),
                        directory, "Preparing the AVR application", log,
                    )
                    listOf(BoardImage(0, binary.readBytes()))
                }
                board.isEsp8266 -> {
                    val boot = ElfFile(File(platform, "bootloaders/eboot/eboot.elf").readBytes())
                    listOf(BoardImage(0, Esp8266Image.assemble(boot, ElfFile(elf.readBytes()), checkNotNull(tuning.esp))))
                }
                else -> espImages(elf, platform, checkNotNull(sdk), checkNotNull(tuning.esp))
            }
            val applicationBytes = images.last().bytes.size
            val limit = tuning.applicationLimit
            if (applicationBytes !in 1..limit) {
                throw IOException("Application uses $applicationBytes bytes. ${board.title} allows $limit with this sketch's Flavour.")
            }
            log("Application uses $applicationBytes of $limit flash bytes.")
            images.forEach { log("Image at 0x${it.offset.toString(16)}: ${it.bytes.size} bytes.") }
            return CompiledSketch(source, board, images, tuning)
        } finally {
            directory.deleteRecursively()
        }
    }

    private suspend fun compileUnits(
        sources: List<File>,
        label: String,
        recipe: Recipe,
        includes: List<File>,
        directory: File,
        lanes: Int,
        status: (String) -> Unit,
        log: (String) -> Unit,
        inCore: Boolean = false,
        forced: Map<File, File> = emptyMap(),
    ): List<File> = coroutineScope {
        val folder = File(directory, if (inCore) "core-objects" else "sketch-objects").apply { mkdirs() }
        val names = HashSet<String>()
        // Arduino's object names: ESP8266's linker script puts *.c.o and *.cpp.o code in flash and keeps
        // umm_malloc.cpp.o in IRAM. A repeated name takes its index to stay unique in core.a.
        val objects = sources.mapIndexed { index, source ->
            val name = "${source.name}.o"
            File(folder, if (names.add(name.lowercase())) name else "$index-$name")
        }
        val running = Semaphore(lanes)
        val finished = AtomicInteger()
        status("Compiling $label… 0 of ${sources.size}")
        sources.zip(objects).map { (source, obj) ->
            async {
                running.withPermit {
                    val output = mutableListOf<String>()
                    val exitCode = run(recipe.compile(source, obj, includes, inCore, forced[source]), directory) { output += it }
                    // Each file's messages stay together while others compile; a failure stops the rest.
                    synchronized(printing) {
                        log("Compiling ${source.name}")
                        output.forEach(log)
                    }
                    if (exitCode != 0) throw IOException("Compiling ${source.name} failed (exit $exitCode).")
                    val count = finished.incrementAndGet()
                    if (count % 8 == 0 || count == sources.size) status("Compiling $label… $count of ${sources.size}")
                }
            }
        }.awaitAll()
        objects
    }

    private suspend fun command(args: List<String>, directory: File, description: String, log: (String) -> Unit) {
        log(description)
        val exitCode = run(args, directory, log)
        if (exitCode != 0) throw IOException("$description failed (exit $exitCode).")
    }

    private fun espImages(elf: File, platform: File, sdk: File, profile: EspBoardProfile): List<BoardImage> {
        fun image(file: File, hashAt: Int? = null) = EspImage.fromElf(
            ElfFile(file.readBytes()), profile.flashMode, profile.imageSizeFrequency, hashAt, profile.chip,
        )
        val partitionDir = File(platform, "tools/partitions")
        return listOf(
            BoardImage(profile.bootAddress, image(File(sdk, "bin/bootloader_${profile.bootMode}_${profile.bootFrequency}.elf"))),
            // Like the Arduino IDE, from the CSV: the core's prebuilt default.bin is an older layout.
            BoardImage(0x8000, EspPartition.encode(File(partitionDir, "${profile.partitions}.csv"), profile.flashBytes)),
            BoardImage(0xe000, File(partitionDir, "boot_app0.bin").readBytes()),
            BoardImage(0x10000, image(elf, 0xb0)),
        )
    }

    private inner class Recipe(
        private val board: SketchBoard, private val sdk: File?, platform: File, private val tuning: BoardTuning,
    ) {
        private val avr = board.isAvr
        private val lx106 = board.isEsp8266
        private val profile = tuning.esp
        private val sdk8266 = File(platform, "tools/sdk")
        private val libc8266 = File(sdk8266, "libc/xtensa-lx106-elf")
        private val common = listOf("-no-canonical-prefixes", "-DARDUINO=10607", "-DARDUINO_${board.buildBoard}",
            "-DF_CPU=${tuning.cpuHz}L")
        private val avrFlags = listOf("-mmcu=atmega328p", "-DARDUINO_ARCH_AVR")
        private val dynamicConfig = if (profile?.chip?.isXtensa == true && !lx106) {
            listOf("-mdynconfig=xtensa_${profile.chip.mcu}.so")
        } else emptyList()
        private val espFlags = listOf(
            "-DARDUINO_ARCH_ESP32",
            "-DARDUINO_BOARD=\"${board.buildBoard}\"", "-DARDUINO_VARIANT=\"${board.variant}\"",
            "-DARDUINO_PARTITION_${profile?.partitions}",
            "-DARDUINO_HOST_OS=\"linux\"", "-DARDUINO_FQBN=\"${board.fqbn}\"", "-DESP32=ESP32",
            "-DCORE_DEBUG_LEVEL=0",
        ) + profile?.usbDefines.orEmpty() + if (profile?.chip == EspChip.ESP32) {
            listOf("-DARDUINO_RUNNING_CORE=1", "-DARDUINO_EVENT_RUNNING_CORE=1")
        } else emptyList()

        private val mmu8266 = listOf("-DMMU_IRAM_SIZE=0x8000", "-DMMU_ICACHE_SIZE=0x8000")
        private val esp8266Flags = listOf(
            "-DARDUINO_ARCH_ESP8266", "-DARDUINO_BOARD=\"${board.buildBoard}\"",
            "-DARDUINO_BOARD_ID=\"${board.boardId}\"", "-DESP8266", "-D__ets__", "-DICACHE_FLASH",
            "-U__STRICT_ANSI__", "-D_GNU_SOURCE", "-DNONOSDK22x_190703=1", "-DLWIP_OPEN_SRC",
            "-DTCP_MSS=536", "-DLWIP_FEATURES=1", "-DLWIP_IPV6=0",
            "-DVTABLES_IN_FLASH",
            "-I${sdk8266.path}/include", "-I${sdk8266.path}/lwip2/include", "-I${libc8266.path}/include",
        ) + mmu8266 + if (board == SketchBoard.NODEMCU_V2) {
            listOf("-DFLASHMODE_DIO", "-DLED_BUILTIN=2")
        } else listOf("-DFLASHMODE_QIO")

        fun program(name: String): String = File(
            toolchain, when {
                avr -> "avr/bin/avr-$name"
                lx106 -> "esp8266/bin/xtensa-lx106-elf-$name"
                profile?.chip?.isXtensa == true -> "bin/xtensa-esp-elf-$name"
                else -> "riscv/bin/riscv32-esp-elf-$name"
            },
        ).path

        private fun flags(name: String) = "@${checkNotNull(sdk).path}/flags/$name"

        fun compile(source: File, obj: File, includes: List<File>, core: Boolean, forced: File? = null): List<String> {
            val assembly = source.extension == "S" || source.extension == "s"
            val cpp = source.extension in setOf("cc", "cpp", "cxx")
            val languageFlags = if (avr) {
                when {
                    assembly -> listOf("-x", "assembler-with-cpp", "-g", "-flto")
                    cpp -> listOf("-g", "-Os", "-std=gnu++11", "-fpermissive", "-fno-exceptions",
                        "-ffunction-sections", "-fdata-sections", "-fno-threadsafe-statics", "-Wno-error=narrowing", "-flto")
                    else -> listOf("-g", "-Os", "-std=gnu11", "-ffunction-sections", "-fdata-sections",
                        "-flto", "-fno-fat-lto-objects")
                }
            } else if (lx106) {
                val common = listOf("-Os", "-g", "-mlongcalls")
                val compiler = when {
                    // The core's .S recipe adds the toolchain's include/ for <xtensa/coreasm.h>.
                    assembly -> listOf("-x", "assembler-with-cpp", "-I${File(toolchain, "esp8266/include").path}")
                    cpp -> listOf("-std=gnu++17", "-fno-exceptions", "-fno-rtti", "-mtext-section-literals",
                        "-ffunction-sections", "-fdata-sections", "-falign-functions=4", "-Werror=return-type")
                    else -> listOf("-std=gnu17", "-fno-exceptions", "-nostdlib", "-mtext-section-literals",
                        "-ffunction-sections", "-fdata-sections", "-falign-functions=4", "-Werror=return-type")
                }
                common + compiler
            } else {
                when {
                    assembly -> listOf("-Os", "-x", "assembler-with-cpp", flags("S_flags"))
                    cpp -> listOf("-Os", "-Werror=return-type", flags("cpp_flags"))
                    else -> listOf("-Os", "-Werror=return-type", flags("c_flags"))
                }
            }
            val target = when {
                avr -> avrFlags
                lx106 -> esp8266Flags
                else -> dynamicConfig + espFlags + listOf(
                    flags("defines"), "-iprefix", "${checkNotNull(sdk).path}/include/", flags("includes"),
                    "-I${sdk.path}/${checkNotNull(profile).memoryType}/include", "-I${sdk.path}",
                ) + if (core) listOf("-DARDUINO_CORE_BUILD") else emptyList()
            }
            // The sketch's Flavour replaces the board's defines it names (CPU speed, debug level, USB) and adds its own.
            return listOf(program(if (cpp) "g++" else "gcc"), "-c") + tuning.applyTo(common + languageFlags + target) +
                includes.map { "-I${it.path}" } + (forced?.takeUnless { assembly }?.let { listOf("-include", it.path) } ?: emptyList()) +
                listOf(source.path, "-o", obj.path)
        }

        fun esp8266LinkerScripts(directory: File): List<List<String>> {
            val ld = File(sdk8266, "ld")
            return listOf("eagle.flash.4m2m.ld" to "local.eagle.flash.ld",
                "eagle.app.v6.common.ld.h" to "local.eagle.app.v6.common.ld").map { (input, output) ->
                val flags = listOf(program("gcc"), "-CC", "-E", "-P", "-x", "c", "-DVTABLES_IN_FLASH") + mmu8266
                flags + listOf(File(ld, input).path, "-o", File(directory, output).path)
            }
        }

        fun link(objects: List<File>, archive: File, elf: File): List<String> {
            val inputs = objects.map(File::getPath) + archive.path
            val output = listOf("-o", elf.path)
            if (avr) {
                // GNU ld follows its executable symlink when looking for the default script.
                val script = File(toolchain, "avr/avr/lib/ldscripts/avr5.xn")
                return listOf(
                    program("gcc"), "-no-canonical-prefixes", "-mmcu=atmega328p", "-Os", "-g", "-flto",
                    "-fuse-linker-plugin", "-Wl,--gc-sections", "-Xlinker", "-T", "-Xlinker", script.path,
                ) + inputs + "-lm" + output
            }
            if (lx106) {
                return listOf(
                    program("gcc"), "-no-canonical-prefixes", "-g", "-Os", "-nostdlib", "-fno-exceptions",
                    "-Wl,--no-check-sections", "-u", "app_entry", "-u", "_printf_float", "-u", "_scanf_float",
                    "-Wl,-static", "-L${sdk8266.path}/lib", "-L${sdk8266.path}/lib/NONOSDK22x_190703",
                    "-L${elf.parent}", "-L${libc8266.path}/lib", "-Tlocal.eagle.flash.ld",
                    "-Wl,--gc-sections", "-Wl,-wrap,system_restart_local", "-Wl,-wrap,spi_flash_read",
                    "-Wl,--start-group",
                ) + inputs + listOf(
                    "-lhal", "-lphy", "-lpp", "-lnet80211", "-llwip2-536-feat", "-lwpa", "-lcrypto", "-lmain",
                    "-lwps", "-lbearssl", "-lespnow", "-lsmartconfig", "-lairkiss", "-lwpa2", "-lstdc++",
                    "-lm", "-lc", "-lgcc", "-Wl,--end-group",
                ) + output
            }
            val sdk = checkNotNull(sdk)
            // The SDK's cross-reference report can write several megabytes to the build console.
            val linkFlags = File(elf.parentFile, "ld_flags")
            linkFlags.writeText(File(sdk, "flags/ld_flags").readText().replace(crossReferenceFlag, ""))
            return listOf(
                program("g++"), "-no-canonical-prefixes",
                // The pinned SDK links with -fno-lto, so this toolchain needs no linker plugin.
                "-fno-use-linker-plugin",
                "-L${sdk.path}/lib", "-L${sdk.path}/ld", "-L${sdk.path}/${checkNotNull(profile).memoryType}", "-Wl,--wrap=esp_panic_handler",
                "-Wl,--wrap=esp_bt_mem_release", "-Wl,--wrap=esp_bt_controller_mem_release",
                "-Wl,--wrap=_Z21esp_matter_mem_callocjj",
                "-Wl,--wrap=_Z22esp_matter_mem_reallocPvj", "-Wl,--wrap=_Z19esp_matter_mem_freePv",
                "@${linkFlags.path}", flags("ld_scripts"), "-Wl,--start-group",
            ) + dynamicConfig + inputs + listOf(flags("ld_libs"), "-Wl,--end-group", "-Wl,-EL") + output
        }
    }

    private class Library(val label: String, private val folder: File) {
        private val src = File(folder, "src").takeIf(File::isDirectory)
        private val utility = File(folder, "utility").takeIf(File::isDirectory)
        val includes = src?.let(::listOf) ?: listOfNotNull(folder, utility)
        val files by lazy {
            src?.walkTopDown()?.filter(File::isFile)?.toList()
                ?: (folder.listFiles().orEmpty().filter(File::isFile) +
                    utility?.walkTopDown().orEmpty().filter(File::isFile).toList())
        }
    }

    private fun librariesFor(
        root: File, installed: List<LibrarySource>, includes: List<File>, source: String,
    ): List<ResolvedLibrary> {
        val bundled = root.listFiles().orEmpty().filter(File::isDirectory).sortedBy(File::getName)
            .map { Library("${it.name} (board package)", it) }
        val candidates = bundled + installed.map { Library("${it.name} ${it.version}", it.folder) }
        val selected = linkedSetOf<Library>()
        val seen = hashSetOf<String>()
        val pending = ArrayDeque(includeNames(source))
        while (pending.isNotEmpty()) {
            val name = pending.removeFirst()
            if (!seen.add(name) || includes.any { File(it, name).isFile }) continue
            val library = candidates.firstOrNull { candidate -> candidate.includes.any { File(it, name).isFile } }
                ?: continue
            if (selected.add(library)) {
                library.files.filter { isUnit(it) || it.extension in setOf("h", "hh", "hpp", "hxx") }
                    .forEach { file ->
                        pending.addAll(includeNames(file.readText()).filterNot { File(file.parentFile, it).isFile })
                    }
            }
        }
        return selected.map { lib ->
            ResolvedLibrary(lib.label, lib.includes, lib.files.filter(::isUnit).sortedBy(File::getPath))
        }
    }

    private data class ResolvedLibrary(val label: String, val includes: List<File>, val units: List<File>)

    private fun includeNames(text: String): List<String> = include.findAll(text)
        .map { it.groupValues[1] }
        .filter { name -> name.isNotEmpty() && '\\' !in name && name.split('/').none { it.isEmpty() || it == ".." } }
        .toList()

    private fun unitsIn(root: File): List<File> = root.walkTopDown().filter(::isUnit).sortedBy(File::getPath).toList()

    private fun isUnit(file: File) = file.isFile && file.extension in setOf("c", "cc", "cpp", "cxx", "S", "s")

    private companion object {
        val crossReferenceFlag = Regex("""(?<!\S)-Wl,--cref(?!\S)""")
        val include = Regex("""(?m)^\s*#\s*include\s*[<"]([^>"]+)[>"]""")
    }
}
