package com.platformio.mcuflasher.sketches

import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.LinkAnnotation
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.TextLinkStyles
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.text.withStyle

/** The serial monitor's inks: the desktop log colors on the dark reading glass. */
internal object SerialInks {
    val normal = Color(0xFFE3EDF6)
    val bright = Color(0xFFF6FBFF)
    val dim = Color(0xFFADC0D3)
    val error = Color(0xFFFF7B75)
    val success = Color(0xFF5CCC6E)
    val warning = Color(0xFFE8B83A)
    val info = Color(0xFF61AFEF)
    val magenta = Color(0xFFF05B9C)
    val system = Color(0xFF80D9CE)

    /** ANSI foregrounds 30-37 and 90-97, as the desktop maps them. */
    val ansi = listOf(dim, error, success, warning, info, magenta, system, normal)
    val brightAnsi = listOf(dim, error, success, warning, info, magenta, system, bright)
}

/**
 * Board output as styled lines, like the desktop's serial monitor: ANSI SGR colors and weights carried from line to
 * line, the app's own lines (sent text, RST and DTR) in their colors, common log levels tinted, and web addresses and
 * IP addresses as links that open in the phone's browser.
 */
internal object SerialFormatting {
    private const val ESC = '\u001B'
    private val partialStart = Regex("^\\[[0-9;]*m")
    // Log levels as boards print them: "[E]", "[ERROR]", ESP-IDF's "E (123)", or "ERROR:" and "WARN " in capitals.
    private const val LEVELS = "(E|ERR|ERROR|FATAL|CRIT|CRITICAL)|(W|WARN|WARNING)|(I|INFO)|(D|V|DEBUG|VERBOSE|TRACE)"
    private val levels = listOf(
        Regex("^\\s*\\[\\s*(?:$LEVELS)\\s*\\]", RegexOption.IGNORE_CASE),
        Regex("^\\s*(?:$LEVELS)\\s*\\(\\s*\\d+\\s*\\)"),
        Regex("^\\s*(?:(ERROR|ERR|FATAL|CRITICAL)|(WARNING|WARN)|(INFO)|(DEBUG|VERBOSE|TRACE))(?::|\\s)"),
    )
    private val link = Regex(
        "(?<![\\w@./%+-])(?:" +
            "(?:https?://|www\\.)[^\\s\"'<>`{}|\\\\^]+" +
            "|(?:25[0-5]|2[0-4]\\d|1\\d\\d|[1-9]?\\d)(?:\\.(?:25[0-5]|2[0-4]\\d|1\\d\\d|[1-9]?\\d)){3}" +
            "(?::\\d{1,5})?(?:/[^\\s\"'<>`{}|\\\\^]*)?" +
            "|[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\\.local(?::\\d{1,5})?(?:/[^\\s\"'<>`{}|\\\\^]*)?" +
            ")",
        RegexOption.IGNORE_CASE,
    )

    private data class Pen(
        val color: Color? = null,
        val background: Color? = null,
        val bold: Boolean = false,
        val dim: Boolean = false,
        val italic: Boolean = false,
        val underline: Boolean = false,
    ) {
        fun span(fallback: Color?) = SpanStyle(
            color = (color ?: fallback ?: SerialInks.normal).let { if (dim) it.copy(alpha = 0.7f) else it },
            background = background ?: Color.Unspecified,
            fontWeight = if (bold) FontWeight.Bold else null,
            fontStyle = if (italic) FontStyle.Italic else null,
            textDecoration = if (underline) TextDecoration.Underline else null,
        )
    }

    /** One styled line per output line; an ANSI clear screen drops the lines before it, as a terminal does. */
    fun lines(output: String): List<AnnotatedString> {
        var text = output.trimEnd('\n')
        // The kept tail can start inside an escape: drop the rest of it rather than show it as text.
        partialStart.find(text)?.let { text = text.substring(it.range.last + 1) }
        val result = ArrayList<AnnotatedString>()
        var pen = Pen()
        for (raw in text.lines()) {
            val runs = ArrayList<Pair<String, Pen>>()
            val plain = StringBuilder()
            val run = StringBuilder()
            var index = 0
            fun flush() {
                if (run.isNotEmpty()) runs += run.toString() to pen
                run.clear()
            }
            while (index < raw.length) {
                val char = raw[index]
                if (char != ESC) {
                    run.append(char)
                    plain.append(char)
                    index++
                    continue
                }
                flush()
                val next = raw.getOrNull(index + 1)
                when (next) {
                    '[' -> {
                        var end = index + 2
                        while (end < raw.length && raw[end] !in '@'..'~') end++
                        if (end >= raw.length) {
                            index = raw.length
                            continue
                        }
                        val params = raw.substring(index + 2, end)
                        when (raw[end]) {
                            'm' -> pen = sgr(pen, params)
                            'J' -> if (params == "2" || params == "3") {
                                result.clear()
                                runs.clear()
                                plain.clear()
                            }
                        }
                        index = end + 1
                    }
                    ']' -> {
                        // Operating system commands, such as a window title, end at BEL or ESC \.
                        var end = index + 2
                        while (end < raw.length && raw[end] != '\u0007' && raw[end] != ESC) end++
                        index = if (end < raw.length && raw[end] == ESC) end + 2 else end + 1
                    }
                    'c' -> {
                        result.clear()
                        runs.clear()
                        plain.clear()
                        pen = Pen()
                        index += 2
                    }
                    else -> index += if (next == null) 1 else 2
                }
            }
            flush()
            result += styled(plain.toString(), runs)
        }
        return result
    }

    private fun styled(line: String, runs: List<Pair<String, Pen>>): AnnotatedString {
        val tint = lineTint(line)
        return buildAnnotatedString {
            for ((part, pen) in runs) withStyle(pen.span(tint)) { append(part) }
            for (match in link.findAll(line)) {
                val address = match.value.trimEnd('.', ',', ';', ':', '!', '?', ')', ']', '\'', '"')
                val url = urlOf(address) ?: continue
                addLink(
                    LinkAnnotation.Url(
                        url,
                        TextLinkStyles(SpanStyle(color = SerialInks.info, textDecoration = TextDecoration.Underline)),
                    ),
                    match.range.first,
                    match.range.first + address.length,
                )
            }
        }
    }

    /** The color for a line with no ANSI color of its own: the app's lines and common log levels. */
    internal fun lineTint(line: String): Color? = when {
        line.startsWith("> ") -> SerialInks.magenta
        line == "[RST]" || line == "[DTR]" -> SerialInks.system
        else -> levels.firstNotNullOfOrNull { it.find(line) }?.groups?.let { groups ->
            when {
                groups[1] != null -> SerialInks.error
                groups[2] != null -> SerialInks.warning
                groups[3] != null -> SerialInks.info
                groups[4] != null -> SerialInks.dim
                else -> null
            }
        }
    }

    /** The address a found link opens: web addresses as written, bare IP and .local hosts over http. */
    internal fun urlOf(address: String): String? {
        if (address.isEmpty() || address.length > 4096) return null
        val lower = address.lowercase()
        return when {
            lower.startsWith("http://") || lower.startsWith("https://") -> address.takeIf { it.length > it.indexOf("//") + 2 }
            lower.startsWith("www.") -> if (address.length > 4) "https://$address" else null
            else -> {
                val host = address.substringBefore('/').substringBefore(':')
                if (host == "0.0.0.0" || host == "255.255.255.255") return null
                val port = address.substringBefore('/').substringAfter(':', "")
                if (port.isNotEmpty() && (port.toIntOrNull() ?: 0) !in 1..65535) return null
                "http://$address"
            }
        }
    }

    private fun sgr(start: Pen, params: String): Pen {
        var pen = start
        val codes = if (params.isEmpty()) listOf(0) else params.split(';').map { it.toIntOrNull() ?: 0 }
        var index = 0
        while (index < codes.size) {
            when (val code = codes[index]) {
                0 -> pen = Pen()
                1 -> pen = pen.copy(bold = true)
                2 -> pen = pen.copy(dim = true)
                3 -> pen = pen.copy(italic = true)
                4 -> pen = pen.copy(underline = true)
                22 -> pen = pen.copy(bold = false, dim = false)
                23 -> pen = pen.copy(italic = false)
                24 -> pen = pen.copy(underline = false)
                in 30..37 -> pen = pen.copy(color = SerialInks.ansi[code - 30])
                in 90..97 -> pen = pen.copy(color = SerialInks.brightAnsi[code - 90])
                39 -> pen = pen.copy(color = null)
                in 40..47 -> pen = pen.copy(background = SerialInks.ansi[code - 40].copy(alpha = 0.28f))
                in 100..107 -> pen = pen.copy(background = SerialInks.brightAnsi[code - 100].copy(alpha = 0.28f))
                49 -> pen = pen.copy(background = null)
                38, 48 -> {
                    val color = when (codes.getOrNull(index + 1)) {
                        5 -> codes.getOrNull(index + 2)?.let(::palette256).also { index += 2 }
                        2 -> {
                            val rgb = (2..4).map { codes.getOrNull(index + it)?.coerceIn(0, 255) ?: 0 }
                            index += 4
                            Color(rgb[0], rgb[1], rgb[2])
                        }
                        else -> null
                    }
                    pen = if (code == 38) pen.copy(color = color) else pen.copy(background = color?.copy(alpha = 0.28f))
                }
            }
            index++
        }
        return pen
    }

    private fun palette256(index: Int): Color = when (index) {
        in 0..7 -> SerialInks.ansi[index]
        in 8..15 -> SerialInks.brightAnsi[index - 8]
        in 16..231 -> {
            val value = index - 16
            val steps = listOf(0, 95, 135, 175, 215, 255)
            Color(steps[value / 36], steps[value / 6 % 6], steps[value % 6])
        }
        in 232..255 -> (8 + (index - 232) * 10).let { Color(it, it, it) }
        else -> SerialInks.normal
    }
}
