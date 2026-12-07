package com.platformio.mcuflasher

import androidx.annotation.Keep
import com.platformio.mcuflasher.compiler.BoardImage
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
    private val checkConnection: () -> Unit,
    private val markAttempt: () -> Unit,
    private val progress: (Int, Int, Boolean) -> Unit,
) {
    private val reader = BufferedSerialRead { buffer, timeout ->
        checkConnection()
        port.read(buffer, timeout)
    }

    fun run(images: List<BoardImage>, uploadBaud: Int) {
        val data = images.map { it.bytes }.toTypedArray()
        val offsets = images.map { it.offset }.toIntArray()
        runNative(data, offsets, uploadBaud)?.let { throw IOException(it) }
    }

    private external fun runNative(images: Array<ByteArray>, offsets: IntArray, uploadBaud: Int): String?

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
