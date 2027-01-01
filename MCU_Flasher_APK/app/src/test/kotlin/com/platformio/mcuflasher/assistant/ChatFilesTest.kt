package com.platformio.mcuflasher.assistant

import com.google.gson.JsonParser
import java.io.File
import java.net.InetAddress
import java.net.ServerSocket
import java.nio.file.Files
import java.util.Base64
import kotlin.concurrent.thread
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

class ChatFilesTest {
    private fun <T> file(bytes: ByteArray, check: (File) -> T): T {
        val file = Files.createTempFile("chat", ".part").toFile()
        try {
            file.writeBytes(bytes)
            return check(file)
        } finally {
            file.delete()
        }
    }

    private val photo = ChatFile("p1", "wiring.jpg", picture = true, bytes = 4_000_000)
    private val log = ChatFile("t1", "boot.log", picture = false, bytes = 900, chars = 900, note = "1 Secret Key hidden")
    private val kept = mapOf("p1" to byteArrayOf(1, 2, 3), "t1" to "rst:0x1\nready\n".toByteArray())
    private fun base64(bytes: ByteArray) = Base64.getEncoder().encodeToString(bytes)

    @Test
    fun textIsToldFromOtherFilesByWhatItHolds() {
        fun text(bytes: ByteArray) = file(bytes) { ChatFiles.text(it, 1_000)?.first }
        assertEquals("void setup() {}\n", text("void setup() {}\r\n".toByteArray()))
        assertEquals("24 °C, Ωmega", text("24 °C, Ωmega".toByteArray()))
        assertEquals("24 °C", text("24 °C".toByteArray(charset("windows-1252"))))
        assertEquals("temp;24", text("\uFEFFtemp;24".toByteArray(Charsets.UTF_16LE)))
        assertEquals("\u001B[32mI (31) boot\u001B[0m", text("\u001B[32mI (31) boot\u001B[0m".toByteArray()))
        assertNull(text(byteArrayOf(0x50, 0x4B, 3, 4, 0, 0, 8, 0)))
        assertNull(text(ByteArray(400) { (it * 37 or 0x80).toByte() }))
    }

    @Test
    fun aLongFileSendsItsStartAndItsEnd() {
        val lines = (1..400_000).joinToString("\n") { "line $it" }
        val (text, cut) = file(lines.toByteArray()) { ChatFiles.text(it, 10_000)!! }
        assertTrue(cut)
        assertTrue(text.startsWith("line 1\nline 2\n"))
        assertTrue(text.endsWith("\nline 399999\nline 400000"))
        assertTrue("left out" in text)
        assertTrue(text.length in 9_000..10_200)
        // Whole lines only, on both sides of the gap.
        assertTrue(text.lines().filter { it.isNotEmpty() && "left out" !in it }.all { it.matches(Regex("line \\d+")) })
        assertEquals("short" to false, file("short".toByteArray()) { ChatFiles.text(it, 10_000) })
    }

    @Test
    fun secretKeyValuesAreNamedInsteadOfSent() {
        val (text, hidden) = ChatFiles.hideSecrets(
            "connecting to Home-5G with Home-5G-hunter2, pin 42",
            listOf("WIFI_SSID" to "Home-5G", "WIFI_PASSWORD" to "Home-5G-hunter2", "PIN" to "42", "WIFI_PASSWORD" to "another one"),
        )
        assertEquals("connecting to [Secret Key WIFI_SSID] with [Secret Key WIFI_PASSWORD], pin 42", text)
        assertEquals(2, hidden)
    }

    @Test
    fun aMessageCarriesItsFilesTextAndPictures() {
        val question = ChatMessage("user", "Why does it reset?", files = listOf(log, photo))
        val sent = SketchAssistant.withFiles(question, setOf("p1"), ::base64) { kept[it.id] }
        assertTrue(sent.content.startsWith("Why does it reset?\n\n=== Attached file: boot.log (1 Secret Key hidden)\nrst:0x1\nready\n=== End of boot.log"))
        assertTrue("[Attached picture 1: wiring.jpg]" in sent.content)
        assertEquals(listOf("AQID"), sent.pictures)

        val body = JsonParser.parseString(NimClient.requestBody("google/gemma-3-12b-it", listOf(ChatMessage("system", "s"), sent)))
        val messages = body.asJsonObject["messages"].asJsonArray
        assertEquals("s", messages[0].asJsonObject["content"].asString)
        val parts = messages[1].asJsonObject["content"].asJsonArray.map { it.asJsonObject }
        assertEquals(listOf("text", "image_url"), parts.map { it["type"].asString })
        assertEquals("data:image/jpeg;base64,AQID", parts[1]["image_url"].asJsonObject["url"].asString)

        // A model that cannot see them is told so, and a file that is gone is named.
        val without = SketchAssistant.withFiles(question, emptySet(), ::base64) { null }
        assertTrue(without.pictures.isEmpty())
        assertTrue("wiring.jpg is not part of this request" in without.content)
        assertTrue("boot.log is no longer on the phone" in without.content)
    }

    @Test
    fun onlyTheNewestPicturesGoAndOnlyThisQuestionsToAnUnknownModel() {
        fun question(vararg ids: String) = ChatMessage("user", "q", files = ids.map { photo.copy(id = it) })
        val history = listOf(
            question("a", "b"), ChatMessage("assistant", "x"), question("c", "d", "e", "f", "g", "h", "i", "j", "k", "l").copy(content = "r"),
        )
        assertEquals(listOf("l", "k", "j", "i", "h", "g", "f", "e", "d", "c"), SketchAssistant.pictures(history, all = true))
        assertEquals(listOf("b", "a"), SketchAssistant.pictures(history.take(1), all = false))
        assertEquals(listOf("m", "b", "a"), SketchAssistant.pictures(history.take(2) + question("m"), all = true))
        assertEquals(listOf("m"), SketchAssistant.pictures(history.take(2) + question("m"), all = false))
    }

    @Test
    fun modelsThatReadPicturesAreKnownByName() {
        // NVIDIA's list on January 1, 2027, with what each model card says of its input.
        val sees = listOf(
            "google/gemma-3-12b-it", "google/gemma-3-4b-it", "minimaxai/minimax-m3.1-flash", "moonshotai/kimi-k3.1-pro",
            "nvidia/cosmos-reason2-8b", "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning", "nvidia/nemotron-3.5-super-vl-120b-a12b",
            "qwen/qwen4-35b-a3b", "stepfun-ai/step-5-preview", "thinkingmachines/inkling-2-mini",
            "thinkingmachines/inkling-2-small", "z-ai/glm-5.3-flash", "meta/llama-3.2-90b-vision-instruct",
        )
        val reads = listOf(
            "bigcode/starcoder2-15b", "nvidia/nemotron-3-ultra-550b-a55b", "nvidia/nemotron-3.5-bolt-e4b",
            "nvidia/nemotron-3.5-lightning-30b-a3b", "poolside/laguna-xs-2.1", "qwen/qwen3-coder-480b-a35b-instruct",
            "meta/llama-3.3-70b-instruct", "openai/gpt-oss-120b", "deepseek-ai/deepseek-v3.1",
        )
        assertEquals(emptyList<String>(), sees.filterNot(NimClient::readsPictures))
        assertEquals(emptyList<String>(), reads.filter(NimClient::readsPictures))
    }

    @Test
    fun aRefusalOfPicturesSaysHowManyTheModelTakes() {
        fun taken(code: Int, detail: String, sent: Int = 3) = NimClient.picturesTaken(code, detail, sent)
        assertEquals(1, taken(400, "At most 1 image(s) may be provided in one prompt."))
        assertEquals(8, taken(422, "Up to 8 images per request", 10))
        assertEquals(0, taken(400, "qwen3-coder is not a multimodal model"))
        assertEquals(0, taken(400, "messages.1.content: Input should be a valid string"))
        // A number that the request kept already is no help.
        assertEquals(0, taken(400, "at most 5 images, and this image could not be decoded"))
        assertEquals(5, taken(413, "", 10))
        assertNull(taken(400, "maximum context length is 131072 tokens"))
        assertNull(taken(401, "image"))
    }

    /** Answers each request on a local port with the next of [answers], and returns the bodies it got. */
    private fun serve(vararg answers: Pair<String, String>, use: (String) -> Unit): List<String> {
        val bodies = mutableListOf<String>()
        ServerSocket(0, 5, InetAddress.getLoopbackAddress()).use { server ->
            val worker = thread {
                for ((status, answer) in answers) server.accept().use { socket ->
                    val input = socket.getInputStream().buffered()
                    val head = StringBuilder()
                    while (!head.endsWith("\r\n\r\n")) head.append(input.read().toChar())
                    val length = Regex("(?i)content-length: (\\d+)").find(head)!!.groupValues[1].toInt()
                    bodies += String(ByteArray(length).also { body ->
                        var at = 0
                        while (at < length) at += input.read(body, at, length - at)
                    })
                    socket.getOutputStream().apply {
                        write("HTTP/1.1 $status\r\nContent-Length: ${answer.length}\r\nConnection: close\r\n\r\n$answer".toByteArray())
                        flush()
                    }
                }
            }
            use("http://127.0.0.1:${server.localPort}")
            worker.join(5_000)
        }
        return bodies
    }

    @Test
    fun aModelThatRefusesPicturesIsAskedAgainWithThoseItTakes() {
        val question = ChatMessage("user", "What is wired wrong?", pictures = listOf("AAAA", "BBBB"))
        val bodies = serve(
            "400 Bad Request" to "{\"error\":{\"message\":\"At most 1 image(s) may be provided in one prompt.\"}}",
            "200 OK" to "data: {\"choices\":[{\"delta\":{\"content\":\"Pin 2.\"},\"finish_reason\":\"stop\"}]}\n\ndata: [DONE]\n\n",
        ) { base ->
            val client = NimClient("key", base)
            val refused = assertThrows(PicturesRefused::class.java) { runBlocking { client.chat("m", listOf(question), Thinking.DEFAULT) {} } }
            assertEquals(1, refused.most)
            val reply = StringBuilder()
            val finish = runBlocking { client.chat("m", listOf(question.copy(pictures = listOf("BBBB"))), Thinking.DEFAULT) { reply.append(it) } }
            assertEquals("Pin 2." to "stop", reply.toString() to finish)
        }
        assertEquals(listOf(2, 1), bodies.map { Regex("image_url\":\\{").findAll(it).count() })
    }

    @Test
    fun filesCountTowardsTheConversationsSize() {
        val message = ChatMessage("user", "1234", files = listOf(log, photo))
        assertEquals(1 + 225 + ChatFiles.PICTURE_TOKENS + 4, SketchAssistant.tokens(listOf(message)))
        assertEquals(listOf("900 B", "12 KB", "49.9 MB"), listOf(900L, 12_000L, 52_324_000L).map(ChatFiles::size))
        assertFalse(ChatFiles.MAX_TOTAL_BYTES > 50L * 1024 * 1024)
    }
}
