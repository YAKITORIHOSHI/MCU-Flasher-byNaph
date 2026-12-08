package com.platformio.mcuflasher.compiler

import java.io.IOException
import java.security.MessageDigest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

class EspPartitionTest {
    @get:Rule val temporary = TemporaryFolder()

    private fun encode(csv: String, flashBytes: Int = 4 * 1024 * 1024) =
        EspPartition.encode(temporary.newFile().apply { writeText(csv) }, flashBytes)

    private fun sha256(bytes: ByteArray) = MessageDigest.getInstance("SHA-256").digest(bytes).joinToString("") { "%02x".format(it) }

    // Arduino-ESP32 4.0.0's tools/partitions CSVs; the digests are gen_esp32part.py's output for them.
    @Test
    fun arduinoLayoutsMatchGenEsp32part() {
        val default = """
            # Name,   Type, SubType, Offset,  Size, Flags
            nvs,      data, nvs,     0x9000,  0x5000,
            otadata,  data, ota,     0xe000,  0x2000,
            app0,     app,  ota_0,   0x10000, 0x140000,
            app1,     app,  ota_1,   0x150000,0x140000,
            spiffs,   data, spiffs,  0x290000,0x160000,
            coredump, data, coredump,0x3F0000,0x10000,
        """.trimIndent()
        assertEquals("148b959cbff1c38aa8e1d5c0ba9d612c54997b945e56a63f41223eef650653a1", sha256(encode(default)))
        val minimal = """
            # Name,   Type, SubType, Offset,   Size, Flags
            nvs,      data, nvs,     0x9000,   0x5000,
            otadata,  data, ota,     0xe000,   0x2000,
            app0,     app,  ota_0,   0x10000,  0x140000,
            spiffs,   data, spiffs,  0x150000, 0xA0000,
            coredump, data, coredump,0x1F0000, 0x10000,
        """.trimIndent()
        assertEquals("8d35292f1e8dee9cad6759cdac4322df05c918570292923a25e223e89935ffb1", sha256(encode(minimal, 2 * 1024 * 1024)))
    }

    @Test
    fun aLayoutWithoutTheApplicationAtItsOffsetIsRefused() {
        assertThrows(IOException::class.java) {
            encode("nvs, data, nvs, 0x9000, 0x5000,\napp0, app, ota_0, 0x20000, 0x140000,\n")
        }
        assertThrows(IOException::class.java) { encode("app0, app, ota_16, 0x10000, 0x140000,\n") }
        assertThrows(IOException::class.java) { encode("app0, app, ota_0, 0x10000, 0x400000,\n") }
    }
}
