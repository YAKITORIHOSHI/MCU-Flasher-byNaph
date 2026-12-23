package com.platformio.mcuflasher.compiler

import java.io.File
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

class ArduinoLibrariesTest {
    @get:Rule val temporary = TemporaryFolder()

    @Test
    fun everyBoardSharesTheInstalledLibrariesAndPrefersItsOwn() {
        val files = temporary.newFolder("files")
        val root = File(files, "arduino-libraries")
        fun library(checksum: String, name: String, architectures: String) =
            File(root, "packages/$checksum/$name").apply {
                mkdirs()
                File(this, "library.properties").writeText("name=$name\nversion=1.0.0\narchitectures=$architectures\n")
            }
        val avr = "a".repeat(64)
        val esp = "b".repeat(64)
        library(avr, "Servo", "avr,megaavr")
        library(esp, "ESP32Servo", "esp32")
        File(root, "installed.json").writeText(
            """[{"name":"Servo","version":"1.2.0","sha256":"$avr"},{"name":"ESP32Servo","version":"3.0.0","sha256":"$esp"}]""",
        )
        val libraries = ArduinoLibraries(files, temporary.newFolder("cache"))

        // A library installed while one sketch was open serves every sketch and board, made-for ones first.
        assertEquals(listOf("ESP32Servo", "Servo"), libraries.sources("esp32").map { it.name })
        assertEquals(listOf("Servo", "ESP32Servo"), libraries.sources("avr").map { it.name })

        assertEquals(setOf("esp32servo"), libraries.remove("servo").keys)
        assertFalse(File(root, "packages/$avr").exists())
        assertTrue(File(root, "packages/$esp").isDirectory)
        assertEquals(setOf("esp32servo"), libraries.installed().keys)
        assertEquals(setOf("esp32servo"), libraries.remove("missing").keys)
    }

    @Test
    fun updatesListOnlyNewerReleasesOfInstalledLibraries() {
        fun release(name: String, version: String) =
            LibraryRelease(name, version, "", Remote("https://example.invalid/$name.zip", "", 0), emptyList())
        val releases = listOf(release("Servo", "1.3.0"), release("Bounce2", "2.7.0"), release("Other", "9.0.0"))
        val installed = mapOf(
            "servo" to InstalledLibrary("Servo", "1.2.0", "x"),
            "bounce2" to InstalledLibrary("Bounce2", "2.71", "y"),
        )
        // 2.71 is newer than 2.7.0 when compared as numbers.
        assertEquals(listOf("Servo"), libraryUpdates(releases, installed).map { it.name })
    }
}
