package com.platformio.mcuflasher.compiler

import java.io.ByteArrayOutputStream
import java.io.IOException
import java.nio.ByteBuffer
import java.nio.ByteOrder

/** The Arduino ESP8266 eboot layout uses a ROM image followed by the sketch at flash offset 4096. */
internal object Esp8266Image {
    private const val APP_OFFSET = 4096
    private const val LENGTH_OFFSET = APP_OFFSET + 16
    private const val CRC_OFFSET = LENGTH_OFFSET + 4

    fun assemble(boot: ElfFile, app: ElfFile, profile: EspBoardProfile): ByteArray {
        val image = ByteArrayOutputStream()
        writeImage(image, boot, listOf(".text", ".rodata"), profile)
        if (image.size() > APP_OFFSET - 8) throw IOException("The ESP8266 bootloader exceeds its flash slot.")
        image.write(ByteArray(APP_OFFSET - image.size()) { 0xaa.toByte() })
        writeImage(image, app, listOf(".irom0.text", ".text", ".text1", ".data", ".rodata"), profile)
        val bytes = image.toByteArray()
        if (bytes.size < CRC_OFFSET + 4) throw IOException("The ESP8266 image has no eboot CRC slot.")
        val metadata = ByteBuffer.wrap(bytes).order(ByteOrder.LITTLE_ENDIAN)
        metadata.putInt(LENGTH_OFFSET, 0)
        metadata.putInt(CRC_OFFSET, 0)
        val crc = crc32BigEndian(bytes)
        metadata.putInt(LENGTH_OFFSET, bytes.size)
        metadata.putInt(CRC_OFFSET, crc)
        return bytes
    }

    private fun writeImage(
        output: ByteArrayOutputStream, elf: ElfFile, names: List<String>, profile: EspBoardProfile,
    ) {
        if (elf.machine != EspChip.ESP8266.machine) throw IOException("Expected an ESP8266 Xtensa image.")
        val start = output.size()
        output.write(byteArrayOf(0xe9.toByte(), names.size.toByte(), profile.flashMode.toByte(),
            profile.imageSizeFrequency.toByte()))
        output.write(le32(elf.entry.toInt()))
        var checksum = 0xef
        for (name in names) {
            val section = elf.sections.singleOrNull { it.name == name && it.loaded }
                ?: throw IOException("The ESP8266 ELF has no $name section.")
            output.write(le32(section.addr.toInt()))
            output.write(le32(section.data.size))
            output.write(section.data)
            for (byte in section.data) checksum = checksum xor (byte.toInt() and 0xff)
        }
        val padding = (15 - (output.size() - start) % 16)
        output.write(ByteArray(padding))
        output.write(checksum)
    }

    private fun crc32BigEndian(bytes: ByteArray): Int {
        var crc = -1
        for (byte in bytes) {
            crc = crc xor ((byte.toInt() and 0xff) shl 24)
            repeat(8) { crc = (crc shl 1) xor if (crc < 0) 0x04c11db7 else 0 }
        }
        return crc
    }

    private fun le32(value: Int) = ByteBuffer.allocate(4).order(ByteOrder.LITTLE_ENDIAN).putInt(value).array()
}
