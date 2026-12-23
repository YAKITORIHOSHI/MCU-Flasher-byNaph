package com.platformio.mcuflasher.compiler

import java.io.File
import java.io.IOException
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.security.MessageDigest

/** Encodes an Arduino partition CSV with explicit offsets byte for byte as gen_esp32part.py does. */
internal object EspPartition {
    private const val TABLE_BYTES = 0xc00
    private val dataSubtypes = mapOf("ota" to 0, "nvs" to 2, "coredump" to 3, "spiffs" to 0x82)

    fun encode(csv: File, flashBytes: Int): ByteArray {
        val table = ByteBuffer.allocate(TABLE_BYTES).order(ByteOrder.LITTLE_ENDIAN)
        var previousEnd = 0x9000
        var bootApp = false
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
                    // The application image is written to 0x10000, so an app partition must start there.
                    bootApp = bootApp || offset == 0x10000
                    when {
                        kind == "factory" -> 0
                        kind.startsWith("ota_") -> 0x10 + (kind.removePrefix("ota_").toIntOrNull()?.takeIf { it in 0..15 } ?: invalid())
                        else -> invalid()
                    }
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
        if (!bootApp) invalid()
        val digest = MessageDigest.getInstance("MD5").digest(table.array().copyOf(table.position()))
        table.putShort(0xebeb.toShort())
        table.put(ByteArray(14) { 0xff.toByte() })
        table.put(digest)
        table.array().fill(0xff.toByte(), fromIndex = table.position())
        return table.array()
    }

    private fun invalid(): Nothing = throw IOException("The Arduino ESP32 partition layout is invalid.")
}
