package com.platformio.mcuflasher.compiler

import java.io.File
import java.nio.file.Files
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

class SketchFlavourTest {
    private lateinit var root: File
    private lateinit var platform: File
    private lateinit var sketch: File

    @Before
    fun setUp() {
        root = Files.createTempDirectory("flavour").toFile()
        platform = File(root, "core").apply { mkdirs() }
        File(platform, "tools/partitions").mkdirs()
        listOf("default", "huge_app").forEach { File(platform, "tools/partitions/$it.csv").writeText("# fixture\n") }
        File(platform, "boards.txt").writeText(BOARDS)
        sketch = File(root, "Blink").apply { mkdirs() }
    }

    @After
    fun tearDown() {
        root.deleteRecursively()
    }

    @Test
    fun aNewSketchStartsAtTheBoardAsTheAppDefinesIt() {
        val state = SketchFlavour.describe(SketchBoard.ESP32S3, platform, SketchFlavour.read(sketch, SketchBoard.ESP32S3))
        assertEquals("", state.reason)
        assertEquals(0, state.changed)
        assertEquals(state.menus.map { it.id }.sortedBy { it.lowercase() }, state.menus.map { it.id })
        val speed = state.menus.single { it.id == "UploadSpeed" }
        // Arduino lists 921600 first; the app uploads at 460800, so that is this board's default.
        assertEquals("460800", speed.default)
        assertEquals("disabled", state.menus.single { it.id == "PSRAM" }.default)
        assertEquals(BoardTuning.of(SketchBoard.ESP32S3), SketchFlavour.tuning(SketchBoard.ESP32S3, platform, emptyMap()).first)
        assertFalse(File(sketch, SketchFlavour.FILE).exists())
    }

    @Test
    fun optionsTheCompilerCannotBuildAreListedButRefused() {
        val state = SketchFlavour.describe(SketchBoard.ESP32S3, platform, emptyMap())
        fun supported(menu: String, option: String) = state.menus.single { it.id == menu }.options.single { it.id == option }.supported
        assertFalse(supported("PartitionScheme", "custom"))
        assertFalse(supported("PartitionScheme", "rainmaker")) // its CSV is not in the package
        assertFalse(supported("EraseFlash", "all"))
        assertFalse(supported("FlashMode", "qio120"))
        assertTrue(supported("FlashMode", "dio"))
        assertThrows(FlavourFailure::class.java) {
            SketchFlavour.choose(sketch, SketchBoard.ESP32S3, platform, "EraseFlash", "all")
        }
        val nano = SketchFlavour.describe(SketchBoard.NANO, platform, emptyMap()).menus.single()
        assertFalse(nano.options.single { it.id == "atmega168" }.supported)
        // The USB loader uploads to an ESP8266 at its own speed only.
        val speeds = SketchFlavour.describe(SketchBoard.NODEMCU_V2, platform, emptyMap()).menus.single().options
        assertEquals(listOf("115200"), speeds.filter { it.supported }.map { it.id })
    }

    @Test
    fun choicesChangeTheBuildAndRestoreForgetsThem() {
        listOf("CPUFreq" to "80", "PSRAM" to "opi", "PartitionScheme" to "huge_app", "DebugLevel" to "verbose",
            "LoopCore" to "0", "UploadSpeed" to "921600").forEach { (menu, option) ->
            SketchFlavour.choose(sketch, SketchBoard.ESP32S3, platform, menu, option)
        }
        val choices = SketchFlavour.read(sketch, SketchBoard.ESP32S3)
        assertEquals("80", choices["CPUFreq"])
        val (tuning, notes) = SketchFlavour.tuning(SketchBoard.ESP32S3, platform, choices)
        assertEquals(80_000_000, tuning.cpuHz)
        assertEquals(921600, tuning.uploadBaud)
        assertEquals(3_145_728, tuning.applicationLimit)
        val profile = checkNotNull(tuning.esp)
        assertEquals("huge_app", profile.partitions)
        assertEquals("qio_opi", profile.memoryType)
        assertEquals(choices, tuning.choices)
        assertTrue(notes.any { it == "Flavour: CPU Frequency: 80MHz (WiFi)" })
        val flags = tuning.applyTo(listOf("-DF_CPU=240000000L", "-DCORE_DEBUG_LEVEL=0", "-DARDUINO_USB_MODE=1", "-Os"))
        assertEquals(listOf("-DF_CPU=240000000L", "-DCORE_DEBUG_LEVEL=5", "-DARDUINO_USB_MODE=1", "-Os",
            "-DARDUINO_RUNNING_CORE=0", "-DBOARD_HAS_PSRAM"), flags)

        // Picking a default again forgets that one choice; Restore to default forgets them all.
        SketchFlavour.choose(sketch, SketchBoard.ESP32S3, platform, "CPUFreq", "240")
        assertFalse("CPUFreq" in SketchFlavour.read(sketch, SketchBoard.ESP32S3))
        assertEquals(5, SketchFlavour.describe(SketchBoard.ESP32S3, platform, SketchFlavour.read(sketch, SketchBoard.ESP32S3)).changed)
        val restored = SketchFlavour.restore(sketch, SketchBoard.ESP32S3, platform)
        assertEquals(0, restored.changed)
        assertFalse(File(sketch, SketchFlavour.FILE).exists())
    }

    @Test
    fun eachBoardKeepsItsOwnChoices() {
        SketchFlavour.choose(sketch, SketchBoard.ESP32S3, platform, "CPUFreq", "80")
        SketchFlavour.choose(sketch, SketchBoard.NANO, platform, "cpu", "atmega328old")
        assertEquals(mapOf("cpu" to "atmega328old"), SketchFlavour.read(sketch, SketchBoard.NANO))
        assertEquals(mapOf("CPUFreq" to "80"), SketchFlavour.read(sketch, SketchBoard.ESP32S3))
        // Nano's fqbn names cpu=atmega328; the old bootloader uploads at 57600 baud.
        assertEquals(57600, SketchFlavour.tuning(SketchBoard.NANO, platform, SketchFlavour.read(sketch, SketchBoard.NANO)).first.uploadBaud)
        SketchFlavour.restore(sketch, SketchBoard.NANO, platform)
        assertEquals(mapOf("CPUFreq" to "80"), SketchFlavour.read(sketch, SketchBoard.ESP32S3))
    }

    @Test
    fun aBoardWithoutMenusOrPackageSaysWhy() {
        assertTrue(SketchFlavour.describe(SketchBoard.UNO, platform, emptyMap()).reason.contains("builds as defined"))
        assertTrue(SketchFlavour.describe(SketchBoard.ESP32S3, File(root, "missing"), emptyMap()).reason.contains("Prepare"))
    }

    @Test
    fun aChoiceThePackageDropsBuildsTheDefault() {
        val (tuning, notes) = SketchFlavour.tuning(SketchBoard.ESP32S3, platform, mapOf("CPUFreq" to "999"))
        assertEquals(SketchBoard.ESP32S3.cpuHz, tuning.cpuHz)
        assertTrue(notes.single().contains("builds with the default"))
    }

    @Test
    fun theFlavourIsPartOfABuildsIdentity() {
        val files = listOf("Blink.ino" to "void setup() {}\nvoid loop() {}\n")
        val plain = SavedBuild.fingerprint(SketchBoard.ESP32S3, "tools", emptyList(), files)
        assertEquals(plain, SavedBuild.fingerprint(SketchBoard.ESP32S3, "tools", emptyList(), files, emptyMap()))
        assertNotEquals(plain, SavedBuild.fingerprint(SketchBoard.ESP32S3, "tools", emptyList(), files, mapOf("CPUFreq" to "80")))
        val document = Any()
        val tuned = BoardTuning.of(SketchBoard.ESP32S3).copy(choices = mapOf("CPUFreq" to "80"))
        val build = CompiledSketch(SketchSource(document, files), SketchBoard.ESP32S3, emptyList(), tuned)
        assertTrue(build.matches(document, files, SketchBoard.ESP32S3, mapOf("CPUFreq" to "80")))
        assertFalse(build.matches(document, files, SketchBoard.ESP32S3))
    }

    private companion object {
        val BOARDS = """
            menu.CPUFreq=CPU Frequency
            menu.PSRAM=PSRAM
            menu.PartitionScheme=Partition Scheme
            menu.UploadSpeed=Upload Speed
            menu.EraseFlash=Erase All Flash Before Sketch Upload
            menu.DebugLevel=Core Debug Level
            menu.LoopCore=Arduino Runs On
            menu.FlashMode=Flash Mode
            menu.cpu=Processor
            # ESP32-S3, as in Arduino-ESP32 4.0.0
            esp32s3.name=ESP32S3 Dev Module
            esp32s3.build.mcu=esp32s3
            esp32s3.menu.PSRAM.disabled=Disabled
            esp32s3.menu.PSRAM.disabled.build.defines=
            esp32s3.menu.PSRAM.disabled.build.psram_type=qspi
            esp32s3.menu.PSRAM.enabled=QSPI PSRAM
            esp32s3.menu.PSRAM.enabled.build.defines=-DBOARD_HAS_PSRAM
            esp32s3.menu.PSRAM.enabled.build.psram_type=qspi
            esp32s3.menu.PSRAM.opi=OPI PSRAM
            esp32s3.menu.PSRAM.opi.build.defines=-DBOARD_HAS_PSRAM
            esp32s3.menu.PSRAM.opi.build.psram_type=opi
            esp32s3.menu.FlashMode.qio=QIO 80MHz
            esp32s3.menu.FlashMode.qio.build.flash_mode=dio
            esp32s3.menu.FlashMode.qio.build.boot=qio
            esp32s3.menu.FlashMode.qio.build.boot_freq=80m
            esp32s3.menu.FlashMode.qio120=QIO 120MHz
            esp32s3.menu.FlashMode.qio120.build.flash_mode=dio
            esp32s3.menu.FlashMode.qio120.build.boot=qio
            esp32s3.menu.FlashMode.qio120.build.boot_freq=120m
            esp32s3.menu.FlashMode.dio=DIO 80MHz
            esp32s3.menu.FlashMode.dio.build.flash_mode=dio
            esp32s3.menu.FlashMode.dio.build.boot=dio
            esp32s3.menu.FlashMode.dio.build.boot_freq=80m
            esp32s3.menu.PartitionScheme.default=Default 4MB with spiffs
            esp32s3.menu.PartitionScheme.default.build.partitions=default
            esp32s3.menu.PartitionScheme.huge_app=Huge APP (3MB No OTA/1MB SPIFFS)
            esp32s3.menu.PartitionScheme.huge_app.build.partitions=huge_app
            esp32s3.menu.PartitionScheme.huge_app.upload.maximum_size=3145728
            esp32s3.menu.PartitionScheme.rainmaker=RainMaker
            esp32s3.menu.PartitionScheme.rainmaker.build.partitions=rainmaker
            esp32s3.menu.PartitionScheme.custom=Custom
            esp32s3.menu.PartitionScheme.custom.build.partitions=
            esp32s3.menu.PartitionScheme.custom.upload.maximum_size=16777216
            esp32s3.menu.CPUFreq.240=240MHz (WiFi)
            esp32s3.menu.CPUFreq.240.build.f_cpu=240000000L
            esp32s3.menu.CPUFreq.80=80MHz (WiFi)
            esp32s3.menu.CPUFreq.80.build.f_cpu=80000000L
            esp32s3.menu.UploadSpeed.921600=921600
            esp32s3.menu.UploadSpeed.921600.upload.speed=921600
            esp32s3.menu.UploadSpeed.256000.windows=256000
            esp32s3.menu.UploadSpeed.460800=460800
            esp32s3.menu.UploadSpeed.460800.upload.speed=460800
            esp32s3.menu.EraseFlash.none=Disabled
            esp32s3.menu.EraseFlash.none.upload.erase_cmd=
            esp32s3.menu.EraseFlash.all=Enabled
            esp32s3.menu.EraseFlash.all.upload.erase_cmd=-e
            esp32s3.menu.DebugLevel.none=None
            esp32s3.menu.DebugLevel.none.build.code_debug=0
            esp32s3.menu.DebugLevel.verbose=Verbose
            esp32s3.menu.DebugLevel.verbose.build.code_debug=5
            esp32s3.menu.LoopCore.1=Core 1
            esp32s3.menu.LoopCore.1.build.loop_core=-DARDUINO_RUNNING_CORE=1
            esp32s3.menu.LoopCore.0=Core 0
            esp32s3.menu.LoopCore.0.build.loop_core=-DARDUINO_RUNNING_CORE=0
            nodemcuv2.name=NodeMCU 1.0 (ESP-12E Module)
            nodemcuv2.menu.UploadSpeed.115200=115200
            nodemcuv2.menu.UploadSpeed.115200.upload.speed=115200
            nodemcuv2.menu.UploadSpeed.921600=921600
            nodemcuv2.menu.UploadSpeed.921600.upload.speed=921600
            nano.name=Arduino Nano
            nano.build.mcu=atmega328p
            nano.menu.cpu.atmega168=ATmega168
            nano.menu.cpu.atmega168.upload.speed=19200
            nano.menu.cpu.atmega168.build.mcu=atmega168
            nano.menu.cpu.atmega328=ATmega328P
            nano.menu.cpu.atmega328.upload.speed=115200
            nano.menu.cpu.atmega328old=ATmega328P (Old Bootloader)
            nano.menu.cpu.atmega328old.upload.speed=57600
            uno.name=Arduino Uno
            uno.build.mcu=atmega328p
        """.trimIndent()
    }
}
