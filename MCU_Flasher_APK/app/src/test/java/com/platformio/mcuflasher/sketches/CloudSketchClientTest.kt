package com.platformio.mcuflasher.sketches

import com.google.gson.JsonElement
import com.google.gson.JsonNull
import com.google.gson.JsonObject
import com.google.gson.JsonPrimitive
import java.security.MessageDigest
import kotlin.io.encoding.Base64
import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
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

    @Test
    fun sketchesWithoutAnInoOrWithAlteredFilesAreRefused() {
        assertThrows(CloudSketchFailure::class.java) { client("Py", mapOf("main.py" to "print(1)\n")).download(entry) }
        assertThrows(CloudSketchFailure::class.java) {
            client("Robot", mapOf("Robot.ino" to loop), digest = { "0".repeat(64) }).download(entry)
        }
    }
}
