package com.platformio.mcuflasher.assistant

import com.google.gson.JsonParser
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Test

class SketchAssistantTest {
    @Test
    fun replyFilesComeFromClosedNamedBlocksAndTheLastCopyWins() {
        val reply = """
            <think>Which pin?</think>Use GPIO 2.

            ```cpp file=Blink.ino
            void setup() {}
            ```
            An example only:
            ```cpp
            int x;
            ```
            ```cpp file="led.h"
            #pragma once
            ```
            ```cpp file=Blink.ino
            void loop() {}
            ```
        """.trimIndent()
        assertEquals(
            listOf(FileEdit("Blink.ino", "void loop() {}"), FileEdit("led.h", "#pragma once")),
            SketchAssistant.fileEdits(reply).sortedBy { it.name },
        )
        val parts = SketchAssistant.parts(reply)
        assertEquals(ReplyPart("Use GPIO 2.", false), parts.first())
        assertEquals(ReplyPart("int x;", true, null), parts[3])
    }

    @Test
    fun aBlockCutOffByTheLengthLimitIsNeverApplied() {
        val reply = "Here it is:\n```cpp file=Blink.ino\nvoid setup() {\n  pinMode("
        assertEquals(emptyList<FileEdit>(), SketchAssistant.fileEdits(reply))
        val block = SketchAssistant.parts(reply).last()
        assertTrue(block.code)
        assertFalse(block.complete)
    }

    @Test
    fun unfinishedThinkingShowsNothingYet() {
        assertEquals("", SketchAssistant.visible("<think>Let me look at the pins"))
        assertEquals("Done.", SketchAssistant.visible("<think>a</think>\n\nDone."))
    }

    @Test
    fun theSystemPromptCarriesEveryTabAndSkipsTooLongFiles() {
        val long = "x".repeat(SketchAssistant.SKETCH_TEXT_LIMIT + 1)
        val prompt = SketchAssistant.systemPrompt(
            "Blink.ino", "ESP32 Dev Module", "led.h",
            listOf("Blink.ino" to "void setup() {}", "led.h" to "#define LED 2", "big.h" to long),
            listOf("# Skill: pins"),
        )
        assertTrue("=== Blink.ino\nvoid setup() {}" in prompt)
        assertTrue("=== led.h\n#define LED 2" in prompt)
        assertTrue("=== big.h (" in prompt)
        assertFalse(long in prompt)
        assertTrue("# Skill: pins" in prompt)
        assertTrue("Board selected in the app: ESP32 Dev Module" in prompt)
    }

    @Test
    fun theConversationSendsRecentHistoryWithoutThinking() {
        val history = (1..20).map { ChatMessage(if (it % 2 == 0) "assistant" else "user", "<think>t</think>m$it") }
        val messages = SketchAssistant.conversation("system", history)
        assertEquals("system", messages.first().role)
        assertEquals(SketchAssistant.HISTORY_LIMIT + 1, messages.size)
        assertEquals("m20", messages.last().content)
        // A reply that only thought is not sent back as an empty turn.
        val thinkingOnly = SketchAssistant.conversation("system", listOf(ChatMessage("user", "q"), ChatMessage("assistant", "<think>hm")))
        assertEquals(listOf("system", "user"), thinkingOnly.map { it.role })
    }

    @Test
    fun streamLinesYieldTextAndTheEnd() {
        assertEquals("Hi", NimClient.streamText("""data: {"choices":[{"delta":{"content":"Hi"}}]}"""))
        assertNull(NimClient.streamText("""data: {"choices":[{"delta":{"role":"assistant"}}]}"""))
        assertNull(NimClient.streamText("""data: {"choices":[{"delta":{"content":null}}]}"""))
        assertNull(NimClient.streamText(": keep-alive"))
        assertNull(NimClient.streamText("data: not json"))
        assertSame(NimClient.STREAM_END, NimClient.streamText("data: [DONE]"))
    }

    @Test
    fun modelListKeepsChatModelsAndPrefersACoder() {
        val body = """{"data":[{"id":"nvidia/nv-embedqa-e5-v5"},{"id":"meta/llama-3.3-70b-instruct"},
            {"id":"qwen/qwen2.5-coder-32b-instruct"},{"id":"meta/llama-guard-4-12b"},{"id":"meta/llama-3.3-70b-instruct"}]}"""
        val models = NimClient.chatModels(body)
        assertEquals(listOf("meta/llama-3.3-70b-instruct", "qwen/qwen2.5-coder-32b-instruct"), models)
        assertEquals("qwen/qwen2.5-coder-32b-instruct", NimClient.defaultModel(models))
        assertEquals("a/b", NimClient.defaultModel(listOf("a/b")))
        assertNull(NimClient.defaultModel(emptyList()))
    }

    @Test
    fun requestsStreamAndErrorsReadPlainly() {
        val body = JsonParser.parseString(NimClient.requestBody("m", listOf(ChatMessage("user", "hi \"there\"")))).asJsonObject
        assertTrue(body["stream"].asBoolean)
        assertEquals("hi \"there\"", body["messages"].asJsonArray[0].asJsonObject["content"].asString)
        assertTrue(NimClient.errorMessage(401, "").contains("API key"))
        assertEquals("NVIDIA answered 500: busy", NimClient.errorMessage(500, """{"detail":"busy"}"""))
        assertEquals("NVIDIA answered 502.", NimClient.errorMessage(502, "<html>"))
    }

    @Test
    fun eachModelFamilyGetsItsOwnThinkingSwitch() {
        fun body(model: String, level: Thinking) =
            JsonParser.parseString(NimClient.requestBody(model, listOf(ChatMessage("user", "hi")), level)).asJsonObject
        assertEquals(listOf(Thinking.DEFAULT, Thinking.LOW, Thinking.MEDIUM, Thinking.HIGH), NimClient.thinkingLevels("openai/gpt-oss-120b"))
        assertEquals(listOf(Thinking.DEFAULT, Thinking.OFF, Thinking.ON), NimClient.thinkingLevels("deepseek-ai/deepseek-v3.1"))
        assertEquals(listOf(Thinking.DEFAULT), NimClient.thinkingLevels("deepseek-ai/deepseek-r1"))
        assertEquals(listOf(Thinking.DEFAULT), NimClient.thinkingLevels("qwen/qwen3-coder-480b-a35b-instruct"))

        assertEquals("high", body("openai/gpt-oss-120b", Thinking.HIGH)["reasoning_effort"].asString)
        assertFalse(body("deepseek-ai/deepseek-v3.1", Thinking.OFF)["chat_template_kwargs"].asJsonObject["thinking"].asBoolean)
        val ultra = body("nvidia/nemotron-3-ultra-550b-a55b", Thinking.MEDIUM)
        assertTrue(ultra["chat_template_kwargs"].asJsonObject["enable_thinking"].asBoolean)
        assertTrue(ultra["chat_template_kwargs"].asJsonObject["medium_effort"].asBoolean)
        assertEquals(8192, ultra["max_tokens"].asInt)
        // Default sends no setting at all, so the model behaves as NVIDIA serves it.
        val plain = body("nvidia/nemotron-3-ultra-550b-a55b", Thinking.DEFAULT)
        assertFalse(plain.has("chat_template_kwargs") || plain.has("reasoning_effort"))
        assertEquals(4096, plain["max_tokens"].asInt)
    }
}
