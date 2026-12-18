package com.platformio.mcuflasher.sketches

import java.math.BigInteger
import java.security.MessageDigest
import java.security.SecureRandom
import javax.crypto.Cipher
import javax.crypto.Mac
import javax.crypto.spec.GCMParameterSpec
import javax.crypto.spec.SecretKeySpec
import kotlin.io.encoding.Base64

/** A user-facing Secret Keys problem. */
internal class SecretKeyFailure(message: String) : IllegalArgumentException(message)

/** A key's type and value, as Secret Keys keeps them. */
internal data class SecretValue(val type: String, val value: String)

/**
 * Secret Keys, as the desktop keeps them (main/core/secret_keys.py): named values a sketch uses without writing
 * them into its files. A build gets only the keys its sources name, as `#define`s in a forced include.
 *
 * Local Keys belong to one sketch, Global Keys to every sketch on this phone, and the sketch's own key wins.
 * Cloud Keys are the account's vault, shared with the desktop: no build reads them until one is added to Local
 * or Global Keys.
 */
internal object SecretKeys {
    val NAME = Regex("[A-Z_][A-Z0-9_]{0,63}")
    const val MAX_VALUE = 4096
    const val DEFAULT_TYPE = "const char*"
    const val MIN_PASSWORD = 6
    const val MAX_PASSWORD = 18
    val CPP_TYPES = listOf(
        "const char*", "char[]", "String", "std::string", "char", "bool", "boolean", "byte",
        "unsigned char", "short", "unsigned short", "int", "unsigned int", "word", "long",
        "unsigned long", "long long", "unsigned long long", "int8_t", "uint8_t", "int16_t", "uint16_t",
        "int32_t", "uint32_t", "int64_t", "uint64_t", "size_t", "float", "double", "IPAddress", "uint8_t[]",
    )
    private val integers = mapOf(
        "byte" to (false to 8), "unsigned char" to (false to 8), "uint8_t" to (false to 8), "int8_t" to (true to 8),
        "short" to (true to 16), "int16_t" to (true to 16), "unsigned short" to (false to 16),
        "uint16_t" to (false to 16), "word" to (false to 16), "int" to (true to 32), "long" to (true to 32),
        "int32_t" to (true to 32), "unsigned int" to (false to 32), "unsigned long" to (false to 32),
        "uint32_t" to (false to 32), "size_t" to (false to 32), "long long" to (true to 64), "int64_t" to (true to 64),
        "unsigned long long" to (false to 64), "uint64_t" to (false to 64),
    )
    private val word = Regex("[A-Za-z_][A-Za-z0-9_]*")
    private val noise = Regex("//[^\\n]*|/\\*[\\s\\S]*?\\*/|\"(?:\\\\.|[^\"\\\\\\n])*\"|'(?:\\\\.|[^'\\\\\\n])*'")
    private val notAType = listOf(
        "return", "case", "goto", "sizeof", "delete", "new", "throw", "else", "do", "using",
        "namespace", "co_return", "co_yield", "if", "while", "for", "switch",
    )
    private val hexByte = Regex("(0[xX])?[0-9A-Fa-f]{1,2}")
    private val floatText = Regex("[+-]?(?:[0-9][0-9_]*(?:\\.[0-9_]*)?|\\.[0-9][0-9_]*)(?:[eE][+-]?[0-9]+)?")

    fun typeLabel(type: String) = if (type.startsWith("py:")) type.drop(3) + " (MicroPython)" else type

    fun nameProblem(name: String): String = when {
        !NAME.matches(name) -> "Use 1–64 capital letters, digits and underscores, not starting with a digit (e.g. WIFI_SSID)."
        name.startsWith("MCU_") -> "Names starting with MCU_ are reserved for MCU Flasher."
        else -> ""
    }

    fun valueProblem(type: String, value: String): String {
        if (value.length > MAX_VALUE) return "A value can hold at most $MAX_VALUE characters."
        return try {
            literal(type, value)
            ""
        } catch (failure: SecretKeyFailure) {
            failure.message.orEmpty()
        }
    }

    fun passwordProblem(password: String) =
        if (password.length !in MIN_PASSWORD..MAX_PASSWORD) "Use $MIN_PASSWORD to $MAX_PASSWORD characters." else ""

    /** The value as Arduino C/C++ writes it. Throws [SecretKeyFailure] when it does not fit the type. */
    fun literal(type: String, value: String): String {
        val label = typeLabel(type)
        val text = value.trim()
        when (type) {
            "const char*", "char[]" -> return cText(value)
            "String", "std::string" -> return "$type(${cText(value)})"
            "char" -> {
                if (value.length != 1 || value[0].code > 127) throw SecretKeyFailure("A char holds one ASCII character, such as A.")
                val c = value[0]
                val quoted = when {
                    c == '\'' -> "\\'"
                    c == '\\' -> "\\\\"
                    c.code in 0x20..0x7E -> c.toString()
                    else -> "\\%03o".format(c.code)
                }
                return "'$quoted'"
            }
            "bool", "boolean" -> return when (text.lowercase()) {
                "true", "1" -> "true"
                "false", "0" -> "false"
                else -> throw SecretKeyFailure("A $label is true or false.")
            }
            "float", "double" -> {
                val number = text.replace("_", "").toDoubleOrNull()?.takeIf { it.isFinite() && floatText.matches(text) }
                    ?: throw SecretKeyFailure("A $label holds a number, such as 3.14.")
                return "(($type)${number.toString().replace('E', 'e')})"
            }
            "IPAddress" -> {
                val parts = text.split('.')
                if (parts.size != 4 || !parts.all { it.length in 1..3 && it.all(Char::isDigit) && it.toInt() <= 255 }) {
                    throw SecretKeyFailure("An IPAddress looks like 192.168.1.10.")
                }
                return "IPAddress(${parts.joinToString(", ") { it.toInt().toString() }})"
            }
            "uint8_t[]" -> {
                val tokens = text.split(Regex("[\\s,:;-]+")).filter { it.isNotEmpty() }
                if (tokens.isEmpty() || !tokens.all { hexByte.matches(it) }) {
                    throw SecretKeyFailure("A uint8_t[] holds hex bytes, such as DE:AD:BE:EF or 0x01, 0x02.")
                }
                return tokens.joinToString(", ", "{", "}") {
                    "0x%02X".format(it.removePrefix("0x").removePrefix("0X").toInt(16))
                }
            }
        }
        val range = integers[type]
        if (range != null) {
            val number = wholeNumber(text) ?: throw SecretKeyFailure("A $label holds a whole number, such as 42 or 0x2A.")
            val (signed, bits) = range
            val one = BigInteger.ONE
            val low = if (signed) one.shiftLeft(bits - 1).negate() else BigInteger.ZERO
            val high = if (signed) one.shiftLeft(bits - 1) - one else one.shiftLeft(bits) - one
            if (number < low || number > high) throw SecretKeyFailure("A $label holds $low to $high.")
            val suffix = when {
                number >= one.shiftLeft(63) -> "ULL"
                number >= one.shiftLeft(31).negate() && number < one.shiftLeft(31) -> ""
                else -> "LL"
            }
            return "(($type)$number$suffix)"
        }
        if (type.startsWith("py:")) {
            throw SecretKeyFailure("${typeLabel(type)} is a MicroPython type, which C/C++ cannot use. Choose an Arduino C++ type.")
        }
        throw SecretKeyFailure("Secret Keys does not know the type $type.")
    }

    /** A whole number as Python's int(text, 0) reads it: decimal, 0x, 0o or 0b, with underscores between digits. */
    internal fun wholeNumber(text: String): BigInteger? {
        var body = text
        var negative = false
        if (body.startsWith('-') || body.startsWith('+')) {
            negative = body[0] == '-'
            body = body.drop(1)
        }
        val (radix, digits) = when {
            body.length > 2 && body[0] == '0' && body[1] in "xX" -> 16 to body.drop(2)
            body.length > 2 && body[0] == '0' && body[1] in "oO" -> 8 to body.drop(2)
            body.length > 2 && body[0] == '0' && body[1] in "bB" -> 2 to body.drop(2)
            else -> 10 to body
        }
        val bare = if (radix != 10) digits.removePrefix("_") else digits
        if (bare.isEmpty() || bare.startsWith('_') || bare.endsWith('_') || "__" in bare) return null
        val clean = bare.replace("_", "")
        if (radix == 10 && clean.length > 1 && clean[0] == '0' && clean.any { it != '0' }) return null
        if (!clean.all { Character.digit(it, radix) >= 0 }) return null
        val number = BigInteger(clean, radix)
        return if (negative) number.negate() else number
    }

    /** A C string literal: octal escapes always take three digits, and \? keeps "??x" from reading as a trigraph. */
    fun cText(value: String): String = buildString {
        append('"')
        for (character in value) {
            val code = character.code
            when {
                character == '\\' || character == '"' -> append('\\').append(character)
                code < 0x20 || code == 0x7F -> append("\\%03o".format(code))
                character == '?' -> append("\\?")
                else -> append(character)
            }
        }
        append('"')
    }

    fun cHeader(values: Map<String, SecretValue>): String {
        val lines = mutableListOf(
            "// Generated by MCU Flasher for this build only: never edit, share or commit it.", "#pragma once",
        )
        for ((name, entry) in values.toSortedMap()) {
            val literal = try {
                literal(entry.type, entry.value)
            } catch (failure: SecretKeyFailure) {
                throw SecretKeyFailure("The secret key $name can't be built: ${failure.message}")
            }
            lines += "#define $name $literal"
        }
        return lines.joinToString("\n") + "\n"
    }

    /**
     * The keys [sources] name, from [stores] in order (Local first, so the sketch's own key wins). A key whose name
     * a source declares itself is left out, so the sketch's own value is the one built in: its name goes to [skipped].
     */
    fun buildValues(
        stores: List<Map<String, SecretValue>>,
        sources: List<String>,
        skipped: MutableList<String>? = null,
    ): Map<String, SecretValue> {
        if (stores.all { it.isEmpty() }) return emptyMap()
        val words = sources.flatMapTo(HashSet()) { text -> word.findAll(text).map { it.value } }
        if (stores.none { store -> store.keys.any { it in words } }) return emptyMap()
        val quiet = sources.map { text ->
            noise.replace(text) { match ->
                val found = match.value
                if (found.startsWith('"') || found.startsWith('\'')) "\"\""
                else "\n".repeat(found.count { it == '\n' }).ifEmpty { " " }
            }
        }
        val values = sortedMapOf<String, SecretValue>()
        val declared = sortedSetOf<String>()
        for (store in stores) {
            for ((name, value) in store) {
                if (name !in words || name in values || name in declared) continue
                if (quiet.any { declares(it, name) }) {
                    declared += name
                    continue
                }
                values[name] = value
            }
        }
        skipped?.addAll(declared)
        return values
    }

    /** Whether a C/C++ source declares [name] itself: a variable, constant, #define or function. */
    internal fun declares(text: String, name: String): Boolean {
        val w = Regex.escape(name)
        if (Regex("(?m)^[ \\t]*#[ \\t]*define[ \\t]+$w\\b").containsMatchIn(text)) return true
        val declaration = Regex(
            "(?m)(?:^|[;{}])[ \\t]*" +
                "(?:(?:static|const|constexpr|volatile|extern|inline|unsigned|signed|long|short|struct)\\s+)*" +
                "(?!(?:${notAType.joinToString("|")})\\b)[A-Za-z_][\\w:]*(?:\\s*<[^;{}()]*?>)?(?:\\s+const)?" +
                "(?:\\s*[*&]+\\s*|\\s+)(?:const\\s+)?$w\\s*(?:[\\[=;({]|[A-Za-z_]\\w*\\s*[=;])",
        )
        return declaration.containsMatchIn(text)
    }

    // Cloud Keys -----------------------------------------------------------------------------------------------
    // The vault's values are sealed with its own random key: AES-GCM, a 12-byte nonce first, the name as AAD.

    fun label(scope: String, name: String) = "mcu-secret:$scope:$name".encodeToByteArray()

    fun seal(key: ByteArray, value: String, label: ByteArray, random: SecureRandom = SecureRandom()): String {
        val nonce = ByteArray(12).also(random::nextBytes)
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.ENCRYPT_MODE, SecretKeySpec(key, "AES"), GCMParameterSpec(128, nonce))
        cipher.updateAAD(label)
        return Base64.encode(nonce + cipher.doFinal(value.encodeToByteArray()))
    }

    /** The value, or null for another key or damaged bytes. */
    fun unseal(key: ByteArray, token: String, label: ByteArray): String? = try {
        val raw = Base64.decode(token)
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.DECRYPT_MODE, SecretKeySpec(key, "AES"), GCMParameterSpec(128, raw, 0, 12))
        cipher.updateAAD(label)
        cipher.doFinal(raw, 12, raw.size - 12).decodeToString(throwOnInvalidSequence = true)
    } catch (_: Exception) {
        null
    }

    /** The account's Secret Keys password check, as the desktop writes it: `scrypt:<salt>:<hash>`. */
    fun passwordCheck(password: String, salt: ByteArray): String {
        val hashed = Scrypt.derive(password.encodeToByteArray(), salt, 1 shl 14, 8, 1, 32)
        return "scrypt:" + Base64.encode(salt) + ":" + Base64.encode(hashed)
    }

    fun passwordMatches(password: String, check: String): Boolean {
        val salt = try {
            Base64.decode(check.split(':').getOrNull(1) ?: return false)
        } catch (_: IllegalArgumentException) {
            return false
        }
        return password.isNotEmpty() &&
            MessageDigest.isEqual(passwordCheck(password, salt).encodeToByteArray(), check.encodeToByteArray())
    }
}

/** scrypt (RFC 7914), for the desktop's Secret Keys password check. */
internal object Scrypt {
    fun derive(password: ByteArray, salt: ByteArray, n: Int, r: Int, p: Int, length: Int): ByteArray {
        require(n > 1 && n and (n - 1) == 0) { "N must be a power of two." }
        val words = 32 * r
        val block = pbkdf2(password, salt, p * 128 * r)
        val x = IntArray(words)
        val v = IntArray(words * n)
        val scratch = IntArray(words)
        for (i in 0 until p) {
            val offset = i * 128 * r
            for (k in 0 until words) x[k] = littleInt(block, offset + k * 4)
            for (j in 0 until n) {
                x.copyInto(v, j * words)
                blockMix(x, scratch, r)
            }
            for (j in 0 until n) {
                val index = x[(2 * r - 1) * 16] and (n - 1)
                for (k in 0 until words) x[k] = x[k] xor v[index * words + k]
                blockMix(x, scratch, r)
            }
            for (k in 0 until words) putLittleInt(block, offset + k * 4, x[k])
        }
        return pbkdf2(password, block, length)
    }

    private fun blockMix(b: IntArray, y: IntArray, r: Int) {
        val t = b.copyOfRange((2 * r - 1) * 16, 2 * r * 16)
        for (i in 0 until 2 * r) {
            for (k in 0 until 16) t[k] = t[k] xor b[i * 16 + k]
            salsa8(t)
            t.copyInto(y, if (i % 2 == 0) (i / 2) * 16 else (r + i / 2) * 16)
        }
        y.copyInto(b)
    }

    private fun salsa8(b: IntArray) {
        val x = b.copyOf()
        fun q(a: Int, c: Int, d: Int, s: Int) {
            x[a] = x[a] xor (x[c] + x[d]).rotateLeft(s)
        }
        repeat(4) {
            q(4, 0, 12, 7); q(8, 4, 0, 9); q(12, 8, 4, 13); q(0, 12, 8, 18)
            q(9, 5, 1, 7); q(13, 9, 5, 9); q(1, 13, 9, 13); q(5, 1, 13, 18)
            q(14, 10, 6, 7); q(2, 14, 10, 9); q(6, 2, 14, 13); q(10, 6, 2, 18)
            q(3, 15, 11, 7); q(7, 3, 15, 9); q(11, 7, 3, 13); q(15, 11, 7, 18)
            q(1, 0, 3, 7); q(2, 1, 0, 9); q(3, 2, 1, 13); q(0, 3, 2, 18)
            q(6, 5, 4, 7); q(7, 6, 5, 9); q(4, 7, 6, 13); q(5, 4, 7, 18)
            q(11, 10, 9, 7); q(8, 11, 10, 9); q(9, 8, 11, 13); q(10, 9, 8, 18)
            q(12, 15, 14, 7); q(13, 12, 15, 9); q(14, 13, 12, 13); q(15, 14, 13, 18)
        }
        for (i in 0 until 16) b[i] += x[i]
    }

    /** PBKDF2-HMAC-SHA256 with one iteration, all scrypt needs. */
    private fun pbkdf2(password: ByteArray, salt: ByteArray, length: Int): ByteArray {
        val mac = Mac.getInstance("HmacSHA256")
        // An empty HMAC key is valid, but SecretKeySpec refuses one: a single zero byte is the same key once padded.
        mac.init(SecretKeySpec(password.takeIf { it.isNotEmpty() } ?: byteArrayOf(0), "HmacSHA256"))
        val out = ByteArray(length)
        var block = 1
        var written = 0
        while (written < length) {
            mac.update(salt)
            mac.update(byteArrayOf((block ushr 24).toByte(), (block ushr 16).toByte(), (block ushr 8).toByte(), block.toByte()))
            val u = mac.doFinal()
            val count = minOf(u.size, length - written)
            u.copyInto(out, written, 0, count)
            written += count
            block++
        }
        return out
    }

    private fun littleInt(bytes: ByteArray, at: Int) = (bytes[at].toInt() and 0xFF) or
        ((bytes[at + 1].toInt() and 0xFF) shl 8) or ((bytes[at + 2].toInt() and 0xFF) shl 16) or
        ((bytes[at + 3].toInt() and 0xFF) shl 24)

    private fun putLittleInt(bytes: ByteArray, at: Int, value: Int) {
        bytes[at] = value.toByte()
        bytes[at + 1] = (value ushr 8).toByte()
        bytes[at + 2] = (value ushr 16).toByte()
        bytes[at + 3] = (value ushr 24).toByte()
    }
}
