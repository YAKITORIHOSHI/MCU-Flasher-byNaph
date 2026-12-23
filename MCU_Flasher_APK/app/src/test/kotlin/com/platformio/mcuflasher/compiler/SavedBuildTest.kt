package com.platformio.mcuflasher.compiler

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNull
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

class SavedBuildTest {
    @get:Rule val temporary = TemporaryFolder()

    @Test
    fun aSavedBuildComesBackOnlyForItsOwnFingerprintAndBoard() {
        val folder = temporary.newFolder("Blink", ".build")
        val files = listOf("Blink.ino" to "void setup() {}\nvoid loop() {}\n")
        val library = InstalledLibrary("Servo", "1.2.0", "a".repeat(64))
        val fingerprint = SavedBuild.fingerprint(SketchBoard.ESP32, "tools", listOf(library), files)
        val images = listOf(BoardImage(0x1000, byteArrayOf(1, 2, 3, 4)), BoardImage(0x10000, ByteArray(4096) { it.toByte() }))

        SavedBuild.write(folder, SketchBoard.ESP32, fingerprint, images)
        val read = checkNotNull(SavedBuild.read(folder, SketchBoard.ESP32, fingerprint))
        assertEquals(images.map { it.offset }, read.map { it.offset })
        images.zip(read).forEach { (written, saved) -> assertArrayEquals(written.bytes, saved.bytes) }

        // Any change to the files, libraries or tools is a new fingerprint, so the old firmware is not reused.
        assertNotEquals(fingerprint, SavedBuild.fingerprint(SketchBoard.ESP32, "tools", emptyList(), files))
        assertNotEquals(fingerprint, SavedBuild.fingerprint(SketchBoard.ESP32, "tools2", listOf(library), files))
        assertNotEquals(fingerprint, SavedBuild.fingerprint(SketchBoard.ESP32, "tools", listOf(library), listOf("Blink.ino" to "")))
        assertNull(SavedBuild.read(folder, SketchBoard.ESP32, "0".repeat(64)))
        assertNull(SavedBuild.read(folder, SketchBoard.ESP32S3, fingerprint))

        // A cut-off file reads as no build rather than as broken firmware.
        val saved = checkNotNull(folder.listFiles()).single { it.name.endsWith(".firmware") }
        saved.writeBytes(saved.readBytes().copyOf(saved.length().toInt() - 10))
        assertNull(SavedBuild.read(folder, SketchBoard.ESP32, fingerprint))
    }
}
