package com.platformio.mcuflasher.sketches

import com.google.gson.JsonElement
import com.google.gson.JsonObject
import com.google.gson.JsonParseException
import com.google.gson.JsonParser
import java.io.ByteArrayOutputStream
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLEncoder
import java.security.MessageDigest
import java.util.Locale
import java.util.UUID
import kotlin.io.encoding.Base64
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.withTimeoutOrNull

internal const val CLOUD_DATABASE = "https://mcu-flasher-c46e3-default-rtdb.asia-southeast1.firebasedatabase.app"
private const val MAX_CLOUD_SKETCHES = 100
private const val MAX_SOURCE_BYTES = 1024 * 1024
private val cloudId = Regex("[A-Za-z0-9_-]{1,128}")

internal class CloudSketchFailure(message: String) : IOException(message)

internal data class CloudSketchEntry(
    val id: String, val name: String, val revision: Int, val updatedAt: Long, val fileCount: Int,
)

internal data class CloudSketchSource(val fileName: String, val source: String)

internal interface CloudSketchTransport {
    fun get(path: String, shallow: Boolean = false): JsonElement
    fun create(path: String, sketch: JsonObject): JsonElement
}

/** The desktop's cloud sketch schema, scoped to the authenticated Firebase UID. */
internal class CloudSketchClient(private val uid: String, private val transport: CloudSketchTransport) {
    private fun ids(): List<String> {
        val keys = transport.get("cloud_sketches", shallow = true)
        if (keys.isJsonNull) return emptyList()
        val ids = keys.objectValue().keySet()
        if (ids.size > MAX_CLOUD_SKETCHES || ids.any { !cloudId.matches(it) }) {
            throw CloudSketchFailure("The Cloud sketch list is invalid or too large.")
        }
        return ids.toList()
    }

    suspend fun list(): List<CloudSketchEntry> = withTimeoutOrNull(40_000) {
        coroutineScope {
            val worker = Dispatchers.IO.limitedParallelism(4)
            ids().map { id -> async(worker) { metadata(id) } }.awaitAll()
                .filterNotNull().sortedByDescending(CloudSketchEntry::updatedAt)
        }
    } ?: throw CloudSketchFailure("Cloud took too long to load. Refresh to try again.")

    fun download(expected: CloudSketchEntry): CloudSketchSource {
        if (!cloudId.matches(expected.id)) invalid()
        val latest = metadata(expected.id)
        if (latest?.revision != expected.revision) {
            throw CloudSketchFailure("This Cloud sketch changed. Refresh the list and open the current revision.")
        }
        if (latest.fileCount != 1) throw CloudSketchFailure("Android opens Cloud sketches with one .ino file.")
        val path = "cloud_sketches/${latest.id}"
        val schema = transport.get("$path/schema")
        if (!schema.isJsonPrimitive || !schema.asJsonPrimitive.isNumber || schema.asString != "1") {
            throw CloudSketchFailure("This Cloud sketch uses an unsupported format.")
        }
        val files = transport.get("$path/versions/r${latest.revision}/files").objectValue()
        val (key, raw) = files.entrySet().singleOrNull() ?: invalid()
        val entry = raw.objectValue()
        val name = entry.string("name")
        val bytes = name.encodeToByteArray()
        if (!name.endsWith(".ino", ignoreCase = true)) {
            throw CloudSketchFailure("Choose a Cloud sketch with an Arduino .ino file.")
        }
        if (bytes.size !in 5..240 || name.startsWith('.') ||
            name.any { it.code < 32 || it in "/\\:<>\"|?*" } || key != fileKey(name)) invalid()
        val source = entry.string("content")
        val encoded = source.encodeToByteArray()
        if (encoded.size !in 1..MAX_SOURCE_BYTES || source.isBlank() || entry.string("sha256") != sha256(encoded)) {
            throw CloudSketchFailure("Cloud source verification failed.")
        }
        return CloudSketchSource(name, source)
    }

    suspend fun upload(name: String, fileName: String, source: String): CloudSketchEntry {
        val title = name.trim()
        if (title.isEmpty() || title.length > 100 || title.any { it.code < 32 }) {
            throw CloudSketchFailure("Enter a Cloud sketch name of up to 100 characters.")
        }
        val bytes = source.encodeToByteArray()
        if (source.isBlank() || bytes.size > MAX_SOURCE_BYTES) {
            throw CloudSketchFailure("A Cloud sketch needs a nonempty .ino file of up to 1 MiB.")
        }
        val entries = list()
        if (entries.size >= MAX_CLOUD_SKETCHES) throw CloudSketchFailure("This account already has 100 Cloud sketches.")
        if (entries.any { normalizedName(it.name) == normalizedName(title) }) {
            throw CloudSketchFailure("A Cloud sketch with that name already exists. Choose a different name.")
        }
        val id = UUID.randomUUID().toString().replace("-", "")
        val timestamp = JsonObject().apply { addProperty(".sv", "timestamp") }
        val meta = JsonObject().apply {
            addProperty("id", id)
            addProperty("name", title)
            addProperty("owner_uid", uid)
            addProperty("revision", 1)
            add("created_at", timestamp)
            add("updated_at", timestamp)
            addProperty("file_count", 1)
        }
        val entry = JsonObject().apply {
            addProperty("name", fileName)
            addProperty("content", source)
            addProperty("sha256", sha256(bytes))
        }
        val revision = JsonObject().apply {
            addProperty("revision", 1)
            add("created_at", timestamp)
            add("files", JsonObject().apply { add(fileKey(fileName), entry) })
        }
        val sketch = JsonObject().apply {
            addProperty("schema", 1)
            add("meta", meta)
            add("versions", JsonObject().apply { add("r1", revision) })
        }
        val created = transport.create("cloud_sketches/$id", sketch).objectValue()
        return parseMetadata(id, created["meta"]?.objectValue() ?: invalid())
    }

    private fun metadata(id: String): CloudSketchEntry? {
        val response = transport.get("cloud_sketches/$id/meta")
        return if (response.isJsonNull) null else parseMetadata(id, response.objectValue())
    }

    private fun parseMetadata(id: String, meta: JsonObject): CloudSketchEntry {
        if (meta.string("id") != id || meta.string("owner_uid") != uid) invalid()
        val name = meta.string("name")
        val revision = meta.number("revision")
        val fileCount = meta.number("file_count")
        if (name.isBlank() || name.length > 100 || revision !in 1..1_000_000_000 || fileCount !in 1..128) invalid()
        return CloudSketchEntry(id, name, revision.toInt(), meta.number("updated_at"), fileCount.toInt())
    }

    private fun normalizedName(value: String) = value.trim().uppercase(Locale.ROOT).lowercase(Locale.ROOT)
    private fun fileKey(name: String) = Base64.UrlSafe.encode(name.encodeToByteArray()).trimEnd('=')
    private fun sha256(bytes: ByteArray): String = MessageDigest.getInstance("SHA-256").digest(bytes)
        .joinToString("") { (it.toInt() and 0xff).toString(16).padStart(2, '0') }

    private fun JsonElement.objectValue(): JsonObject = if (isJsonObject) asJsonObject else invalid()

    private fun JsonObject.string(name: String): String =
        get(name)?.takeIf { it.isJsonPrimitive && it.asJsonPrimitive.isString }?.asString ?: invalid()

    private fun JsonObject.number(name: String): Long =
        get(name)?.takeIf { it.isJsonPrimitive && it.asJsonPrimitive.isNumber }?.asString?.toLongOrNull() ?: invalid()

    private fun invalid(): Nothing = throw CloudSketchFailure("The Cloud sketch data is invalid.")
}

/** Sends Firebase ID tokens only to the app's own Database endpoint. */
internal class FirebaseSketchTransport(private val uid: String, token: String) : CloudSketchTransport {
    private val auth = URLEncoder.encode(token, "UTF-8")

    init {
        if (!cloudId.matches(uid) || token.isBlank()) throw CloudSketchFailure("Sign in to access Cloud sketches.")
    }

    override fun get(path: String, shallow: Boolean): JsonElement = request(path, shallow, null)
    override fun create(path: String, sketch: JsonObject): JsonElement = request(path, false, sketch)

    private fun request(path: String, shallow: Boolean, sketch: JsonObject?): JsonElement {
        val query = if (shallow) "shallow=true&auth=$auth" else "auth=$auth"
        val connection = URL("$CLOUD_DATABASE/users/$uid/$path.json?$query").openConnection() as HttpURLConnection
        connection.instanceFollowRedirects = false
        connection.connectTimeout = 8_000
        connection.readTimeout = 12_000
        connection.setRequestProperty("Accept", "application/json")
        try {
            if (sketch != null) {
                val bytes = sketch.toString().encodeToByteArray()
                connection.requestMethod = "PUT"
                connection.doOutput = true
                connection.setRequestProperty("Content-Type", "application/json; charset=utf-8")
                connection.setRequestProperty("If-Match", "null_etag")
                connection.setFixedLengthStreamingMode(bytes.size)
                connection.outputStream.use { it.write(bytes) }
            }
            when (val status = connection.responseCode) {
                200 -> Unit
                401, 403 -> throw CloudSketchFailure("Cloud access was denied. Sign in again and retry.")
                412 -> throw CloudSketchFailure("That Cloud sketch already exists. Try saving again.")
                else -> throw CloudSketchFailure("Cloud request failed (HTTP $status).")
            }
            val output = ByteArrayOutputStream()
            connection.inputStream.use { input ->
                val buffer = ByteArray(16 * 1024)
                while (true) {
                    val count = input.read(buffer)
                    if (count < 0) break
                    if (output.size() + count > 8 * MAX_SOURCE_BYTES) {
                        throw CloudSketchFailure("The Cloud response is too large.")
                    }
                    output.write(buffer, 0, count)
                }
            }
            return JsonParser.parseString(output.toString("UTF-8"))
        } catch (failure: CloudSketchFailure) {
            throw failure
        } catch (_: JsonParseException) {
            throw CloudSketchFailure("The Cloud response is invalid.")
        } catch (_: IOException) {
            throw CloudSketchFailure("Could not reach Cloud. Check your internet connection and try again.")
        } finally {
            connection.disconnect()
        }
    }
}
