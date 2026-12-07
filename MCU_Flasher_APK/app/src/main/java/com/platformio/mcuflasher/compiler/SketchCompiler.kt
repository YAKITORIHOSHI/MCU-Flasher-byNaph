package com.platformio.mcuflasher.compiler

import java.io.File
import java.io.IOException
import java.util.UUID

internal const val ESP32_XTENSA_CONFIG = "xtensa_esp32.so"

internal enum class SketchBoard(
    val title: String,
    val fqbn: String,
    val uploadBaud: Int,
    val applicationLimit: Int,
    val buildBoard: String,
    val variant: String,
    val cpuHz: Int,
) {
    ESP32("ESP32 Dev Module", "esp32:esp32:esp32", 460800, 0x140000, "ESP32_DEV", "esp32", 240000000),
    UNO("Arduino Uno", "arduino:avr:uno", 115200, 32256, "AVR_UNO", "standard", 16000000),
    UNO_MINI("Arduino UNO Mini", "arduino:avr:unomini", 115200, 32256, "AVR_UNO", "standard", 16000000),
    NANO("Arduino Nano (new bootloader)", "arduino:avr:nano:cpu=atmega328",
        115200, 30720, "AVR_NANO", "eightanaloginputs", 16000000),
    NANO_OLD("Arduino Nano (old bootloader)", "arduino:avr:nano:cpu=atmega328old",
        57600, 30720, "AVR_NANO", "eightanaloginputs", 16000000),
    DUEMILANOVE("Arduino Duemilanove (ATmega328P)", "arduino:avr:diecimila:cpu=atmega328",
        57600, 30720, "AVR_DUEMILANOVE", "standard", 16000000),
    PRO_MINI_5V("Arduino Pro / Pro Mini (5 V, 16 MHz)", "arduino:avr:pro:cpu=16MHzatmega328",
        57600, 30720, "AVR_PRO", "eightanaloginputs", 16000000),
    PRO_MINI_3V3("Arduino Pro / Pro Mini (3.3 V, 8 MHz)", "arduino:avr:pro:cpu=8MHzatmega328",
        57600, 30720, "AVR_PRO", "eightanaloginputs", 8000000);

    val isAvr get() = this != ESP32
    val architecture get() = if (isAvr) "avr" else "esp32"
}

internal data class SketchSource(val document: Any, val fileName: String, val text: String)

internal class CompiledSketch(val source: SketchSource, val board: SketchBoard, val images: List<BoardImage>) {
    fun matches(document: Any, text: CharSequence, board: SketchBoard?): Boolean =
        source.document === document && source.text.contentEquals(text) && this.board == board
}

internal class BoardImage(val offset: Int, val bytes: ByteArray)

/** Builds the selected board's Arduino recipe from a snapshot in a private workspace. */
internal class SketchCompiler(
    private val cache: File,
    private val toolchain: File,
    private val run: suspend (List<String>, File, (String) -> Unit) -> Int,
) {
    suspend fun build(
        source: SketchSource,
        board: SketchBoard,
        platform: File,
        sdk: File?,
        toolVersion: String,
        status: (String) -> Unit,
        log: (String) -> Unit,
        installedLibraries: List<LibrarySource> = emptyList(),
    ): CompiledSketch {
        val directory = File(cache, "sketch-${UUID.randomUUID()}")
        if ((!cache.isDirectory && !cache.mkdirs()) || !directory.mkdir()) {
            throw IOException("Could not create the build workspace.")
        }
        try {
            val core = File(platform, if (board.isAvr) "cores/arduino" else "cores/esp32")
            val variant = File(platform, "variants/${board.variant}")
            if (!core.isDirectory || !variant.isDirectory) throw IOException("The selected board package is incomplete.")
            val sketch = File(directory, source.fileName + ".cpp")
            sketch.writeText(InoPreprocessor.process(listOf(source.fileName to source.text)))
            val includes = listOf(core, variant, directory)
            status("Resolving libraries…")
            val libraries = librariesFor(File(platform, "libraries"), installedLibraries, includes, source.text)
            if (libraries.isEmpty()) log("Libraries used: none")
            else libraries.forEach { log("Library: ${it.label}") }
            val recipe = Recipe(board, sdk)
            val coreVersion = if (board.isAvr) toolVersion else "$toolVersion-esp32-${Esp32Platform.VERSION}"
            val archive = File(cache, "core-v3-${board.buildBoard}-${board.variant}-${board.cpuHz}-$coreVersion.a")
            if (!archive.isFile || archive.length() == 0L) {
                val units = unitsIn(core)
                if (units.isEmpty()) throw IOException("The Arduino core has no source files.")
                log("Building the Arduino core (${units.size} sources).")
                val objects = compileUnits(units, "Arduino core", recipe, includes, directory, status, log, inCore = true)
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
            } else {
                log("Reusing the cached Arduino core.")
            }

            val allIncludes = includes + libraries.flatMap { it.includes }
            log("Building the sketch and its libraries.")
            val objects = compileUnits(
                listOf(sketch) + libraries.flatMap { it.units }, source.fileName,
                recipe, allIncludes, directory, status, log,
            )
            status("Linking ${source.fileName}…")
            val elf = File(directory, "sketch.elf")
            command(recipe.link(objects, archive, elf), directory, "Linking the sketch", log)
            val images = if (board.isAvr) {
                val binary = File(directory, "sketch.bin")
                command(
                    listOf(recipe.program("objcopy"), "-O", "binary", "-j", ".text", "-j", ".data", elf.path, binary.path),
                    directory, "Preparing the AVR application", log,
                )
                listOf(BoardImage(0, binary.readBytes()))
            } else {
                espImages(elf, platform, checkNotNull(sdk))
            }
            val applicationBytes = images.last().bytes.size
            if (applicationBytes !in 1..board.applicationLimit) {
                throw IOException("Application uses $applicationBytes bytes. ${board.title} allows ${board.applicationLimit}.")
            }
            log("Application uses $applicationBytes of ${board.applicationLimit} flash bytes.")
            images.forEach { log("Image at 0x${it.offset.toString(16)}: ${it.bytes.size} bytes.") }
            return CompiledSketch(source, board, images)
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
        status: (String) -> Unit,
        log: (String) -> Unit,
        inCore: Boolean = false,
    ): List<File> = sources.mapIndexed { index, source ->
        if (index % 8 == 0 || index == sources.lastIndex) {
            status("Compiling $label… ${index + 1} of ${sources.size}")
        }
        val obj = File(directory, "${if (inCore) "core" else "sketch"}-$index.o")
        command(recipe.compile(source, obj, includes, inCore), directory, "Compiling ${source.name}", log)
        obj
    }

    private suspend fun command(args: List<String>, directory: File, description: String, log: (String) -> Unit) {
        log(description)
        val exitCode = run(args, directory, log)
        if (exitCode != 0) throw IOException("$description failed (exit $exitCode).")
    }

    private fun espImages(elf: File, platform: File, sdk: File): List<BoardImage> {
        fun image(file: File, hashAt: Int? = null) = EspImage.fromElf(
            ElfFile(file.readBytes()), EspImage.FLASH_MODE_DIO, EspImage.FLASH_4MB_80M, hashAt,
        )
        val partitionDir = File(platform, "tools/partitions")
        return listOf(
            BoardImage(0x1000, image(File(sdk, "bin/bootloader_dio_80m.elf"))),
            BoardImage(0x8000, File(partitionDir, "default.bin").readBytes()),
            BoardImage(0xe000, File(partitionDir, "boot_app0.bin").readBytes()),
            BoardImage(0x10000, image(elf, 0xb0)),
        )
    }

    private inner class Recipe(private val board: SketchBoard, private val sdk: File?) {
        private val avr = board.isAvr
        private val common = listOf("-no-canonical-prefixes", "-DARDUINO=10607", "-DARDUINO_${board.buildBoard}",
            "-DF_CPU=${board.cpuHz}L")
        private val avrFlags = listOf("-mmcu=atmega328p", "-DARDUINO_ARCH_AVR")
        private val espFlags = listOf(
            "-mdynconfig=$ESP32_XTENSA_CONFIG", "-DARDUINO_ARCH_ESP32",
            "-DARDUINO_BOARD=\"${board.buildBoard}\"", "-DARDUINO_VARIANT=\"${board.variant}\"", "-DARDUINO_PARTITION_default",
            "-DARDUINO_HOST_OS=\"linux\"", "-DARDUINO_FQBN=\"${board.fqbn}\"", "-DESP32=ESP32",
            "-DCORE_DEBUG_LEVEL=0", "-DARDUINO_RUNNING_CORE=1", "-DARDUINO_EVENT_RUNNING_CORE=1",
            "-DARDUINO_USB_CDC_ON_BOOT=0",
        )

        fun program(name: String): String = File(
            toolchain, if (avr) "avr/bin/avr-$name" else "bin/xtensa-esp-elf-$name",
        ).path

        private fun flags(name: String) = "@${checkNotNull(sdk).path}/flags/$name"

        fun compile(source: File, obj: File, includes: List<File>, core: Boolean): List<String> {
            val assembly = source.extension == "S"
            val cpp = source.extension in setOf("cc", "cpp", "cxx")
            val languageFlags = if (avr) {
                when {
                    assembly -> listOf("-x", "assembler-with-cpp", "-g", "-flto")
                    cpp -> listOf("-g", "-Os", "-std=gnu++11", "-fpermissive", "-fno-exceptions",
                        "-ffunction-sections", "-fdata-sections", "-fno-threadsafe-statics", "-Wno-error=narrowing", "-flto")
                    else -> listOf("-g", "-Os", "-std=gnu11", "-ffunction-sections", "-fdata-sections",
                        "-flto", "-fno-fat-lto-objects")
                }
            } else {
                when {
                    assembly -> listOf("-Os", "-x", "assembler-with-cpp", flags("S_flags"))
                    cpp -> listOf("-Os", "-Werror=return-type", flags("cpp_flags"))
                    else -> listOf("-Os", "-Werror=return-type", flags("c_flags"))
                }
            }
            val target = if (avr) avrFlags else espFlags + listOf(
                flags("defines"), "-iprefix", "${checkNotNull(sdk).path}/include/", flags("includes"),
                "-I${sdk.path}/dio_qspi/include", "-I${sdk.path}",
            ) + if (core) listOf("-DARDUINO_CORE_BUILD") else emptyList()
            return listOf(program(if (cpp) "g++" else "gcc"), "-c") + common + languageFlags + target +
                includes.map { "-I${it.path}" } + listOf(source.path, "-o", obj.path)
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
            val sdk = checkNotNull(sdk)
            // The SDK's cross-reference report can write several megabytes to the build console.
            val linkFlags = File(elf.parentFile, "ld_flags")
            linkFlags.writeText(File(sdk, "flags/ld_flags").readText().replace(crossReferenceFlag, ""))
            return listOf(
                program("g++"), "-no-canonical-prefixes", "-mdynconfig=$ESP32_XTENSA_CONFIG",
                // The pinned SDK links with -fno-lto, so this toolchain needs no linker plugin.
                "-fno-use-linker-plugin",
                "-L${sdk.path}/lib", "-L${sdk.path}/ld", "-L${sdk.path}/dio_qspi", "-Wl,--wrap=esp_panic_handler",
                "-Wl,--wrap=esp_bt_mem_release", "-Wl,--wrap=esp_bt_controller_mem_release",
                "-Wl,--wrap=_Z21esp_matter_mem_callocjj",
                "-Wl,--wrap=_Z22esp_matter_mem_reallocPvj", "-Wl,--wrap=_Z19esp_matter_mem_freePv",
                "@${linkFlags.path}", flags("ld_scripts"), "-Wl,--start-group",
            ) + inputs + listOf(flags("ld_libs"), "-Wl,--end-group", "-Wl,-EL") + output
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

    private fun isUnit(file: File) = file.isFile && file.extension in setOf("c", "cc", "cpp", "cxx", "S")

    private companion object {
        val crossReferenceFlag = Regex("""(?<!\S)-Wl,--cref(?!\S)""")
        val include = Regex("""(?m)^\s*#\s*include\s*[<"]([^>"]+)[>"]""")
    }
}
