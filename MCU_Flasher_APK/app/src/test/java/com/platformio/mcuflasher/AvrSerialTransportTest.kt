package com.platformio.mcuflasher

import com.hoho.android.usbserial.driver.UsbSerialPort
import java.io.IOException
import java.lang.reflect.Proxy
import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

class AvrSerialTransportTest {
    @Test
    fun syncSkipsStrayBytesBeforeCheckingTheChipSignature() {
        val replies = ArrayDeque<Byte>()
        var syncRequests = 0
        val port = Proxy.newProxyInstance(
            UsbSerialPort::class.java.classLoader,
            arrayOf(UsbSerialPort::class.java),
        ) { _, method, arguments ->
            when (method.name) {
                "setDTR", "setRTS", "purgeHwBuffers" -> null
                "read" -> {
                    val buffer = arguments[0] as ByteArray
                    if (replies.isEmpty()) 0 else {
                        buffer[0] = replies.removeFirst()
                        1
                    }
                }
                "write" -> {
                    val bytes = arguments[0] as ByteArray
                    when (bytes[0].toInt()) {
                        0x30 -> {
                            if (syncRequests++ == 0) replies.addLast(0x55)
                            replies.addAll(listOf(0x14, 0x10))
                        }
                        0x75 -> replies.addAll(listOf(0x14, 0x1e, 0x95.toByte(), 0x14, 0x10))
                        else -> error("Unexpected bootloader command")
                    }
                    null
                }
                else -> error("Unexpected USB operation: ${method.name}")
            }
        } as UsbSerialPort

        val rejected = assertThrows(IOException::class.java) {
            AvrSerialTransport(port) {}.upload(byteArrayOf(1), 32256,
                beforeWrite = { error("A mismatched signature must prevent writing") },
                progress = {}, verified = {},
            )
        }
        assertEquals(1, syncRequests)
        assertTrue(rejected.message.orEmpty().contains("bootloader signature"))
    }
}
