package com.platformio.mcuflasher

import com.hoho.android.usbserial.driver.UsbSerialPort
import java.io.IOException

/** STK500v1 over the Arduino Uno and new-bootloader Nano serial connection. */
internal class AvrSerialTransport(
    private val port: UsbSerialPort,
    private val checkConnection: () -> Unit,
) {
    private val reader = BufferedSerialRead { buffer, timeout ->
        checkConnection()
        port.read(buffer, timeout)
    }

    fun upload(
        application: ByteArray,
        applicationLimit: Int,
        beforeWrite: () -> Unit,
        progress: (Int) -> Unit,
        verified: () -> Unit,
        uploadBaud: Int = 115200,
    ) {
        if (application.size !in 1..applicationLimit || applicationLimit % PAGE_SIZE != 0) {
            throw IOException("The application exceeds the selected AVR board's flash area.")
        }
        // Unload the reset capacitor before asserting the modem lines, as in avrdude's Arduino port.
        port.dtr = false
        port.rts = false
        Thread.sleep(250)
        checkConnection()
        port.dtr = true
        port.rts = true
        Thread.sleep(50)
        runCatching { port.purgeHwBuffers(false, true) }.onFailure {
            if (it !is UnsupportedOperationException) throw it
        }
        synchronize(uploadBaud)
        if (!command(byteArrayOf(READ_SIGNATURE), 3).contentEquals(SIGNATURE_ATMEGA328P)) {
            throw IOException("The bootloader signature differs from the selected ATmega328P board.")
        }
        command(byteArrayOf(ENTER_PROGRAMMING))
        beforeWrite()

        for (offset in application.indices step PAGE_SIZE) {
            val end = minOf(offset + PAGE_SIZE, application.size)
            val page = ByteArray(PAGE_SIZE) { 0xff.toByte() }
            application.copyInto(page, 0, offset, end)

            loadAddress(offset)
            command(byteArrayOf(PROGRAM_PAGE, 0, PAGE_SIZE.toByte(), FLASH) + page)
            loadAddress(offset)
            val readback = command(byteArrayOf(READ_PAGE, 0, PAGE_SIZE.toByte(), FLASH), PAGE_SIZE)
            if (!page.contentEquals(readback)) {
                throw IOException("AVR flash verification failed at byte %04X.".format(offset))
            }
            if (end % 1024 == 0 || end == application.size) progress(end)
        }
        verified()
        command(byteArrayOf(LEAVE_PROGRAMMING))
    }

    private fun synchronize(uploadBaud: Int) {
        val response = ByteArray(1)
        repeat(6) {
            checkConnection()
            port.write(byteArrayOf(GET_SYNC, END), SYNC_TIMEOUT_MS)
            val deadline = System.nanoTime() + SYNC_TIMEOUT_MS * 1_000_000L
            // A sketch can leave bytes on the USB bridge before reset. Look for the complete sync
            // reply in the stream so stray bytes cannot misalign every retry by one byte.
            var inSync = false
            while (true) {
                val remaining = deadline - System.nanoTime()
                if (remaining <= 0) break
                val timeout = ((remaining + 999_999) / 1_000_000).toInt()
                if (!reader.readExactly(response, response.size, timeout)) break
                if (inSync && response[0] == OK) return
                inSync = response[0] == IN_SYNC
            }
        }
        throw IOException("The AVR bootloader did not respond at $uploadBaud baud. Check the board and bootloader selection.")
    }

    private fun loadAddress(byteOffset: Int) {
        val word = byteOffset / 2
        command(byteArrayOf(LOAD_ADDRESS, word.toByte(), (word shr 8).toByte()))
    }

    private fun command(payload: ByteArray, count: Int = 0): ByteArray {
        checkConnection()
        port.write(payload + END, 1_000)
        val result = ByteArray(count + 2)
        if (!reader.readExactly(result, result.size, 1_000)) throw IOException("The AVR bootloader response timed out.")
        if (result.first() != IN_SYNC || result.last() != OK) throw IOException("The AVR bootloader rejected the command.")
        return result.copyOfRange(1, result.lastIndex)
    }

    private companion object {
        const val SYNC_TIMEOUT_MS = 250
        const val PAGE_SIZE = 128
        const val GET_SYNC: Byte = 0x30
        const val ENTER_PROGRAMMING: Byte = 0x50
        const val LEAVE_PROGRAMMING: Byte = 0x51
        const val LOAD_ADDRESS: Byte = 0x55
        const val PROGRAM_PAGE: Byte = 0x64
        const val READ_PAGE: Byte = 0x74
        const val READ_SIGNATURE: Byte = 0x75
        const val FLASH: Byte = 0x46
        const val END: Byte = 0x20
        const val IN_SYNC: Byte = 0x14
        const val OK: Byte = 0x10
        val SIGNATURE_ATMEGA328P = byteArrayOf(0x1e, 0x95.toByte(), 0x0f)
    }
}
