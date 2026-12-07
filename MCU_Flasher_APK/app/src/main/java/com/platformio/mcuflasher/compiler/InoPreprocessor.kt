package com.platformio.mcuflasher.compiler

/**
 * Arduino's .ino handling: join the tabs (main file first), include Arduino.h and declare
 * every top-level function before its first use, with #line markers so diagnostics point
 * at the user's files.
 * shortcut: a brace/regex scan instead of arduino-cli's ctags pass; it skips templates and
 * functions with default arguments, so declare those yourself. Upgrade if users hit it.
 */
internal object InoPreprocessor {
    private val keywords = setOf("if", "else", "for", "while", "switch", "do", "return", "catch", "sizeof", "defined")
    private val signature = Regex("""^([A-Za-z_][\w\s:<>,*&]*?[\s*&])\s*([A-Za-z_]\w*)\s*\(([^;{}]*)\)\s*(const\s*)?$""", RegexOption.DOT_MATCHES_ALL)

    fun process(files: List<Pair<String, String>>): String {
        val joined = StringBuilder()
        files.forEach { (path, text) ->
            joined.append("#line 1 \"").append(path.escapeLine()).append("\"\n").append(text)
            if (!text.endsWith("\n")) joined.append('\n')
        }
        val source = joined.toString()
        val (prototypes, firstLine) = prototypes(source)
        val lines = source.lines()
        val out = StringBuilder("#include <Arduino.h>\n")
        if (firstLine == null || prototypes.isEmpty()) return out.append(source).toString()
        // Prototypes go just before the first function definition, keeping its file's line numbering.
        val (file, line) = origin(lines, firstLine)
        for (i in 0 until firstLine) out.append(lines[i]).append('\n')
        prototypes.forEach { out.append(it).append(";\n") }
        out.append("#line ").append(line).append(" \"").append(file.escapeLine()).append("\"\n")
        for (i in firstLine until lines.size) {
            out.append(lines[i])
            if (i < lines.size - 1) out.append('\n')
        }
        return out.toString()
    }

    /** Returns the declarations and the source line index where the first definition starts. */
    internal fun prototypes(source: String): Pair<List<String>, Int?> {
        val code = blankCommentsAndStrings(source)
        val found = mutableListOf<String>()
        val declared = mutableSetOf<String>()
        var firstLine: Int? = null
        var depth = 0
        var start = 0
        var i = 0
        while (i < code.length) {
            val c = code[i]
            when {
                c == '#' && lineStartsHere(code, i) -> {
                    i = code.indexOf('\n', i).let { if (it < 0) code.length else it }
                    if (depth == 0) start = i
                    continue
                }
                c == '{' -> {
                    if (depth == 0) {
                        val header = code.substring(start, i).trim()
                        val match = signature.matchEntire(header)
                        if (match != null && headerIsFunction(header, match)) {
                            val text = header.replace(Regex("\\s+"), " ")
                            if (text !in declared) found.add(text)
                            if (firstLine == null) {
                                val headerStart = start + code.substring(start, i).indexOfFirst { !it.isWhitespace() }
                                firstLine = code.substring(0, headerStart).count { it == '\n' }
                            }
                        }
                    }
                    depth++
                }
                c == '}' -> {
                    depth = maxOf(0, depth - 1)
                    if (depth == 0) start = i + 1
                }
                c == ';' && depth == 0 -> {
                    val statement = code.substring(start, i).trim().replace(Regex("\\s+"), " ")
                    if (signature.matchEntire(statement) != null) declared.add(statement)
                    start = i + 1
                }
            }
            i++
        }
        return found.filter { it !in declared } to firstLine
    }

    private fun headerIsFunction(header: String, match: MatchResult): Boolean {
        val prefix = match.groupValues[1]
        val name = match.groupValues[2]
        val args = match.groupValues[3]
        val words = Regex("\\w+").findAll(prefix).map { it.value }.toSet()
        return name !in keywords && words.none { it in setOf("class", "struct", "enum", "union", "namespace", "template", "return", "else", "new") } &&
            '=' !in prefix && '=' !in args && "operator" !in header && !header.startsWith("typedef")
    }

    private fun lineStartsHere(code: String, index: Int): Boolean {
        var j = index - 1
        while (j >= 0 && code[j] != '\n') {
            if (!code[j].isWhitespace()) return false
            j--
        }
        return true
    }

    /** Replaces comments and literal contents with spaces, keeping newlines and offsets. */
    internal fun blankCommentsAndStrings(source: String): String {
        val out = StringBuilder(source)
        var i = 0
        while (i < source.length) {
            val c = source[i]
            val next = source.getOrNull(i + 1)
            when {
                c == '/' && next == '/' -> while (i < source.length && source[i] != '\n') { out[i] = ' '; i++ }
                c == '/' && next == '*' -> {
                    val end = source.indexOf("*/", i + 2).let { if (it < 0) source.length else it + 2 }
                    for (k in i until end) if (source[k] != '\n') out[k] = ' '
                    i = end
                }
                c == '"' || c == '\'' -> {
                    var k = i + 1
                    while (k < source.length && source[k] != c && source[k] != '\n') {
                        if (source[k] == '\\') k++
                        k++
                    }
                    for (m in i + 1 until minOf(k, source.length)) if (source[m] != '\n') out[m] = ' '
                    i = k + 1
                }
                else -> i++
            }
        }
        return out.toString()
    }

    private fun origin(lines: List<String>, index: Int): Pair<String, Int> {
        for (i in index downTo 0) {
            val marker = Regex("""^#line (\d+) "(.*)"$""").matchEntire(lines[i]) ?: continue
            return marker.groupValues[2].replace("\\\\", "\\").replace("\\\"", "\"") to
                marker.groupValues[1].toInt() + (index - i - 1)
        }
        return "" to index + 1
    }

    private fun String.escapeLine() = replace("\\", "\\\\").replace("\"", "\\\"")
}
