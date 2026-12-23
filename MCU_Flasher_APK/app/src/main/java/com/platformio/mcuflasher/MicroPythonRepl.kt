package com.platformio.mcuflasher

import com.hoho.android.usbserial.driver.SerialTimeoutException
import com.hoho.android.usbserial.driver.UsbSerialPort
import com.platformio.mcuflasher.compiler.EspChip
import com.platformio.mcuflasher.compiler.pythonBytes
import com.platformio.mcuflasher.compiler.pythonText
import java.io.IOException
import java.security.MessageDigest

/** The board runs other firmware: it needs MicroPython's first. */
internal class NoRepl : IOException("The board did not answer as a MicroPython REPL.")

/** The board runs the generic ESP32-S3 firmware for the other kind of PSRAM; [octal] is the one it needs. */
internal class WrongBuild(val octal: Boolean, machine: String) : IOException("$machine does not match this ESP32-S3's PSRAM.")

private class ReplTimeout(message: String) : IOException(message)

/**
 * Sends a MicroPython sketch over the board's raw REPL, as the desktop's micropython_serial.py does. Each file is written
 * under a temporary name and checked there by its SHA-256; only when all are does each take its place.
 */
internal class MicroPythonRepl(
    private val port: UsbSerialPort,
    private val checkConnection: () -> Unit,
    /** Restarts the board through its reset line, if it has one. */
    private val restart: () -> Unit,
    private val log: (String) -> Unit,
) {
    private val buffer = ByteArray(4096)
    private var next = 0
    private var end = 0
    /** Raw paste has flow control; MicroPython before 1.14 lacks it and gets the plain raw REPL. */
    private var rawPaste = true

    /** Uploads [files], restarts the board into them and returns what it already printed since. */
    fun upload(files: List<Pair<String, ByteArray>>, chip: EspChip, checkPsram: Boolean, sent: (Int) -> Unit): ByteArray {
        open()
        try {
            val (machine, release, storage) = exec(FACTS).trim().lines().takeLast(3).map(String::trim)
            val name = machine.substringAfterLast(" with ").lowercase().filter(Char::isLetterOrDigit)
            // The longest match: an ESP32-S3 also starts with esp32, and a module may add to its chip's name.
            if (EspChip.entries.filter { name.startsWith(it.mcu) }.maxByOrNull { it.mcu.length } != chip) {
                throw IOException("The selected board uses ${chip.name}, but the MicroPython device reports $machine.")
            }
            log("Connected to $machine, MicroPython $release.")
            // Only MicroPython's own generic firmware is swapped; a board maker's is left alone.
            if (checkPsram && chip == EspChip.ESP32S3 && machine.startsWith("Generic ESP32S3 module")) {
                val octal = exec(OCTAL_PSRAM).trim().endsWith("True")
                if (octal != ("Octal-SPIRAM" in machine)) throw WrongBuild(octal, machine)
            }
            if (storage == "0" && "made" in exec(MOUNT_OR_MAKE_FILESYSTEM)) {
                log("The board's MicroPython could not read its filesystem, so a new, empty one was made, as on its first start.")
            }
            exec(REMOVE_LEFTOVERS)

            val chunk = if (chip == EspChip.ESP8266) 512 else 4096 // The ESP8266 compiles each piece in little RAM.
            var done = 0
            files.forEachIndexed { index, (path, bytes) ->
                try {
                    send(path, bytes, LEFTOVER + index, chunk) { sent(done + it) }
                } catch (stalled: ReplTimeout) {
                    // Some USB-serial bridges stall the first transfer after they open; the next one goes through.
                    log("${stalled.message} Opening the REPL again and writing $path once more.")
                    write("\u0004")
                    skip(300)
                    try {
                        open()
                    } catch (_: NoRepl) {
                        throw stalled // It ran MicroPython a moment ago: its firmware is not the problem.
                    }
                    send(path, bytes, LEFTOVER + index, chunk) { sent(done + it) }
                }
                done += bytes.size
            }
            // Every folder above a file, outermost first: data/css/site.css needs /data, then /data/css.
            val folders = files.flatMap { (path, _) -> path.indices.filter { path[it] == '/' }.map { path.take(it) } }.distinct()
            if (folders.isNotEmpty()) {
                exec("import os\nfor d in [${folders.joinToString { pythonText("/$it") }}]:\n try:\n  os.mkdir(d)\n except OSError:\n  pass")
            }
            files.forEachIndexed { index, (path, bytes) ->
                exec("import os\nos.rename('$LEFTOVER$index', ${pythonText("/$path")})")
                log("Uploaded $path (${bytes.size} bytes).")
            }
        } catch (failure: Exception) {
            // The sketch stays stopped, but the board is left tidy and at its ordinary prompt when it still answers.
            try {
                exec(REMOVE_LEFTOVERS)
                write("\r\u0002")
            } catch (_: Exception) {
            }
            throw failure
        }
        try {
            write("\r\u0002")
            readUntil("show its prompt", 3_000, ">>> ")
            write("\u0004") // Only at the ordinary prompt does Ctrl+D run main.py.
            readUntil("restart", 4_000, "soft reboot\r\n")
        } catch (_: ReplTimeout) {
            log("The board did not confirm its restart, so it is being reset. If main.py does not run, press its Reset button.")
            restart()
        }
        return buffer.copyOfRange(next, end)
    }

    private fun open() {
        if (stop(5)) return
        log("The sketch did not stop for the REPL; restarting the board to reach it while it starts.")
        restart()
        if (!stop(15)) throw NoRepl()
    }

    /** Interrupts until the raw REPL opens: one Ctrl+C may only end boot.py, and main.py starts right after it. */
    private fun stop(seconds: Int): Boolean {
        val deadline = System.nanoTime() + seconds * 1_000_000_000L
        do {
            try {
                write("\r")
                // One after another: a sketch that catches a Ctrl+C is stopped by the next, while it handles the first.
                repeat(25) {
                    write("\u0003")
                    skip(4)
                }
                write("\r\u0001")
                readUntil("open the raw REPL", 700, BANNER)
                // A board that was still starting answers every earlier round now, too: only after a silence is it done.
                do receive(100) while (end > 0 && System.nanoTime() < deadline)
                write("\r\u0001")
                readUntil("open the raw REPL", 700, BANNER)
                return true
            } catch (_: ReplTimeout) {
                continue
            }
        } while (System.nanoTime() < deadline)
        return false
    }

    private fun send(path: String, bytes: ByteArray, temporary: String, chunk: Int, sent: (Int) -> Unit) {
        exec("f=open('$temporary','wb')\nw=f.write")
        for (start in bytes.indices step chunk) {
            val stop = minOf(start + chunk, bytes.size)
            exec("w(${pythonBytes(bytes.copyOfRange(start, stop))})")
            sent(stop)
        }
        exec("f.close()")
        val digest = MessageDigest.getInstance("SHA-256").digest(bytes).joinToString("") { "%02x".format(it) }
        // Allows for a board that reads its own file back at 20 KB/s.
        val found = exec(SHA256.format(temporary), REPLY_MS + bytes.size / 20).trim().lines().last().trim()
        if (found != digest) throw IOException("The board did not receive all bytes of $path.")
    }

    /** Runs [code] on the board and returns what it printed; its exception becomes this one. */
    private fun exec(code: String, millis: Int = REPLY_MS): String {
        readUntil("show the raw REPL prompt", REPLY_MS, ">")
        if (rawPaste) {
            write("\u0005A\u0001")
            readUntil("answer the raw-paste request", REPLY_MS, "R\u0001", "R\u0000", "w REPL; CTRL-B to exit\r\n>") { rawPaste = it == "R\u0001" }
        }
        val bytes = code.encodeToByteArray()
        if (rawPaste) {
            paste(bytes)
        } else {
            for (start in bytes.indices step 256) {
                write(bytes.copyOfRange(start, minOf(start + 256, bytes.size)))
                Thread.sleep(10)
            }
            write("\u0004")
            readUntil("accept the command", REPLY_MS, "OK")
        }
        val output = readUntil("finish the command", millis, "\u0004")
        val error = readUntil("finish the command", REPLY_MS, "\u0004").trim()
        if ("ENOSPC" in error) throw IOException("The board's storage has no room left for this sketch.")
        if (error.isNotEmpty()) throw IOException("The board reported: ${error.lines().last()}")
        return output
    }

    private fun paste(bytes: ByteArray) {
        val deadline = System.nanoTime() + REPLY_MS * 1_000_000L
        val window = read(deadline, "open its raw-paste window").code or (read(deadline, "open its raw-paste window").code shl 8)
        var room = window
        var start = 0
        while (start < bytes.size) {
            val wait = System.nanoTime() + REPLY_MS * 1_000_000L
            while (room == 0) when (read(wait, "accept more of the command")) {
                '\u0001' -> room += window
                '\u0004' -> { // The board gave up on the command: its error follows.
                    write("\u0004")
                    return
                }
            }
            val count = minOf(room, bytes.size - start)
            write(bytes.copyOfRange(start, start + count))
            start += count
            room -= count
        }
        write("\u0004")
        readUntil("confirm the end of the command", REPLY_MS, "\u0004")
    }

    /** What the board sends before one of [markers]; [found] gets that marker. Other output may come first. */
    private fun readUntil(what: String, millis: Int, vararg markers: String, found: (String) -> Unit = {}): String {
        val deadline = System.nanoTime() + millis * 1_000_000L
        val text = StringBuilder()
        while (true) {
            text.append(read(deadline, what))
            val marker = markers.firstOrNull { text.endsWith(it) } ?: continue
            found(marker)
            return text.toString().removeSuffix(marker).toByteArray(Charsets.ISO_8859_1).decodeToString()
        }
    }

    private fun read(deadline: Long, what: String): Char {
        while (next == end) {
            val left = (deadline - System.nanoTime()) / 1_000_000
            if (left <= 0) throw ReplTimeout("The board did not $what in time.")
            receive(left)
        }
        return (buffer[next++].toInt() and 0xFF).toChar()
    }

    /** Drops what the board sends for [millis]. */
    private fun skip(millis: Int) {
        val deadline = System.nanoTime() + millis * 1_000_000L
        while (true) {
            val left = (deadline - System.nanoTime()) / 1_000_000
            next = end
            if (left <= 0) return
            receive(left)
        }
    }

    private fun receive(millis: Long) {
        checkConnection()
        next = 0
        end = 0
        end = port.read(buffer, millis.coerceIn(1, 200).toInt())
    }

    private fun write(text: String) = write(text.encodeToByteArray())

    private fun write(bytes: ByteArray) {
        checkConnection()
        try {
            port.write(bytes, 2_000)
        } catch (_: SerialTimeoutException) {
            throw ReplTimeout("The board did not take the upload's data in time.")
        }
    }

    private companion object {
        const val REPLY_MS = 10_000
        const val LEFTOVER = "/.mcu-upload-"
        const val BANNER = "raw REPL; CTRL-B to exit\r\n"

        const val FACTS = "import os\ns = os.statvfs('/')\nprint(os.uname().machine)\nprint(os.uname().release)\nprint(s[0] * s[2])"

        /** Also clears what a cancelled or unplugged upload left, the desktop's included. */
        const val REMOVE_LEFTOVERS =
            "import os\nfor n in os.listdir('/'):\n if n.startswith('.mcu-upload-'):\n  os.remove('/' + n)"

        // esptool's ESP32-S3 get_psram_cap, read from its eFuses: 1 (8 MB) and 3 (16 MB) are octal PSRAM.
        const val OCTAL_PSRAM = "from machine import mem32 as m\n" +
            "print((((m[0x60007054] >> 3) & 3) | (((m[0x60007058] >> 19) & 1) << 2)) in (1, 3))"

        // Firmware written over other data finds a filesystem it can't mount, and MicroPython then stops in
        // inisetup.fs_corrupted. That checks the first block only: blank, it makes a new filesystem.
        const val MOUNT_OR_MAKE_FILESYSTEM = "from flashbdev import bdev\nimport vfs\ntry:\n vfs.mount(bdev, '/')\n" +
            "except OSError:\n bdev.writeblocks(0, b'\\xff' * bdev.ioctl(5, 0))\n import inisetup\n inisetup.setup()\n print('made')"

        const val SHA256 = "import hashlib, binascii\nh = hashlib.sha256()\nb = memoryview(bytearray(512))\n" +
            "with open('%s', 'rb') as f:\n while True:\n  n = f.readinto(b)\n  if not n:\n   break\n  h.update(b[:n])\n" +
            "print(binascii.hexlify(h.digest()).decode())"
    }
}
