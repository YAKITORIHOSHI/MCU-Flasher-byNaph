package com.platformio.mcuflasher.compiler

import java.io.File
import java.io.IOException
import java.security.MessageDigest
import java.util.zip.ZipFile
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock

/**
 * MicroPython [VERSION]'s generic firmware for every ESP board: the files the desktop app writes too, each pinned by its
 * size and SHA-256 and kept in [folder]. A board that runs other firmware gets it before a MicroPython sketch's files.
 */
internal class MicroPythonFirmware(private val folder: File) {
    private val downloading = Mutex()

    private fun file(remote: Remote) = File(folder, remote.url.substringAfterLast('/'))
    private fun present(remote: Remote) = file(remote).length() == remote.size
    private fun allPresent() = BUILDS.values.all(::present)

    /** Every board's firmware as one package of Bootstrap, so a board's first MicroPython upload needs no internet. */
    fun bootstrapPackage() =
        BoardPackage(TITLE, BUILDS.values.filterNot(::present).sumOf { it.size }, 0, ::allPresent, ::check) { report ->
            BUILDS.keys.forEachIndexed { index, name ->
                fetch(name) { done, total ->
                    val share = (index + done.toFloat() / total.coerceAtLeast(1)) / BUILDS.size
                    report("Downloading $TITLE… ${(share * 100).toInt()}%", share)
                }
            }
        }

    private suspend fun check(progress: (Float) -> Unit): IntegrityReport {
        BUILDS.values.forEachIndexed { index, remote ->
            currentCoroutineContext().ensureActive()
            progress(index.toFloat() / BUILDS.size)
            if (present(remote) && !intact(remote)) {
                file(remote).delete()
                return IntegrityReport.Damaged("${file(remote).name} has different contents", 1)
            }
        }
        return if (allPresent()) IntegrityReport.Intact(BUILDS.size) else IntegrityReport.Missing
    }

    /** Downloads [board]'s firmware unless it is here; [octal] is the ESP32-S3 build for octal PSRAM. */
    suspend fun fetch(board: SketchBoard, octal: Boolean, progress: (Long, Long) -> Unit) = fetch(nameOf(board, octal), progress)

    private suspend fun fetch(name: String, progress: (Long, Long) -> Unit) = downloading.withLock {
        val remote = BUILDS.getValue(name)
        if (!present(remote)) Archives.download(remote, file(remote), progress)
    }

    /** [board]'s images in address order, checked against their published digest just before a write. */
    fun images(board: SketchBoard, octal: Boolean): List<BoardImage> {
        val remote = BUILDS.getValue(nameOf(board, octal))
        val file = file(remote)
        if (!intact(remote)) {
            file.delete()
            throw IOException("MicroPython's firmware for ${board.title} is not on this phone yet. Connect to the internet, then upload again.")
        }
        val profile = checkNotNull(board.esp)
        if (board.isEsp8266) {
            // The published header names no flash size that fits; esptool patches it too, and the filesystem goes by it.
            val image = file.readBytes()
            image[3] = (profile.imageSizeFrequency and 0xF0 or (image[3].toInt() and 0x0F)).toByte()
            return listOf(BoardImage(0, image))
        }
        val names = listOf("bootloader/bootloader.bin", "partition_table/partition-table.bin", "micropython.bin")
        return ZipFile(file).use { zip ->
            names.zip(listOf(profile.bootAddress, 0x8000, 0x10000)) { name, offset ->
                BoardImage(offset, zip.getInputStream(zip.getEntry(name)).use { it.readBytes() })
            }
        }
    }

    private fun intact(remote: Remote): Boolean = present(remote) &&
        MessageDigest.getInstance("SHA-256").digest(file(remote).readBytes()).joinToString("") { "%02x".format(it) } == remote.sha256

    companion object {
        const val VERSION = "1.29.0"
        private const val TITLE = "MicroPython $VERSION firmware"
        private const val RELEASE =
            "https://github.com/YAKITORIHOSHI/MCU-Flasher-byNaph/releases/download/micropython-v$VERSION-firmware/micropython-$VERSION-"

        /** The flash [images] are built for: the board must have at least that much. An ESP32's header names it. */
        fun flashBytes(board: SketchBoard, images: List<BoardImage>) =
            if (board.isEsp8266) checkNotNull(board.esp).flashBytes else 1 shl (20 + (images.last().bytes[3].toInt() and 0xFF ushr 4))

        private fun nameOf(board: SketchBoard, octal: Boolean): String {
            val chip = checkNotNull(board.esp).chip
            if (chip == EspChip.ESP8266) return "ESP8266_GENERIC"
            val model = chip.name.removePrefix("ESP32")
            return "ESP32_GENERIC" + (if (model.isEmpty()) "" else "_$model") + if (octal && chip == EspChip.ESP32S3) "-SPIRAM_OCT" else ""
        }

        // The desktop's own table (_FIRMWARE_ASSETS in src/modules/micropython_tools.py): change both together.
        private val BUILDS: Map<String, Remote> = listOf(
            Triple("ESP32_GENERIC", 2_414_775L, "0227574d2cadbab61d81f842e6c4569132ba339b42634cef1aa3318551da7568"),
            Triple("ESP32_GENERIC_S2", 2_071_906L, "c743d8eedce96ecccfcebaa2b79a972bce698fd76e49c1ab3b69f39d0aa12270"),
            Triple("ESP32_GENERIC_S3", 2_409_746L, "25f47417b8b2b45bbd0fdc25c7d886c612c102d51109a3f662df4705b591cff8"),
            Triple("ESP32_GENERIC_S3-SPIRAM_OCT", 2_413_753L, "2ef847deaa530025581dc636fa95b7d83ac978cb7a694f559e7c5bfa56cae1e1"),
            Triple("ESP32_GENERIC_C2", 1_989_191L, "7f8d9d8f6029a0d089e742eb4258449be7a0c0c41ab3e8bd903f9d69430b4292"),
            Triple("ESP32_GENERIC_C3", 2_150_232L, "765529a21e4f8a53e6461b1c3befbebf3ef167b95291d400992a30d973a1aba0"),
            Triple("ESP32_GENERIC_C5", 2_440_096L, "146940abbfbf2f5862d9358dcfd994a8dd6fdc35da0119543c74c119b53a49bb"),
            Triple("ESP32_GENERIC_C6", 2_431_835L, "5b404d8b128caea46920359baf999033df294ead9ea67b9585441e5b8552ea2e"),
            Triple("ESP32_GENERIC_H2", 1_891_942L, "ce5df207243b8451a2f5ad7a6b9b80d7eef9d1f58add1bb4abb5a674bfdc867e"),
            Triple("ESP32_GENERIC_P4", 1_936_671L, "8980e5d4d22dbe587ded922c544318ee794d8bc1d39c7a4dda6ec56452fe220b"),
        ).associate { (name, size, sha256) -> name to Remote("$RELEASE$name.zip", sha256, size) } + (
            "ESP8266_GENERIC" to Remote("https://micropython.org/resources/firmware/ESP8266_GENERIC-20260824-v$VERSION.bin",
                "94bfdf94a6c48ac5dfe79203577baad61a58c2525cc39a010b934a6666d4c551", 643_424)
            )
    }
}
