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
  <link rel="icon" href="data:,">
  <link rel="stylesheet" href="style.css">
</head>
<body>
  <main>
    <canvas id="board" aria-hidden="true"></canvas>
    <h1 aria-label="Welcome to MCU Flasher">
      <span>Welcome to</span>
      <!-- "MCU Flasher", one path for each letter: a charge from the chip lights each of them. -->
      <svg viewBox="2 0 668 82" aria-hidden="true">
      <linearGradient id="shine" gradientUnits="userSpaceOnUse" x1="-240" y1="0" x2="0" y2="60">
        <stop/><stop offset=".5"/><stop offset="1"/>
      </linearGradient>
      <path pathLength="1" d="M8 78V8H22L51 57H44L74 8H87L87 78H72L72 31H75L51 71H44L20 31H23V78Z"/>
      <path pathLength="1" d="M138 79Q130 79 123 77Q116 74 111 69Q106 64 103 58Q100 51 100 43Q100 35 103 28Q106 22 111 17Q116 12 123 9Q130 7 138 7Q147 7 155 10Q162 13 167 19L157 29Q153 25 149 23Q144 21 139 21Q134 21 130 22Q126 24 123 27Q120 30 118 34Q117 38 117 43Q117 48 118 52Q120 56 123 59Q126 62 130 64Q134 65 139 65Q144 65 149 63Q153 61 157 57L167 67Q162 73 155 76Q147 79 138 79Z"/>
      <path pathLength="1" d="M209 79Q194 79 186 71Q178 63 178 47V8H194V47Q194 57 198 61Q202 65 209 65Q217 65 221 61Q225 57 225 47V8H241V47Q241 63 233 71Q224 79 209 79Z"/>
      <path pathLength="1" d="M287 78V8H340V21H304V78ZM302 53V39H336V53Z"/>
      <path pathLength="1" d="M351 78V4H367V78Z"/>
      <path pathLength="1" d="M415 78V68L414 65V46Q414 41 411 39Q408 36 402 36Q398 36 393 37Q389 39 386 41L381 30Q385 27 391 25Q397 23 404 23Q416 23 423 29Q430 35 430 47V78ZM399 79Q393 79 388 77Q384 75 381 71Q379 67 379 62Q379 58 381 54Q383 51 389 48Q394 46 402 46H416V55H404Q398 55 396 57Q394 59 394 62Q394 65 396 67Q399 68 403 68Q407 68 410 66Q413 65 414 61L417 68Q415 73 410 76Q406 79 399 79Z"/>
      <path pathLength="1" d="M463 79Q456 79 450 77Q443 75 440 73L445 62Q449 64 454 66Q459 67 464 67Q469 67 471 66Q474 64 474 62Q474 60 472 59Q470 58 467 58Q464 57 461 57Q457 56 454 55Q450 55 447 53Q445 51 443 48Q441 45 441 41Q441 36 444 32Q447 28 452 26Q458 23 466 23Q471 23 477 25Q483 26 487 28L481 39Q477 37 474 36Q470 35 466 35Q461 35 458 37Q456 38 456 40Q456 42 458 43Q459 44 462 45Q465 45 469 46Q472 46 476 47Q479 48 482 50Q485 51 487 54Q488 57 488 62Q488 67 485 71Q482 74 477 77Q471 79 463 79Z"/>
      <path pathLength="1" d="M499 78V4H515V39L511 35Q514 29 519 26Q525 23 532 23Q538 23 543 26Q548 28 551 34Q554 39 554 47V78H538V50Q538 43 536 40Q533 37 528 37Q524 37 521 38Q518 40 516 43Q515 46 515 51V78Z"/>
      <path pathLength="1" d="M596 79Q587 79 580 75Q573 72 569 65Q565 59 565 51Q565 43 569 37Q573 31 579 27Q586 23 594 23Q602 23 608 27Q614 30 618 36Q622 43 622 51Q622 52 622 53Q622 55 622 55H578V46H613L607 49Q607 45 606 42Q604 39 601 37Q598 35 594 35Q590 35 587 37Q584 39 582 42Q580 45 580 49V52Q580 56 582 59Q584 63 588 65Q591 66 596 66Q601 66 604 65Q607 64 610 61L618 70Q614 74 609 77Q603 79 596 79Z"/>
      <path pathLength="1" d="M633 78V24H648V39L646 35Q648 29 654 26Q659 23 667 23V38Q666 38 665 38Q664 38 663 38Q657 38 653 41Q649 45 649 53V78Z"/>
      </svg>
    </h1>
    <section class="chip">
      <svg class="bolt" viewBox="40 11 72 129" aria-hidden="true">
        <linearGradient id="gold" x1=".8" y1="0" x2=".2" y2="1">
          <stop stop-color="#fbefc9"/><stop offset=".45" stop-color="#d79a2a"/><stop offset="1" stop-color="#ffd65c"/>
        </linearGradient>
        <path fill="url(#gold)" stroke="#ffe07a" stroke-width="2" stroke-linejoin="round" d="M94 16L80 67.5L106.5 65.7L58 134.5L71 85L45 86.6Z"/>
        <path fill="#fff6d8" opacity=".55" d="M94 16L45 86.6L74 75Z"/>
        <path fill="#8a5510" opacity=".45" d="M80 67.5L106.5 65.7L58 134.5L85 76Z"/>
      </svg>
      <h2>{name}</h2>
      <p id="status" role="status">Waiting for the board…</p>
      <button id="toggle" type="button">Toggle LED</button>
    </section>
    <p class="hint">Make this page yours: edit index.html, style.css and app.js</p>
    <canvas id="stage" aria-hidden="true"></canvas>
  </main>
  <script src="app.js"></script>
</body>
</html>
"""

    private const val WEB_STYLE = """/* MCU Flasher's own look: Smoked Blue glass here, Frost White below for a device in light mode. */
:root {
  color-scheme: dark light;
  --scene: #132236;
  --beam: #315680;
  --orb: #7f9fc452;
  --spark: #4fa38e5c;
  --sheet: linear-gradient(155deg, #bcdcff33, #bcdcff0f 38%, #bcdcff0a 62%, #bcdcff24);
  --well: linear-gradient(155deg, #26384ef2, #101b2af2 45%, #152538f2);
  --edge: #d6e9ff47;
  --spec: #ffffff99;
  --shadow: #00050c80;
  --text: #f6fbff;
  --dim: #adc0d3;
  --accent: #80d9ce;
  --tint: #80d9ce57;
  --clear: #80d9ce22;
  --bright: #f6fbff;
  --trace: #6f92b466;
  --gold: #ffd768;
  --on: #5ccc6e;
}

@media (prefers-color-scheme: light) {
  :root {
    --scene: #c3d5e5;
    --beam: #eef5fa;
    --orb: #ffffffb3;
    --spark: #e6f2ffcc;
    --sheet: linear-gradient(155deg, #ffffffb0, #ffffff61 38%, #ffffff52 62%, #ffffff8f);
    --well: linear-gradient(155deg, #fffffffa, #f1f7fcf2 45%, #fffffffa);
    --edge: #5b789480;
    --spec: #5b789480;
    --shadow: #1a3a5c3d;
    --text: #1f2328;
    --dim: #57606a;
    --accent: #0969da;
    --tint: #0969da4d;
    --clear: #0969da1f;
    --bright: #7fc0ff;
    --trace: #5b789480;
    --gold: #e09a12;
    --on: #1a7f37;
  }
}

* {
  box-sizing: border-box;
  margin: 0;
}

body {
  min-height: 100vh;
  padding: 12px;
  overflow-x: hidden;
  background: linear-gradient(155deg, transparent 12%, var(--beam) 25% 33%, transparent 45% 55%, var(--beam) 69% 75%, transparent 88%) var(--scene);
  color: var(--text);
  font: 500 14px/1.4 Montserrat, "Segoe UI", Ubuntu, Roboto, system-ui, sans-serif;
}

/* Lights out of focus behind the glass. They drift. */
body::before, body::after {
  content: "";
  position: fixed;
  inset: -8%;
  background:
    radial-gradient(circle at 80% 17%, var(--orb) 0 56px, transparent 76px),
    radial-gradient(circle at 10% 82%, var(--orb) 0 64px, transparent 88px),
    radial-gradient(circle at 57% 88%, var(--orb) 0 18px, transparent 28px);
  animation: drift 17s ease-in-out infinite alternate;
}

body::after {
  background:
    radial-gradient(circle at 90% 33%, var(--spark) 0 26px, transparent 38px),
    radial-gradient(circle at 24% 92%, var(--spark) 0 26px, transparent 38px),
    radial-gradient(circle at 5% 55%, var(--orb) 0 22px, transparent 32px);
  animation-duration: 11s;
  animation-direction: alternate-reverse;
}

/* A sheet of glass: lit along its top, the accent along its lower edge. */
main {
  position: relative;
  z-index: 1;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: space-between;
  min-height: calc(100vh - 24px);
  padding: clamp(20px, 5vh, 56px) 16px 20px;
  overflow: hidden;
  border: 1px solid var(--edge);
  border-top-color: var(--spec);
  border-bottom-color: var(--accent);
  border-radius: 22px;
  background: var(--sheet);
  box-shadow: 0 10px 30px var(--shadow);
  text-align: center;
}

/* The light under the pointer. */
main::before {
  content: "";
  position: absolute;
  left: -260px;
  top: -260px;
  width: 520px;
  height: 520px;
  background: radial-gradient(closest-side, var(--accent), transparent);
  opacity: 0;
  transform: translate(var(--x, 0), var(--y, 0));
  transition: opacity .5s;
}

main:hover::before {
  opacity: .16;
}

canvas {
  position: absolute;
  left: 0;
  top: 0;
  width: 100%;
  height: 100%;
  pointer-events: none;
}

h1 {
  position: relative;
  width: min(86%, max(640px, 44vw));
  font-size: clamp(16px, 2.6vw, 24px);
  font-weight: 600;
}

h1 svg {
  display: block;
  width: 100%;
  margin-top: 6px;
  overflow: visible;
}

h1 path {
  fill: url(#shine);
  stroke: var(--accent);
  stroke-width: 1.4;
  stroke-dasharray: 1;
  paint-order: stroke;
}

#shine stop { stop-color: var(--accent); }
#shine stop:nth-child(2) { stop-color: var(--bright); }

/* app.js adds "live" and lights a letter when the charge reaches it. */
.live h1 path {
  fill-opacity: 0;
  stroke-dashoffset: 1;
}

.live h1 path.lit {
  fill-opacity: 1;
  stroke-dashoffset: 0;
  transition: stroke-dashoffset .7s ease-out, fill-opacity .5s .45s;
}

/* The chip. */
.chip {
  position: relative;
  display: flex;
  flex-direction: column;
  align-items: center;
  width: clamp(290px, 18vw, 340px);
  margin: clamp(76px, 13vh, 104px) 0 80px;
  padding: 20px 24px 22px;
  border: 1px solid var(--edge);
  border-top-color: var(--spec);
  border-bottom-color: var(--accent);
  border-radius: 18px;
  background: var(--well);
  box-shadow: 0 14px 34px var(--shadow);
  animation: land .6s cubic-bezier(.2, 1.5, .4, 1) backwards;
}

/* The mark of pin 1, and the LED. */
.chip::before, .chip::after {
  content: "";
  position: absolute;
  top: 16px;
  left: 16px;
  width: 12px;
  height: 12px;
  border-radius: 50%;
  background: var(--scene);
  box-shadow: inset 0 1px 2px var(--shadow);
}

.chip::after {
  left: auto;
  right: 16px;
  transition: background .25s, box-shadow .25s;
}

.lit .chip::after {
  background: #4fe3f2;
  box-shadow: 0 0 6px 2px #4fe3f2, 0 0 26px 8px #2bb3c68c;
}

.bolt {
  width: 25%;
  overflow: visible;
}

h2 {
  max-width: 100%;
  margin: 8px 0;
  overflow-wrap: anywhere;
  font-size: 18px;
  font-weight: 600;
}

#status {
  padding: 4px 14px;
  border: 1px solid var(--edge);
  border-radius: 99px;
  color: var(--dim);
  font-size: 13px;
}

#status::before {
  content: "";
  display: inline-block;
  width: 8px;
  height: 8px;
  margin-right: 8px;
  border-radius: 50%;
  background: var(--dim);
}

.lit #status::before {
  background: var(--on);
}

button {
  position: relative;
  margin-top: 14px;
  padding: 10px 26px;
  border: 1px solid var(--accent);
  border-top-color: var(--spec);
  border-radius: 14px;
  background: linear-gradient(var(--tint), var(--clear) 52%, var(--tint));
  color: var(--text);
  font: inherit;
  font-weight: 600;
  cursor: pointer;
  transition: transform .15s, box-shadow .2s;
}

button:hover { box-shadow: 0 0 22px var(--tint); }
button:active { transform: scale(.95); }
button:focus-visible { outline: 2px solid var(--accent); outline-offset: 3px; }

.hint {
  position: relative;
  font-size: 12px;
}

@keyframes land { from { opacity: 0; transform: scale(1.5); } }
@keyframes drift { to { transform: translate(5%, -4%); } }

@media (prefers-reduced-motion: reduce) {
  *, ::before, ::after { animation: none !important; transition: none !important; }
}
"""

    private const val WEB_SCRIPT = """// Served from the board's LittleFS. The sketch answers /api/led with the LED state ("on" or "off").
const status = document.getElementById("status");

async function led(method) {
  try {
    const response = await fetch("/api/led", { method });
    const state = await response.text();
    status.textContent = "LED is " + state;
    document.body.classList.toggle("lit", state.trim() === "on");
  } catch (error) {
    status.textContent = "The board did not answer.";
  }
}

document.getElementById("toggle").addEventListener("click", () => {
  led("POST");
  strike();
});
led("GET");

// ---- The show: charges run along the traces between the chip and the page. It needs nothing from the board. ----

const PIN = 24;      // Pixels between two of the chip's pins.
const ACROSS = 10;   // Pins along its top and its bottom: one at the top for each letter of the title.
const TAIL = 54;     // Length of a charge.

const sheet = document.querySelector("main"), chip = document.querySelector(".chip"), bolt = document.querySelector(".bolt");
const title = document.querySelector("h1"), letters = [...title.querySelectorAll("path")], shine = document.getElementById("shine");
const [board, stage] = ["board", "stage"].map(id => document.getElementById(id).getContext("2d"));
const calm = matchMedia("(prefers-reduced-motion: reduce)").matches, light = matchMedia("(prefers-color-scheme: light)");
let width = 0, height = 0, core, color, traces = [], charges = [], waves = [], arcs = [];
let clock = 0, last = 0, grown = 0, struck = -9, nextStrike = 1.3;

/** An element's box in the sheet's own pixels. */
function place(element) {
  const box = element.getBoundingClientRect(), from = sheet.getBoundingClientRect();
  const left = box.left - from.left - 1, top = box.top - from.top - 1;
  return { left, top, right: left + box.width, bottom: top + box.height, x: left + box.width / 2, y: top + box.height / 2 };
}

/** A trace from a pin through these points, its corners cut at 45 degrees. */
function trace(points, letter) {
  const path = new Path2D(), cut = [points[0]];
  let length = 0;
  for (let index = 1; index < points.length; index++) {
    const [[a, b], [x, y], next] = [points[index - 1], points[index], points[index + 1]];
    if (!next || (a !== x && b !== y)) {
      cut.push([x, y]);
      continue;
    }
    const size = Math.min(9, Math.hypot(x - a, y - b) / 2, Math.hypot(next[0] - x, next[1] - y) / 2);
    for (const [to, other] of [[a - x, b - y], [next[0] - x, next[1] - y]]) {
      cut.push([x + Math.sign(to) * size, y + Math.sign(other) * size]);
    }
  }
  cut.forEach((point, index) => {
    if (index) length += Math.hypot(point[0] - cut[index - 1][0], point[1] - cut[index - 1][1]);
    path.lineTo(...point);
  });
  traces.push({ path, length, letter, end: cut[cut.length - 1] });
}

/** Lays out the traces for the page's size: to each letter from the top, out to the sheet's edges elsewhere. */
function build() {
  const style = getComputedStyle(document.documentElement);
  color = Object.fromEntries(["trace", "accent", "gold", "bright"].map(name => [name, style.getPropertyValue("--" + name)]));
  width = sheet.clientWidth;
  height = sheet.clientHeight;
  const scale = Math.min(devicePixelRatio || 1, 2);
  for (const pen of [board, stage]) {
    pen.canvas.width = width * scale;
    pen.canvas.height = height * scale;
    pen.setTransform(scale, 0, 0, scale, 0, 0);
    pen.lineCap = pen.lineJoin = "round";
  }
  // The chip may still be landing: its box without that motion.
  const wide = chip.offsetWidth, tall = chip.offsetHeight, left = chip.offsetLeft, top = chip.offsetTop;
  core = { left, top, wide, tall, right: left + wide, bottom: top + tall, x: left + wide / 2, y: top + tall / 2 };
  core.rows = Math.floor((tall - 50) / PIN);
  traces = [];
  charges = [];

  const floor = place(title).bottom + 12, room = core.top - 20 - floor, ends = letters.map(letter => place(letter).x);
  const hint = place(chip.nextElementSibling), wider = width > hint.right - hint.left + 290;
  for (let pin = 0; pin < ACROSS; pin++) {
    const offset = pin - (ACROSS - 1) / 2, side = Math.sign(offset), far = Math.abs(offset) + 0.5;  // 1 to 5, from the middle.
    const x = core.x + offset * PIN, to = ends[pin], way = to > x;
    // Where several run side by side, the outer one turns first: then none cross.
    const before = ends.filter((end, other) => end > core.x + (other - (ACROSS - 1) / 2) * PIN === way && (way ? other > pin : other < pin)).length;
    const level = core.top - 20 - room * before / ACROSS;
    trace([[x, core.top], [x, level], [to, level], [to, floor]], pin);
    const down = core.bottom + 24 + (5 - far) * 10, out = wider ? core.x + side * (hint.right - hint.x + far * 24) : x + side * far * 7;
    trace([[x, core.bottom], [x, down], [out, down], [out, !wider ? down + 14 : far % 2 ? height + 20 : hint.top - 4]]);
  }
  const middle = (core.rows - 1) / 2, fan = (tall / 2 + 10) / middle - PIN;
  for (let pin = 0; pin < core.rows; pin++) {
    const offset = pin - middle, y = core.y + offset * PIN, slope = Math.abs(offset) * fan + 14;
    for (const way of [-1, 1]) {
      const from = way < 0 ? core.left : core.right, bend = from + way * (22 + (core.rows / 2 - Math.abs(offset)) * 12);
      const edge = way < 0 ? -20 : width + 20, short = pin % 3 === 1 ? bend + way * (slope + 40 + pin * 17) : edge;
      trace([[from, y], [bend, y], [bend + way * slope, y + offset * fan], [short, y + offset * fan]]);
    }
  }
}

/** One gold pin: its foot at the chip, then its lead. */
function pin(x, y, turn) {
  board.save();
  board.translate(x, y);
  board.rotate(turn);
  for (const [wide, from, long] of [[12, 0, 7], [9, 7, 8]]) {
    const gold = board.createLinearGradient(-wide / 2, 0, wide / 2, 0);
    ["#f6e0a4", "#e6ca83", "#d3b270", "#8f753d"].forEach((shade, index) => gold.addColorStop(index / 3, shade));
    board.fillStyle = gold;
    board.fillRect(-wide / 2, -from - long, wide, long);
  }
  board.restore();
}

/** Paints what stands still, with the traces grown to part of their length. */
function paintBoard(part) {
  board.clearRect(0, 0, width, height);
  board.lineWidth = 1.6;
  board.strokeStyle = color.trace;
  for (const { path, length, end } of traces) {
    board.setLineDash([length * part, length + 9]);
    board.stroke(path);
    if (part < 1) continue;
    board.setLineDash([]);
    board.beginPath();
    board.arc(...end, 3.5, 0, 7);
    board.stroke();
  }
  for (let index = 0; index < ACROSS; index++) {
    const x = core.x + (index - (ACROSS - 1) / 2) * PIN;
    pin(x, core.top, 0);
    pin(x, core.bottom, Math.PI);
  }
  for (let index = 0; index < core.rows; index++) {
    const y = core.y + (index - (core.rows - 1) / 2) * PIN;
    pin(core.left, y, -Math.PI / 2);
    pin(core.right, y, Math.PI / 2);
  }
}

function send(line, speed, shade, inward = false) {
  charges.push({ line, speed, shade, inward, at: 0 });
}

/** A charge has reached this letter: it is drawn the first time and flashes after that. */
function lightUp(letter) {
  letter.classList.add("lit");
  letter.animate([{ stroke: color.gold, strokeWidth: 8 }, { stroke: color.gold, strokeWidth: 8, strokeOpacity: 0 }], { duration: 600 });
}

/** The bolt strikes: arcs to the pins, a charge down every trace and a shine across the title. */
function strike() {
  if (calm) return;
  struck = clock;
  const from = place(bolt);
  for (let index = 0; index < 7; index++) {
    const turn = (0.15 - (index + Math.random()) / 7 * 1.3) * Math.PI, far = Math.max(Math.abs(Math.cos(turn)) / core.wide, Math.abs(Math.sin(turn)) / core.tall) * 2;
    let path = [[from.x, from.y], [core.x + Math.cos(turn) / far, core.y + Math.sin(turn) / far]];
    for (let spread = 26; spread > 3; spread /= 2) {
      path = path.flatMap((point, at) => at ? [[0, 1].map(axis =>
        (point[axis] + path[at - 1][axis]) / 2 + (Math.random() - 0.5) * spread), point] : [point]);
    }
    arcs.push({ path, born: clock + Math.random() * 0.12 });
  }
  waves.push({ born: clock, x: 0 });
  for (const line of traces) send(line, 380 + Math.random() * 320, color.gold);
  bolt.animate([{ transform: "scale(1.35)", filter: "brightness(2.2) drop-shadow(0 0 18px #ffc941)" },
    { transform: "none", filter: "brightness(1) drop-shadow(0 0 0 #ffc94100)" }], { duration: 650, easing: "ease-out" });
}

function paintCharge({ line, at, shade, inward }) {
  const reach = [[9, 0.2, TAIL], [2.6, 1, TAIL], [3.4, 1, 5]];  // Its glow, its body and its bright head.
  reach.forEach(([size, alpha, tail], index) => {
    stage.globalAlpha = alpha;
    stage.lineWidth = size;
    stage.strokeStyle = index === 2 ? color.bright : shade;
    stage.setLineDash([tail, line.length + TAIL * 2]);
    stage.lineDashOffset = inward ? at - line.length : tail - at;
    stage.stroke(line.path);
  });
}

function paintStage() {
  stage.clearRect(0, 0, width, height);
  charges.forEach(paintCharge);
  stage.setLineDash([]);
  for (const { born, x, y } of waves) {
    const age = (clock - born) / 1.1, out = 14 + age * 240;
    stage.globalAlpha = (1 - age) ** 2 * 0.7;
    stage.strokeStyle = color.accent;
    stage.lineWidth = 1 + 5 * (1 - age);
    stage.beginPath();
    if (x) stage.arc(x, y, age * 130, 0, 7);
    else stage.roundRect(core.left - out, core.top - out, core.wide + out * 2, core.tall + out * 2, 18 + out);
    stage.stroke();
  }
  for (const { path, born } of arcs) {
    if (clock < born) continue;
    const fade = 1 - (clock - born) / 0.4;
    stage.beginPath();
    path.forEach(point => stage.lineTo(...point));
    for (const [shade, size, alpha] of [[color.gold, 8, 0.3], [color.gold, 2.4, 1], ["#fff", 1, 1]]) {
      stage.globalAlpha = alpha * fade;
      stage.strokeStyle = shade;
      stage.lineWidth = size;
      stage.stroke();
    }
  }
  stage.globalAlpha = 1;
}

function frame(now) {
  const step = Math.min((now - last) / 1000, 0.05), lit = document.body.classList.contains("lit");
  last = now;
  clock += step;
  if (grown < 1 && clock > 0.45) {
    grown = Math.min(1, grown + step / 0.8);
    paintBoard(1 - (1 - grown) ** 3);
  }
  if (clock > nextStrike) {
    strike();
    nextStrike = clock + 6 + Math.random() * 3;
  }
  if (grown === 1 && Math.random() < step * (lit ? 22 : 11)) {
    const line = traces[Math.floor(Math.random() * traces.length)];
    send(line, 130 + Math.random() * 220, Math.random() < (lit ? 0.5 : 0.2) ? color.gold : color.accent, line.letter === undefined && Math.random() < 0.5);
  }
  if (clock - struck < 1.5) shine.setAttribute("gradientTransform", "translate(" + (clock - struck) * 680 + " 0)");
  waves = waves.filter(wave => clock - wave.born < 1.1);
  arcs = arcs.filter(arc => clock - arc.born < 0.4);
  charges = charges.filter(charge => {
    const before = charge.at, { length, letter } = charge.line;
    charge.at += charge.speed * step;
    if (letter >= 0 && before < length && charge.at >= length) lightUp(letters[letter]);
    return charge.at < length + TAIL;
  });
  paintStage();
  requestAnimationFrame(frame);
}

function restart() {
  build();
  if (calm || grown === 1) paintBoard(1);
  if (calm) letters.forEach(letter => letter.classList.add("lit"));  // One still picture for people who asked for less motion.
}

document.body.classList.add("live");
restart();
addEventListener("resize", restart);
light.addEventListener("change", restart);
sheet.addEventListener("pointermove", event => {
  const from = sheet.getBoundingClientRect();
  sheet.style.setProperty("--x", event.clientX - from.left + "px");
  sheet.style.setProperty("--y", event.clientY - from.top + "px");
});
sheet.addEventListener("pointerdown", event => {
  const from = sheet.getBoundingClientRect();
  if (!calm) waves.push({ born: clock, x: event.clientX - from.left, y: event.clientY - from.top });
});
if (!calm) requestAnimationFrame(now => frame(last = now));
"""
}
