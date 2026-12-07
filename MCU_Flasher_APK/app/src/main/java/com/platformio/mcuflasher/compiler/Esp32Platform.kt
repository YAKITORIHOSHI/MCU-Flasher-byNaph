package com.platformio.mcuflasher.compiler

import android.content.Context
import java.io.File
import java.io.IOException
import java.util.UUID
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive

internal data class EspPlatform(val core: File, val sdk: File?)

/** Pinned releases install the Arduino core and each chip's SDK independently. */
internal class Esp32Platform(private val context: Context) {
    private val esp32Root = File(context.filesDir, "arduino-esp32/$VERSION")
    private val esp8266Root = File(context.filesDir, "arduino-esp8266/$ESP8266_VERSION")
    private val downloads = File(context.cacheDir, "downloads")

    suspend fun prepare(board: SketchBoard, status: (String) -> Unit): EspPlatform {
        if (board.isEsp8266) {
            val core = File(esp8266Root, "core")
            install(core, ESP8266_CORE, "Arduino ESP8266 $ESP8266_VERSION", "esp8266-$ESP8266_VERSION/", status)
            return EspPlatform(core, null)
        }
        val profile = checkNotNull(board.esp)
        val chip = profile.chip.mcu
        val core = File(esp32Root, "core-all")
        val sdk = File(esp32Root, "$chip-libs")
        if (profile.chip == EspChip.ESP32C2) {
            installC2(sdk, status)
        } else {
            install(sdk, sdkArchives.getValue(chip), "${board.title} SDK", "$chip-libs/", status)
        }
        install(core, ESP32_CORE, "Arduino-ESP32 $VERSION", "esp32-core-$VERSION/", status, ::keepEsp32Core)
        if (!File(core, "variants/${board.variant}/pins_arduino.h").isFile ||
            !File(sdk, "flags/ld_libs").isFile ||
            !File(sdk, "bin/bootloader_${profile.bootMode}_${profile.bootFrequency}.elf").isFile) {
            throw IOException("The board package for ${board.title} is incomplete.")
        }
        return EspPlatform(core, sdk)
    }

    private suspend fun install(
        destination: File, remote: Remote, name: String, strip: String, status: (String) -> Unit,
        keep: (String) -> Boolean = { true },
    ) {
        // Existing ESP32 installations already contain the classic chip's SDK at this path.
        if (File(destination, ".installed").isFile ||
            destination.name == "esp32-libs" && File(destination, "flags/ld_libs").isFile &&
            File(esp32Root, ".installed").isFile) return
        val archive = File(downloads, remote.url.substringAfterLast('/'))
        var lastMiB = -1L
        try {
            Archives.download(remote, archive) { bytes, total ->
                val mib = bytes shr 20
                if (mib != lastMiB) {
                    lastMiB = mib
                    status("Downloading $name… $mib of ${total shr 20} MiB")
                }
            }
            status("Unpacking $name…")
            val operation = currentCoroutineContext()
            unpack(destination) { stage ->
                archive.inputStream().use {
                    Archives.unzip(it, stage, strip, keep, checkCancelled = operation::ensureActive)
                }
                val anchor = if (destination.name.endsWith("-libs")) "flags/ld_libs" else "platform.txt"
                if (!File(stage, anchor).isFile) throw IOException("The downloaded $name package is incomplete.")
            }
        } finally {
            archive.delete()
        }
    }

    private suspend fun installC2(destination: File, status: (String) -> Unit) {
        if (File(destination, ".installed").isFile) return
        val source = try {
            context.assets.open("toolchain/esp32c2-libs-$VERSION.zip")
        } catch (_: IOException) {
            throw IOException("ESP32-C2 requires the C2 SDK built for Arduino-ESP32 $VERSION. This APK does not include it.")
        }
        status("Unpacking the ESP32-C2 SDK…")
        val operation = currentCoroutineContext()
        source.use {
            unpack(destination) { stage ->
                Archives.unzip(source, stage, "esp32c2-libs/", checkCancelled = operation::ensureActive)
                if (!File(stage, "flags/ld_libs").isFile) throw IOException("The ESP32-C2 SDK is incomplete.")
            }
        }
    }

    private suspend fun unpack(destination: File, extract: (File) -> Unit) {
        val parent = checkNotNull(destination.parentFile)
        if (!parent.isDirectory && !parent.mkdirs()) throw IOException("Could not prepare the core package directory.")
        val stage = File(parent, ".preparing-${UUID.randomUUID()}")
        if (!stage.mkdir()) throw IOException("Could not stage the board package.")
        try {
            extract(stage)
            currentCoroutineContext().ensureActive()
            File(stage, ".installed").writeText(destination.name)
            if (destination.exists() || !stage.renameTo(destination)) {
                throw IOException("Could not publish the prepared board package.")
            }
        } finally {
            stage.deleteRecursively()
        }
    }

    private fun keepEsp32Core(path: String) = path.startsWith("cores/") || path.startsWith("libraries/") ||
        path.startsWith("variants/") || path.startsWith("tools/partitions/") ||
        path in setOf("platform.txt", "boards.txt", "package.json")

    companion object {
        const val VERSION = "4.0.0"
        const val ESP8266_VERSION = "3.1.2"
        private const val RELEASE = "https://github.com/espressif/arduino-esp32/releases/download/$VERSION"
        private val ESP32_CORE = Remote("$RELEASE/esp32-core-$VERSION.zip",
            "94529fbcec06457dc84f04ce7e5b374e8a82b51b2bdb23ca9a2a719874350d25", 62_781_672)
        private val ESP8266_CORE = Remote("https://github.com/esp8266/Arduino/releases/download/$ESP8266_VERSION/esp8266-$ESP8266_VERSION.zip",
            "b3f47686d7783c120c2f10bf82788f921c53db8642cc87012599abb6e335b182", 39_269_515)

        private fun sdk(chip: String, sha: String, size: Long) =
            Remote("$RELEASE/$chip-libs-$VERSION.zip", sha, size)
        private val sdkArchives = mapOf(
            "esp32" to sdk("esp32", "2dd193923a6483a00116edfc7026a0789225e345785d4bd7a9871c5e14f8d927", 47_126_914),
            "esp32c3" to sdk("esp32c3", "b0b156f7ee2b7f52f47ed08385a42b972c54288a1c8e5ea03be5515a9170d820", 71_157_678),
            "esp32c5" to sdk("esp32c5", "c5f37e45cc8963786c572784357a4b3730d40e246fe75a8a0deec00c7d3d54b9", 96_560_226),
            "esp32c6" to sdk("esp32c6", "de6dea2c783ef4518f7592a5e171ab09195642f1e21782ba71544baf8fb6a37a", 78_525_205),
            "esp32h2" to sdk("esp32h2", "7a1f8e6f2bba31567a38a09ea053b2eae0a27b6955b60c58d7af61bd896ea779", 74_993_414),
            "esp32p4" to sdk("esp32p4", "a5bb7c6ac1832f1a3d92342380e7558a90bdff1bc34200a5758e6b83d9c2414f", 109_516_454),
            "esp32s2" to sdk("esp32s2", "36979f2fc6b652409fd8a55e0c25c9adbcc84693322ffcd91dcc21660bd83b23", 44_836_832),
            "esp32s3" to sdk("esp32s3", "a7b8bc581b75af1f671d9327f682357da9d8c728374fd296c41fd2e55236d0be", 82_585_805),
        )
    }
}
