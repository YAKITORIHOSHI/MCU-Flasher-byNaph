package com.platformio.mcuflasher

import java.io.File
import java.io.IOException
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.security.MessageDigest
import java.util.zip.ZipEntry
import java.util.zip.ZipOutputStream
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

class FirmwareArchiveTest {
    @get:Rule val temporary = TemporaryFolder()

    private val images = linkedMapOf(
        "bootloader" to ByteArray(32).apply { this[0] = 0xe9.toByte(); this[2] = 2; this[3] = 0x20 },
        "partitions" to partitionTable(),
        "boot_app0" to ByteArray(8192),
        "application" to ByteArray(32).apply { this[0] = 0xe9.toByte() },
    )

    @Test fun importsFourSeparateExactImages() {
        val read = FirmwareArchive.read(zip())
        assertEquals("USB bench", read.manifest.label)
        assertEquals(listOf(0x1000, 0x8000, 0xe000, 0x10000), read.manifest.images.map { it.offset })
        images.values.zip(read.images).forEach { (expected, actual) -> assertArrayEquals(expected, actual) }
    }

    @Test fun rejectsWrongSchemaTargetAndProfile() {
        for (value in listOf(
            manifest().replace("\"format_version\":1", "\"format_version\":2"),
            manifest().replace("\"format_version\":1", "\"format_version\":1,\"format_version\":2"),
            manifest().replace("\"flash_bytes\":4194304", "\"flash_bytes\":8388608"),
            manifest().replace("esp32dev-arduino-cp210x-v1", "esp32dev-arduino-cp210x-v2"),
            manifest().replace("\"framework\":\"arduino\"", "\"framework\":\"espidf\""),
            manifest().replace("\"verification\":\"image-md5\"", "\"verification\":\"skip\""),
            manifest() + "{}",
        )) {
            assertThrows(IOException::class.java) { FirmwareArchive.read(zip(value)) }
        }
    }

    @Test fun rejectsChangedImageLengthDigestAndHeader() {
        val name = "images/application.bin"
        val data = images.getValue("application")
        val changed = data.copyOf().apply { this[20] = 42 }
        assertThrows(IOException::class.java) { FirmwareArchive.read(zip(payload = payload() + (name to changed))) }
        assertThrows(IOException::class.java) { FirmwareArchive.read(zip(payload = payload() + (name to data.copyOf(36)))) }
        assertThrows(IOException::class.java) { FirmwareArchive.read(zip(payload = payload() + (name to data.copyOf(28)))) }
        val invalidBoot = images.getValue("bootloader").copyOf().apply { this[3] = 0x30 }
        assertThrows(IOException::class.java) {
            FirmwareArchive.read(zip(manifest(images + ("bootloader" to invalidBoot)),
                payload() + ("images/bootloader.bin" to invalidBoot)))
        }
        val invalidPartition = images.getValue("partitions").copyOf().apply { this[9] = 0 }
        assertThrows(IOException::class.java) {
            FirmwareArchive.read(zip(manifest(images + ("partitions" to invalidPartition)),
                payload() + ("images/partitions.bin" to invalidPartition)))
        }
    }

    @Test fun rejectsUnsafeExtraDuplicateAndMissingEntries() {
        for (name in listOf("../firmware.bin", "/images/application.bin", "images\\application.bin", "readme.txt")) {
            assertThrows(IOException::class.java) { FirmwareArchive.read(zip(payload = payload() + (name to byteArrayOf(1)))) }
        }
        assertThrows(IOException::class.java) { FirmwareArchive.read(zip(payload = payload() - "images/application.bin")) }
        val duplicate = zip(payload = payload() + ("xanifest.json" to byteArrayOf(1)))
        val bytes = duplicate.readBytes()
        val needle = "xanifest.json".encodeToByteArray()
        var found = 0
        for (index in 0..bytes.size - needle.size) {
            if (needle.indices.all { bytes[index + it] == needle[it] }) {
                bytes[index] = 'm'.code.toByte()
                found++
            }
        }
        assertEquals(2, found)
        duplicate.writeBytes(bytes)
        assertThrows(IOException::class.java) { FirmwareArchive.read(duplicate) }
    }

    @Test fun rejectsOverlappingEraseRangesAndMisalignment() {
        assertThrows(IOException::class.java) {
            FirmwareArchive.read(zip(manifest().replace("\"offset\":65536", "\"offset\":61440")))
        }
        assertThrows(IOException::class.java) {
            FirmwareArchive.read(zip(manifest().replace("\"offset\":65536", "\"offset\":57344")))
        }
        assertThrows(IOException::class.java) {
            FirmwareArchive.read(zip(manifest().replace("\"bytes\":32", "\"bytes\":31")))
        }
    }

    @Test fun rejectsCompressedOversizedDataAndTruncatedZip() {
        val name = "images/application.bin"
        assertThrows(IOException::class.java) {
            FirmwareArchive.read(zip(payload = payload() + (name to ByteArray(FirmwareArchive.MAX_ARCHIVE))))
        }
        val truncated = zip()
        val bytes = truncated.readBytes()
        truncated.writeBytes(bytes.copyOf(bytes.size - 30))
        assertThrows(IOException::class.java) { FirmwareArchive.read(truncated) }
    }

    @Test fun acceptsDesktopBenchPackageWhenSupplied() {
        val path = System.getenv("MCU_FLASHER_VERIFY_ANDROID_PACKAGE")
        assumeTrue(path != null)
        val read = FirmwareArchive.read(File(checkNotNull(path)))
        assertEquals("USB bench", read.manifest.label)
        assertEquals(4, read.images.size)
        val marker = Regex("MCU_FLASHER_ANDROID_ESP32DEV_BENCH_[a-f0-9]{32}")
        assertTrue(marker.containsMatchIn(read.images.last().decodeToString()))
    }

    private fun payload() = images.mapKeys { "images/${it.key}.bin" }

    private fun manifest(data: Map<String, ByteArray> = images): String {
        val addresses = listOf(4096, 32768, 57344, 65536)
        val entries = data.entries.mapIndexed { index, (role, bytes) ->
            val sha = MessageDigest.getInstance("SHA-256").digest(bytes).toHexString()
            """{"role":"$role","name":"images/$role.bin","offset":${addresses[index]},"bytes":${bytes.size},"sha256":"$sha"}"""
        }
        return """{"format_version":1,"type":"esp-serial","profile":"pio-esp32dev-arduino-cp210x-v1",
            "target":{"platform":"espressif32","board":"esp32dev","framework":"arduino","chip":"esp32","flash_bytes":4194304},
            "provenance":{"label":"USB bench","build_id":"${"a".repeat(64)}","source_revision":"${"b".repeat(64)}",
            "builder":"PlatformIO 6.2.0","framework":"3.3.10"},
            "flash_plan":{"strategy":"separate-images","mode":"dio","frequency_hz":40000000,"images":[${entries.joinToString(",")}]},
            "reset":"manual-en","verification":"image-md5"}"""
    }

    private fun zip(manifest: String = manifest(), payload: Map<String, ByteArray> = payload()): File {
        val file = temporary.newFile()
        ZipOutputStream(file.outputStream()).use { zip ->
            for ((name, data) in mapOf("manifest.json" to manifest.encodeToByteArray()) + payload) {
                zip.putNextEntry(ZipEntry(name))
                zip.write(data)
                zip.closeEntry()
            }
        }
        return file
    }

    private fun partitionTable(): ByteArray {
        val buffer = ByteBuffer.allocate(3072).order(ByteOrder.LITTLE_ENDIAN)
        fun entry(type: Int, subtype: Int, offset: Int, size: Int, name: String) {
            buffer.putShort(0x50aa.toShort()).put(type.toByte()).put(subtype.toByte())
                .putInt(offset).putInt(size).put(name.encodeToByteArray().copyOf(16)).putInt(0)
        }
        entry(1, 2, 0x9000, 0x5000, "nvs")
        entry(1, 0, 0xe000, 0x2000, "otadata")
        entry(0, 0x10, 0x10000, 0x140000, "app0")
        entry(0, 0x11, 0x150000, 0x140000, "app1")
        entry(1, 0x82, 0x290000, 0x160000, "spiffs")
        entry(1, 3, 0x3f0000, 0x10000, "coredump")
        val digest = MessageDigest.getInstance("MD5").digest(buffer.array().copyOf(buffer.position()))
        buffer.putShort(0xebeb.toShort()).put(ByteArray(14) { 0xff.toByte() }).put(digest)
        while (buffer.hasRemaining()) buffer.put(0xff.toByte())
        return buffer.array()
    }
}
