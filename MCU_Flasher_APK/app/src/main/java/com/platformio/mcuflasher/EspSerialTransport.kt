package com.platformio.mcuflasher

import androidx.annotation.Keep
import com.platformio.mcuflasher.compiler.BoardImage
import com.platformio.mcuflasher.compiler.SketchBoard
import com.hoho.android.usbserial.driver.SerialTimeoutException
import com.hoho.android.usbserial.driver.UsbSerialPort
import java.io.IOException

internal class BufferedSerialRead(private val receive: (ByteArray, Int) -> Int) {
    private val buffer = ByteArray(4096)
    private var next = 0
    private var end = 0

    fun readExactly(destination: ByteArray, size: Int, timeoutMs: Int): Boolean {
        if (timeoutMs <= 0) return false
        val deadline = System.nanoTime() + timeoutMs * 1_000_000L
        var copied = 0
        while (copied < size) {
            val remaining = deadline - System.nanoTime()
            if (remaining <= 0) return false
            if (next == end) {
                val wait = ((remaining + 999_999) / 1_000_000).coerceAtMost(200).toInt()
                end = receive(buffer, wait)
                next = 0
                if (end == 0) continue
                if (System.nanoTime() >= deadline) {
                    next = end
                    return false
                }
            }
            val count = minOf(end - next, size - copied)
            buffer.copyInto(destination, copied, next, next + count)
            next += count
            copied += count
        }
        return true
    }
}

/** Synchronous JNI callbacks run on the USB owner, from connection through verification. */
@Keep
internal class EspSerialTransport(
    private val port: UsbSerialPort,
    /** Espressif's own USB Serial/JTAG port, which takes its own reset sequence. */
    private val usbJtag: Boolean,
    private val checkConnection: () -> Unit,
    private val markAttempt: () -> Unit,
    private val progress: (Int, Int, Boolean) -> Unit,
) {
    private val reader = BufferedSerialRead { buffer, timeout ->
        checkConnection()
        port.read(buffer, timeout)
    }

    /** [flashBytes] is the flash size the firmware was built for: the sketch's Flavour may change the board's. */
    fun run(images: List<BoardImage>, board: SketchBoard, uploadBaud: Int, flashBytes: Int = checkNotNull(board.esp).flashBytes) {
        val data = images.map { it.bytes }.toTypedArray()
        val offsets = images.map { it.offset }.toIntArray()
        val profile = checkNotNull(board.esp)
        runNative(data, offsets, uploadBaud, profile.chip.loaderId, flashBytes)?.let { throw IOException(it) }
    }

    private external fun runNative(
        images: Array<ByteArray>, offsets: IntArray, uploadBaud: Int, chip: Int, flashBytes: Int,
    ): String?

    fun setBaudRate(baud: Int) {
        checkConnection()
        port.setParameters(baud, 8, UsbSerialPort.STOPBITS_1, UsbSerialPort.PARITY_NONE)
    }

    fun readBytes(buffer: ByteArray, size: Int, timeout: Int): Boolean {
        checkConnection()
        return reader.readExactly(buffer, size, timeout)
    }

    fun writeBytes(buffer: ByteArray, size: Int, timeout: Int) {
        checkConnection()
        try {
            port.write(buffer, size, timeout)
        } catch (error: SerialTimeoutException) {
            throw IOException("The USB write timed out after ${error.bytesTransferred} of $size bytes.", error)
        }
    }

    /** The loader calls this before each connection attempt: esptool's resets into the ROM bootloader. */
    fun enterBootloader(attempt: Int) {
        checkConnection()
        modemLines {
            if (usbJtag) {
                port.rts = false
                port.dtr = false
                Thread.sleep(100)
                port.dtr = true
                port.rts = false
                Thread.sleep(100)
                // Through DTR=RTS=1 rather than 0/0, as esptool does.
                port.rts = true
                port.dtr = false
                port.rts = true
                Thread.sleep(100)
                port.dtr = false
                port.rts = false
            } else {
                port.dtr = false
                port.rts = true // EN low: the chip is held in reset.
                Thread.sleep(100)
                port.dtr = true // IO0 low while EN rises: download mode.
                port.rts = false
                Thread.sleep(if (attempt % 2 == 0) 50L else 550L)
                port.dtr = false
            }
        }
    }

    /** Restarts the board into the new sketch, as esptool's hard reset does; false when the bridge has no modem lines. */
    fun hardReset(): Boolean = modemLines {
        port.dtr = false
        port.rts = true
        Thread.sleep(if (usbJtag) 200L else 100L)
        port.rts = false
        if (usbJtag) Thread.sleep(200)
    }

    private fun modemLines(pulse: () -> Unit): Boolean = try {
        pulse()
        true
    } catch (_: UnsupportedOperationException) {
        // A bridge without modem lines leaves BOOT and EN to the user.
        false
    }

    fun beforeWrite() {
        checkConnection()
        markAttempt()
        checkConnection()
    }

    fun imageProgress(index: Int, bytes: Int, verified: Boolean) = progress(index, bytes, verified)

    companion object {
        init {
            System.loadLibrary("mcu_flasher")
        }
    }
}
