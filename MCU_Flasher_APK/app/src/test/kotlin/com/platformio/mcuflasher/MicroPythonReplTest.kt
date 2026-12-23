package com.platformio.mcuflasher

import com.hoho.android.usbserial.driver.UsbSerialPort
import com.platformio.mcuflasher.compiler.EspChip
import java.io.ByteArrayOutputStream
import java.io.IOException
import java.lang.reflect.Proxy
import java.security.MessageDigest
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

class MicroPythonReplTest {
    private val sketch = listOf(
        "data/css/site.css" to ByteArray(9000) { it.toByte() },
        "sensors.py" to "NAME = \"é\\n\"\n".encodeToByteArray(),
        "main.py" to "import sensors\n".encodeToByteArray(),
    )

    @Test
    fun aSketchTakesItsPlaceOnlyAfterEveryFileArrived() {
        for (rawPaste in listOf(true, false)) {
            val board = Board(rawPaste = rawPaste)
            val sent = mutableListOf<Int>()
            val output = board.upload(sketch, sent = sent::add)
            assertEquals("Hello\r\n", output.decodeToString() + board.unread())
            sketch.forEach { (path, bytes) -> assertArrayEquals(path, bytes, board.files["/$path"]) }
            assertEquals(sketch.map { "/${it.first}" }.toSet(), board.files.keys) // An older upload's leftover is gone.
            assertEquals(listOf("mkdir \"/data\", \"/data/css\"", "/data/css/site.css", "/sensors.py", "/main.py", "restart"), board.events)
            assertEquals(sketch.sumOf { it.second.size }, sent.last())
        }
    }

    @Test
    fun aFileThatArrivesAlteredReplacesNothing() {
        val board = Board(stored = { bytes -> bytes.copyOf().also { it[0]++ } })
        val failure = assertThrows(IOException::class.java) { board.upload(sketch) }
        assertEquals("The board did not receive all bytes of data/css/site.css.", failure.message)
        assertEquals(setOf("/main.py"), board.files.keys)
        assertEquals("old", board.files.getValue("/main.py").decodeToString())
        assertTrue(board.events.isEmpty())
    }

    @Test
    fun theBoardMustBeTheSelectedChipWithItsOwnBuild() {
        val wrongChip = assertThrows(IOException::class.java) { Board("Generic ESP32S3 module with ESP32S3").upload(sketch) }
        assertEquals("The selected board uses ESP32, but the MicroPython device reports Generic ESP32S3 module with ESP32S3.", wrongChip.message)
        val board = Board("Generic ESP32S3 module with ESP32S3", octal = true)
        assertTrue(assertThrows(WrongBuild::class.java) { board.upload(sketch, EspChip.ESP32S3) }.octal)
        // A board maker's own firmware is left alone.
        Board("Maker S3 with ESP32S3", octal = true).upload(sketch, EspChip.ESP32S3)
    }

    /** A board's MicroPython at the other end of the port: its REPL, and the few statements an upload sends. */
    private class Board(
        private val machine: String = "Generic ESP32 module with ESP32",
        private val octal: Boolean = false,
        private val rawPaste: Boolean = true,
        /** What the board's flash keeps of the bytes written to it. */
        private val stored: (ByteArray) -> ByteArray = { it },
    ) {
        val files = linkedMapOf("/main.py" to "old".encodeToByteArray(), "/.mcu-upload-7" to ByteArray(3))
        val events = mutableListOf<String>()
        private val output = ArrayDeque<Byte>()
        private val input = ByteArrayOutputStream()
        private var raw = false
        private var pasting = false
        private var open = ""

        fun upload(files: List<Pair<String, ByteArray>>, chip: EspChip = EspChip.ESP32, sent: (Int) -> Unit = {}) =
            MicroPythonRepl(port, checkConnection = {}, restart = { error("The board answers without a reset") }, log = {})
                .upload(files, chip, checkPsram = true, sent)

        private val port = Proxy.newProxyInstance(
            UsbSerialPort::class.java.classLoader, arrayOf(UsbSerialPort::class.java),
        ) { _, method, arguments ->
            when (method.name) {
                "read" -> {
                    val buffer = arguments[0] as ByteArray
                    // As a USB bridge does: a few bytes at a time.
                    val count = minOf(output.size, buffer.size, 7)
                    repeat(count) { buffer[it] = output.removeFirst() }
                    count
                }
                "write" -> (arguments[0] as ByteArray).forEach { take(it.toInt()) }.let { null }
                else -> error("Unexpected USB operation: ${method.name}")
            }
        } as UsbSerialPort

        fun unread() = output.toByteArray().decodeToString()

        private fun say(text: String) = output.addAll(text.toByteArray(Charsets.ISO_8859_1).asList())

        private fun take(byte: Int) {
            when {
                pasting && byte == 4 -> {
                    pasting = false
                    say("\u0004")
                    run()
                }
                pasting -> {
                    input.write(byte)
                    if (input.size() % WINDOW == 0) say("\u0001")
                }
                byte == 1 && raw && rawPaste && input.toString() == "\u0005A" -> {
                    pasting = true
                    input.reset()
                    say("R\u0001${WINDOW.toChar()}\u0000\u0001")
                }
                byte == 1 -> {
                    raw = true
                    input.reset()
                    say("raw REPL; CTRL-B to exit\r\n>")
                }
                byte == 2 -> {
                    raw = false
                    say("\r\nMicroPython v1.29.0\r\n>>> ")
                }
                byte == 3 -> input.reset()
                byte == 4 && raw -> {
                    say("OK")
                    run()
                }
                byte == 4 -> {
                    events += "restart"
                    say("\r\nMPY: soft reboot\r\nHello\r\n")
                }
                raw -> input.write(byte)
            }
        }

        private fun run() {
            val code = input.toString()
            input.reset()
            val name = code.substringAfter("'").substringBefore("'")
            val printed = when {
                "os.statvfs" in code -> "$machine\r\n1.29.0\r\n2097152\r\n"
                "mem32" in code -> if (octal) "True\r\n" else "False\r\n"
                "os.listdir" in code -> "".also { files.keys.removeAll { it.startsWith("/.mcu-upload-") } }
                code.startsWith("f=open(") -> "".also { open = name; files[open] = ByteArray(0) }
                code.startsWith("w(b\"") -> "".also { files[open] = files.getValue(open) + stored(bytesOf(code.drop(4).dropLast(2))) }
                "sha256" in code -> MessageDigest.getInstance("SHA-256")
                    .digest(files.getValue(code.substringAfter("open('").substringBefore("'")))
                    .joinToString("", postfix = "\r\n") { "%02x".format(it) }
                "os.mkdir" in code -> "".also { events += "mkdir " + code.substringAfter('[').substringBefore(']') }
                "os.rename(" in code -> "".also {
                    val target = code.substringAfter(", \"").substringBefore('"')
                    files[target] = checkNotNull(files.remove(name))
                    events += target
                }
                else -> ""
            }
            say("$printed\u0004\u0004>")
        }

        private fun bytesOf(literal: String): ByteArray {
            val bytes = ByteArrayOutputStream()
            var index = 0
            while (index < literal.length) {
                val escaped = literal[index] == '\\'
                if (escaped) index++
                when {
                    escaped && literal[index] == 'x' -> bytes.write(literal.substring(index + 1, index + 3).toInt(16)).also { index += 2 }
                    escaped && literal[index] == 'n' -> bytes.write(10)
                    else -> bytes.write(literal[index].code)
                }
                index++
            }
            return bytes.toByteArray()
        }

        private companion object {
            const val WINDOW = 64
        }
    }
}
