package com.platformio.mcuflasher.compiler

import java.io.File
import java.nio.file.Files
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withContext
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Test

/**
 * Builds a multi-file sketch for every board with x86-64 builds of the APK's compilers, the cores and
 * the SDKs the phone downloads. Set MCU_FLASHER_HOST_FIXTURES to MCU_Flasher_APK/.fixtures to run it.
 */
class HostBoardBuildTest {
    private val fixtures = System.getenv("MCU_FLASHER_HOST_FIXTURES")?.let(::File)

    private val sketch = listOf(
        "Blink.ino" to "#include \"led.h\"\nvoid setup() { pinMode(LED, OUTPUT); Serial.begin(115200); }\n" +
            "void loop() { toggle(); delay(500); }\n",
        "toggle.ino" to "void toggle() { digitalWrite(LED, !digitalRead(LED)); report(millis()); }\n",
        "report.cpp" to "#include <Arduino.h>\n#include \"led.h\"\nvoid report(unsigned long now) { Serial.println(now); }\n",
        "led.h" to "#pragma once\n#define LED 2\nvoid report(unsigned long now);\n",
    )

    @Test
    fun everyBoardBuildsAMultiFileSketch(): Unit = runBlocking {
        val root = fixtures
        assumeTrue(root?.isDirectory == true)
        checkNotNull(root)
        val toolchain = File(root, "espressif/toolchain")
        val platforms = File(root, "espressif/platforms")
        val failures = mutableListOf<String>()
        // MCU_FLASHER_HOST_JOBS=1 times the old one-file-at-a-time build against the parallel one.
        val lanes = System.getenv("MCU_FLASHER_HOST_JOBS")?.toIntOrNull() ?: Runtime.getRuntime().availableProcessors()
        val started = System.nanoTime()
        // No prebuilt ESP32-C2 SDK exists for Arduino-ESP32 4.0.0; the app says so when C2 compiles.
        for (board in SketchBoard.entries.filter { it != SketchBoard.ESP32C2 }) {
            val (platform, sdk) = when {
                board.isAvr -> File(root, "ArduinoCore-avr-1.8.8") to null
                board.isEsp8266 -> File(platforms, "esp8266-3.1.2") to null
                else -> File(platforms, "esp32-core-4.0.0") to File(platforms, "${checkNotNull(board.esp).chip.mcu}-libs")
            }
            val cache = Files.createTempDirectory("host-build").toFile()
            val log = StringBuilder()
            try {
                val compiler = SketchCompiler(cache, toolchain, { args, directory, onLine ->
                    withContext(Dispatchers.IO) { host(args, directory, toolchain, onLine) }
                }, { lanes })
                val build = compiler.build(SketchSource(Any(), sketch), board, platform, sdk, "host", {}, { log.appendLine(it) })
                println("${board.title}: " + build.images.joinToString { "0x${it.offset.toString(16)} ${it.bytes.size} B" })
            } catch (failure: Exception) {
                failures += "${board.title}: ${failure.message}\n${log.takeLast(3000)}"
            } finally {
                cache.deleteRecursively()
            }
        }
        println("Built every board with $lanes compilers at once in ${(System.nanoTime() - started) / 1_000_000_000} s.")
        assertTrue(failures.joinToString("\n\n"), failures.isEmpty())
    }

    @Test
    fun aSketchsFlavourReachesTheEsp32S3Build(): Unit = runBlocking {
        val root = fixtures
        assumeTrue(root?.isDirectory == true)
        checkNotNull(root)
        val toolchain = File(root, "espressif/toolchain")
        val platforms = File(root, "espressif/platforms")
        val platform = File(platforms, "esp32-core-4.0.0")
        val board = SketchBoard.ESP32S3
        val folder = Files.createTempDirectory("flavour-sketch").toFile()
        val cache = Files.createTempDirectory("host-build").toFile()
        val commands = mutableListOf<List<String>>()
        try {
            listOf("CPUFreq" to "80", "PSRAM" to "opi", "PartitionScheme" to "huge_app", "DebugLevel" to "verbose",
                "LoopCore" to "0", "FlashSize" to "8M").forEach { (menu, option) ->
                SketchFlavour.choose(folder, board, platform, menu, option)
            }
            val (tuning, notes) = SketchFlavour.tuning(board, platform, SketchFlavour.read(folder, board))
            assertTrue(notes.joinToString(), notes.size == 6 && notes.none { "can't" in it })
            val compiler = SketchCompiler(cache, toolchain, { args, directory, onLine ->
                synchronized(commands) { commands += args }
                withContext(Dispatchers.IO) { host(args, directory, toolchain, onLine) }
            }, { Runtime.getRuntime().availableProcessors() })
            val build = compiler.build(SketchSource(Any(), sketch), board, platform, File(platforms, "esp32s3-libs"), "host",
                {}, {}, tuning = tuning)
            val sketchCompile = commands.first { args -> args.any { it.endsWith("report.cpp") } }
            listOf("-DF_CPU=80000000L", "-DCORE_DEBUG_LEVEL=5", "-DARDUINO_RUNNING_CORE=0", "-DBOARD_HAS_PSRAM",
                "-DARDUINO_PARTITION_huge_app").forEach { assertTrue("$it in $sketchCompile", it in sketchCompile) }
            assertTrue(sketchCompile.none { it == "-DCORE_DEBUG_LEVEL=0" })
            assertTrue(commands.last().any { it.contains("/qio_opi") })
            // The 8 MB huge_app table: the 3 MB application starts at 0x10000.
            assertTrue(build.images.single { it.offset == 0x8000 }.bytes.isNotEmpty())
            assertTrue(build.tuning.applicationLimit == 3_145_728 && build.tuning.flashBytes == 8 * 1024 * 1024)
            println("ESP32-S3 with a Flavour: " + build.images.joinToString { "0x${it.offset.toString(16)} ${it.bytes.size} B" })
        } finally {
            cache.deleteRecursively()
            folder.deleteRecursively()
        }
    }

    /** Toolchain.run's environment without Android's process launcher. */
    private fun host(args: List<String>, directory: File, toolchain: File, onLine: (String) -> Unit): Int {
        val builder = ProcessBuilder(args).directory(directory).redirectErrorStream(true)
        builder.environment().apply {
            remove("LD_PRELOAD")
            remove("LD_LIBRARY_PATH")
            remove("XTENSA_GNU_CONFIG")
            put("LANG", "C")
            val dynamicConfig = args.firstOrNull { it.startsWith("-mdynconfig=") }
            if (File(args.first()).name.startsWith("xtensa-esp-elf-") && dynamicConfig != null) {
                put("XTENSA_GNU_CONFIG", dynamicConfig.substringAfter('='))
                put("LD_LIBRARY_PATH", File(toolchain, "lib").path)
            }
        }
        val process = builder.start()
        process.inputStream.bufferedReader().forEachLine(onLine)
        return process.waitFor()
    }
}
