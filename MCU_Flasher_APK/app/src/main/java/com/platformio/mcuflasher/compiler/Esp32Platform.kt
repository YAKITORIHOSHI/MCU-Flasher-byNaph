package com.platformio.mcuflasher.compiler

import android.content.Context
import java.io.File
import java.io.IOException

/** The official Arduino-ESP32 core and its prebuilt ESP-IDF libraries for the classic ESP32. */
internal class Esp32Platform(context: Context) {
    private val base = File(context.filesDir, "arduino-esp32")
    val root = File(base, VERSION)
    val core = File(root, "core")
    val sdk = File(root, "esp32-libs")
    private val marker = File(root, ".installed")
    private val downloads = File(context.cacheDir, "downloads")

    val installed get() = marker.isFile

    /** Downloads (or takes [local] copies of) both archives, verifies them and unpacks what the ESP32 Dev Module needs. */
    suspend fun install(progress: (String, Float?) -> Unit, local: ((Remote) -> File?)? = null) {
        base.deleteRecursively()
        val archives = listOf(CORE to "Arduino-ESP32 core", LIBS to "ESP32 libraries")
        val files = archives.map { (remote, label) ->
            local?.invoke(remote) ?: File(downloads, remote.url.substringAfterLast('/')).also { file ->
                Archives.download(remote, file) { done, total ->
                    progress("Downloading $label… ${done shr 20} of ${total shr 20} MB", done.toFloat() / total)
                }
            }
        }
        try {
            progress("Unpacking the Arduino-ESP32 core…", null)
            files[0].inputStream().use { input ->
                Archives.unzip(input, core, "esp32-core-$VERSION/", ::keep)
            }
            progress("Unpacking the ESP32 libraries…", null)
            files[1].inputStream().use { Archives.unzip(it, sdk, "esp32-libs/") }
            if (!File(core, "platform.txt").isFile || !File(sdk, "flags/ld_libs").isFile) throw IOException("The board package is incomplete.")
            marker.writeText(VERSION)
        } catch (failure: Exception) {
            base.deleteRecursively()
            throw failure
        } finally {
            if (local == null) files.forEach(File::delete)
        }
    }

    fun uninstall() {
        base.deleteRecursively()
    }

    private fun keep(path: String) = path.startsWith("cores/") || path.startsWith("libraries/") ||
        path.startsWith("variants/$VARIANT/") || path.startsWith("tools/partitions/") ||
        path in setOf("platform.txt", "boards.txt", "package.json")

    companion object {
        const val VERSION = "4.0.0"
        const val VARIANT = "esp32"
        val CORE = Remote("https://github.com/espressif/arduino-esp32/releases/download/4.0.0/esp32-core-4.0.0.zip",
            "94529fbcec06457dc84f04ce7e5b374e8a82b51b2bdb23ca9a2a719874350d25", 62_781_672)
        val LIBS = Remote("https://github.com/espressif/arduino-esp32/releases/download/4.0.0/esp32-libs-4.0.0.zip",
            "2dd193923a6483a00116edfc7026a0789225e345785d4bd7a9871c5e14f8d927", 47_126_914)
        const val DOWNLOAD_MB = (62_781_672 + 47_126_914) shr 20
    }
}
