package com.platformio.mcuflasher.compiler

import java.io.ByteArrayOutputStream
import java.io.IOException
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.security.MessageDigest

/** An allocated ELF section: data for PROGBITS-like sections, size only for NOBITS (.bss). */
internal class ElfSection(val name: String, val addr: Long, var data: ByteArray, val size: Long, val loaded: Boolean)

internal class ElfFile(private val bytes: ByteArray) {
    val entry: Long
    val sections: List<ElfSection>

    init {
        val b = ByteBuffer.wrap(bytes).order(ByteOrder.LITTLE_ENDIAN)
        if (bytes.size < 0x34 || bytes[0] != 0x7f.toByte() || String(bytes, 1, 3) != "ELF") throw IOException("Not an ELF file.")
        val machine = b.getShort(18).toInt() and 0xffff
        if (machine != 0x5e) throw IOException("Not an Xtensa ELF file.")
        entry = b.getInt(24).toUInt().toLong()
        val shoff = b.getInt(32)
        val shentsize = b.getShort(46).toInt() and 0xffff
        val shnum = b.getShort(48).toInt() and 0xffff
        val shstrndx = b.getShort(50).toInt() and 0xffff
        if (shentsize != 0x28 || shnum == 0) throw IOException("Unexpected ELF section headers.")
        fun header(i: Int) = IntArray(9) { b.getInt(shoff + i * 0x28 + it * 4) }
        val strtab = header(shstrndx)
        fun name(offset: Int): String {
            var end = strtab[4] + offset
            while (bytes[end] != 0.toByte()) end++
            return String(bytes, strtab[4] + offset, end - strtab[4] - offset)
        }
        sections = (0 until shnum).mapNotNull { i ->
            val h = header(i)
            val type = h[1]
            val addr = h[3].toUInt().toLong()
            val size = h[5].toUInt().toLong()
            when {
                addr == 0L || size == 0L -> null
                type in PROGBITS_TYPES -> ElfSection(name(h[0]), addr, bytes.copyOfRange(h[4], h[4] + size.toInt()), size, true)
                type == 8 -> ElfSection(name(h[0]), addr, ByteArray(0), size, false)
                else -> null
            }
        }
    }

    fun sha256(): ByteArray = MessageDigest.getInstance("SHA-256").digest(bytes)

    private companion object {
        val PROGBITS_TYPES = setOf(0x01, 0x0e, 0x0f, 0x10)
    }
}

/**
 * esptool 5.3.1 `elf2image --chip esp32` (sections, not segments), ported byte for byte:
 * merge adjacent sections, place flash-mapped segments at their 64 KiB MMU offsets padded with
 * RAM data, XOR checksum, optional ELF SHA-256 at 0xb0 and the appended image SHA-256.
 */
internal object EspImage {
    const val FLASH_MODE_DIO = 2
    const val FLASH_4MB_80M = 0x20 or 0x0f
    private const val IROM_ALIGN = 0x10000
    private const val SEG_HEADER = 8

    private class Segment(var addr: Long, var data: ByteArray, val name: String)

    private val memoryMap = listOf(
        Triple(0x00000000L, 0x00010000L, "PADDING"), Triple(0x3F400000L, 0x3F800000L, "DROM"),
        Triple(0x3F800000L, 0x3FC00000L, "EXTRAM_DATA"), Triple(0x3FF80000L, 0x3FF82000L, "RTC_DRAM"),
        Triple(0x3FF90000L, 0x40000000L, "BYTE_ACCESSIBLE"), Triple(0x3FFAE000L, 0x40000000L, "DRAM"),
        Triple(0x3FFE0000L, 0x3FFFFFFCL, "DIRAM_DRAM"), Triple(0x40000000L, 0x40070000L, "IROM"),
        Triple(0x40070000L, 0x40078000L, "CACHE_PRO"), Triple(0x40078000L, 0x40080000L, "CACHE_APP"),
        Triple(0x40080000L, 0x400A0000L, "IRAM"), Triple(0x400A0000L, 0x400BFFFCL, "DIRAM_IRAM"),
        Triple(0x400C0000L, 0x400C2000L, "RTC_IRAM"), Triple(0x400D0000L, 0x40400000L, "IROM"),
        Triple(0x50000000L, 0x50002000L, "RTC_DATA"),
    )

    private fun memoryTypes(addr: Long) = memoryMap.filter { addr >= it.first && addr < it.second }.map { it.third }

    private fun isFlash(addr: Long) = addr in 0x400D0000L until 0x40400000L || addr in 0x3F400000L until 0x3F800000L

    private fun pad4(data: ByteArray) = if (data.size % 4 == 0) data else data.copyOf(data.size + 4 - data.size % 4)

    fun fromElf(elf: ElfFile, flashMode: Int, flashSizeFreq: Int, elfSha256Offset: Int? = null): ByteArray {
        var segments = elf.sections.filter { it.loaded }.map { Segment(it.addr, pad4(it.data), it.name) }
        segments = merge(segments)
        if (segments.size > 16) throw IOException("Invalid segment count ${segments.size} (max 16).")
        val elfSha = if (elfSha256Offset != null) elf.sha256() else null
        val out = ByteArrayOutputStream()
        out.write(byteArrayOf(0xE9.toByte(), segments.size.toByte(), flashMode.toByte(), flashSizeFreq.toByte()))
        out.write(le32(elf.entry))
        // Extended header: WP pin disabled, drive strengths 0, chip id 0, min rev 0/0, max rev 65535, digest appended.
        out.write(byteArrayOf(0xEE.toByte(), 0, 0, 0, 0, 0, 0, 0, 0, 0xFF.toByte(), 0xFF.toByte(), 0, 0, 0, 0, 1))
        var checksum = 0xEF
        var total = 0
        val sorted = segments.sortedBy { it.addr }
        val flash = sorted.filter { isFlash(it.addr) }.toMutableList()
        val ram = sorted.filterNot { isFlash(it.addr) }.toMutableList()
        flash.indexOfFirst { it.name == ".flash.appdesc" }.takeIf { it > 0 }?.let { flash.add(0, flash.removeAt(it)) }
        ram.indexOfFirst { it.name == ".dram0.bootdesc" }.takeIf { it > 0 }?.let { ram.add(0, ram.removeAt(it)) }
        for (i in 1 until flash.size) {
            if (flash[i].addr / IROM_ALIGN == flash[i - 1].addr / IROM_ALIGN) {
                throw IOException("Segments at 0x%08x and 0x%08x share a 64 KB flash page.".format(flash[i].addr, flash[i - 1].addr))
            }
        }

        fun save(segment: Segment) {
            var data = segment.data
            val pos = out.size()
            if (elfSha != null && elfSha256Offset!! >= pos && elfSha256Offset < pos + data.size) {
                val patch = elfSha256Offset - pos
                if (patch < SEG_HEADER || patch + 32 > data.size) throw IOException("Cannot place the ELF SHA-256 on a segment boundary.")
                val at = patch - SEG_HEADER
                if ((at until at + 32).any { data[it] != 0.toByte() }) throw IOException("The ELF SHA-256 slot is not empty.")
                data = data.copyOf().also { elfSha.copyInto(it, at) }
            }
            if (data.size and 3 != 0) throw IOException("Invalid segment length ${data.size}.")
            out.write(le32(segment.addr))
            out.write(le32(data.size.toLong()))
            out.write(data)
            for (byte in data) checksum = checksum xor (byte.toInt() and 0xff)
            total++
        }

        while (flash.isNotEmpty()) {
            val segment = flash.first()
            val alignPast = (segment.addr % IROM_ALIGN).toInt() - SEG_HEADER
            var pad = (IROM_ALIGN - out.size() % IROM_ALIGN) + alignPast
            if (pad == 0 || pad == IROM_ALIGN) pad = 0 else {
                pad -= SEG_HEADER
                if (pad < 0) pad += IROM_ALIGN
            }
            if (pad > 0) {
                if (ram.isNotEmpty() && pad > SEG_HEADER) {
                    val head = ram[0]
                    val take = minOf(pad, head.data.size)
                    save(Segment(head.addr, head.data.copyOf(take), head.name))
                    head.data = head.data.copyOfRange(take, head.data.size)
                    head.addr += take
                    if (head.data.isEmpty()) ram.removeAt(0)
                } else save(Segment(0, ByteArray(pad), segment.name))
            } else {
                // ESP-IDF's 2nd stage bootloader skipped the last MMU page when a segment ended < 0x24 bytes past it.
                val remainder = (out.size() + segment.data.size + SEG_HEADER) % IROM_ALIGN
                if (remainder < 0x24) segment.data += ByteArray(0x24 - remainder)
                save(segment)
                flash.removeAt(0)
            }
        }
        ram.forEach(::save)
        while (out.size() % 16 != 15) out.write(0)
        out.write(checksum)
        val image = out.toByteArray()
        image[1] = total.toByte()
        return image + MessageDigest.getInstance("SHA-256").digest(image)
    }

    private fun merge(segments: List<Segment>): List<Segment> {
        if (segments.isEmpty()) return segments
        val result = ArrayDeque<Segment>()
        for (i in segments.size - 1 downTo 1) {
            val elem = segments[i - 1]
            val next = segments[i]
            if (memoryTypes(elem.addr) == memoryTypes(next.addr) && next.addr == elem.addr + elem.data.size) {
                elem.data += next.data
            } else result.addFirst(next)
        }
        result.addFirst(segments[0])
        return result
    }

    private fun le32(value: Long) = ByteArray(4) { (value shr (8 * it)).toByte() }
}
