package com.platformio.mcuflasher.sketches

import java.io.File
import java.nio.file.Files
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

class SketchStoreTest {
    private val root: File = Files.createTempDirectory("sketch-store").toFile()
    private val store = SketchStore(root, "account")
    private val main = "void setup() {}\nvoid loop() {}\n"
    private val revision1 = listOf(SketchFile("CRIS.ino", main), SketchFile("pins.h", "#define LED 2\n"))
    private val cris = SketchName.parse("CRIS")

    @After
    fun cleanUp() {
        root.deleteRecursively()
    }

    private fun stems() = store.list().map { it.name.stem }.sorted()

    @Test
    fun searchingASketchReadsTheEditorsTabsAndItsOtherFiles() {
        store.importCloud("abc", 1, revision1)
        store.addFiles(cris, listOf("notes.txt" to "Wire the LED to pin 2.\n"))
        // The editor's unsaved text is searched, not the saved file.
        val tabs = listOf(SketchFile("CRIS.ino", "// LED blink\n$main"), SketchFile("src/h/pins.h", "#define LED 2\n"))
        val results = store.searchSketch(cris, "LED", tabs)
        assertEquals(setOf("CRIS.ino", "src/h/pins.h", "notes.txt"), results.map { it.path }.toSet())
        assertTrue(results.first { it.path == "CRIS.ino" }.tab)
        assertTrue(results.isNotEmpty() && results.all { it.sketch == cris })
    }

    @Test
    fun openingTheSameCloudSketchAgainReusesItsCopy() {
        store.importCloud("abc", 1, revision1)
        // A root header moves to src/h, as on the desktop, and the copy still counts as unedited.
        assertEquals(CloudCopy(cris, 1, edited = false), store.cloudCopy("abc"))
        assertEquals(listOf("CRIS.ino", "src/h/pins.h"), store.open(cris).files.map { it.name })
        assertEquals(CloudCopy(cris, 1, edited = false), store.cloudCopy("abc"))
        assertEquals(listOf("CRIS"), stems())
    }

    @Test
    fun anUneditedCopyTakesTheNewerRevisionInPlace() {
        store.importCloud("abc", 1, revision1)
        val revision2 = listOf(SketchFile("CRIS.ino", "$main// 2\n"), SketchFile("drive.cpp", "int speed;\n"))
        val opened = store.importCloud("abc", 2, revision2, replacing = cris)
        assertEquals(listOf(revision2[0], SketchFile("src/cpp/drive.cpp", "int speed;\n")), opened.files)
        assertEquals(CloudCopy(cris, 2, edited = false), store.cloudCopy("abc"))
        assertEquals(listOf("CRIS"), stems())
    }

    @Test
    fun aMicroPythonSketchIsItsFolderAndMainPy() {
        val robot = SketchName.parse("Robot")
        assertEquals("main.py", store.create(robot, SketchKind.PYTHON, listOf("led.py" to "")).entry.main)
        store.addFile(robot, sketchFileName("notes.md", "py", python = true))
        assertThrows(IllegalArgumentException::class.java) { sketchFileName("led.cpp", "py", python = true) }
        assertEquals("sensors.py", sketchFileName("sensors", "py", python = true))
        val rover = store.renameSketch(robot, SketchName.parse("Rover"))
        assertEquals(listOf("main.py", "led.py", "notes.md"), store.open(rover).files.map { it.name })
        // From Cloud it takes the Cloud sketch's name, since its main file has none of its own.
        val opened = store.importCloud("py1", 1, listOf(SketchFile("main.py", "print(1)\n")), title = "Lab robot")
        assertEquals("Lab_robot", opened.entry.name.stem)
        assertEquals(CloudCopy(opened.entry.name, 1, edited = false), store.cloudCopy("py1"))
    }

    @Test
    fun saveWritesEveryChangedFileOrNone() {
        store.importCloud("abc", 1, revision1)
        store.save(cris, listOf(SketchFileSave("src/h/pins.h", "#define LED 2\n", "#define LED 4\n")))
        assertEquals("#define LED 4\n", store.open(cris).files[1].source)
        assertTrue(store.cloudCopy("abc")!!.edited)
        // pins.h no longer holds what this save expects, so CRIS.ino is not written either.
        assertThrows(SketchSaveConflict::class.java) {
            store.save(cris, listOf(
                SketchFileSave("CRIS.ino", main, "changed\n"),
                SketchFileSave("src/h/pins.h", "#define LED 2\n", "#define LED 5\n"),
            ))
        }
        assertEquals(main, store.open(cris).files[0].source)
    }

    @Test
    fun copiesFromEarlierOpensBecomeOneLinkedCopy() {
        // Older versions made CRIS, CRIS_2 and CRIS_3 for three opens of one Cloud sketch.
        for (stem in listOf("CRIS", "CRIS_2", "CRIS_3", "CRIS_4")) {
            val name = SketchName.parse(stem)
            store.create(name)
            val text = if (stem == "CRIS_4") "// edited here\n" else main
            store.save(name, listOf(SketchFileSave(name.fileName, NEW_SKETCH_SOURCE, text)))
        }
        val opened = store.importCloud("abc", 1, listOf(SketchFile("CRIS.ino", main)))
        assertEquals(cris, opened.entry.name)
        assertEquals(listOf("CRIS", "CRIS_4"), stems())
        assertEquals(CloudCopy(cris, 1, edited = false), store.cloudCopy("abc"))
    }

    @Test
    fun filesAreAddedRenamedAndDeletedAndTheMainFileRenamesTheSketch() {
        store.importCloud("abc", 1, revision1)
        store.addFile(cris, sketchFileName("motor"))
        assertEquals(listOf("CRIS.ino", "motor.ino", "src/h/pins.h"), store.open(cris).files.map { it.name })
        assertThrows(IllegalArgumentException::class.java) { store.addFile(cris, "src/h/PINS.h") }
        assertThrows(IllegalArgumentException::class.java) { sketchFileName("main.py") }
        assertEquals(cris, store.renameFile(cris, "src/h/pins.h", "src/hpp/board.hpp"))
        store.deleteFile(cris, "motor.ino")
        assertThrows(IllegalArgumentException::class.java) { store.deleteFile(cris, "CRIS.ino") }
        val renamed = store.renameFile(cris, "CRIS.ino", "Rover.ino")
        assertEquals(SketchName.parse("Rover"), renamed)
        assertEquals(listOf("Rover.ino", "src/hpp/board.hpp"), store.open(renamed).files.map { it.name })
        assertEquals(listOf("Rover"), stems())
        // The Cloud link moves with the folder; the renamed files differ from the linked revision.
        assertEquals(CloudLinkState("abc", 1, edited = true), store.cloudLink(renamed, store.open(renamed).files))
        // A path is never a file name.
        assertThrows(java.io.IOException::class.java) { store.addFile(renamed, "../escape.h") }
        assertThrows(java.io.IOException::class.java) { store.deleteFile(renamed, "../Rover/src/hpp/board.hpp") }
        // Once its Cloud sketch is deleted, the copy is unlinked and the next Push creates a new one.
        store.unlinkCloud(renamed)
        assertEquals(null, store.cloudLink(renamed, store.open(renamed).files))
        assertEquals(null, store.cloudCopy("abc"))
    }

    @Test
    fun aHeaderAndItsSourceAreAddedWithTheirTextOrNotAtAll() {
        store.importCloud("abc", 1, revision1)
        store.addFiles(cris, listOf("src/h/motor.h" to "#pragma once\n", "src/cpp/motor.cpp" to "#include \"../h/motor.h\"\n"))
        val files = store.open(cris).files.associate { it.name to it.source }
        assertEquals("#pragma once\n", files["src/h/motor.h"])
        assertEquals("#include \"../h/motor.h\"\n", files["src/cpp/motor.cpp"])
        // One name already taken: neither file is written.
        assertThrows(IllegalArgumentException::class.java) {
            store.addFiles(cris, listOf("src/h/drive.h" to "", "src/h/PINS.h" to ""))
        }
        // One name is a path: the file written before it is taken back.
        assertThrows(java.io.IOException::class.java) {
            store.addFiles(cris, listOf("drive.cpp" to "int speed;\n", "../escape.h" to ""))
        }
        assertEquals(
            listOf("CRIS.ino", "src/cpp/motor.cpp", "src/h/motor.h", "src/h/pins.h"),
            store.open(cris).files.map { it.name },
        )
    }

    @Test
    fun anotherSketchWithTheNameKeepsItsFolder() {
        store.create(cris)
        val opened = store.importCloud("abc", 1, revision1)
        assertEquals(listOf("CRIS_2.ino", "src/h/pins.h"), opened.files.map { it.name })
        assertEquals(SketchName.parse("CRIS_2"), store.cloudCopy("abc")?.name)
        assertEquals(NEW_SKETCH_SOURCE, store.open(cris).files.single().source)
    }
}
