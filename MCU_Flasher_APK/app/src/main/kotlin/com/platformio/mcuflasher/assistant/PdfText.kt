package com.platformio.mcuflasher.assistant

import java.io.ByteArrayOutputStream
import java.nio.charset.Charset
import java.util.zip.DataFormatException
import java.util.zip.Inflater
import kotlin.math.abs
import kotlin.math.hypot

/** The text of a PDF's first [read] pages out of [pages]. */
internal class PdfPages(val text: String, val read: Int, val pages: Int)

/**
 * Reads the text of a PDF, page by page: enough for a datasheet, a report or a printed web page. Android offers this
 * only from version 15 on. A scan has no text, and a protected file is refused.
 */
internal class PdfText private constructor(private val data: ByteArray) {
    private class Name(val text: String)
    private class Ref(val number: Int)
    private class Operator(val text: String)
    private class Stream(val dict: Map<String, Any?>, val start: Int, val end: Int)
    private class Text(val bytes: ByteArray)

    /** Where each object starts in the file, and where the packed ones are inside their streams. */
    private val direct = HashMap<Int, Int>()
    private val packed = HashMap<Int, Pair<ByteArray, Int>>()
    private val loaded = HashMap<Int, Any?>()
    private val fonts = HashMap<Any, Font>()

    private object End
    private object ListEnd
    private object DictEnd

    private class Lexer(val b: ByteArray, var at: Int, val end: Int = b.size) {
        private fun space(c: Int) = c == 32 || c in 9..13 || c == 0
        private fun delimiter(c: Int) = c == '('.code || c == ')'.code || c == '<'.code || c == '>'.code || c == '['.code ||
            c == ']'.code || c == '{'.code || c == '}'.code || c == '/'.code || c == '%'.code

        fun skipSpace() {
            while (at < end) {
                val c = b[at].toInt()
                if (c == '%'.code) while (at < end && b[at].toInt() != 10 && b[at].toInt() != 13) at++
                else if (space(c)) at++ else return
            }
        }

        private fun word(): String {
            val start = at
            while (at < end && !space(b[at].toInt()) && !delimiter(b[at].toInt())) at++
            return String(b, start, at - start, Charsets.ISO_8859_1)
        }

        /** The next value: lists and dictionaries whole, [End] at the end of the data. */
        fun next(depth: Int = 0): Any? {
            skipSpace()
            if (at >= end) return End
            when (val c = b[at].toInt().toChar()) {
                '/' -> {
                    at++
                    val raw = word()
                    return Name(if ('#' in raw) HEX_IN_NAME.replace(raw) { it.groupValues[1].toInt(16).toChar().toString() } else raw)
                }
                '(' -> return literal()
                '<' -> {
                    at++
                    if (at < end && b[at].toInt().toChar() == '<') {
                        at++
                        return dict(depth)
                    }
                    return hex()
                }
                '>' -> {
                    at++
                    if (at < end && b[at].toInt().toChar() == '>') at++
                    return DictEnd
                }
                '[' -> {
                    at++
                    return list(depth)
                }
                ']' -> {
                    at++
                    return ListEnd
                }
                '{', '}', ')' -> {
                    at++
                    return Operator(c.toString())
                }
                else -> {
                    val word = word()
                    if (word.isEmpty()) {
                        at++
                        return Operator("")
                    }
                    if (c.isDigit() || c == '-' || c == '+' || c == '.') word.toDoubleOrNull()?.let { return it }
                    return when (word) {
                        "true" -> true
                        "false" -> false
                        "null" -> null
                        else -> Operator(word)
                    }
                }
            }
        }

        private fun items(depth: Int, close: Any): List<Any?> {
            val items = ArrayList<Any?>()
            while (depth < MAX_DEPTH) {
                val value = next(depth + 1)
                if (value === close || value === End) break
                if (value is Operator) {
                    // "12 0 R" is a reference to object 12.
                    if (value.text == "R" && items.size >= 2) {
                        items.removeAt(items.lastIndex)
                        (items.removeAt(items.lastIndex) as? Double)?.let { items += Ref(it.toInt()) }
                    }
                    continue
                }
                if (value !== ListEnd && value !== DictEnd) items += value
            }
            return items
        }

        private fun list(depth: Int): List<Any?> = items(depth, ListEnd)

        private fun dict(depth: Int): Map<String, Any?> {
            val items = items(depth, DictEnd)
            val dict = HashMap<String, Any?>()
            var index = 0
            while (index + 1 < items.size) {
                val key = items[index] as? Name
                if (key != null) dict[key.text] = items[index + 1]
                index += if (key != null) 2 else 1
            }
            return dict
        }

        private fun hex(): Text {
            val out = ByteArrayOutputStream()
            var high = -1
            while (at < end) {
                val c = b[at++].toInt().toChar()
                if (c == '>') break
                val digit = Character.digit(c, 16)
                if (digit < 0) continue
                high = if (high < 0) digit else {
                    out.write(high * 16 + digit)
                    -1
                }
            }
            if (high >= 0) out.write(high * 16)
            return Text(out.toByteArray())
        }

        private fun literal(): Text {
            val out = ByteArrayOutputStream()
            var open = 1
            at++
            while (at < end) {
                var c = b[at++].toInt()
                when (c.toChar()) {
                    '(' -> open++
                    ')' -> if (--open == 0) break
                    '\\' -> {
                        if (at >= end) break
                        c = b[at++].toInt()
                        when (c.toChar()) {
                            'n' -> c = 10
                            'r' -> c = 13
                            't' -> c = 9
                            'b' -> c = 8
                            'f' -> c = 12
                            '\r' -> {
                                if (at < end && b[at].toInt() == 10) at++
                                continue
                            }
                            '\n' -> continue
                            in '0'..'7' -> {
                                var value = c - 48
                                var digits = 1
                                while (digits < 3 && at < end && b[at].toInt().toChar() in '0'..'7') {
                                    value = value * 8 + (b[at++] - 48)
                                    digits++
                                }
                                c = value
                            }
                        }
                    }
                }
                out.write(c)
            }
            return Text(out.toByteArray())
        }
    }

    private fun matches(at: Int, word: String): Boolean =
        at >= 0 && at + word.length <= data.size && word.indices.all { data[at + it].toInt() == word[it].code }

    private fun find(word: String, from: Int, to: Int = data.size): Int {
        for (at in from until minOf(to, data.size - word.length + 1)) if (matches(at, word)) return at
        return -1
    }

    /** Finds every "N G obj" in the file, the last copy of a number winning, as after an edit saved at the end. */
    private fun index() {
        fun digits(end: Int): Int {
            var at = end
            while (at > 0 && data[at - 1] in 48..57) at--
            return at
        }
        fun spaces(end: Int): Int {
            var at = end
            while (at > 0 && (data[at - 1].toInt() == 32 || data[at - 1] in 9..13)) at--
            return at
        }
        val packs = ArrayList<Int>()
        val starts = ArrayList<Pair<Int, Int>>()
        for (at in data.indices) {
            val c = data[at].toInt()
            if (c == 'o'.code && matches(at, "obj")) {
                val generation = spaces(at)
                val number = digits(generation)
                if (generation == at || number == generation) continue
                val gap = spaces(number)
                val start = digits(gap)
                if (gap == number || start == gap || gap - start > 9) continue
                val id = String(data, start, gap - start, Charsets.ISO_8859_1).toInt()
                direct[id] = at + 3
                starts += id to at + 3
            } else if (c == '/'.code) {
                if (matches(at, "/Encrypt")) throw ChatFileRefused("It is protected, so its text cannot be read.")
                if (matches(at, "/ObjStm")) starts.lastOrNull()?.let { packs += it.second }
            }
        }
        for (pack in packs) {
            val stream = value(pack) as? Stream ?: continue
            val count = number(stream.dict["N"])?.toInt() ?: continue
            val first = number(stream.dict["First"])?.toInt() ?: continue
            val bytes = bytes(stream)
            val head = Lexer(bytes, 0, minOf(first, bytes.size))
            repeat(count) {
                val id = (head.next() as? Double)?.toInt() ?: return@repeat
                val offset = (head.next() as? Double)?.toInt() ?: return@repeat
                packed[id] = bytes to first + offset
            }
        }
    }

    /** The object whose contents start at [at] in the file. */
    private fun value(at: Int): Any? {
        val lexer = Lexer(data, at)
        val value = lexer.next()
        if (value !is Map<*, *>) return value.takeUnless { it === End }
        lexer.skipSpace()
        if (!matches(lexer.at, "stream")) return value
        var start = lexer.at + 6
        if (matches(start, "\r\n")) start += 2 else if (start < data.size && (data[start].toInt() == 10 || data[start].toInt() == 13)) start++
        @Suppress("UNCHECKED_CAST")
        val dict = value as Map<String, Any?>
        val length = number(dict["Length"])?.toInt() ?: -1
        val told = start + length
        val end = if (length >= 0 && told <= data.size && find("endstream", told, told + 12) >= 0) told
        else find("endstream", start).takeIf { it >= 0 } ?: data.size
        return Stream(dict, start, end)
    }

    private fun resolve(value: Any?): Any? {
        var current = value
        repeat(MAX_DEPTH) {
            val number = (current as? Ref)?.number ?: return current
            current = loaded.getOrPut(number) {
                direct[number]?.let { value(it) } ?: packed[number]?.let { (bytes, at) -> Lexer(bytes, at).next() }
            }
        }
        return null
    }

    private fun number(value: Any?): Double? = resolve(value) as? Double
    private fun name(value: Any?): String? = (resolve(value) as? Name)?.text
    private fun list(value: Any?): List<Any?>? = resolve(value) as? List<*>

    @Suppress("UNCHECKED_CAST")
    private fun dict(value: Any?): Map<String, Any?>? = when (val found = resolve(value)) {
        is Stream -> found.dict
        is Map<*, *> -> found as Map<String, Any?>
        else -> null
    }

    /** A stream's contents, or nothing when it is packed in a way only pictures use. */
    private fun bytes(stream: Stream): ByteArray {
        val raw = data.copyOfRange(stream.start, maxOf(stream.start, stream.end))
        val filters = when (val filter = resolve(stream.dict["Filter"])) {
            null -> return raw
            is Name -> listOf(filter.text)
            is List<*> -> filter.mapNotNull(::name)
            else -> return ByteArray(0)
        }
        if (filters.any { it != "FlateDecode" && it != "Fl" }) return ByteArray(0)
        return filters.fold(raw) { bytes, _ -> inflate(bytes) }
    }

    private fun inflate(bytes: ByteArray): ByteArray {
        val inflater = Inflater()
        try {
            inflater.setInput(bytes)
            val out = ByteArrayOutputStream(bytes.size * 4)
            val buffer = ByteArray(16 * 1024)
            while (!inflater.finished() && out.size() < MAX_STREAM) {
                val count = inflater.inflate(buffer)
                if (count == 0 && (inflater.needsInput() || inflater.needsDictionary())) break
                out.write(buffer, 0, count)
            }
            return out.toByteArray()
        } catch (_: DataFormatException) {
            return ByteArray(0)
        } finally {
            inflater.end()
        }
    }

    /** How a font's bytes become characters, and how wide each one is, in thousandths of the font size. */
    private class Font(
        val codeBytes: Int, val characters: Map<Int, String>, val rest: Charset?, val widths: Map<Int, Double>, val usual: Double,
    ) {
        fun text(code: Int): String = characters[code]
            ?: if (rest != null) String(byteArrayOf(code.toByte()), rest).filter { it >= ' ' } else ""
    }

    private fun font(value: Any?): Font {
        val dict = dict(value) ?: return PLAIN
        return fonts.getOrPut((value as? Ref)?.number ?: dict) {
            val composite = name(dict["Subtype"]) == "Type0"
            val mapped = (resolve(dict["ToUnicode"]) as? Stream)?.let { unicode(bytes(it)) }.orEmpty()
            val widths = HashMap<Int, Double>()
            if (composite) {
                val inner = dict(list(dict["DescendantFonts"])?.firstOrNull()).orEmpty()
                val parts = list(inner["W"]).orEmpty().map(::resolve)
                var at = 0
                while (at + 1 < parts.size) {
                    val from = (parts[at] as? Double)?.toInt() ?: break
                    val each = parts[at + 1]
                    if (each is List<*>) {
                        each.forEachIndexed { index, width -> number(width)?.let { widths[from + index] = it } }
                        at += 2
                    } else {
                        val to = (each as? Double)?.toInt() ?: break
                        val width = (parts.getOrNull(at + 2) as? Double) ?: break
                        for (code in from..minOf(to, from + 0xFFFF)) widths[code] = width
                        at += 3
                    }
                }
                Font(2, mapped, null, widths, number(inner["DW"]) ?: 1000.0)
            } else {
                val first = number(dict["FirstChar"])?.toInt() ?: 0
                list(dict["Widths"])?.forEachIndexed { index, width -> number(width)?.let { widths[first + index] = it } }
                // A Type 3 font measures in its own units.
                if (name(dict["Subtype"]) == "Type3") {
                    val unit = (list(dict["FontMatrix"])?.firstOrNull() as? Double) ?: 0.001
                    widths.keys.toList().forEach { widths[it] = widths.getValue(it) * unit * 1000 }
                }
                val characters = HashMap<Int, String>()
                val encoding = dict(dict["Encoding"])
                val mac = "MacRomanEncoding" in listOf(name(dict["Encoding"]), name(encoding?.get("BaseEncoding")))
                var code = 0
                for (item in list(encoding?.get("Differences")).orEmpty().map(::resolve)) {
                    if (item is Double) code = item.toInt() else if (item is Name) glyph(item.text)?.let { characters[code++] = it } ?: code++
                }
                characters += mapped
                Font(1, characters, if (mac) MAC else WINDOWS, widths, 500.0)
            }
        }
    }

    /** The code to text table of a font's ToUnicode map. */
    private fun unicode(map: ByteArray): Map<Int, String> {
        val table = HashMap<Int, String>()
        val lexer = Lexer(map, 0)
        fun code(text: Text) = text.bytes.fold(0) { sum, byte -> (sum shl 8) or (byte.toInt() and 0xFF) }
        fun string(text: Text) = String(text.bytes, Charsets.UTF_16BE)
        val pending = ArrayList<Any?>()
        while (table.size < MAX_CODES) {
            val value = lexer.next()
            if (value === End) break
            if (value !is Operator) {
                pending += value
                continue
            }
            when (value.text) {
                "endbfchar" -> pending.chunked(2).forEach { pair ->
                    val from = pair[0] as? Text ?: return@forEach
                    (pair.getOrNull(1) as? Text)?.let { table[code(from)] = string(it) }
                }
                "endbfrange" -> pending.chunked(3).forEach { range ->
                    val from = code(range[0] as? Text ?: return@forEach)
                    val to = code(range.getOrNull(1) as? Text ?: return@forEach)
                    when (val target = range.getOrNull(2)) {
                        is List<*> -> target.forEachIndexed { index, item -> (item as? Text)?.let { table[from + index] = string(it) } }
                        is Text -> string(target).takeIf(String::isNotEmpty)?.let { start ->
                            for (code in from..minOf(to, from + 0xFFFF)) table[code] = start.dropLast(1) + (start.last() + (code - from))
                        }
                    }
                }
            }
            pending.clear()
        }
        return table
    }

    private fun glyph(name: String): String? {
        val base = name.substringBefore('.')
        if (base.length == 1) return base
        GLYPHS[base]?.let { return it }
        val hex = if (base.startsWith("uni")) base.drop(3).take(4) else if (base.startsWith("u")) base.drop(1) else return null
        return hex.toIntOrNull(16)?.takeIf { it in 32..0xFFFF }?.toChar()?.toString()
    }

    /** The pages in reading order, each with the fonts and forms it inherits. */
    private fun pages(): List<Pair<Map<String, Any?>, Any?>> {
        val pages = ArrayList<Pair<Map<String, Any?>, Any?>>()
        val seen = HashSet<Int>()
        fun walk(node: Any?, inherited: Any?, depth: Int) {
            if (node is Ref && !seen.add(node.number) || depth > MAX_DEPTH) return
            val dict = dict(node) ?: return
            val resources = dict["Resources"] ?: inherited
            val kids = list(dict["Kids"])
            if (kids == null) pages += dict to resources else kids.forEach { walk(it, resources, depth + 1) }
        }
        // The newest trailer, at the end of the file or in a linearized file's first part, names the catalog.
        var at = data.size
        while (pages.isEmpty() && at > 0) {
            at--
            while (at >= 0 && !(data[at].toInt() == '/'.code && matches(at, "/Root"))) at--
            if (at < 0) break
            val lexer = Lexer(data, at + 5, minOf(data.size, at + 64))
            val number = (lexer.next() as? Double)?.toInt() ?: continue
            walk(dict(Ref(number))?.get("Pages"), null, 0)
        }
        return pages
    }

    /** Draws the text of [content] into [out], a space or line break wherever the next piece of text stands apart. */
    private inner class Painter(val out: StringBuilder) {
        private var lastX = 0.0
        private var lastY = 0.0
        private var started = false

        fun paint(content: ByteArray, resources: Any?, matrix: DoubleArray, depth: Int) {
            val fontList = dict(dict(resources)?.get("Font")).orEmpty()
            val forms = dict(dict(resources)?.get("XObject")).orEmpty()
            val lexer = Lexer(content, 0)
            val operands = ArrayList<Any?>()
            val saved = ArrayList<DoubleArray>()
            var page = matrix
            var line = IDENTITY
            var text = IDENTITY
            var font = PLAIN
            var size = 1.0
            var leading = 0.0
            var letterGap = 0.0
            var wordGap = 0.0
            var stretch = 1.0
            fun number(index: Int) = operands.getOrNull(index) as? Double ?: 0.0
            fun six() = DoubleArray(6) { number(it) }
            fun move(x: Double, y: Double) {
                line = multiply(doubleArrayOf(1.0, 0.0, 0.0, 1.0, x, y), line)
                text = line
            }
            fun show(string: Text) {
                val place = multiply(text, page)
                val height = (hypot(place[2], place[3]) * size).coerceAtLeast(0.01)
                if (started) {
                    when {
                        abs(place[5] - lastY) > height * 0.5 -> if (!out.endsWith("\n")) out.append('\n')
                        place[4] - lastX > height * 2 -> out.append("  ")
                        place[4] - lastX > height * 0.17 || place[4] < lastX - height -> if (!out.endsWith(" ")) out.append(' ')
                    }
                }
                started = true
                var advance = 0.0
                val bytes = string.bytes
                var at = 0
                while (at + font.codeBytes <= bytes.size) {
                    var code = 0
                    repeat(font.codeBytes) { code = (code shl 8) or (bytes[at++].toInt() and 0xFF) }
                    out.append(font.text(code))
                    advance += (font.widths[code] ?: font.usual) / 1000 * size + letterGap
                    if (font.codeBytes == 1 && code == 32) advance += wordGap
                }
                text = multiply(doubleArrayOf(1.0, 0.0, 0.0, 1.0, advance * stretch, 0.0), text)
                val end = multiply(text, page)
                lastX = end[4]
                lastY = end[5]
            }
            while (out.length < MAX_PAGE_CHARS) {
                val value = lexer.next()
                if (value === End) break
                if (value !is Operator) {
                    if (operands.size < MAX_OPERANDS) operands += value
                    continue
                }
                when (value.text) {
                    "q" -> if (saved.size < MAX_SAVED) saved += page
                    "Q" -> saved.removeLastOrNull()?.let { page = it }
                    "cm" -> page = multiply(six(), page)
                    "BT" -> {
                        line = IDENTITY
                        text = IDENTITY
                    }
                    "Tf" -> {
                        font = (operands.getOrNull(0) as? Name)?.let { font(fontList[it.text]) } ?: PLAIN
                        size = number(1)
                    }
                    "TL" -> leading = number(0)
                    "Tc" -> letterGap = number(0)
                    "Tw" -> wordGap = number(0)
                    "Tz" -> stretch = number(0) / 100
                    "Td" -> move(number(0), number(1))
                    "TD" -> {
                        leading = -number(1)
                        move(number(0), number(1))
                    }
                    "Tm" -> {
                        line = six()
                        text = line
                    }
                    "T*" -> move(0.0, -leading)
                    "Tj" -> (operands.lastOrNull() as? Text)?.let(::show)
                    "'", "\"" -> {
                        move(0.0, -leading)
                        (operands.lastOrNull() as? Text)?.let(::show)
                    }
                    "TJ" -> (operands.lastOrNull() as? List<*>)?.forEach { item ->
                        if (item is Text) show(item)
                        else if (item is Double) text = multiply(doubleArrayOf(1.0, 0.0, 0.0, 1.0, -item / 1000 * size * stretch, 0.0), text)
                    }
                    "Do" -> {
                        val form = (operands.lastOrNull() as? Name)?.let { resolve(forms[it.text]) } as? Stream
                        if (form != null && depth < MAX_FORMS && name(form.dict["Subtype"]) == "Form") {
                            val own = list(form.dict["Matrix"])?.takeIf { it.size == 6 }
                            val placed = if (own == null) page else multiply(DoubleArray(6) { number(own[it]) ?: 0.0 }, page)
                            paint(bytes(form), form.dict["Resources"] ?: resources, placed, depth + 1)
                        }
                    }
                    // A picture inside the page: its bytes are not operators.
                    "ID" -> {
                        var at = lexer.at
                        while (at + 3 < content.size && !(content[at] in 9..32 && content[at + 1].toInt() == 'E'.code &&
                                content[at + 2].toInt() == 'I'.code && content[at + 3] in 9..32)) at++
                        lexer.at = minOf(content.size, at + 3)
                    }
                }
                operands.clear()
            }
        }
        private fun number(value: Any?): Double? = this@PdfText.number(value)
    }

    private fun contents(page: Map<String, Any?>): ByteArray {
        val streams = when (val contents = resolve(page["Contents"])) {
            is Stream -> listOf(contents)
            is List<*> -> contents.mapNotNull { resolve(it) as? Stream }
            else -> emptyList()
        }
        val out = ByteArrayOutputStream()
        for (stream in streams) {
            out.write(bytes(stream))
            out.write(10)
        }
        return out.toByteArray()
    }

    companion object {
        private const val MAX_DEPTH = 64
        private const val MAX_FORMS = 4
        private const val MAX_SAVED = 256
        private const val MAX_OPERANDS = 64
        private const val MAX_CODES = 200_000
        private const val MAX_STREAM = 32 * 1024 * 1024
        private const val MAX_PAGE_CHARS = 1_000_000
        private val HEX_IN_NAME = Regex("#([0-9A-Fa-f]{2})")
        private val WINDOWS: Charset = Charset.forName("windows-1252")
        private val MAC: Charset = runCatching { Charset.forName("x-MacRoman") }.getOrDefault(WINDOWS)
        /** Letters that a font draws as one, back as the letters they are. */
        private val JOINED = mapOf('\uFB00' to "ff", '\uFB01' to "fi", '\uFB02' to "fl", '\uFB03' to "ffi", '\uFB04' to "ffl")
        private val IDENTITY = doubleArrayOf(1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
        private val PLAIN = Font(1, emptyMap(), WINDOWS, emptyMap(), 500.0)

        /** Names fonts give the characters that are not letters; a letter's name is the letter. */
        private val GLYPHS = (
            "space   exclam ! quotedbl \" numbersign # dollar $ percent % ampersand & quotesingle ' parenleft ( parenright ) " +
                "asterisk * plus + comma , hyphen - minus − period . slash / zero 0 one 1 two 2 three 3 four 4 five 5 six 6 " +
                "seven 7 eight 8 nine 9 colon : semicolon ; less < equal = greater > question ? at @ bracketleft [ backslash \\ " +
                "bracketright ] asciicircum ^ underscore _ grave ` braceleft { bar | braceright } asciitilde ~ quoteleft ‘ " +
                "quoteright ’ quotedblleft “ quotedblright ” endash – emdash — bullet • ellipsis … fi fi fl fl ff ff ffi ffi " +
                "ffl ffl degree ° plusminus ± mu µ multiply × divide ÷ Omega Ω omega ω Delta Δ pi π lessequal ≤ greaterequal ≥ " +
                "notequal ≠ approxequal ≈ arrowright → arrowleft ← copyright © registered ® trademark ™ section § periodcentered ·"
            ).let { table ->
                val parts = table.removePrefix("space   ").split(' ')
                parts.chunked(2).associate { it[0] to it[1] } + ("space" to " ")
            }

        /** [a] applied before [b], as PDF multiplies its matrices. */
        private fun multiply(a: DoubleArray, b: DoubleArray) = doubleArrayOf(
            a[0] * b[0] + a[1] * b[2], a[0] * b[1] + a[1] * b[3],
            a[2] * b[0] + a[3] * b[2], a[2] * b[1] + a[3] * b[3],
            a[4] * b[0] + a[5] * b[2] + b[4], a[4] * b[1] + a[5] * b[3] + b[5],
        )

        fun isPdf(head: ByteArray): Boolean = "%PDF-" in String(head, 0, minOf(head.size, 1024), Charsets.ISO_8859_1)

        /**
         * The text of [data]'s pages until [limit] characters are full. Throws [ChatFileRefused] when the file is
         * protected, damaged or a scan without text.
         */
        fun read(data: ByteArray, limit: Int): PdfPages {
            val pdf = PdfText(data).apply { index() }
            val pages = pdf.pages()
            val out = StringBuilder()
            var read = 0
            for ((page, resources) in pages) {
                val text = StringBuilder()
                pdf.Painter(text).paint(pdf.contents(page), resources, IDENTITY, 0)
                val shown = text.trim().map { JOINED[it] ?: it }.joinToString("")
                if (out.length + shown.length > limit) {
                    // At least the start of a first page that is too long by itself.
                    if (read == 0) out.append(shown, 0, limit)
                    break
                }
                read++
                if (shown.isNotEmpty()) out.append("[Page $read]\n").append(shown).append("\n\n")
            }
            if (out.isBlank()) {
                throw ChatFileRefused(
                    if (pages.isEmpty()) "It could not be read as a PDF."
                    else "It holds no text, as a scan does. Attach a picture of the page instead.",
                )
            }
            return PdfPages(out.trim().toString(), maxOf(read, 1), pages.size)
        }
    }
}
