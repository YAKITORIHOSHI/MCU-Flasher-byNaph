package com.platformio.mcuflasher.assistant

import com.google.gson.JsonArray
import com.google.gson.JsonObject
import com.google.gson.JsonParser
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL
import java.util.Locale
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.awaitCancellation
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/** A chat message; [note] says what applying an assistant reply's edits did. */
internal data class ChatMessage(
    val role: String,
    val content: String,
    val applied: Boolean = false,
    val note: String? = null,
    /** The files the user attached to it. */
    val files: List<ChatFile> = emptyList(),
    /** The attached pictures as Base64 JPEGs, only in a message on its way to the model. */
    val pictures: List<String> = emptyList(),
)

/** The model did not take a request's pictures; [most] is how many it takes, 0 when it said no number. */
internal class PicturesRefused(val most: Int, message: String) : IOException(message)

/** One streamed event: part of the answer, part of the model's thinking, and why the reply ended, when it did. */
internal class StreamPiece(val content: String?, val reasoning: String?, val finish: String? = null)

/** How long a model reasons before it answers; DEFAULT sends no setting, so the model works as NVIDIA serves it. */
internal enum class Thinking(val label: String) { DEFAULT("Default"), OFF("Off"), ON("On"), LOW("Low"), MEDIUM("Medium"), HIGH("High") }

/** NVIDIA NIM's OpenAI-compatible API at build.nvidia.com, with the user's own key. */
internal class NimClient(private val apiKey: String, private val base: String = "https://integrate.api.nvidia.com/v1") {

    /** The chat models this key can use, by ID, read fresh from NVIDIA each time. */
    suspend fun models(): List<String> = withContext(Dispatchers.IO) {
        val connection = open("$base/models")
        try {
            checkStatus(connection)
            chatModels(connection.inputStream.bufferedReader().use { it.readText() })
        } finally {
            connection.disconnect()
        }
    }

    /**
     * Streams the reply to [messages]: [onText] gets each piece as NVIDIA sends it. Returns why the reply ended as
     * NVIDIA says it (`length` when it ran out of output tokens), or null when it did not say.
     */
    suspend fun chat(
        model: String, messages: List<ChatMessage>, thinking: Thinking, onText: suspend (String) -> Unit,
    ): String? = coroutineScope {
        var connection = open("$base/chat/completions")
        val pictures = messages.sumOf { it.pictures.size }
        // A blocked socket read ignores cancellation; closing the connection ends it when the user taps Stop.
        val closer = launch(Dispatchers.IO) {
            try {
                awaitCancellation()
            } finally {
                connection.disconnect()
            }
        }
        try {
            withContext(Dispatchers.IO) {
                // A roomy output limit first, so thinking and long edits fit; a model that refuses it gets the old one.
                if (!send(connection, requestBody(model, messages, thinking, roomy = true), allowSmaller = true, pictures)) {
                    connection.disconnect()
                    connection = open("$base/chat/completions")
                    send(connection, requestBody(model, messages, thinking), allowSmaller = false, pictures)
                }
                // NIM streams a reasoning model's thinking in reasoning_content; it is kept inside <think> tags,
                // the form other reasoning models write inline, so the chat can show it apart from the answer.
                var thinkingOpen = false
                var finish: String? = null
                connection.inputStream.bufferedReader().useLines { lines ->
                    for (line in lines) {
                        ensureActive()
                        val piece = streamPiece(line) ?: continue
                        if (piece === END_PIECE) break
                        piece.finish?.let { finish = it }
                        piece.reasoning?.let {
                            onText(if (thinkingOpen) it else "<think>$it")
                            thinkingOpen = true
                        }
                        piece.content?.let {
                            onText(if (thinkingOpen) "</think>$it" else it)
                            thinkingOpen = false
                        }
                    }
                }
                if (thinkingOpen) onText("</think>")
                finish
            }
        } finally {
            closer.cancel()
        }
    }

    /**
     * Posts [body] on [connection]. False when [allowSmaller] and NVIDIA refused the request's output limit, so the
     * caller can ask again with a smaller one; any other refusal throws, [PicturesRefused] when it is about the
     * request's [pictures].
     */
    private fun send(connection: HttpURLConnection, body: String, allowSmaller: Boolean, pictures: Int): Boolean {
        connection.requestMethod = "POST"
        connection.doOutput = true
        connection.setRequestProperty("Content-Type", "application/json")
        connection.setRequestProperty("Accept", "text/event-stream")
        connection.outputStream.use { it.write(body.toByteArray()) }
        val code = connection.responseCode
        if (code in 200..299) return true
        val detail = connection.errorStream?.bufferedReader()?.use { it.readText() }.orEmpty()
        if (allowSmaller && (code == 400 || code == 422) && tokenLimit.containsMatchIn(detail)) return false
        if (pictures > 0) picturesTaken(code, detail, pictures)?.let { throw PicturesRefused(it, errorMessage(code, detail)) }
        throw IOException(errorMessage(code, detail))
    }

    private fun open(url: String) = (URL(url).openConnection() as HttpURLConnection).apply {
        connectTimeout = 20_000
        readTimeout = 180_000
        setRequestProperty("Authorization", "Bearer $apiKey")
    }

    private fun checkStatus(connection: HttpURLConnection) {
        val code = connection.responseCode
        if (code in 200..299) return
        val detail = connection.errorStream?.bufferedReader()?.use { it.readText() }.orEmpty()
        throw IOException(errorMessage(code, detail))
    }

    companion object {
        val STREAM_END = String(charArrayOf('\u0000'))

        // Models NVIDIA lists that do not chat: embeddings, rerankers, speech, image generation, safety filters.
        private val notChat = Regex(
            "embed|rerank|reward|clip|parakeet|whisper|canary|tts|asr|sdxl|diffusion|flux|retriever|ocr|guard|safety|bge|detector|pii",
            RegexOption.IGNORE_CASE,
        )

        // Coding models first, when this key offers them; otherwise the list's first.
        private val preferred = listOf(
            "qwen/qwen3-coder-480b-a35b-instruct", "qwen/qwen2.5-coder-32b-instruct", "meta/llama-3.3-70b-instruct",
            "meta/llama-3.1-70b-instruct", "mistralai/codestral-22b-instruct-v0.1",
        )

        fun defaultModel(models: List<String>): String? = preferred.firstOrNull(models::contains) ?: models.firstOrNull()

        private val tokenLimit = Regex("token", RegexOption.IGNORE_CASE)
        /** Output tokens asked for first; a model that refuses so many gets [SMALL_OUTPUT] (or twice that with thinking). */
        const val ROOMY_OUTPUT = 16_384
        private const val SMALL_OUTPUT = 4096

        private val alwaysThinking = Regex("deepseek-r1|thinking|qwq", RegexOption.IGNORE_CASE)
        private val deepseekSwitch = Regex("deepseek-v3\\.[1-9]|deepseek-v4", RegexOption.IGNORE_CASE)

        /**
         * Models that take pictures, by the names their makers give such models: NVIDIA's list does not say which do.
         * Checked against the model cards at build.nvidia.com in January 2027.
         */
        private val seesPictures = Regex(
            "vision|multimodal|omni|pixtral|paligemma|kosmos|fuyu|vila|neva|vlm|[-_.]vl([-_.]|$)|\\dv([-_.]|$)|" +
                "gemma-[34]|llama-4|ministral|mistral-(small|medium|large)-[34]|kimi-k(2\\.[5-9]|[3-9])|" +
                "qwen(3\\.[5-9]|[4-9])|minimax-m[3-9]|step-[3-9]|inkling|glm-(5\\.[3-9]|[6-9])|cosmos-reason",
            RegexOption.IGNORE_CASE,
        )
        private val textOnly = Regex("coder|gemma-3-(1b|270m)", RegexOption.IGNORE_CASE)

        /** Whether [model] is known to take pictures; another one may still do. */
        fun readsPictures(model: String) = seesPictures.containsMatchIn(model) && !textOnly.containsMatchIn(model)

        private val aboutPictures = Regex(
            "image|picture|multi-?modal|vision|media|content.{0,60}(string|str\\b|text|list)", RegexOption.IGNORE_CASE,
        )
        private val mostPictures = Regex(
            "(?:at most|up to|maximum(?: of| is)?|max|limit(?: of| is)?|only)\\s*(\\d+)\\s*(?:image|picture)", RegexOption.IGNORE_CASE,
        )

        /**
         * How many pictures a model takes that refused a request with [sent] of them, as its answer says, or 0 when it
         * takes none or does not say; null when the refusal is about something else.
         */
        fun picturesTaken(code: Int, detail: String, sent: Int): Int? {
            if (code == 413) return sent / 2
            if (code !in listOf(400, 415, 422, 500) || !aboutPictures.containsMatchIn(detail)) return null
            return mostPictures.find(detail)?.groupValues?.get(1)?.toIntOrNull()?.takeIf { it < sent } ?: 0
        }

        fun alwaysThinks(model: String) = alwaysThinking.containsMatchIn(model)

        /** The levels [model] takes on NVIDIA NIM, DEFAULT first; DEFAULT alone when it has no switch. */
        fun thinkingLevels(model: String): List<Thinking> {
            val id = model.lowercase(Locale.ROOT)
            return when {
                alwaysThinks(id) -> listOf(Thinking.DEFAULT)
                "gpt-oss" in id -> listOf(Thinking.DEFAULT, Thinking.LOW, Thinking.MEDIUM, Thinking.HIGH)
                "nemotron-3-ultra" in id -> listOf(Thinking.DEFAULT, Thinking.OFF, Thinking.MEDIUM, Thinking.HIGH)
                "nemotron-3" in id || "glm" in id || deepseekSwitch.containsMatchIn(id) ||
                    ("qwen3" in id && "coder" !in id && "instruct" !in id) -> listOf(Thinking.DEFAULT, Thinking.OFF, Thinking.ON)
                else -> listOf(Thinking.DEFAULT)
            }
        }

        fun chatModels(body: String): List<String> =
            JsonParser.parseString(body).asJsonObject["data"].asJsonArray
                .mapNotNull { it.asJsonObject["id"]?.asString }
                .filterNot { notChat.containsMatchIn(it) }
                .distinct()
                .sorted()

        fun requestBody(
            model: String, messages: List<ChatMessage>, thinking: Thinking = Thinking.DEFAULT, roomy: Boolean = false,
        ): String = JsonObject().apply {
            addProperty("model", model)
            add("messages", JsonArray().apply {
                messages.forEach { message ->
                    add(JsonObject().apply {
                        addProperty("role", message.role)
                        if (message.pictures.isEmpty()) addProperty("content", message.content)
                        else add("content", contentParts(message))
                    })
                }
            })
            val id = model.lowercase(Locale.ROOT)
            when {
                thinking == Thinking.DEFAULT -> Unit
                "gpt-oss" in id -> addProperty("reasoning_effort", thinking.name.lowercase(Locale.ROOT))
                else -> add("chat_template_kwargs", JsonObject().apply {
                    // DeepSeek's chat templates name the switch "thinking"; Nemotron 3, Qwen3 and GLM "enable_thinking".
                    addProperty(if ("deepseek" in id) "thinking" else "enable_thinking", thinking != Thinking.OFF)
                    // Nemotron 3 Ultra's middle level.
                    if (thinking == Thinking.MEDIUM) addProperty("medium_effort", true)
                })
            }
            addProperty("temperature", 0.2)
            addProperty("top_p", 0.7)
            // A reply that still runs out is continued by the app (finish_reason "length"). Reasoning spends tokens
            // before the answer, so with the smaller limit a chosen thinking level gets twice as many.
            addProperty(
                "max_tokens",
                when {
                    roomy -> ROOMY_OUTPUT
                    thinking == Thinking.DEFAULT || thinking == Thinking.OFF -> SMALL_OUTPUT
                    else -> SMALL_OUTPUT * 2
                },
            )
            addProperty("stream", true)
        }.toString()

        /** A message with pictures goes as a list of parts, its text first. */
        private fun contentParts(message: ChatMessage) = JsonArray().apply {
            add(JsonObject().apply {
                addProperty("type", "text")
                addProperty("text", message.content)
            })
            for (picture in message.pictures) add(JsonObject().apply {
                addProperty("type", "image_url")
                add("image_url", JsonObject().apply { addProperty("url", "data:image/jpeg;base64,$picture") })
            })
        }

        private val END_PIECE = StreamPiece(null, null)

        /** The answer and thinking one server-sent event line adds, [END_PIECE] at the end, or null for other lines. */
        fun streamPiece(line: String): StreamPiece? {
            if (!line.startsWith("data:")) return null
            val data = line.removePrefix("data:").trim()
            if (data == "[DONE]") return END_PIECE
            val choice = runCatching { JsonParser.parseString(data).asJsonObject["choices"]?.asJsonArray?.firstOrNull() }
                .getOrNull()?.takeIf { it.isJsonObject }?.asJsonObject ?: return null
            val delta = choice["delta"]?.takeIf { it.isJsonObject }?.asJsonObject
            fun field(name: String) = delta?.get(name)?.takeUnless { it.isJsonNull }?.takeIf { it.isJsonPrimitive }?.asString
                ?.takeIf(String::isNotEmpty)
            val reasoning = field("reasoning_content") ?: field("reasoning")
            val content = field("content")
            val finish = choice["finish_reason"]?.takeUnless { it.isJsonNull }?.takeIf { it.isJsonPrimitive }?.asString
                ?.takeIf(String::isNotEmpty)
            return if (reasoning == null && content == null && finish == null) null else StreamPiece(content, reasoning, finish)
        }

        /** The text one server-sent event line adds, [STREAM_END] at the end, or null for other lines. */
        fun streamText(line: String): String? {
            if (!line.startsWith("data:")) return null
            val data = line.removePrefix("data:").trim()
            if (data == "[DONE]") return STREAM_END
            val choice = runCatching { JsonParser.parseString(data).asJsonObject["choices"]?.asJsonArray?.firstOrNull() }
                .getOrNull()?.takeIf { it.isJsonObject }?.asJsonObject ?: return null
            val content = choice["delta"]?.takeIf { it.isJsonObject }?.asJsonObject?.get("content")
            return content?.takeUnless { it.isJsonNull }?.asString?.takeIf(String::isNotEmpty)
        }

        fun errorMessage(code: Int, body: String): String {
            val detail = runCatching {
                val json = JsonParser.parseString(body).asJsonObject
                json["detail"]?.asString ?: json["error"]?.let { if (it.isJsonObject) it.asJsonObject["message"]?.asString else it.asString }
            }.getOrNull()?.takeIf(String::isNotBlank)
            return when (code) {
                401, 403 -> "NVIDIA did not accept this API key. Check it at build.nvidia.com."
                404 -> "NVIDIA does not offer this model to your key. Choose another model."
                429 -> "NVIDIA's rate limit was reached. Wait a moment and send again."
                else -> "NVIDIA answered $code" + (detail?.let { ": $it" } ?: ".")
            }
        }
    }
}
