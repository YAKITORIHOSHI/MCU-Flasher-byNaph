package com.platformio.mcuflasher.compiler

import java.io.File
import java.io.IOException
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.security.MessageDigest

/** Encodes the explicit offsets and partition kinds in the bundled Arduino minimal layout. */
internal object EspPartition {
    private const val TABLE_BYTES = 0xc00
    private val dataSubtypes = mapOf("ota" to 0, "nvs" to 2, "coredump" to 3, "spiffs" to 0x82)

    fun encode(csv: File, flashBytes: Int): ByteArray {
        val table = ByteBuffer.allocate(TABLE_BYTES).order(ByteOrder.LITTLE_ENDIAN)
        var previousEnd = 0x9000
        for (line in csv.readLines()) {
            val text = line.substringBefore('#').trim()
            if (text.isEmpty()) continue
            val values = text.split(',').map(String::trim)
            if (values.size != 6 || values[5].isNotEmpty() || table.remaining() < 64) invalid()
            val (label, type, kind, address, length) = values
            val name = label.encodeToByteArray()
            if (name.size !in 1..15) invalid()
            val offset = address.removePrefix("0x").toIntOrNull(16) ?: invalid()
            val size = length.removePrefix("0x").toIntOrNull(16) ?: invalid()
            if (size <= 0 || offset < previousEnd || offset.toLong() + size > flashBytes ||
                (offset or size) and 0xfff != 0) invalid()
            val subtype = when (type) {
                "app" -> {
                    if (kind != "ota_0" || offset != 0x10000) invalid()
                    0x10
                }
                "data" -> dataSubtypes[kind] ?: invalid()
                else -> invalid()
            }
            table.putShort(0x50aa)
            table.put(if (type == "app") 0 else 1)
            table.put(subtype.toByte())
            table.putInt(offset).putInt(size)
            table.put(name.copyOf(16))
            table.putInt(0)
            previousEnd = offset + size
        }
        if (table.position() == 0) invalid()
        val digest = MessageDigest.getInstance("MD5").digest(table.array().copyOf(table.position()))
        table.putShort(0xebeb.toShort())
        table.put(ByteArray(14) { 0xff.toByte() })
        table.put(digest)
        table.array().fill(0xff.toByte(), fromIndex = table.position())
        return table.array()
    }

    private fun invalid(): Nothing = throw IOException("The Arduino ESP32 partition layout is invalid.")
}
