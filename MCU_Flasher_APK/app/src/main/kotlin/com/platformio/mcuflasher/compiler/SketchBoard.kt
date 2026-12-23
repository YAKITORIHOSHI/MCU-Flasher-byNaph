package com.platformio.mcuflasher.compiler

import java.util.Locale

// Loader IDs are target_chip_t values from esp-serial-flasher v2.1.0.
// Image IDs and mapped address windows come from esptool 5.3.1.
internal enum class EspChip(
    val loaderId: Int,
    val imageId: Int,
    val machine: Int,
    val irom: LongRange = LongRange.EMPTY,
    val drom: LongRange = LongRange.EMPTY,
    val nativeUsb: Boolean = false,
) {
    ESP8266(0, -1, 94),
    ESP32(1, 0, 94, 0x400d0000L until 0x40400000, 0x3f400000L until 0x3f800000),
    ESP32S2(2, 2, 94, 0x40080000L until 0x40b80000, 0x3f000000L until 0x3f3f0000),
    ESP32C3(3, 5, 243, 0x42000000L until 0x42800000, 0x3c000000L until 0x3c800000, nativeUsb = true),
    ESP32S3(4, 9, 94, 0x42000000L until 0x44000000, 0x3c000000L until 0x3e000000, nativeUsb = true),
    ESP32C2(5, 12, 243, 0x42000000L until 0x42400000, 0x3c000000L until 0x3c400000),
    ESP32C5(6, 23, 243, 0x42000000L until 0x44000000, nativeUsb = true),
    ESP32H2(7, 16, 243, 0x42000000L until 0x42800000, 0x42800000L until 0x43000000, nativeUsb = true),
    ESP32C6(8, 13, 243, 0x42000000L until 0x42800000, 0x42800000L until 0x43000000, nativeUsb = true),
    ESP32P4(9, 18, 243, 0x40000000L until 0x4c000000, nativeUsb = true);

    val mcu get() = name.lowercase(Locale.ROOT)
    val isXtensa get() = machine == 94
}

internal data class EspBoardProfile(
    val chip: EspChip,
    val bootAddress: Int,
    val flashMiB: Int = 4,
    val bootFrequency: String = "80m",
    val frequencyCode: Int = 15,
    val bootMode: String = "qio",
    val flashMode: Int = 2,
    val partitions: String = "default",
    /** The PSRAM interface, qspi or opi, as Arduino's build.psram_type; a sketch's Flavour may change it. */
    val psram: String = "qspi",
    /** Arduino's build.memory_type when a Flavour choice names it outright. */
    val memory: String? = null,
) {
    val flashBytes get() = flashMiB * 1024 * 1024
    val memoryType get() = memory ?: "${bootMode}_$psram"

    // ESP8266 uses a different size encoding from ESP32.
    val imageSizeFrequency get() = (if (chip == EspChip.ESP8266) 0x40 else flashMiB.countTrailingZeroBits() shl 4) or frequencyCode

    val usbDefines: List<String>
        get() = when (chip) {
            EspChip.ESP32, EspChip.ESP32C2 -> listOf("-DARDUINO_USB_CDC_ON_BOOT=0")
            EspChip.ESP32S2 -> listOf("-DARDUINO_USB_MODE=0", "-DARDUINO_USB_CDC_ON_BOOT=0",
                "-DARDUINO_USB_MSC_ON_BOOT=0", "-DARDUINO_USB_DFU_ON_BOOT=0")
            EspChip.ESP32S3 -> listOf("-DARDUINO_USB_MODE=1", "-DARDUINO_USB_CDC_ON_BOOT=0",
                "-DARDUINO_USB_MSC_ON_BOOT=0", "-DARDUINO_USB_DFU_ON_BOOT=0")
            EspChip.ESP32P4 -> listOf("-DARDUINO_USB_PORT=0", "-DARDUINO_USB_MODE=1", "-DARDUINO_USB_CDC_ON_BOOT=1",
                "-DARDUINO_USB_MSC_ON_BOOT=0", "-DARDUINO_USB_DFU_ON_BOOT=0")
            else -> listOf("-DARDUINO_USB_MODE=1", "-DARDUINO_USB_CDC_ON_BOOT=0")
        }
}

internal enum class SketchBoard(
    val title: String,
    val fqbn: String,
    val uploadBaud: Int,
    val applicationLimit: Int,
    val buildBoard: String,
    val variant: String,
    val cpuHz: Int,
    val esp: EspBoardProfile? = null,
) {
    ESP32("ESP32 Dev Module", "esp32:esp32:esp32", 460800, 0x140000, "ESP32_DEV", "esp32", 240000000,
        EspBoardProfile(EspChip.ESP32, 0x1000, bootMode = "dio")),
    ESP32C2("ESP32C2 Dev Module", "esp32:esp32:esp32c2", 460800, 0x140000, "ESP32C2_DEV", "esp32c2", 120000000,
        EspBoardProfile(EspChip.ESP32C2, 0, flashMiB = 2, bootFrequency = "60m", partitions = "minimal")),
    ESP32C3("ESP32C3 Dev Module", "esp32:esp32:esp32c3", 460800, 0x140000, "ESP32C3_DEV", "esp32c3", 160000000,
        EspBoardProfile(EspChip.ESP32C3, 0)),
    ESP32C5("ESP32C5 Dev Module", "esp32:esp32:esp32c5", 460800, 0x140000, "ESP32C5_DEV", "esp32c5", 240000000,
        EspBoardProfile(EspChip.ESP32C5, 0x2000)),
    ESP32C6("ESP32C6 Dev Module", "esp32:esp32:esp32c6", 460800, 0x140000, "ESP32C6_DEV", "esp32c6", 160000000,
        EspBoardProfile(EspChip.ESP32C6, 0, frequencyCode = 0)),
    ESP32H2("ESP32H2 Dev Module", "esp32:esp32:esp32h2", 460800, 0x140000, "ESP32H2_DEV", "esp32h2", 96000000,
        EspBoardProfile(EspChip.ESP32H2, 0, bootFrequency = "64m")),
    ESP32P4("ESP32P4 Dev Module", "esp32:esp32:esp32p4", 460800, 0x140000, "ESP32P4_DEV", "esp32p4", 400000000,
        EspBoardProfile(EspChip.ESP32P4, 0x2000)),
    ESP32S2("ESP32S2 Dev Module", "esp32:esp32:esp32s2", 460800, 0x140000, "ESP32S2_DEV", "esp32s2", 240000000,
        EspBoardProfile(EspChip.ESP32S2, 0x1000)),
    ESP32S3("ESP32S3 Dev Module", "esp32:esp32:esp32s3", 460800, 0x140000, "ESP32S3_DEV", "esp32s3", 240000000,
        EspBoardProfile(EspChip.ESP32S3, 0)),
    NODEMCU_V2("NodeMCU 1.0 (ESP-12E Module)", "esp8266:esp8266:nodemcuv2",
        115200, 0x100000, "ESP8266_NODEMCU_ESP12E", "nodemcu", 80000000,
        EspBoardProfile(EspChip.ESP8266, 0, bootFrequency = "40m", frequencyCode = 0, bootMode = "dio")),
    NODEMCU("NodeMCU 0.9 (ESP-12 Module)", "esp8266:esp8266:nodemcu",
        115200, 0x100000, "ESP8266_NODEMCU_ESP12", "nodemcu", 80000000,
        EspBoardProfile(EspChip.ESP8266, 0, bootFrequency = "40m", frequencyCode = 0, flashMode = 0)),
    UNO("Arduino Uno", "arduino:avr:uno", 115200, 32256, "AVR_UNO", "standard", 16000000),
    UNO_MINI("Arduino UNO Mini", "arduino:avr:unomini", 115200, 32256, "AVR_UNO", "standard", 16000000),
    NANO("Arduino Nano", "arduino:avr:nano:cpu=atmega328",
        115200, 30720, "AVR_NANO", "eightanaloginputs", 16000000),
    DUEMILANOVE("Arduino Duemilanove (ATmega328P)", "arduino:avr:diecimila:cpu=atmega328",
        57600, 30720, "AVR_DUEMILANOVE", "standard", 16000000),
    PRO_MINI_5V("Arduino Pro / Pro Mini (5 V, 16 MHz)", "arduino:avr:pro:cpu=16MHzatmega328",
        57600, 30720, "AVR_PRO", "eightanaloginputs", 16000000),
    PRO_MINI_3V3("Arduino Pro / Pro Mini (3.3 V, 8 MHz)", "arduino:avr:pro:cpu=8MHzatmega328",
        57600, 30720, "AVR_PRO", "eightanaloginputs", 8000000);

    val architecture = fqbn.substringAfter(':').substringBefore(':')
    val isAvr get() = architecture == "avr"
    val isEsp8266 get() = architecture == "esp8266"
    /** ArduinoOTA over Wi-Fi: every ESP board with a Wi-Fi radio (ESP32-H2 has none). */
    val supportsOta get() = esp != null && esp.chip != EspChip.ESP32H2
    val otaPort get() = if (isEsp8266) 8266 else 3232
    val boardId = fqbn.substringAfterLast(':')
}
