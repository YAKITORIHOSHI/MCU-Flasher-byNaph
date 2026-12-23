package com.platformio.mcuflasher.compiler

import java.io.File
import java.io.IOException
import java.util.Locale
import java.util.Properties
import java.util.concurrent.ConcurrentHashMap

/** One choice of an Arduino IDE board menu, as the board package's boards.txt defines it. */
internal class BoardOption(val id: String, val label: String, val props: Map<String, String>)

internal class BoardDefinition(val props: Map<String, String>, val menus: Map<String, List<BoardOption>>)

/** A board package's boards.txt: the menu titles and each board's settings and menus, in file order. */
internal class BoardsTxt(val titles: Map<String, String>, val boards: Map<String, BoardDefinition>) {
    companion object {
        private val cache = ConcurrentHashMap<String, Pair<String, BoardsTxt>>()

        fun read(file: File): BoardsTxt {
            val stamp = "${file.length()}:${file.lastModified()}"
            cache[file.path]?.takeIf { it.first == stamp }?.let { return it.second }
            return parse(file.readText()).also { cache[file.path] = stamp to it }
        }

        fun parse(text: String): BoardsTxt {
            val titles = LinkedHashMap<String, String>()
            val props = LinkedHashMap<String, LinkedHashMap<String, String>>()
            val labels = LinkedHashMap<String, LinkedHashMap<String, LinkedHashMap<String, String>>>()
            val optionProps = HashMap<Triple<String, String, String>, LinkedHashMap<String, String>>()
            text.lineSequence().forEach { raw ->
                val line = raw.trim()
                val equals = line.indexOf('=')
                if (line.startsWith("#") || equals <= 0) return@forEach
                val key = line.substring(0, equals).trim()
                val value = line.substring(equals + 1).trim()
                val parts = key.split('.')
                when {
                    parts.size == 2 && parts[0] == "menu" -> titles[parts[1]] = value
                    parts.size >= 4 && parts[1] == "menu" -> if (parts.size == 4) {
                        labels.getOrPut(parts[0]) { LinkedHashMap() }.getOrPut(parts[2]) { LinkedHashMap() }[parts[3]] = value
                    } else {
                        optionProps.getOrPut(Triple(parts[0], parts[2], parts[3])) { LinkedHashMap() }[parts.drop(4).joinToString(".")] = value
                    }
                    parts.size >= 2 -> props.getOrPut(parts[0]) { LinkedHashMap() }[parts.drop(1).joinToString(".")] = value
                }
            }
            val boards = props.keys.associateWith { board ->
                BoardDefinition(props.getValue(board), labels[board].orEmpty().mapValues { (menu, options) ->
                    options.map { (id, label) -> BoardOption(id, label, optionProps[Triple(board, menu, id)].orEmpty()) }
                })
            }
            return BoardsTxt(titles, boards)
        }
    }
}

/** What a sketch's Flavour changes in a build and upload; [of] is the board as the app defines it. */
internal data class BoardTuning(
    val cpuHz: Int,
    val uploadBaud: Int,
    val applicationLimit: Int,
    val esp: EspBoardProfile?,
    /** Defines to set (a value, or "" for a bare define) or, with null, to leave out. */
    val macros: Map<String, String?> = emptyMap(),
    val choices: Map<String, String> = emptyMap(),
) {
    val flashBytes get() = esp?.flashBytes ?: 0

    /** [flags] with each -D the Flavour names replaced or removed, and its new defines added. */
    fun applyTo(flags: List<String>): List<String> {
        if (macros.isEmpty()) return flags
        val seen = HashSet<String>()
        val kept = flags.mapNotNull { flag ->
            val name = defineName(flag) ?: return@mapNotNull flag
            if (name !in macros) return@mapNotNull flag
            seen += name
            macros[name]?.let { define(name, it) }
        }
        return kept + macros.filterKeys { it !in seen }.mapNotNull { (name, value) -> value?.let { define(name, it) } }
    }

    companion object {
        fun of(board: SketchBoard) = BoardTuning(board.cpuHz, board.uploadBaud, board.applicationLimit, board.esp)
        private fun define(name: String, value: String) = if (value.isEmpty()) "-D$name" else "-D$name=$value"
        internal fun defineName(flag: String) = flag.takeIf { it.startsWith("-D") }?.drop(2)?.substringBefore('=')
    }
}

internal class FlavourChoice(val id: String, val label: String, val supported: Boolean)

internal class FlavourMenu(
    val id: String,
    val title: String,
    val default: String,
    val selected: String,
    val options: List<FlavourChoice>,
) {
    val changed get() = selected != default
    fun label(option: String) = options.firstOrNull { it.id == option }?.label ?: option
}

/** A board's menus for one sketch, or why it has none. */
internal class FlavourMenus(val board: SketchBoard, val menus: List<FlavourMenu>, val reason: String = "") {
    val changed get() = menus.count(FlavourMenu::changed)
}

internal class FlavourFailure(message: String) : IOException(message)

/**
 * Flavour: the Arduino IDE's Tools menu options for the selected board, kept per sketch in the sketch's folder.
 * A new sketch starts at the board as the app defines it; only options this compiler can build can be picked.
 */
internal object SketchFlavour {
    const val FILE = ".flavour"
    const val UPLOAD_SPEED = "UploadSpeed"

    private val macroKeys = mapOf(
        "build.cdc_on_boot" to "ARDUINO_USB_CDC_ON_BOOT", "build.msc_on_boot" to "ARDUINO_USB_MSC_ON_BOOT",
        "build.dfu_on_boot" to "ARDUINO_USB_DFU_ON_BOOT", "build.usb_mode" to "ARDUINO_USB_MODE",
        "build.code_debug" to "CORE_DEBUG_LEVEL",
    )
    private val flagKeys = setOf("build.loop_core", "build.event_core", "build.defines", "build.debug_port", "build.debug_level")
    private val espOnly = setOf("build.partitions", "build.flash_size", "build.boot", "build.flash_mode", "build.psram_type", "build.memory_type")
    private val valueKeys = setOf("upload.speed", "upload.maximum_size", "build.f_cpu") + espOnly
    // Settings for tools the app does not use: picking them changes nothing it builds or writes.
    private val ignored = Regex(
        """^(bootloader|program|debug|recipe|tools)\.|^upload\.(tool|protocol|use_1200bps_touch|wait_for_upload_port|""" +
            """maximum_data_size|extra_flags|flags)(\.|$)|\.(windows|linux|macosx)$|^build\.(img_freq|copy_jtag_files|""" +
            """openocdscript|flash_size_bytes|eeprom_start|spiffs_[a-z]+|rfcal_addr)$|^(vid|pid)\.|^upload_port\.""",
    )
    private val flashModes = mapOf("qio" to 0, "qout" to 1, "dio" to 2, "dout" to 3)

    fun boardsTxt(platform: File) = File(platform, "boards.txt")

    /** The board's id in boards.txt and the menu choices its app definition names, such as Nano's cpu=atmega328. */
    private fun boardKey(board: SketchBoard): Pair<String, Map<String, String>> {
        val parts = board.fqbn.split(':')
        val named = parts.getOrNull(3).orEmpty().split(',').filter { '=' in it }
            .associate { it.substringBefore('=') to it.substringAfter('=') }
        return parts[2] to named
    }

    // ── the sketch's choices ─────────────────────────────────────────────────

    fun read(sketch: File?, board: SketchBoard): Map<String, String> {
        val file = sketch?.let { File(it, FILE) }?.takeIf(File::isFile) ?: return emptyMap()
        val properties = Properties()
        try {
            file.inputStream().use(properties::load)
        } catch (_: IOException) {
            return emptyMap()
        } catch (_: IllegalArgumentException) {
            return emptyMap()
        }
        val prefix = "${board.name}."
        return properties.stringPropertyNames().filter { it.startsWith(prefix) }.sorted()
            .associate { it.removePrefix(prefix) to properties.getProperty(it) }
    }

    private fun write(sketch: File, board: SketchBoard, choices: Map<String, String>) {
        val file = File(sketch, FILE)
        val properties = Properties()
        if (file.isFile) runCatching { file.inputStream().use(properties::load) }
        properties.stringPropertyNames().filter { it.startsWith("${board.name}.") }.forEach(properties::remove)
        choices.forEach { (menu, option) -> properties.setProperty("${board.name}.$menu", option) }
        if (properties.isEmpty) {
            if (file.exists() && !file.delete()) throw IOException("Could not reset the Flavour of this sketch.")
            return
        }
        if (!sketch.isDirectory) throw IOException("This sketch is unavailable.")
        val staged = File.createTempFile(".flavour-", ".tmp", sketch)
        try {
            staged.outputStream().use { stream ->
                // Properties writes a time stamp; the sorted lines keep the file stable otherwise.
                val text = properties.stringPropertyNames().sorted().joinToString("") { "$it=${properties.getProperty(it)}\n" }
                stream.write(text.toByteArray())
                stream.fd.sync()
            }
            if (!staged.renameTo(file)) throw IOException("Could not save the Flavour of this sketch.")
        } finally {
            staged.delete()
        }
    }

    // ── the board's menus ────────────────────────────────────────────────────

    private class Resolved(val definition: BoardDefinition, val defaults: Map<String, String>)

    private fun resolve(board: SketchBoard, boards: BoardsTxt): Resolved? {
        val (id, named) = boardKey(board)
        val definition = boards.boards[id] ?: return null
        val base = baseValues(board)
        val defaults = definition.menus.mapValues { (menu, options) ->
            named[menu]?.takeIf { wanted -> options.any { it.id == wanted } }
                ?: options.firstOrNull { option -> option.props.all { (key, value) -> base[key]?.let { it == value } ?: true } }?.id
                ?: options.first().id
        }
        return Resolved(definition, defaults)
    }

    /** The app's own settings for [board] in boards.txt's terms, to find the menu choice each one matches. */
    private fun baseValues(board: SketchBoard): Map<String, String> {
        val values = mutableMapOf(
            "upload.speed" to board.uploadBaud.toString(), "build.f_cpu" to "${board.cpuHz}L",
            "upload.maximum_size" to board.applicationLimit.toString(), "build.code_debug" to "0",
            "build.loop_core" to "-DARDUINO_RUNNING_CORE=1", "build.event_core" to "-DARDUINO_EVENT_RUNNING_CORE=1",
        )
        if (board.isAvr) values["build.mcu"] = "atmega328p"
        val profile = board.esp
        if (profile != null && !board.isEsp8266) {
            values += mapOf(
                "build.mcu" to profile.chip.mcu, "build.partitions" to profile.partitions,
                "build.flash_size" to "${profile.flashMiB}MB", "build.boot" to profile.bootMode,
                "build.flash_mode" to (flashModes.entries.firstOrNull { it.value == profile.flashMode }?.key ?: ""),
                "build.psram_type" to "qspi", "build.defines" to "",
            )
            profile.usbDefines.forEach { flag ->
                val name = BoardTuning.defineName(flag) ?: return@forEach
                macroKeys.entries.firstOrNull { it.value == name }?.let { values[it.key] = flag.substringAfter('=') }
            }
        }
        return values
    }

    /** The settings that differ between two choices of one menu. */
    private fun changes(from: BoardOption, to: BoardOption): Map<String, String> =
        (from.props.keys + to.props.keys).filter { from.props[it].orEmpty() != to.props[it].orEmpty() }
            .associateWith { to.props[it].orEmpty() }

    private fun supported(board: SketchBoard, changes: Map<String, String>, platform: File?): Boolean =
        changes.all { (key, value) ->
            when {
                ignored.containsMatchIn(key) -> true
                "{" in value -> false
                key in espOnly && (board.esp == null || board.isEsp8266) -> false
                key == "build.partitions" -> value.isNotBlank() &&
                    (platform == null || File(platform, "tools/partitions/$value.csv").isFile)
                key == "build.flash_size" -> Regex("""\d+MB""").matches(value)
                key == "build.flash_mode" -> value in flashModes
                key == "build.boot" -> value in flashModes || value == "opi"
                // The USB loader can't change an ESP8266's upload speed.
                key == "upload.speed" && board.isEsp8266 -> value == board.uploadBaud.toString()
                key in setOf("upload.speed", "upload.maximum_size") -> value.toIntOrNull()?.let { it > 0 } == true
                key == "build.f_cpu" -> value.removeSuffix("L").toIntOrNull()?.let { it > 0 } == true
                key in valueKeys -> value.isNotBlank()
                key in macroKeys -> value.isNotBlank()
                key in flagKeys -> value.split(Regex("\\s+")).filter(String::isNotEmpty).all { it.startsWith("-D") && it.length > 2 }
                else -> false
            }
        }

    /** The menus of [board] for a sketch whose stored choices are [choices]; [platform] is its installed package. */
    fun describe(board: SketchBoard, platform: File?, choices: Map<String, String>): FlavourMenus {
        val file = platform?.let(::boardsTxt)
        if (file == null || !file.isFile) {
            return FlavourMenus(board, emptyList(), "Prepare the ${board.title} board package first: compile once or install it in Bootstrap.")
        }
        val boards = BoardsTxt.read(file)
        val resolved = resolve(board, boards)
            ?: return FlavourMenus(board, emptyList(), "${board.title} is not in its board package's boards.txt.")
        val menus = resolved.definition.menus.map { (id, options) ->
            val default = options.first { it.id == resolved.defaults.getValue(id) }
            val listed = options.map { FlavourChoice(it.id, it.label, it === default || supported(board, changes(default, it), platform)) }
            val selected = choices[id]?.takeIf { wanted -> listed.any { it.id == wanted && it.supported } } ?: default.id
            FlavourMenu(id, boards.titles[id] ?: id, default.id, selected, listed)
        }.sortedBy { it.id.lowercase(Locale.ROOT) }
        if (menus.isEmpty()) return FlavourMenus(board, emptyList(), "${board.title} has no options: it builds as defined.")
        return FlavourMenus(board, menus)
    }

    fun choose(sketch: File, board: SketchBoard, platform: File?, menu: String, option: String): FlavourMenus {
        val state = describe(board, platform, read(sketch, board))
        if (state.reason.isNotEmpty()) throw FlavourFailure(state.reason)
        val target = state.menus.firstOrNull { it.id == menu } ?: throw FlavourFailure("${board.title} has no $menu option.")
        val choice = target.options.firstOrNull { it.id == option } ?: throw FlavourFailure("${target.title} has no $option choice.")
        if (!choice.supported) throw FlavourFailure("${target.title}: ${choice.label} can't be built on Android yet.")
        val choices = state.menus.filter { it.changed && it.id != menu }.associate { it.id to it.selected }.toMutableMap()
        if (option != target.default) choices[menu] = option
        write(sketch, board, choices)
        return describe(board, platform, read(sketch, board))
    }

    fun restore(sketch: File, board: SketchBoard, platform: File?): FlavourMenus {
        write(sketch, board, emptyMap())
        return describe(board, platform, emptyMap())
    }

    /**
     * What the stored [choices] change in a build of [board], with a note for each one; a choice the package no
     * longer offers or this compiler can't build is skipped with a note, so the build matches the board as defined.
     */
    fun tuning(board: SketchBoard, platform: File?, choices: Map<String, String>): Pair<BoardTuning, List<String>> {
        val plain = BoardTuning.of(board)
        if (choices.isEmpty()) return plain to emptyList()
        val file = platform?.let(::boardsTxt)?.takeIf(File::isFile)
            ?: throw FlavourFailure("The ${board.title} board package has no boards.txt for this sketch's Flavour.")
        val resolved = resolve(board, BoardsTxt.read(file)) ?: return plain to listOf("Flavour: ${board.title} has no options here.")
        val boards = BoardsTxt.read(file)
        var tuning = plain
        val notes = mutableListOf<String>()
        val macros = linkedMapOf<String, String?>()
        var profile = board.esp
        choices.toSortedMap().forEach { (menu, option) ->
            val options = resolved.definition.menus[menu]
            val title = boards.titles[menu] ?: menu
            val default = options?.firstOrNull { it.id == resolved.defaults[menu] }
            val picked = options?.firstOrNull { it.id == option }
            if (default == null || picked == null) {
                notes += "Flavour: $title has no $option choice now; it builds with the default."
                return@forEach
            }
            if (picked === default) return@forEach
            val change = changes(default, picked)
            if (!supported(board, change, platform)) {
                notes += "Flavour: $title: ${picked.label} can't be built on Android; it builds with the default."
                return@forEach
            }
            change.forEach { (key, value) ->
                when {
                    ignored.containsMatchIn(key) -> Unit
                    key == "upload.speed" -> tuning = tuning.copy(uploadBaud = value.toInt())
                    key == "upload.maximum_size" -> tuning = tuning.copy(applicationLimit = value.toInt())
                    key == "build.f_cpu" -> tuning = tuning.copy(cpuHz = value.removeSuffix("L").toInt())
                    key == "build.partitions" -> profile = profile?.copy(partitions = value)
                    key == "build.flash_size" -> profile = profile?.copy(flashMiB = value.removeSuffix("MB").toInt())
                    key == "build.boot" -> profile = profile?.copy(bootMode = value)
                    key == "build.flash_mode" -> profile = profile?.copy(flashMode = flashModes.getValue(value))
                    key == "build.psram_type" -> profile = profile?.copy(psram = value)
                    key == "build.memory_type" -> profile = profile?.copy(memory = value)
                    key in macroKeys -> macros[macroKeys.getValue(key)] = value
                    key in flagKeys -> {
                        // The default's defines leave, the choice's come in: PSRAM Enabled adds BOARD_HAS_PSRAM.
                        default.props[key].orEmpty().split(Regex("\\s+")).mapNotNull(BoardTuning::defineName)
                            .forEach { name -> macros.putIfAbsent(name, null) }
                        value.split(Regex("\\s+")).filter(String::isNotEmpty).forEach { flag ->
                            macros[checkNotNull(BoardTuning.defineName(flag))] = flag.drop(2).substringAfter('=', "")
                        }
                    }
                }
            }
            notes += "Flavour: $title: ${picked.label}"
        }
        // The stored choices name this build, also one skipped above, so the next compile with them reuses it.
        return tuning.copy(esp = profile, macros = macros, choices = choices) to notes
    }
}
