package com.platformio.mcuflasher.sketches

import com.platformio.mcuflasher.compiler.InoPreprocessor
import java.util.Locale
import kotlin.io.encoding.Base64

/** The Arduino C++ template of a new sketch's main .ino, the same text the desktop writes. */
internal const val NEW_SKETCH_SOURCE = "void setup() {\n\n}\n\nvoid loop() {\n\n}\n"

/** The Arduino C template of a new sketch's main .c: bare AVR C with its own main(). */
internal const val NEW_C_SKETCH_SOURCE =
    "#include <avr/io.h>\n\nint main(void) {\n    \n    while (1) {\n\n    }\n\n}\n"

/** The PLC template of a new sketch's main .S: AVR assembly with one global main, the desktop's empty template. */
internal const val NEW_PLC_SKETCH_SOURCE = "#include <avr/io.h>\n\n.global main\nmain:\n\nloop:\n    rjmp loop\n"

/** The MicroPython template of a new sketch's main.py, the same text the desktop writes. */
internal const val NEW_PYTHON_SKETCH_SOURCE = "import micropython\n\nprint(\"Hello from MicroPython!\")\n"

/** What a new sketch's main file is: Standard Arduino (.ino Arduino C++ or .c Arduino C), PLC (.S) or MicroPython (main.py). */
internal enum class SketchKind(val extension: String, val label: String, val template: String) {
    INO("ino", "Arduino C++ (.ino)", NEW_SKETCH_SOURCE),
    C("c", "Arduino C (.c)", NEW_C_SKETCH_SOURCE),
    PLC("S", "PLC (.S)", NEW_PLC_SKETCH_SOURCE),
    PYTHON("py", "MicroPython (main.py)", NEW_PYTHON_SKETCH_SOURCE),
}

/**
 * The desktop's sketch layout, shared by the phone and Cloud: a main `<Name>.ino` or `<Name>.c` and its notes
 * (.txt, .md) in the root; the other C and C++ files in `src/h`, `src/hpp`, `src/cpp`, `src/c` and `src/S`; the
 * Web Bundle in `data/`. A MicroPython sketch keeps `main.py` and its modules in the root and its files in `data/`.
 * Paths here are relative to the sketch folder and always use `/`.
 */
internal object SketchLayout {
    const val MAX_DEPTH = 8

    /** The folder each root helper file moves to on open. */
    private val sourceFolders = mapOf("h" to "src/h", "hpp" to "src/hpp", "cpp" to "src/cpp", "c" to "src/c", "s" to "src/S")
    private val rootTypes = setOf("ino", "c", "cpp", "h", "hpp", "s", "txt", "md", "py")
    private val srcTypes = setOf("ino", "c", "cc", "cpp", "cxx", "h", "hh", "hpp", "hxx", "s", "txt")
    private val compiledTypes = setOf("ino", "c", "cc", "cpp", "cxx", "h", "hh", "hpp", "hxx", "s")
    private val reservedName = Regex("(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\\..*)?", RegexOption.IGNORE_CASE)
    private val quotedInclude = Regex("^([ \\t]*#[ \\t]*include[ \\t]*\")([^\"\\r\\n]+)(\")", RegexOption.MULTILINE)
    private val inoMain = Regex("\\bvoid\\s+(?:setup|loop)\\s*\\(\\s*(?:void)?\\s*\\)\\s*\\{")
    private val cMain = Regex("(?<![\\w])int\\s+main\\s*\\(\\s*(?:void)?\\s*\\)\\s*\\{")

    fun extension(path: String) = path.substringAfterLast('/').substringAfterLast('.', "").lowercase(Locale.ROOT)
    fun fileName(path: String) = path.substringAfterLast('/')
    fun isRoot(path: String) = '/' !in path

    /** One folder or file name of a sketch path, by the desktop's rule, so the sketch also opens on Windows. */
    fun validPart(part: String): Boolean = part.isNotEmpty() && part != "." && part != ".." && !part.startsWith('.') &&
        !part.endsWith('.') && !part.endsWith(' ') && part.none { it.code < 32 || it.code == 127 || it in "/\\:<>\"|?*" } &&
        !reservedName.matches(part)

    /** A file a sketch keeps: a root source or note, a C/C++ file under `src/`, or any file under `data/`. */
    fun isSketchPath(path: String): Boolean {
        val parts = path.split('/')
        if (parts.size > MAX_DEPTH || !parts.all(::validPart) || path.encodeToByteArray().size > 240) return false
        val type = extension(path)
        return when {
            parts.size == 1 -> type in rootTypes
            parts[0] == "src" -> type in srcTypes
            else -> parts[0] == "data"
        }
    }

    /** Compiled into the firmware: sources and headers, never the notes or the Web Bundle. */
    fun isCompiled(path: String) = !path.startsWith("data/") && extension(path) in compiledTypes

    fun isNote(path: String) = isRoot(path) && extension(path) in setOf("txt", "md", "py")

    /** The types the editor shows as tabs; other files, .cc, .cxx, .hh and .hxx included, stay in the sketch and still build. */
    private val tabTypes = setOf("ino", "h", "hpp", "c", "cpp", "s", "html", "css", "js", "txt", "md")
    /** Notes MCU Flasher writes for AI agents itself: kept with the sketch, never a tab and never in Cloud. */
    private val appNotes = setOf("agents.md", "opencode.md")

    /** Whether [path] is one of the notes MCU Flasher writes for AI agents, such as the root AGENTS.md. */
    fun isAppNote(path: String) = isRoot(path) && path.lowercase(Locale.ROOT) in appNotes

    /** Whether [path] is a tab in the editor: a listed type (.py in a MicroPython sketch), and not one of the app's own notes. */
    fun isTab(path: String, python: Boolean = false) =
        (extension(path) in tabTypes || python && extension(path) == "py") && !isAppNote(path)

    /** A root file an older app saved under its flat Cloud name, such as `src~cpp~Motor.cpp`: its real path. */
    fun flatNamePath(name: String): String? =
        if (isRoot(name)) pathOfCloudName(name)?.takeIf { !it.second }?.first?.takeIf { it != name } else null

    /** A top-level `int main(void) {` (comments and strings ignored), so the .c file is a main sketch. */
    fun hasCMain(source: String): Boolean = defines(source, cMain)

    /** A top-level `setup()` or `loop()` definition, so the .ino file is a main sketch. */
    fun hasInoMain(source: String): Boolean = defines(source, inoMain)

    /** `.global main` (or `.globl main`) and a `main:` label at a line's start, so the .S file is a PLC main. */
    fun hasAsmMain(source: String): Boolean {
        val code = asmComments.replace(source) { match -> "\n".repeat(match.value.count { it == '\n' }).ifEmpty { " " } }
        return asmGlobalMain.containsMatchIn(code) && asmMainLabel.containsMatchIn(code)
    }

    private val asmComments = Regex("/\\*[\\s\\S]*?\\*/|//[^\\n]*|;[^\\n]*")
    private val asmGlobalMain = Regex("(?m)^[ \\t]*\\.glob(?:a)?l[ \\t]+main[ \\t]*$")
    private val asmMainLabel = Regex("(?m)^main[ \\t]*:")

    private fun defines(source: String, pattern: Regex): Boolean {
        val code = InoPreprocessor.blankCommentsAndStrings(source)
        return pattern.findAll(code).any { match -> depthAt(code, match.range.first) == 0 }
    }

    private fun depthAt(code: String, index: Int): Int {
        var depth = 0
        for (i in 0 until index) when (code[i]) {
            '{' -> depth++
            '}' -> if (depth > 0) depth--
        }
        return depth
    }

    /**
     * The root files that hold a main sketch: `.ino` files that define setup() or loop(), `.c` files that define
     * main(), and PLC `.S` files with a global main. More than one means the sketch has a duplicate main, which only
     * the user can settle.
     */
    fun mainFiles(files: List<SketchFile>): List<String> = files.filter { file ->
        isRoot(file.name) && !file.binary && when (extension(file.name)) {
            "ino" -> hasInoMain(file.source)
            "c" -> hasCMain(file.source)
            "s" -> file.name.endsWith(".S") && hasAsmMain(file.source)
            else -> false
        }
    }.map { it.name }

    /** The main sketch's language: an Arduino C main replaces the core's main(), and keeps the AI to plain C. */
    fun isCMain(path: String) = isRoot(path) && extension(path) == "c"

    /** A PLC sketch: its main is AVR assembly in a root `.S`, which replaces the core's main(). */
    fun isAsmMain(path: String) = isRoot(path) && path.endsWith(".S")

    /** A MicroPython sketch: its main is always the root `main.py`, which the board runs after each restart. */
    fun isPythonMain(path: String) = path == "main.py"

    /** The tag a sketch shows: "PLC" for a .S main, "MicroPython" for main.py, "Standard Arduino" otherwise. */
    fun kindLabel(main: String) = when {
        isAsmMain(main) -> "PLC"
        isPythonMain(main) -> "MicroPython"
        else -> "Standard Arduino"
    }

    /**
     * Where each root helper file moves on open: `.h`, `.hpp`, `.cpp`, `.c` and `.S` go to their `src` folder. The
     * main file, any other root `.c` with main(), a file whose place is taken and a MicroPython sketch's files stay.
     */
    fun organizePlan(files: List<SketchFile>, main: String): Map<String, String> {
        if (isPythonMain(main)) return emptyMap()
        val taken = files.map { it.name.lowercase(Locale.ROOT) }.toMutableSet()
        val mains = mainFiles(files).toSet()
        val moves = linkedMapOf<String, String>()
        for (file in files) {
            if (!isRoot(file.name) || file.name == main || file.name in mains || file.binary) continue
            // An older app saved some files under their flat Cloud name, such as src~cpp~Motor.cpp: back they go.
            val target = flatNamePath(file.name)
                ?: sourceFolders[extension(file.name)]?.let { "$it/${file.name}" }
                ?: continue
            if (target.lowercase(Locale.ROOT) in taken) continue
            taken.add(target.lowercase(Locale.ROOT))
            moves[file.name] = target
        }
        return moves
    }

    /** [files] after [moves], with every quoted include of a moved root file pointing at its new place. */
    fun organize(files: List<SketchFile>, moves: Map<String, String>): List<SketchFile> {
        if (moves.isEmpty()) return files
        val rootNames = files.filter { isRoot(it.name) }.map { it.name }.toSet()
        return files.map { file ->
            val path = moves[file.name] ?: file.name
            val source = if (file.binary || extension(path) !in compiledTypes) file.source
            else rewriteIncludes(file.source, path, rootNames, moves)
            SketchFile(path, source, file.binary)
        }
    }

    fun rewriteIncludes(source: String, path: String, rootNames: Set<String>, moves: Map<String, String>): String =
        quotedInclude.replace(source) { match ->
            val name = match.groupValues[2]
            if ('/' in name || '\\' in name || name !in rootNames || (name !in moves && isRoot(path))) {
                match.value
            } else {
                match.groupValues[1] + relativePath(path.substringBeforeLast('/', ""), moves[name] ?: name) + match.groupValues[3]
            }
        }

    /** [target] seen from folder [from], both relative to the sketch folder. */
    fun relativePath(from: String, target: String): String {
        val base = from.split('/').filter(String::isNotEmpty)
        val parts = target.split('/')
        var common = 0
        while (common < base.size && common < parts.size - 1 && base[common] == parts[common]) common++
        return (List(base.size - common) { ".." } + parts.drop(common)).joinToString("/")
    }

    /** The folder a new file of this type goes to; notes and the main file stay in the root. */
    fun folderFor(name: String): String? = sourceFolders[extension(name)]

    /** The Web Bundle a sketch serves from LittleFS, as the desktop writes it. */
    fun webBundle(sketch: String): List<Pair<String, String>> = listOf(
        "data/index.html" to WEB_INDEX.replace("{name}", sketch),
        "data/style.css" to WEB_STYLE,
        "data/app.js" to WEB_SCRIPT,
    )

    // ---- Cloud names: Cloud holds one flat list of files, so a folder path is written into the name. ----

    private const val SEPARATOR = "~"
    private val folderTokens = setOf("src", "data", "src.b64", "data.b64", "note")
    private val escaped = Regex("%(25|7[Ee])")

    /** The Cloud name of [path]: `src/h/Name.h` is `src~h~Name.h.txt`, a root `README.md` is `note~README.md.txt`. */
    fun cloudName(path: String, binary: Boolean): String {
        val parts = path.split('/')
        if (parts.size == 1) {
            return if (extension(path) == "md") "note$SEPARATOR${escape(path)}.txt" else path
        }
        val token = parts[0] + if (binary) ".b64" else ""
        return token + SEPARATOR + parts.drop(1).joinToString(SEPARATOR, transform = ::escape) + ".txt"
    }

    /** The file a Cloud name stands for: its path, and whether its content is Base64 (a binary Web Bundle file). */
    fun pathOfCloudName(name: String): Pair<String, Boolean>? {
        if (SEPARATOR !in name) return null
        // Older apps stored some files without the ".txt" the desktop adds, such as src~cpp~Motor.cpp: both read.
        val parts = name.removeSuffix(".txt").split(SEPARATOR)
        val token = parts[0]
        if (token !in folderTokens || parts.size < 2 || parts.size > MAX_DEPTH) return null
        val rest = parts.drop(1).map { part -> escaped.replace(part) { if (it.groupValues[1] == "25") "%" else "~" } }
        if (!rest.all(::validPart)) return null
        val folder = token.removeSuffix(".b64")
        val path = if (folder == "note") {
            if (rest.size != 1 || extension(rest[0]) != "md") return null
            rest[0]
        } else {
            "$folder/${rest.joinToString("/")}"
        }
        return if (isSketchPath(path)) path to token.endsWith(".b64") else null
    }

    private fun escape(part: String) = part.replace("%", "%25").replace("~", "%7E")

    /** Bytes as one file's text: UTF-8 when it decodes, else Base64 with [SketchFile.binary] set. */
    fun fileOf(path: String, bytes: ByteArray): SketchFile = try {
        SketchFile(path, bytes.decodeToString(throwOnInvalidSequence = true))
    } catch (_: CharacterCodingException) {
        SketchFile(path, Base64.Default.encode(bytes), binary = true)
    }

    fun bytesOf(file: SketchFile): ByteArray =
        if (file.binary) Base64.Default.decode(file.source) else file.source.encodeToByteArray()

    private const val WEB_INDEX = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{name}</title>
  <link rel="stylesheet" href="style.css">
</head>
<body>
  <main>
    <h1>{name}</h1>
    <p id="status">Waiting for the board…</p>
    <button id="toggle" type="button">Toggle LED</button>
  </main>
  <script src="app.js"></script>
</body>
</html>
"""

    private const val WEB_STYLE = """:root { color-scheme: light dark; font-family: system-ui, sans-serif; }
body { margin: 0; min-height: 100vh; display: grid; place-items: center; }
main { text-align: center; padding: 24px; }
button { font: inherit; padding: 10px 20px; border-radius: 8px; border: 1px solid currentColor; cursor: pointer; }
"""

    private val WEB_SCRIPT = """// Served from the board's LittleFS. The sketch answers /api/led with the LED state ("on" or "off").
const status = document.getElementById("status");

async function led(method) {
  try {
    const response = await fetch("/api/led", { method });
    status.textContent = `LED is ${'$'}{await response.text()}`;
  } catch (error) {
    status.textContent = "The board did not answer.";
  }
}

document.getElementById("toggle").addEventListener("click", () => led("POST"));
led("GET");
"""
}
