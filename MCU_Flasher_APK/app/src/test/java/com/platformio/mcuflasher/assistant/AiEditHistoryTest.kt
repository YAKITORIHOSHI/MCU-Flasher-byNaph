package com.platformio.mcuflasher.assistant

import java.nio.file.Files
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class AiEditHistoryTest {
    private val old = "int led = 13;\n\nvoid setup() {\n  pinMode(led, OUTPUT);\n}\n\nvoid loop() {\n  delay(1000);\n}\n"
    private val new = old.replace("int led = 13;", "int led = 2;\nint button = 4;").replace("delay(1000)", "delay(250)")

    @Test
    fun eachSketchKeepsItsOwnEdits() {
        val root = Files.createTempDirectory("ai-edits").toFile()
        try {
            val history = AiEditHistory(root)
            val first = AiEdit(history.newId(), 1_000, "Use pin 2", listOf(AiFileChange("Blink.ino", old, new)), "c1", "r1")
            val second = AiEdit(history.newId(), 2_000, "Add a header", listOf(AiFileChange("pins.h", null, "#define LED 2\n")))
            history.record("me", "Blink", first)
            history.record("me", "Blink", second)
            history.record("me", "Rover", AiEdit(history.newId(), 3_000, "Motors", listOf(AiFileChange("Rover.ino", "a", "b"))))

            assertEquals(listOf(second.id, first.id), history.list("me", "Blink").map { it.id })
            assertEquals(first, history.list("me", "Blink").last())
            assertTrue(history.list("someone else", "Blink").isEmpty())

            history.markReverted("me", "Blink", listOf(first.id), 5_000)
            assertEquals(5_000L, history.list("me", "Blink").first { it.id == first.id }.reverted)
            assertNull(history.list("me", "Blink").first { it.id == second.id }.reverted)

            history.rename("me", "Blink", "Blinker")
            assertEquals(2, history.list("me", "Blinker").size)
            history.clear("me", "Blinker")
            assertTrue(history.list("me", "Blinker").isEmpty())
            assertEquals(1, history.list("me", "Rover").size)
        } finally {
            root.deleteRecursively()
        }
    }

    @Test
    fun onlyTheNewestEditsAreKept() {
        val root = Files.createTempDirectory("ai-edits").toFile()
        try {
            val history = AiEditHistory(root)
            repeat(AiEditHistory.MAX_EDITS + 3) {
                history.record("me", "Blink", AiEdit(history.newId(), it.toLong(), "Edit $it", listOf(AiFileChange("Blink.ino", "a", "b$it"))))
            }
            val kept = history.list("me", "Blink")
            assertEquals(AiEditHistory.MAX_EDITS, kept.size)
            assertEquals("Edit ${AiEditHistory.MAX_EDITS + 2}", kept.first().request)
            assertEquals("Edit 3", kept.last().request)
        } finally {
            root.deleteRecursively()
        }
    }

    @Test
    fun encodedEditsReadBack() {
        val edit = AiEdit("e1", 42, "Why?", listOf(AiFileChange("a.ino", null, "x"), AiFileChange("b.h", "y", "z")), "c", "r", 7)
        assertEquals(edit, AiEditHistory.decode(AiEditHistory.encode(edit)))
        assertNull(AiEditHistory.decode("""{"id":"e1","changes":[]}"""))
        assertNull(AiEditHistory.decode("""{"id":"../x","changes":[{"file":"a","after":"b"}]}"""))
    }

    @Test
    fun undoingOneEditKeepsLaterChangesElsewhere() {
        // The user changed setup() after the AI's edit; undoing the edit keeps that and takes the AI's lines out.
        val later = new.replace("pinMode(led, OUTPUT);", "pinMode(led, OUTPUT);\n  Serial.begin(115200);")
        val undone = AiRevert.undoChange(later, old, new)
        assertEquals(old.replace("pinMode(led, OUTPUT);", "pinMode(led, OUTPUT);\n  Serial.begin(115200);"), undone.text)
        assertEquals(0, undone.blocked)
        assertEquals(2, undone.undone)
    }

    @Test
    fun aChangeEditedAgainStays() {
        val later = new.replace("delay(250)", "delay(100)")
        val undone = AiRevert.undoChange(later, old, new)
        assertEquals(1, undone.blocked)
        assertEquals(1, undone.undone)
        assertTrue(undone.text.startsWith("int led = 13;\n\nvoid setup()"))
        assertTrue("delay(100)" in undone.text)
    }

    @Test
    fun undoKeepsTheFilesLineEndings() {
        val windows = new.replace("\n", "\r\n")
        assertEquals(old.replace("\n", "\r\n"), AiRevert.undoChange(windows, old, new).text)
    }

    @Test
    fun goingBackRestoresEachFileToBeforeTheChosenEdit() {
        val first = AiEdit("e1", 1, "Pin 2", listOf(AiFileChange("Blink.ino", old, new)))
        val second = AiEdit("e2", 2, "Faster", listOf(AiFileChange("Blink.ino", new, "$new// fast\n"), AiFileChange("pins.h", null, "#define X\n")))
        val edits = listOf(second, first)
        val current = mapOf("Blink.ino" to "$new// fast\n// mine\n", "pins.h" to "#define X\n")

        val back = AiRevert.plan(edits, "e1", RevertMode.GO_BACK, current)
        assertEquals(listOf("e1", "e2"), back.editIds)
        assertEquals(old, back.files.first { it.name == "Blink.ino" }.text)
        // A file the AI made stays; deleting a tab is the user's call.
        assertNull(back.files.first { it.name == "pins.h" }.text)

        val only = AiRevert.plan(edits, "e2", RevertMode.ONLY_THIS, current)
        assertEquals(listOf("e2"), only.editIds)
        assertEquals("$new// mine\n", only.files.first { it.name == "Blink.ino" }.text)

        val gone = AiRevert.plan(edits, "e1", RevertMode.ONLY_THIS, emptyMap())
        assertTrue(gone.writes.isEmpty())
    }

    @Test
    fun theDiffShowsRemovedAndAddedLines() {
        val rows = AiRevert.diff(old, new)
        assertNotNull(rows.firstOrNull { it.kind == '-' && it.text == "int led = 13;" })
        // A line that takes a removed line's place is changed; a line beyond those is added.
        assertNotNull(rows.firstOrNull { it.kind == '~' && it.text == "int led = 2;" })
        assertNotNull(rows.firstOrNull { it.kind == '+' && it.text == "int button = 4;" })
        assertNotNull(rows.firstOrNull { it.kind == '~' && it.text == "  delay(250);" })
        assertEquals(listOf('+'), AiRevert.diff("a\n", "a\nb\n").map { it.kind })
        assertEquals(listOf('-'), AiRevert.diff("a\nb\n", "a\n").map { it.kind })
        assertEquals(1 to 2, AiRevert.counts("a\nb\n", "a\nc\nd\n"))
    }
}
