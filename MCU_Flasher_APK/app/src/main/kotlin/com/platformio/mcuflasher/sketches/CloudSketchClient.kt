package com.platformio.mcuflasher.sketches

import com.google.gson.JsonElement
import com.google.gson.JsonObject
import com.google.gson.JsonParseException
import com.google.gson.JsonParser
import java.io.ByteArrayOutputStream
import java.nio.charset.CharacterCodingException
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLEncoder
import java.security.MessageDigest
import java.text.DateFormat
import java.util.Date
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
// The desktop's response limit: 4 MiB of source can grow when JSON escapes it.
private const val MAX_RESPONSE_BYTES = 24 * 1024 * 1024
// The desktop's history bounds; the published rules keep revisions no older than the newest 20.
private const val MAX_REVISIONS = 20
private const val MAX_HISTORY_BYTES = 16 * 1024 * 1024
private val cloudId = Regex("[A-Za-z0-9_-]{1,128}")
// PlatformIO's test for the .ino that holds setup() or loop().
private val mainSketch = Regex("""\bvoid\s+(setup|loop)\s*\(""")

internal open class CloudSketchFailure(message: String) : IOException(message)

/** The Cloud sketch a local copy is linked to was deleted, from this or another device. */
internal class CloudSketchDeleted : CloudSketchFailure("This Cloud sketch was deleted.")

/** The Database's rules refused a request, or the sign-in ended. */
internal class CloudAccessDenied : CloudSketchFailure("Cloud access was denied. Sign in again and retry.")

private const val ARDUINO = "Standard Arduino"

internal data class CloudSketchEntry(
    val id: String, val name: String, val revision: Int, val updatedAt: Long, val fileCount: Int,
    /** The sketch's type as the desktop tags it: "MicroPython" for a root main.py, "PLC" for a root .S, else "Standard Arduino". */
    val kind: String = "Standard Arduino",
) {
    /** When the Cloud copy was last updated, in the phone's date and time format. */
    val updated: String
        get() = DateFormat.getDateTimeInstance(DateFormat.MEDIUM, DateFormat.SHORT).format(Date(updatedAt))
}

internal interface CloudSketchTransport {
    fun get(path: String, shallow: Boolean = false): JsonElement
    fun create(path: String, sketch: JsonObject): JsonElement
    /** The value at [path] and its ETag, which [replace] needs to write it back. */
    fun record(path: String): Pair<JsonElement, String>
    /** Writes [sketch] over [path] only while it still has [etag]: a push never overwrites another one. */
    fun replace(path: String, sketch: JsonObject, etag: String): JsonElement
    /** A value outside the account: [path] starts at the Database's root. */
    fun shared(path: String): JsonElement
    /** Writes every one of [changes] or none, each a path below [path], which starts at the Database's root. */
    fun update(path: String, changes: JsonObject)
}

/** The desktop's cloud sketch schema, scoped to the authenticated Firebase UID. */
internal class CloudSketchClient(private val uid: String, private val transport: CloudSketchTransport) {
    /** IDs of this account's Cloud sketches, and the sketches that other people's IDs open. */
    fun shares(claims: MutableMap<String, Long>) = SharedSketchClient(uid, transport, this, claims)

    private fun ids(): List<String> {
        val keys = transport.get("cloud_sketches", shallow = true)
        if (keys.isJsonNull) return emptyList()
        val ids = keys.objectValue().keySet()
        if (ids.size > MAX_CLOUD_SKETCHES || ids.any { !cloudId.matches(it) }) {
            throw CloudSketchFailure("The Cloud sketch list is invalid or too large.")
        }
        return ids.toList()
    }

    /** The Cloud sketches Android opens, those with a main file, newest first. */
    suspend fun list(): List<CloudSketchEntry> = entries(openable = true)

    /** Every Cloud sketch's metadata, or only those Android opens ([openable]), newest first. */
    private suspend fun entries(openable: Boolean): List<CloudSketchEntry> = withTimeoutOrNull(40_000) {
        coroutineScope {
            val worker = Dispatchers.IO.limitedParallelism(4)
            ids().map { id ->
                async(worker) {
                    metadata(id)?.let { entry -> if (openable) kindOf(entry)?.let { entry.copy(kind = it) } else entry }
                }
            }.awaitAll()
                .filterNotNull().sortedByDescending(CloudSketchEntry::updatedAt)
        }
    } ?: throw CloudSketchFailure("Cloud took too long to load. Refresh to try again.")

    /**
     * The desktop's rule: Standard Arduino (a root .ino or .c), MicroPython (a root main.py) or PLC (a root .S). A sketch
     * whose current revision has none of them is not listed. The names are read shallow, without the sources.
     */
    private fun kindOf(entry: CloudSketchEntry): String? {
        val keys = try {
            transport.get("cloud_sketches/${entry.id}/versions/r${entry.revision}/files", shallow = true)
        } catch (_: CloudSketchFailure) {
            return ARDUINO // As on the desktop: a row whose names cannot be read is listed, and opening it explains.
        }
        if (!keys.isJsonObject) return ARDUINO
        // The desktop's own test: root names, an older `Name.ino.txt` read as `Name.ino`.
        val roots = keys.asJsonObject.keySet().mapNotNull(::fileNameOf).filter { '~' !in it }.map {
            if (it.endsWith(".txt") && it.removeSuffix(".txt").contains('.')) it.removeSuffix(".txt") else it
        }
        return when {
            roots.any { it.endsWith(".ino", ignoreCase = true) } -> ARDUINO
            roots.any(SketchLayout::isPythonMain) -> "MicroPython"
            roots.any { it.endsWith(".S") } -> "PLC"
            roots.any { it.endsWith(".c", ignoreCase = true) } -> ARDUINO
            else -> null
        }
    }

    /** The newest revision of Cloud sketch [id]. */
    fun latest(id: String): CloudSketchEntry {
        if (!cloudId.matches(id)) invalid()
        return metadata(id) ?: throw CloudSketchDeleted()
    }

    /**
     * The revision's files, verified, with the main file first and the rest by path. Names like `src~h~Led.h.txt`
     * and `data~index.html.txt` are the desktop's flat Cloud names for files in the src and data folders, so they
     * come back to those folders here; `.b64` ones hold a binary Web Bundle file as Base64.
     */
    fun download(expected: CloudSketchEntry): List<SketchFile> {
        if (!cloudId.matches(expected.id)) invalid()
        val latest = metadata(expected.id)
        if (latest?.revision != expected.revision) {
            throw CloudSketchFailure("This Cloud sketch changed. Refresh the list and open the current revision.")
        }
        val path = "cloud_sketches/${latest.id}"
        val schema = transport.get("$path/schema")
        if (!schema.isJsonPrimitive || !schema.asJsonPrimitive.isNumber || schema.asString != "1") {
            throw CloudSketchFailure("This Cloud sketch uses an unsupported format.")
        }
        return verified(transport.get("$path/versions/r${latest.revision}/files"), latest.name)
    }

    /** The files of a revision, or of a shared copy of one, checked and named as [download] describes. */
    fun verified(raw: JsonElement, name: String): List<SketchFile> {
        val title = name.trim()
        val entries = raw.objectValue().entrySet()
        if (entries.size !in 1..MAX_SKETCH_FILES) invalid()
        val seen = hashSetOf<String>()
        var total = 0L
        val files = entries.map { (key, raw) ->
            val entry = raw.objectValue()
            val name = entry.string("name")
            val folder = SketchLayout.pathOfCloudName(name)
            if ((folder == null && !validFileName(name)) || key != fileKey(name)) invalid()
            val path = folder?.first ?: name
            if (!seen.add(path.lowercase(Locale.ROOT))) invalid()
            val source = entry.string("content")
            val bytes = source.encodeToByteArray()
            total += bytes.size
            if (bytes.size > MAX_SKETCH_FILE_BYTES || total > MAX_SKETCH_BYTES || entry.string("sha256") != sha256(bytes)) {
                throw CloudSketchFailure("Cloud source verification failed.")
            }
            if (folder?.second == true && runCatching { Base64.Default.decode(source) }.isFailure) {
                throw CloudSketchFailure("The Cloud copy of $path is damaged.")
            }
            SketchFile(path, source, binary = folder?.second == true)
        }
        val inos = files.filter { SketchLayout.isRoot(it.name) && it.name.endsWith(".ino", ignoreCase = true) && it.source.isNotBlank() }
            .sortedWith(compareBy(String.CASE_INSENSITIVE_ORDER) { it.name })
        val cMains = files.filter { SketchLayout.isCMain(it.name) && SketchLayout.hasCMain(it.source) }
            .sortedWith(compareBy(String.CASE_INSENSITIVE_ORDER) { it.name })
        val asmMains = files.filter { SketchLayout.isAsmMain(it.name) && SketchLayout.hasAsmMain(it.source) }
            .sortedWith(compareBy(String.CASE_INSENSITIVE_ORDER) { it.name })
        val python = files.filter { inos.isEmpty() && SketchLayout.isPythonMain(it.name) }
        val sketches = python.ifEmpty { inos + cMains + asmMains }
        if (sketches.isEmpty()) {
            throw CloudSketchFailure("Android opens sketches with a main .ino, .c, .S or main.py file. Open this one on the desktop.")
        }
        val primary = sketches.firstOrNull { it.name.substringBeforeLast('.').equals(title, ignoreCase = true) }
            ?: sketches.singleOrNull()
            ?: inos.firstOrNull { mainSketch.containsMatchIn(it.source) }
            ?: sketches.first()
        return listOf(primary) + (files - primary).sortedWith(SketchStore.pathOrder)
    }

    /** The files of a revision, as the desktop writes them: name, content and SHA-256, keyed by the name's Base64. */
    fun fileEntries(files: List<SketchFile>): JsonObject {
        val sizes = files.map { it.source.encodeToByteArray() }
        if (files.isEmpty() || files.size > MAX_SKETCH_FILES || files.first().source.isBlank() ||
            sizes.any { it.size > MAX_SKETCH_FILE_BYTES } || sizes.sumOf { it.size } > MAX_SKETCH_BYTES) {
            throw CloudSketchFailure("A Cloud sketch holds a nonempty main file and up to 128 files of 1 MiB, 4 MiB in all.")
        }
        if (files.any { !SketchLayout.isSketchPath(it.name) || (SketchLayout.isRoot(it.name) && SketchLayout.extension(it.name) != "md" && !validFileName(it.name)) } ||
            files.map { it.name.lowercase(Locale.ROOT) }.toSet().size != files.size) {
            throw CloudSketchFailure("A file name in this sketch cannot be saved to Cloud.")
        }
        return JsonObject().apply {
            files.zip(sizes).forEach { (file, bytes) ->
                val name = SketchLayout.cloudName(file.name, file.binary)
                add(fileKey(name), JsonObject().apply {
                    addProperty("name", name)
                    addProperty("content", file.source)
                    addProperty("sha256", sha256(bytes))
                })
            }
        }
    }

    /**
     * Pushes [files] as Cloud sketch [id]'s next revision, as the desktop's Push does: only while the Cloud still holds
     * [expectedRevision], and only when the files differ from it. The newest 20 revisions stay in its history.
     */
    fun push(id: String, expectedRevision: Int, sketchFiles: List<SketchFile>): CloudSketchEntry {
        if (!cloudId.matches(id)) invalid()
        val files = cloudFiles(sketchFiles)
        val entries = fileEntries(files)
        val (value, etag) = transport.record("cloud_sketches/$id")
        if (value.isJsonNull) throw CloudSketchDeleted()
        val record = value.objectValue()
        val schema = record["schema"]
        if (schema == null || !schema.isJsonPrimitive || !schema.asJsonPrimitive.isNumber || schema.asString != "1") {
            throw CloudSketchFailure("This Cloud sketch uses an unsupported format.")
        }
        val meta = record["meta"]?.objectValue() ?: invalid()
        val current = parseMetadata(id, meta)
        if (current.revision != expectedRevision) {
            throw CloudSketchFailure("This Cloud sketch changed. Pull it before pushing again.")
        }
        val versions = record["versions"]?.objectValue() ?: invalid()
        val latest = versions["r$expectedRevision"]?.objectValue()?.get("files")?.objectValue() ?: invalid()
        // Files the Cloud already holds add no revision, as on the desktop.
        if (digests(latest) == digests(entries)) return current
        val revision = expectedRevision + 1
        if (revision > 1_000_000_000) throw CloudSketchFailure("This Cloud sketch has reached its revision limit.")
        meta.addProperty("revision", revision)
        meta.add("updated_at", serverTime())
        meta.add("edited_at", serverTime())
        meta.addProperty("file_count", files.size)
        versions.add("r$revision", JsonObject().apply {
            addProperty("revision", revision)
            add("created_at", serverTime())
            add("files", entries)
        })
        val ordered = versions.keySet().sortedBy { it.drop(1).toLongOrNull() ?: 0 }.toMutableList()
        while (ordered.size > MAX_REVISIONS || versions.toString().encodeToByteArray().size > MAX_HISTORY_BYTES) {
            if (ordered.size == 1) throw CloudSketchFailure("These files are too large for the Cloud sketch's history.")
            versions.remove(ordered.removeAt(0))
        }
        val written = transport.replace("cloud_sketches/$id", record, etag).objectValue()
        return parseMetadata(id, written["meta"]?.objectValue() ?: invalid())
    }

    /** The files Cloud keeps: every sketch file but the notes MCU Flasher writes for AI agents, such as AGENTS.md. */
    fun cloudFiles(files: List<SketchFile>) = files.filterNot { SketchLayout.isAppNote(it.name) }

    private fun digests(files: JsonObject): Map<String, String> =
        files.entrySet().associate { (_, raw) -> raw.objectValue().let { it.string("name") to it.string("sha256") } }

    private fun serverTime() = JsonObject().apply { addProperty(".sv", "timestamp") }

    /** Saves [files], the main file first, as a new Cloud sketch named [name]. */
    suspend fun upload(name: String, sketchFiles: List<SketchFile>): CloudSketchEntry {
        val files = cloudFiles(sketchFiles)
        val title = name.trim()
        if (title.isEmpty() || title.length > 100 || title.any { it.code < 32 }) {
            throw CloudSketchFailure("Enter a Cloud sketch name of up to 100 characters.")
        }
        val fileEntries = fileEntries(files)
        // The name and the 100-sketch limit count every Cloud sketch, those Android can't open included.
        val entries = entries(openable = false)
        if (entries.size >= MAX_CLOUD_SKETCHES) throw CloudSketchFailure("This account already has 100 Cloud sketches.")
        if (entries.any { normalizedName(it.name) == normalizedName(title) }) {
            throw CloudSketchFailure("A Cloud sketch with that name already exists. Choose a different name.")
        }
        val id = UUID.randomUUID().toString().replace("-", "")
        val timestamp = serverTime()
        val meta = JsonObject().apply {
            addProperty("id", id)
            addProperty("name", title)
            addProperty("owner_uid", uid)
            addProperty("revision", 1)
            add("created_at", timestamp)
            add("updated_at", timestamp)
            addProperty("file_count", files.size)
        }
        val revision = JsonObject().apply {
            addProperty("revision", 1)
            add("created_at", timestamp)
            add("files", fileEntries)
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

    /**
     * The desktop's rule for a root file's own Cloud name: a safe name of up to 240 bytes with a sketch file type. A
     * root .md is never stored by its own name: Cloud holds it as `note~Name.md.txt`.
     */
    private fun validFileName(name: String) = name.encodeToByteArray().size in 3..240 && SketchLayout.isRoot(name) &&
        SketchLayout.isSketchPath(name) && SketchLayout.extension(name) != "md"

    private fun normalizedName(value: String) = value.trim().uppercase(Locale.ROOT).lowercase(Locale.ROOT)
    private fun fileKey(name: String) = Base64.UrlSafe.encode(name.encodeToByteArray()).trimEnd('=')

    /** The file name a [fileKey] stands for, or null when it is not one. */
    private fun fileNameOf(key: String): String? = try {
        Base64.UrlSafe.decode(key + "=".repeat((4 - key.length % 4) % 4)).decodeToString(throwOnInvalidSequence = true)
    } catch (_: IllegalArgumentException) {
        null
    } catch (_: CharacterCodingException) {
        null
    }
    private fun sha256(bytes: ByteArray): String = MessageDigest.getInstance("SHA-256").digest(bytes)
        .joinToString("") { (it.toInt() and 0xff).toString(16).padStart(2, '0') }
}

internal fun JsonElement.objectValue(): JsonObject = if (isJsonObject) asJsonObject else invalid()

internal fun JsonObject.string(name: String): String =
    get(name)?.takeIf { it.isJsonPrimitive && it.asJsonPrimitive.isString }?.asString ?: invalid()

internal fun JsonObject.number(name: String): Long =
    get(name)?.takeIf { it.isJsonPrimitive && it.asJsonPrimitive.isNumber }?.asString?.toLongOrNull() ?: invalid()

private fun invalid(): Nothing = throw CloudSketchFailure("The Cloud sketch data is invalid.")

/** Sends Firebase ID tokens only to the app's own Database endpoint. */
internal class FirebaseSketchTransport(private val uid: String, token: String) : CloudSketchTransport {
    private val auth = URLEncoder.encode(token, "UTF-8")

    init {
        if (!cloudId.matches(uid) || token.isBlank()) throw CloudSketchFailure("Sign in to access Cloud sketches.")
    }

    override fun get(path: String, shallow: Boolean): JsonElement = request(mine(path), shallow, null, null).first
    override fun create(path: String, sketch: JsonObject): JsonElement = request(mine(path), false, sketch, "null_etag").first
    override fun shared(path: String): JsonElement = request(path, false, null, null).first
    override fun update(path: String, changes: JsonObject) { request(path, false, changes, null) }

    private fun mine(path: String) = "users/$uid/$path"

    override fun record(path: String): Pair<JsonElement, String> {
        val (value, etag) = request(mine(path), false, null, null, etag = true)
        if (etag.isNullOrEmpty()) throw CloudSketchFailure("Cloud did not provide a revision guard. Nothing was changed.")
        return value to etag
    }

    override fun replace(path: String, sketch: JsonObject, etag: String): JsonElement = request(mine(path), false, sketch, etag).first

    /**
     * A Database request. With [sketch] it is a PUT that applies only while the value has [ifMatch] ("null_etag": it is
     * new), or without [ifMatch] a PATCH, which Firebase also takes as a POST with a header.
     */
    private fun request(
        path: String, shallow: Boolean, sketch: JsonObject?, ifMatch: String?, etag: Boolean = false,
    ): Pair<JsonElement, String?> {
        val query = if (shallow) "shallow=true&auth=$auth" else "auth=$auth"
        val connection = URL("$CLOUD_DATABASE/$path.json?$query").openConnection() as HttpURLConnection
        connection.instanceFollowRedirects = false
        connection.connectTimeout = 8_000
        connection.readTimeout = 12_000
        connection.setRequestProperty("Accept", "application/json")
        if (etag) connection.setRequestProperty("X-Firebase-ETag", "true")
        try {
            if (sketch != null) {
                val bytes = sketch.toString().encodeToByteArray()
                connection.requestMethod = if (ifMatch == null) "POST" else "PUT"
                connection.doOutput = true
                connection.setRequestProperty("Content-Type", "application/json; charset=utf-8")
                if (ifMatch == null) connection.setRequestProperty("X-HTTP-Method-Override", "PATCH")
                else connection.setRequestProperty("If-Match", ifMatch)
                connection.setFixedLengthStreamingMode(bytes.size)
                connection.outputStream.use { it.write(bytes) }
            }
            when (val status = connection.responseCode) {
                200 -> Unit
                401, 403 -> throw CloudAccessDenied()
                412 -> throw CloudSketchFailure(
                    if (ifMatch == "null_etag") "That Cloud sketch already exists. Try saving again."
                    else "This Cloud sketch changed. Pull it before pushing again.",
                )
                else -> throw CloudSketchFailure("Cloud request failed (HTTP $status).")
            }
            val output = ByteArrayOutputStream()
            connection.inputStream.use { input ->
                val buffer = ByteArray(16 * 1024)
                while (true) {
                    val count = input.read(buffer)
                    if (count < 0) break
                    if (output.size() + count > MAX_RESPONSE_BYTES) {
                        throw CloudSketchFailure("The Cloud response is too large.")
                    }
                    output.write(buffer, 0, count)
                }
            }
            return JsonParser.parseString(output.toString("UTF-8")) to connection.getHeaderField("ETag")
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
