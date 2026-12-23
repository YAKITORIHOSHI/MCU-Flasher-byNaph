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
        assertTrue("```library" in prompt)
        val python = SketchAssistant.systemPrompt(
            "main.py", "ESP32 Dev Module", "main.py", listOf("main.py" to "print(1)"), emptyList(), pythonSketch = true,
        )
        assertTrue("```python file=main.py" in python && "MicroPython only" in python)
        assertFalse("```library" in python || "src/h" in python)
    }

    @Test
    fun theConversationSendsEverythingSinceTheLastSummaryWithoutThinking() {
        val history = listOf(ChatMessage("user", "old"), ChatMessage(SketchAssistant.SUMMARY_ROLE, "- asked about pins")) +
            (1..20).map { ChatMessage(if (it % 2 == 0) "assistant" else "user", "<think>t</think>m$it") }
        val messages = SketchAssistant.conversation("system", history)
        assertEquals("system", messages.first().role)
        assertEquals(21, messages.size)
        assertEquals("m20", messages.last().content)
        assertEquals("- asked about pins", SketchAssistant.summary(history))
        // A reply that only thought is not sent back as an empty turn.
        val thinkingOnly = SketchAssistant.conversation("system", listOf(ChatMessage("user", "q"), ChatMessage("assistant", "<think>hm")))
        assertEquals(listOf("system", "user"), thinkingOnly.map { it.role })
    }

    @Test
    fun compactionStartsAt400kTokensAndKeepsTheNewestMessages() {
        val small = (1..10).map { ChatMessage(if (it % 2 == 0) "assistant" else "user", "m$it") }
        assertFalse(SketchAssistant.needsCompaction("system", small))
        val big = (1..10).map { ChatMessage(if (it % 2 == 0) "assistant" else "user", "x".repeat(170_000)) }
        assertTrue(SketchAssistant.needsCompaction("system", big))
        assertEquals(big.size - SketchAssistant.KEEP_AFTER_COMPACTION, SketchAssistant.compactionCut(big))
        val request = SketchAssistant.compactionRequest(big)
        assertEquals(listOf("system", "user"), request.map { it.role })
        assertTrue(request[1].content.length < 6 * 6_100 + 200)
    }

    @Test
    fun editBlocksChangeOnlyTheMatchedLines() {
        val reply = """
            I renamed the pin.
            ```edit file=Blink.ino
            <<<<<<< SEARCH
              pinMode(2, OUTPUT);
            =======
              pinMode(LED, OUTPUT);
            >>>>>>> REPLACE
            ```
        """.trimIndent()
        val source = "void setup() {\n\tpinMode(2, OUTPUT);  \n}\n"
        assertTrue(SketchAssistant.changesFiles(reply))
        assertEquals(emptyList<FileEdit>(), SketchAssistant.fileEdits(reply))
        val plan = SketchAssistant.plan(reply, listOf("Blink.ino" to source))
        // The model's indentation differed; the line still matched, kept the file's tab, and only it changed.
        assertEquals("void setup() {\n\tpinMode(LED, OUTPUT);\n}\n", plan.updated["Blink.ino"])
        assertEquals(emptyList<String>(), plan.problems)
    }

    @Test
    fun anEditThatMatchesNowhereOrTwiceLeavesTheFileAlone() {
        assertNull(SketchAssistant.replaceOnce("a\nb\n", TextChange("c", "d")))
        assertNull(SketchAssistant.replaceOnce("x\nx\n", TextChange("x", "y")))
        assertEquals("a\nz\n", SketchAssistant.replaceOnce("a\nb\n", TextChange("b", "z")))
        val reply = "```edit file=Blink.ino\n<<<<<<< SEARCH\nmissing\n=======\nnew\n>>>>>>> REPLACE\n```"
        val plan = SketchAssistant.plan(reply, listOf("Blink.ino" to "void loop() {}\n"))
        assertTrue(plan.updated.isEmpty())
        assertEquals(1, plan.problems.size)
    }

    @Test
    fun aWholeFileForANewNameCreatesATab() {
        val reply = "```cpp file=led.h\n#pragma once\n```"
        val plan = SketchAssistant.plan(reply, listOf("Blink.ino" to "void setup() {}\n"))
        assertEquals(listOf(FileEdit("led.h", "#pragma once\n")), plan.created)
        assertTrue(plan.updated.isEmpty())
    }

    @Test
    fun thinkingIsShownApartFromTheAnswer() {
        val reply = "<think>Check the pin.</think>Use GPIO 2."
        assertEquals("Check the pin.", SketchAssistant.thoughts(reply))
        assertEquals("Use GPIO 2.", SketchAssistant.visible(reply))
        assertTrue(SketchAssistant.stillThinking("<think>Hm"))
        val piece = NimClient.streamPiece("""data: {"choices":[{"delta":{"reasoning_content":"why"}}]}""")
        assertEquals("why", piece?.reasoning)
        assertNull(piece?.content)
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
        val roomy = JsonParser.parseString(NimClient.requestBody("meta/llama-3.3-70b-instruct", emptyList(), roomy = true)).asJsonObject
        assertEquals(NimClient.ROOMY_OUTPUT, roomy["max_tokens"].asInt)
    }

    @Test
    fun theEndOfAReplySaysWhyItStopped() {
        val cut = NimClient.streamPiece("""data: {"choices":[{"delta":{},"finish_reason":"length"}]}""")
        assertEquals("length", cut?.finish)
        assertNull(cut?.content)
        assertEquals("stop", NimClient.streamPiece("""data: {"choices":[{"finish_reason":"stop"}]}""")?.finish)
        assertNull(NimClient.streamPiece("""data: {"choices":[{"delta":{"content":"x"},"finish_reason":null}]}""")?.finish)
    }

    @Test
    fun librariesInstallOnlyWhenTheUserAsked() {
        val reply = "<think>ok</think>Installing it.\n\n```library\nArduinoJson\n- FastLED@3.7.0\nArduinoJson\n```\n"
        assertEquals(listOf("ArduinoJson", "FastLED@3.7.0"), SketchAssistant.libraryRequests(reply, "Please install ArduinoJson and FastLED"))
        assertEquals(listOf("ArduinoJson", "FastLED@3.7.0"), SketchAssistant.libraryRequests(reply, "download the library for the LEDs"))
        assertTrue(SketchAssistant.libraryRequests(reply, "make the LED blink faster").isEmpty())
        assertTrue(SketchAssistant.libraryRequests("No block here.", "install ArduinoJson").isEmpty())
    }

    @Test
    fun aReplyCutInsideAnEditNamesItsFile() {
        assertEquals("Blink.ino", SketchAssistant.unfinishedFile("Done.\n```edit file=Blink.ino\n<<<<<<< SEARCH\n  delay(1000);"))
        assertNull(SketchAssistant.unfinishedFile("```cpp file=Blink.ino\nvoid setup() {}\n```\n"))
        assertNull(SketchAssistant.unfinishedFile("```cpp\nint x;"))
    }

    @Test
    fun aFlavourBlockChangesOptionsOnlyWhenTheUserAskedAboutThem() {
        val reply = "Done.\n```flavour\nCPUFreq=80\n- PartitionScheme: huge_app\ncpufreq=160\n```\n"
        val request = SketchAssistant.flavourRequest(reply, "Set the CPU to 80 MHz and use a bigger app partition")
        assertEquals(FlavourRequest(false, listOf("CPUFreq" to "80", "PartitionScheme" to "huge_app")), request)
        assertNull(SketchAssistant.flavourRequest(reply, "make the LED blink faster"))
        assertNull(SketchAssistant.flavourRequest("No block here.", "change the Flavour"))
        assertEquals(
            FlavourRequest(true, emptyList()),
            SketchAssistant.flavourRequest("```flavour\nrestore\n```", "put the Flavour back to default"),
        )
        val prompt = SketchAssistant.systemPrompt("Blink.ino", "ESP32", "Blink.ino", emptyList(), emptyList(),
            flavour = "- CPUFreq (CPU Frequency): current 240, default 240; choices 240=240MHz, 80=80MHz")
        assertTrue(prompt.contains("```flavour"))
        assertTrue(prompt.contains("CPUFreq (CPU Frequency)"))
        assertFalse(SketchAssistant.systemPrompt("Blink.ino", "Uno", "Blink.ino", emptyList(), emptyList()).contains("```flavour"))
    }
}
