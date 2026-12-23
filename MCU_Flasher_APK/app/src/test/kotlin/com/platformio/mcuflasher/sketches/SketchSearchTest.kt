package com.platformio.mcuflasher.sketches

import java.io.File
import java.nio.file.Files
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class SketchSearchTest {
    @Test
    fun everyWordMustAppearAndCaseIsIgnored() {
        assertEquals(listOf("pinmode", "led"), searchTerms("  pinMode   LED "))
        assertNull(matchAll("pinMode(2, OUTPUT);", listOf("pinmode", "led")))
        assertEquals(listOf(0..6, 8..10), matchAll("pinMode(LED, OUTPUT);", listOf("pinmode", "led")))
    }

    @Test
    fun theStoreSearchesEveryFileOfEverySketchButHiddenOnes() {
        val storage = Files.createTempDirectory("search").toFile()
        try {
            val store = SketchStore(storage, "account")
            val blink = SketchName.parse("Blink")
            store.create(blink)
            store.addFiles(blink, listOf("led.h" to "#define LED 2\n", "notes.txt" to "LED on pin 2\n"))
            val folder = File(File(File(storage, "sketches").listFiles()!!.single(), "Blink"), "data")
            folder.mkdirs()
            File(folder, "readme.md").writeText("The LED blinks.\n")
            File(File(folder.parentFile, ".build"), "out.txt").apply { parentFile!!.mkdirs() }.writeText("LED\n")
            File(folder, "image.bin").writeBytes(byteArrayOf(76, 69, 68, 0, 1))
            // The app's own agent notes are for the AI only: no search finds them.
            File(folder.parentFile, "AGENTS.md").writeText("LED notes for AI agents\n")

            val results = store.searchSketches("led")
            assertEquals(setOf("led.h", "notes.txt", "data/readme.md"), results.map { it.path }.toSet())
            assertTrue(store.searchSketch(blink, "agents", emptyList()).isEmpty())
            assertTrue(store.searchSketch(blink, "led", emptyList()).none { it.path == "AGENTS.md" })
            // A name match comes first; its matching line is listed too.
            assertEquals("led.h", results.first().path)
            assertTrue(results.first().nameMatch)
            assertEquals(0, results.first().lines.single().line)
            // Web Bundle files under data/ open as editor tabs, as on the desktop.
            assertTrue(results.single { it.path == "data/readme.md" }.tab)
            assertTrue(store.searchSketches("   ").isEmpty())
        } finally {
            storage.deleteRecursively()
        }
    }
}
