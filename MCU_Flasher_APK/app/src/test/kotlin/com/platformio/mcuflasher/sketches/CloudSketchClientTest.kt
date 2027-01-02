package com.platformio.mcuflasher.sketches

import com.google.gson.JsonElement
import com.google.gson.JsonNull
import com.google.gson.JsonObject
import com.google.gson.JsonPrimitive
import java.security.MessageDigest
import kotlin.io.encoding.Base64
import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import kotlinx.coroutines.runBlocking
import org.junit.Test

class CloudSketchClientTest {
    private fun sha256(text: String) = MessageDigest.getInstance("SHA-256").digest(text.encodeToByteArray())
        .joinToString("") { (it.toInt() and 0xff).toString(16).padStart(2, '0') }

    /** A Cloud sketch [name] at revision 3 holding [files]. */
    private fun client(name: String, files: Map<String, String>, digest: (String) -> String = ::sha256) =
        CloudSketchClient("u1", object : CloudSketchTransport {
            override fun get(path: String, shallow: Boolean): JsonElement = when {
                path.endsWith("/meta") -> JsonObject().apply {
                    addProperty("id", "s1")
                    addProperty("name", name)
                    addProperty("owner_uid", "u1")
                    addProperty("revision", 3)
                    addProperty("updated_at", 1)
                    addProperty("file_count", files.size)
                }
                path.endsWith("/schema") -> JsonPrimitive(1)
                path.endsWith("/versions/r3/files") -> JsonObject().apply {
                    files.forEach { (file, text) ->
                        add(Base64.UrlSafe.encode(file.encodeToByteArray()).trimEnd('='), JsonObject().apply {
                            addProperty("name", file)
                            addProperty("content", text)
                            addProperty("sha256", digest(text))
                        })
                    }
                }
                else -> JsonNull.INSTANCE
            }

            override fun create(path: String, sketch: JsonObject): JsonElement = error("Not used")
            override fun record(path: String): Pair<JsonElement, String> = error("Not used")
            override fun replace(path: String, sketch: JsonObject, etag: String): JsonElement = error("Not used")
            override fun shared(path: String): JsonElement = error("Not used")
            override fun update(path: String, changes: JsonObject) = error("Not used")
        })

    private val entry = CloudSketchEntry("s1", "MAIN_EXECUTOR_CODE", 3, 1, 5)
    private val loop = "void setup() {}\nvoid loop() {}\n"

    @Test
    fun theFileNamedAfterTheSketchOpensFirst() {
        val files = mapOf(
            "zeta.ino" to "void helper() {}\n", "MAIN_EXECUTOR_CODE.ino" to loop, "motor.h" to "#pragma once\n",
            "notes.txt" to "", "motor.cpp" to "#include \"motor.h\"\n",
        )
        val opened = client("MAIN_EXECUTOR_CODE", files).download(entry)
        assertEquals(listOf("MAIN_EXECUTOR_CODE.ino", "motor.cpp", "motor.h", "notes.txt", "zeta.ino"), opened.map { it.name })
        assertEquals(loop, opened.first().source)
    }

    @Test
    fun otherwiseTheFileWithSetupAndLoopOpensFirst() {
        val opened = client("Robot", mapOf("a.ino" to "void helper() {}\n", "robot_main.ino" to loop)).download(entry)
        assertEquals(listOf("robot_main.ino", "a.ino"), opened.map { it.name })
    }

    /** A whole Cloud record in memory with an ETag, as Firebase keeps one. */
    private class Database(var record: JsonObject) : CloudSketchTransport {
        var writes = 0
        private fun at(path: String): JsonElement = path.removePrefix("cloud_sketches").trim('/').split('/')
            .filter(String::isNotEmpty).drop(1).fold(record as JsonElement) { node, key ->
                if (node.isJsonObject) node.asJsonObject[key] ?: JsonNull.INSTANCE else JsonNull.INSTANCE
            }

        override fun get(path: String, shallow: Boolean): JsonElement = when {
            path == "cloud_sketches" -> JsonObject().apply { addProperty(record["meta"].asJsonObject["id"].asString, true) }
            shallow -> at(path).let { node ->
                if (node.isJsonObject) JsonObject().apply { node.asJsonObject.keySet().forEach { addProperty(it, true) } } else node
            }
            else -> at(path)
        }

        override fun create(path: String, sketch: JsonObject): JsonElement = error("Not used")
        override fun shared(path: String): JsonElement = error("Not used")
        override fun update(path: String, changes: JsonObject) = error("Not used")
        override fun record(path: String): Pair<JsonElement, String> = record.deepCopy() to "etag${record.hashCode()}"
        override fun replace(path: String, sketch: JsonObject, etag: String): JsonElement {
            if (etag != "etag${record.hashCode()}") throw CloudSketchFailure("This Cloud sketch changed. Pull it before pushing again.")
            writes++
            // The server resolves timestamps.
            fun resolve(node: JsonElement): JsonElement = when {
                node.isJsonObject && node.asJsonObject.has(".sv") -> JsonPrimitive(2)
                node.isJsonObject -> JsonObject().apply { node.asJsonObject.entrySet().forEach { (k, v) -> add(k, resolve(v)) } }
                else -> node
            }
            record = resolve(sketch).asJsonObject
            return record
        }
    }

    private fun fileEntries(files: Map<String, String>) = JsonObject().apply {
        files.forEach { (file, text) ->
            add(Base64.UrlSafe.encode(file.encodeToByteArray()).trimEnd('='), JsonObject().apply {
                addProperty("name", file)
                addProperty("content", text)
                addProperty("sha256", sha256(text))
            })
        }
    }

    private fun database(revisions: Int, files: Map<String, String>) = Database(JsonObject().apply {
        addProperty("schema", 1)
        add("meta", JsonObject().apply {
            addProperty("id", "s1")
            addProperty("name", "Robot")
            addProperty("owner_uid", "u1")
            addProperty("revision", revisions)
            addProperty("created_at", 1)
            addProperty("updated_at", 1)
            addProperty("file_count", files.size)
        })
        add("versions", JsonObject().apply {
            for (revision in 1..revisions) add("r$revision", JsonObject().apply {
                addProperty("revision", revision)
                addProperty("created_at", 1)
                add("files", fileEntries(files))
            })
        })
    })

    @Test
    fun pushAddsTheNextRevisionAndKeepsTheNewestTwenty() {
        val database = database(20, mapOf("Robot.ino" to loop))
        val pushed = CloudSketchClient("u1", database)
            .push("s1", 20, listOf(SketchFile("Robot.ino", "$loop// 21\n"), SketchFile("pins.h", "#define LED 2\n")))
        assertEquals(21, pushed.revision)
        assertEquals(2, pushed.fileCount)
        val versions = database.record["versions"].asJsonObject.keySet()
        assertEquals((2..21).map { "r$it" }.toSet(), versions)
        assertEquals(2L, database.record["meta"].asJsonObject["edited_at"].asLong)
    }

    @Test
    fun theAppsAgentNotesNeverGoToCloud() {
        val database = database(3, mapOf("Robot.ino" to loop))
        val client = CloudSketchClient("u1", database)
        val notes = listOf(SketchFile("AGENTS.md", "# For AI agents\n"), SketchFile("OPENCODE.md", "notes\n"))
        // Only the notes differ from revision 3: nothing is written.
        assertEquals(3, client.push("s1", 3, listOf(SketchFile("Robot.ino", loop)) + notes).revision)
        assertEquals(0, database.writes)
        val pushed = client.push("s1", 3, listOf(SketchFile("Robot.ino", "$loop// 4\n"), SketchFile("README.md", "# Robot\n")) + notes)
        assertEquals(2, pushed.fileCount)
        val names = database.record["versions"].asJsonObject["r4"].asJsonObject["files"].asJsonObject.entrySet()
            .map { it.value.asJsonObject["name"].asString }.toSet()
        assertEquals(setOf("Robot.ino", "note~README.md.txt"), names)
    }

    @Test
    fun pushOfUnchangedFilesWritesNothingAndAStaleOneIsRefused() {
        val database = database(3, mapOf("Robot.ino" to loop))
        val client = CloudSketchClient("u1", database)
        assertEquals(3, client.push("s1", 3, listOf(SketchFile("Robot.ino", loop))).revision)
        assertEquals(0, database.writes)
        val failure = assertThrows(CloudSketchFailure::class.java) { client.push("s1", 2, listOf(SketchFile("Robot.ino", "changed\n"))) }
        assertEquals("This Cloud sketch changed. Pull it before pushing again.", failure.message)
    }

    @Test
    fun aDeletedSketchIsReportedAsDeleted() {
        val database = database(3, mapOf("Robot.ino" to loop))
        database.record = JsonObject()
        val gone = object : CloudSketchTransport by database {
            override fun get(path: String, shallow: Boolean): JsonElement = JsonNull.INSTANCE
            override fun record(path: String): Pair<JsonElement, String> = JsonNull.INSTANCE to "null_etag"
        }
        val client = CloudSketchClient("u1", gone)
        assertThrows(CloudSketchDeleted::class.java) { client.push("s1", 3, listOf(SketchFile("Robot.ino", loop))) }
        assertThrows(CloudSketchDeleted::class.java) { client.latest("s1") }
    }

    @Test
    fun aNewSketchsNameIsCheckedAgainstHiddenSketchesToo() = runBlocking {
        // The account's only sketch is a "Robot" Android can't open: hidden from the list, yet its name is taken.
        val database = database(1, mapOf("app.py" to "print(1)\n"))
        val failure = assertThrows(CloudSketchFailure::class.java) {
            runBlocking { CloudSketchClient("u1", database).upload("robot", listOf(SketchFile("robot.ino", loop))) }
        }
        assertEquals("A Cloud sketch with that name already exists. Choose a different name.", failure.message)
    }

    @Test
    fun theListTagsEachSketchAndLeavesOutThoseWithoutAMainFile() = runBlocking {
        fun kinds(vararg names: String) =
            runBlocking { CloudSketchClient("u1", database(1, names.associateWith { "\n" })).list().map { it.kind } }
        assertEquals(listOf("Standard Arduino"), kinds("Robot.ino", "main.py"))
        assertEquals(listOf("MicroPython"), kinds("main.py", "led.py", "data~index.html.txt"))
        assertEquals(listOf("PLC"), kinds("Robot.S"))
        assertEquals(emptyList<String>(), kinds("app.py"))
    }

    @Test
    fun aMicroPythonSketchOpensWithMainFirst() {
        val files = mapOf("app.py" to "a = 1\n", "main.py" to "import app\n", "data~index.html.txt" to "<p>")
        assertEquals(listOf("main.py", "app.py", "data/index.html"), client("Py", files).download(entry).map { it.name })
    }

    @Test
    fun sketchesWithoutAMainFileOrWithAlteredFilesAreRefused() {
        assertThrows(CloudSketchFailure::class.java) { client("Py", mapOf("app.py" to "print(1)\n")).download(entry) }
        assertThrows(CloudSketchFailure::class.java) {
            client("Robot", mapOf("Robot.ino" to loop), digest = { "0".repeat(64) }).download(entry)
        }
    }
}
