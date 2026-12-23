package com.platformio.mcuflasher

import com.google.gson.Strictness
import com.google.gson.stream.JsonReader
import com.google.gson.stream.JsonToken
import java.io.File
import java.io.IOException
import java.io.InputStream
import java.io.StringReader
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.security.MessageDigest
import java.util.zip.ZipFile
import java.util.zip.ZipInputStream

internal data class FlashImage(val role: String, val name: String, val offset: Int, val size: Int, val sha256: String)

internal data class FirmwareManifest(
    val label: String,
    val buildId: String,
    val sourceRevision: String,
    val builder: String,
    val framework: String,
    val images: List<FlashImage>,
)

internal data class FirmwarePackage(val manifest: FirmwareManifest, val images: List<ByteArray>)

internal object FirmwareArchive {
    const val PROFILE = "pio-esp32dev-arduino-cp210x-v1"
    const val FLASH_SIZE = 4 * 1024 * 1024
    const val MAX_ARCHIVE = FLASH_SIZE + 128 * 1024
    const val MANIFEST = "manifest.json"
    private const val MAX_MANIFEST = 8192
    private const val SECTOR = 4096
    private val sha256 = Regex("[a-f0-9]{64}")
    private val sourceRevision = Regex("[a-f0-9]{32}([a-f0-9]{32})?")
    private val version = Regex("[A-Za-z0-9][A-Za-z0-9 .+_~-]{0,79}")
    private val roles = listOf("bootloader", "partitions", "boot_app0", "application")
    private val offsets = listOf(0x1000, 0x8000, 0xe000, 0x10000)
    private val capacities = listOf(0x7000, SECTOR, 0x2000, 0x140000)
    private val names = roles.map { "images/$it.bin" }
    private data class Partition(val kind: Int, val subtype: Int, val offset: Int, val size: Int, val name: String)
    private val partitions = listOf(
        Partition(1, 2, 0x9000, 0x5000, "nvs"),
        Partition(1, 0, 0xe000, 0x2000, "otadata"),
        Partition(0, 0x10, 0x10000, 0x140000, "app0"),
        Partition(0, 0x11, 0x150000, 0x140000, "app1"),
        Partition(1, 0x82, 0x290000, 0x160000, "spiffs"),
        Partition(1, 3, 0x3f0000, 0x10000, "coredump"),
    )

    fun read(file: File): FirmwarePackage {
        checkPackage(file.isFile && file.length() in 1..MAX_ARCHIVE.toLong(), "The firmware archive exceeds its size limit.")
        // Check the central directory and then every local entry. The latter catches hidden
        // entries, mismatched names, truncated data and CRC errors before bytes can reach USB.
        val [manifestBytes, directory] = ZipFile(file).use { zip ->
            val entries = zip.entries().asSequence().take(names.size + 2).toList()
            checkPackage(
                entries.map { it.name }.sorted() == (names + MANIFEST).sorted() && entries.none { it.isDirectory },
                "The archive contains duplicate, missing or unexpected entries.",
            )
            val entry = zip.getEntry(MANIFEST)
            checkPackage(entry.size in 1..MAX_MANIFEST.toLong(), "The firmware manifest exceeds its size limit.")
            zip.getInputStream(entry).use { it.readExactly(entry.size.toInt()) } to entries.associateBy { it.name }
        }
        val manifest = parseManifest(manifestBytes.decodeToString(throwOnInvalidSequence = true))
        val images = mutableMapOf<String, ByteArray>()
        val seen = mutableSetOf<String>()
        ZipInputStream(file.inputStream().buffered()).use { zip ->
            while (true) {
                val entry = zip.nextEntry ?: break
                val name = entry.name
                checkPackage(seen.add(name) && !entry.isDirectory, "The archive contains duplicate entries or directories.")
                if (name == MANIFEST) {
                    checkPackage(zip.readExactly(manifestBytes.size).contentEquals(manifestBytes), "The manifest entries disagree.")
                } else {
                    val image = manifest.images.firstOrNull { it.name == name }
                        ?: throw IOException("The archive contains an unexpected entry.")
                    val bytes = zip.readExactly(image.size)
                    val digest = MessageDigest.getInstance("SHA-256").digest(bytes).toHexString()
                    checkPackage(digest == image.sha256, "SHA-256 verification failed for ${image.role}.")
                    validateImage(image.role, bytes)
                    images[name] = bytes
                }
                zip.closeEntry()
                val indexed = directory.getValue(name)
                checkPackage(entry.size == indexed.size && entry.crc == indexed.crc && entry.method == indexed.method,
                    "The archive entries disagree with their index.")
            }
        }
        checkPackage(seen == (names + MANIFEST).toSet(), "The archive is missing image data.")
        return FirmwarePackage(manifest, manifest.images.map { images.getValue(it.name) })
    }

    private fun parseManifest(text: String): FirmwareManifest = JsonReader(StringReader(text)).use { reader ->
        reader.strictness = Strictness.STRICT
        val root = fields(
            jsonValue(reader), "format_version", "type", "profile", "target", "provenance",
            "flash_plan", "reset", "verification",
        )
        checkPackage(reader.peek() == JsonToken.END_DOCUMENT, "The archive manifest has trailing content.")
        checkPackage(root["format_version"] == 1 && root["type"] == "esp-serial" && root["profile"] == PROFILE,
            "This firmware package version or profile is unsupported.")
        val target = fields(root["target"], "platform", "board", "framework", "chip", "flash_bytes")
        checkPackage(
            target == mapOf("platform" to "espressif32", "board" to "esp32dev", "framework" to "arduino",
                "chip" to "esp32", "flash_bytes" to FLASH_SIZE),
            "This package requires a different board profile.",
        )
        checkPackage(root["reset"] == "manual-en" && root["verification"] == "image-md5",
            "The package requires an unsupported reset or verification method.")
        val plan = fields(root["flash_plan"], "strategy", "mode", "frequency_hz", "images")
        checkPackage(plan["strategy"] == "separate-images" && plan["mode"] == "dio" && plan["frequency_hz"] == 40_000_000,
            "The flash settings differ from the ESP32 Dev Module profile.")
        val entries = plan["images"] as? List<*> ?: throw IOException("The image plan is missing.")
        checkPackage(entries.size == roles.size, "The package must contain all four ESP32 images.")
        var eraseEnd = 0
        val images = entries.mapIndexed { index, entry ->
            val image = fields(entry, "role", "name", "offset", "bytes", "sha256")
            val offset = image["offset"] as? Int ?: throw IOException("The image offset is invalid.")
            val size = image["bytes"] as? Int ?: throw IOException("The image length is invalid.")
            val digest = image["sha256"] as? String ?: ""
            checkPackage(offset >= eraseEnd && offset % SECTOR == 0 && size in 4..FLASH_SIZE && size % 4 == 0,
                "Image and erase ranges must be aligned and disjoint.")
            eraseEnd = offset.checkedEraseEnd(size)
            checkPackage(
                image["role"] == roles[index] && image["name"] == names[index] &&
                    offset == offsets[index] && size <= capacities[index] && sha256.matches(digest),
                "The image plan differs from the ESP32 Dev Module profile.",
            )
            FlashImage(roles[index], names[index], offset, size, digest)
        }
        val provenance = fields(root["provenance"], "label", "build_id", "source_revision", "builder", "framework")
        val label = provenance["label"] as? String ?: ""
        val id = provenance["build_id"] as? String ?: ""
        val revision = provenance["source_revision"] as? String ?: ""
        val builder = provenance["builder"] as? String ?: ""
        val framework = provenance["framework"] as? String ?: ""
        checkPackage(
            label.codePointCount(0, label.length) in 1..80 && label.isNotBlank() &&
                label.none { it.isISOControl() || it in "/\\:\u2028\u2029" || it.category == CharCategory.FORMAT } &&
                sha256.matches(id) && sourceRevision.matches(revision) && version.matches(builder) && version.matches(framework),
            "The build provenance is invalid.",
        )
        FirmwareManifest(label, id, revision, builder, framework, images)
    }

    private fun Int.checkedEraseEnd(size: Int): Int {
        val end = toLong() + ((size + SECTOR - 1) / SECTOR) * SECTOR
        checkPackage(end <= FLASH_SIZE, "An image erase range extends past the flash capacity.")
        return end.toInt()
    }

    private fun jsonValue(reader: JsonReader, depth: Int = 0): Any {
        checkPackage(depth < 8, "The manifest nesting is too deep.")
        return when (reader.peek()) {
            JsonToken.BEGIN_OBJECT -> buildMap<String, Any> {
                reader.beginObject()
                while (reader.hasNext()) {
                    val key = reader.nextName()
                    checkPackage(key !in this, "The firmware manifest repeats a field.")
                    put(key, jsonValue(reader, depth + 1))
                }
                reader.endObject()
            }
            JsonToken.BEGIN_ARRAY -> buildList {
                reader.beginArray()
                while (reader.hasNext()) {
                    checkPackage(size < 8, "The manifest has too many entries.")
                    add(jsonValue(reader, depth + 1))
                }
                reader.endArray()
            }
            JsonToken.STRING -> reader.nextString()
            JsonToken.NUMBER -> reader.nextString().toIntOrNull()
                ?: throw IOException("The manifest contains an invalid integer.")
            else -> throw IOException("The firmware manifest has an unsupported value.")
        }
    }

    private fun fields(value: Any?, vararg names: String): Map<*, *> {
        val obj = value as? Map<*, *> ?: throw IOException("A manifest object is missing.")
        checkPackage(obj.keys == names.toSet(), "The firmware manifest has missing or unknown fields.")
        return obj
    }

    private fun validateImage(role: String, bytes: ByteArray) {
        when (role) {
            "bootloader", "application" -> {
                checkPackage(bytes.size >= 24 && bytes[0] == 0xe9.toByte() && bytes[12] == 0.toByte() && bytes[13] == 0.toByte(),
                    "The $role lacks a valid ESP32 image header.")
                if (role == "bootloader") {
                    checkPackage(bytes[2] == 2.toByte() && bytes[3] == 0x20.toByte(),
                        "The bootloader header must specify DIO, 40 MHz and 4 MiB.")
                }
            }
            "partitions" -> validatePartitions(bytes)
            "boot_app0" -> checkPackage(bytes.size == 0x2000, "The ESP32 boot selection image has the wrong length.")
        }
    }

    private fun validatePartitions(bytes: ByteArray) {
        val end = partitions.size * 32
        checkPackage(bytes.size >= end + 32, "The ESP32 partition table is incomplete.")
        val table = ByteBuffer.wrap(bytes).order(ByteOrder.LITTLE_ENDIAN)
        partitions.forEach { expected ->
            val magic = table.short.toInt() and 0xffff
            val kind = table.get().toInt() and 0xff
            val subtype = table.get().toInt() and 0xff
            val offset = table.int
            val size = table.int
            val label = ByteArray(16)
            table.get(label)
            val flags = table.int
            checkPackage(magic == 0x50aa && kind == expected.kind && subtype == expected.subtype &&
                offset == expected.offset && size == expected.size &&
                label.contentEquals(expected.name.encodeToByteArray().copyOf(16)) && flags == 0,
                "The ESP32 partition table differs from the standard layout.")
        }
        val prefix = byteArrayOf(0xeb.toByte(), 0xeb.toByte()) + ByteArray(14) { 0xff.toByte() }
        val digest = MessageDigest.getInstance("MD5").digest(bytes.copyOfRange(0, end))
        checkPackage(bytes.copyOfRange(end, end + 32).contentEquals(prefix + digest) &&
            (end + 32 until bytes.size).all { bytes[it] == 0xff.toByte() },
            "The ESP32 partition table checksum or padding is invalid.")
    }

    private fun InputStream.readExactly(size: Int): ByteArray {
        val data = ByteArray(size)
        var used = 0
        while (used < size) {
            val count = read(data, used, size - used)
            checkPackage(count > 0, "The archive contains a truncated entry.")
            used += count
        }
        checkPackage(read() == -1, "An archive entry exceeds its declared length.")
        return data
    }

    private fun checkPackage(condition: Boolean, message: String) {
        if (!condition) throw IOException(message)
    }
}
