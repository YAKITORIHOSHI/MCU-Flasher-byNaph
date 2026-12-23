package com.platformio.mcuflasher.assistant

import java.io.File
import java.nio.file.Files
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class AssistantHistoryTest {
    @Test
    fun eachSketchKeepsItsOwnConversations() {
        val root = Files.createTempDirectory("history").toFile()
        try {
            val history = AssistantHistory(root)
            val first = history.newId()
            history.save("me", "Blink", first, listOf(ChatMessage("user", "Why is the LED off?"), ChatMessage("assistant", "Pin 2.")))
            val second = history.newId()
            history.save("me", "Blink", second, listOf(ChatMessage("user", "Add a button")))
            history.save("me", "Rover", history.newId(), listOf(ChatMessage("user", "Motors")))
            // A conversation with no question yet is not kept.
            history.save("me", "Blink", history.newId(), emptyList())

            assertEquals(setOf(first, second), history.list("me", "Blink").map { it.id }.toSet())
            assertEquals("Why is the LED off?", history.load("me", "Blink", first)?.title)
            assertEquals(1, history.list("me", "Rover").size)
            assertTrue(history.list("someone else", "Blink").isEmpty())

            history.delete("me", "Blink", first)
            assertNull(history.load("me", "Blink", first))
            history.rename("me", "Blink", "Blinker")
            assertEquals(listOf(second), history.list("me", "Blinker").map { it.id })
            history.deleteAll("me", "Blinker")
            assertTrue(history.list("me", "Blinker").isEmpty())
            assertEquals(1, history.list("me", "Rover").size)
        } finally {
            root.deleteRecursively()
        }
    }

    @Test
    fun conversationsRoundTripWithoutReflection() {
        val messages = listOf(
            ChatMessage("user", "Make it blink faster"),
            ChatMessage("assistant", "```edit file=Blink.ino\n<<<<<<< SEARCH\ndelay(1000);\n=======\ndelay(250);\n>>>>>>> REPLACE\n```", applied = true, note = "Applied to Blink.ino."),
            ChatMessage(SketchAssistant.SUMMARY_ROLE, "Earlier: LED on pin 2."),
        )
        val conversation = Conversation("cabc123", "Make it blink faster", 10L, 20L, messages)
        val back = AssistantHistory.decode(AssistantHistory.encode(conversation))
        assertEquals(conversation, back)
        // Every message comes back as a ChatMessage, which the history list counts without a cast failure.
        assertEquals(1, back!!.messages.count { it.role == "assistant" })
    }

    @Test
    fun damagedOrShrunkFilesAreSkipped() {
        val root = Files.createTempDirectory("history").toFile()
        try {
            val history = AssistantHistory(root)
            val good = history.newId()
            history.save("me", "Blink", good, listOf(ChatMessage("user", "Hello")))
            val folder = root.walkTopDown().first { it.isFile && it.name == "$good.json" }.parentFile!!
            // What the shrunk release build wrote: renamed fields, which a field-by-field read does not mistake for a conversation.
            File(folder, "cold1.json").writeText("""{"a":"cold1","b":"Hi","c":1,"d":2,"e":[{"a":"user","b":"Hi"}]}""")
            File(folder, "cbad2.json").writeText("""{"id":"cbad2","messages":"not a list"}""")
            File(folder, "cbad3.json").writeText("{ not json")
            File(folder, "cbad4.json").writeText("""{"id":"cbad4","updatedAt":"soon","messages":[{"role":{},"content":"x"},{"role":"user","content":"kept"}]}""")

            val listed = history.list("me", "Blink")
            assertEquals(setOf(good, "cbad4"), listed.map { it.id }.toSet())
            assertEquals("kept", history.load("me", "Blink", "cbad4")?.title)
            assertNull(history.load("me", "Blink", "cold1"))
        } finally {
            root.deleteRecursively()
        }
    }
}
