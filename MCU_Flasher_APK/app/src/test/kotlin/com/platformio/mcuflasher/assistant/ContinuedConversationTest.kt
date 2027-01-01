package com.platformio.mcuflasher.assistant

import java.io.File
import java.nio.file.Files
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class ContinuedConversationTest {
    private val log = ChatFile("t1", "boot.log", picture = false, bytes = 14, chars = 14)
    private val photo = ChatFile("p1", "wiring.jpg", picture = true, bytes = 4_000)

    private fun history(check: (AssistantHistory, File) -> Unit) {
        val root = Files.createTempDirectory("history").toFile()
        try {
            check(AssistantHistory(root), root)
        } finally {
            root.deleteRecursively()
        }
    }

    @Test
    fun everyConversationHasAnIdOfTheSameForm() {
        val form = Regex("mc-flshr-AI-[A-Z0-9]{16}")
        val made = List(200) { ConversationId.new() }
        assertTrue(made.all(form::matches))
        assertEquals(made.size, made.toSet().size)
        assertEquals(made.first(), ConversationId.of(made.first()))
        // A conversation from before keeps one ID for good, unlike any other's.
        val old = ConversationId.of("cmabc12f3de4567")
        assertTrue(form.matches(old))
        assertEquals(old, ConversationId.of("cmabc12f3de4567"))
        assertNotEquals(old, ConversationId.of("cmabc12f3de4568"))
    }

    @Test
    fun idsAreFoundInAMessageHoweverTheyAreTyped() {
        assertEquals(
            listOf("mc-flshr-AI-ABCDEFGH12345678", "mc-flshr-AI-SHORT"),
            ConversationId.mentioned(
                "Continue mc-flshr-AI-ABCDEFGH12345678, please (MC-FLSHR-ai-abcdefgh12345678) and `mc-flshr-AI-short`.",
            ),
        )
        assertEquals(emptyList<String>(), ConversationId.mentioned("Flash the mc-flshr sketch, xmc-flshr-AI-ABCDEFGH12345678"))
    }

    @Test
    fun aConversationIsFoundInAnySketchOfTheAccountAlone() = history { history, root ->
        val id = history.newId()
        history.save("me", "Rover", id, listOf(ChatMessage("user", "Motors")))
        history.save("me", "Blink", history.newId(), listOf(ChatMessage("user", "LED")))
        assertEquals("Motors", history.find("me", id)?.conversation?.title)
        assertEquals("Rover", history.find("me", id)?.conversation?.sketch)
        assertNull(history.find("someone else", id))
        assertNull(history.find("me", "mc-flshr-AI-SHORT"))
        // One saved by the app before these IDs, under its old file name.
        val folder = root.walkTopDown().first { it.name == "$id.json" }.parentFile!!
        File(folder, "cm1old2.json").writeText(
            """{"id":"cm1old2","title":"Servo","createdAt":1,"updatedAt":2,"messages":[{"role":"user","content":"Servo"}]}""",
        )
        assertEquals("cm1old2", history.find("me", ConversationId.of("cm1old2"))?.conversation?.id)
        assertEquals("Servo", history.load("me", "Rover", "cm1old2")?.title)
    }

    @Test
    fun attachedFilesStayWithTheirConversation() = history { history, root ->
        val id = history.newId()
        val question = ChatMessage("user", "Why?", files = listOf(log.copy(note = "start and end only"), photo))
        history.putFile("me", "Blink", id, AttachedFile(log, "ready\n".toByteArray()))
        history.putFile("me", "Blink", id, AttachedFile(photo, byteArrayOf(9)))
        history.save("me", "Blink", id, listOf(question))
        assertEquals(listOf(question), history.load("me", "Blink", id)?.messages)
        assertEquals(1, history.list("me", "Blink").size)
        assertArrayEquals("ready\n".toByteArray(), history.find("me", id)?.file("t1"))
        assertNull(history.file("me", "Blink", id, "../$id"))
        history.rename("me", "Blink", "Blinker")
        assertArrayEquals(byteArrayOf(9), history.file("me", "Blinker", id, "p1"))
        history.delete("me", "Blinker", id)
        assertTrue(root.walkTopDown().none { it.isFile })
    }

    @Test
    fun aContinuedConversationBringsItsMessagesAndFiles() {
        val conversation = Conversation(
            "mc-flshr-AI-ABCDEFGH12345678", "Why does it reset?", 1, 2,
            listOf(
                ChatMessage("user", "folded away"), ChatMessage(SketchAssistant.SUMMARY_ROLE, "- the LED is on pin 2"),
                ChatMessage("user", "Why does it reset?", files = listOf(log, photo)),
                ChatMessage("assistant", "<think>hm</think>The supply is weak."),
            ),
            sketch = "Rover",
        )
        val message = SketchAssistant.continuing(conversation.id, conversation) { "rst:0x1\nready" }
        assertEquals(SketchAssistant.CONTINUED_ROLE, message.role)
        assertEquals("mc-flshr-AI-ABCDEFGH12345678 · Why does it reset? · 3 messages", message.note)
        for (part in listOf("about the sketch Rover", "- the LED is on pin 2", "=== Attached file: boot.log\nrst:0x1\nready", "[Attached: wiring.jpg]",
            "Assistant:\nThe supply is weak.")) assertTrue(part, part in message.content)
        assertFalse("folded away" in message.content || "hm</think>" in message.content)

        // It rides in the system prompt of the conversation that named it, never as a turn of its own.
        val here = listOf(ChatMessage("user", "Go on with mc-flshr-AI-ABCDEFGH12345678"), message)
        val prompt = SketchAssistant.systemPrompt(
            "Blink.ino", null, "Blink.ino", listOf("Blink.ino" to ""), emptyList(), continued = SketchAssistant.continued(here),
        )
        assertTrue("The supply is weak." in prompt && "continue it here" in prompt)
        assertEquals(listOf("system", "user"), SketchAssistant.conversation(prompt, here).map { it.role })
        // A conversation that continues this one in turn still knows the first.
        val second = Conversation("mc-flshr-AI-BBBBBBBB12345678", "Go on", 1, 2, here + ChatMessage("assistant", "Done."))
        assertTrue("The supply is weak." in SketchAssistant.continuing(second.id, second) { null }.content)
        // And a summary of this chat is made from it too.
        val long = here + (1..6).map { ChatMessage(if (it % 2 == 0) "user" else "assistant", "m$it") }
        assertTrue("The supply is weak." in SketchAssistant.compactionRequest(long).last().content)
    }

    @Test
    fun aVeryLongConversationBringsItsNewestMessages() {
        val messages = (1..40).map { ChatMessage(if (it % 2 == 0) "assistant" else "user", "message $it " + "x".repeat(10_000)) }
        val text = SketchAssistant.continuing("id", Conversation("id", "t", 1, 2, messages)) { null }.content
        assertTrue(text.length < SketchAssistant.CONTINUED_CHARS + 1_000)
        assertTrue("message 40 " in text && "message 20 " in text)
        assertFalse("message 1 " in text)
        assertTrue(Regex("\\[\\d+ older messages are left out]").containsMatchIn(text))
    }
}
