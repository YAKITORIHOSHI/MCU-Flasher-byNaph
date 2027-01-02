package com.platformio.mcuflasher.sketches

import com.google.gson.JsonElement
import com.google.gson.JsonNull
import com.google.gson.JsonObject
import com.google.gson.JsonParser
import com.google.gson.JsonPrimitive
import java.nio.file.Files
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

class SharedSketchesTest {
    private val blink = "void setup() { WiFi.begin(WIFI_SSID); }\nvoid loop() {}\n"

    /** A Database in memory for every account, with the published rules' answers for shared sketches. */
    private class Database {
        val root = JsonObject()
        var broken = 0

        private fun at(path: String): JsonElement = path.split('/').filter(String::isNotEmpty)
            .fold(root as JsonElement) { node, key -> (node as? JsonObject)?.get(key) ?: JsonNull.INSTANCE }

        private fun write(path: String, value: JsonElement) {
            val keys = path.split('/').filter(String::isNotEmpty)
            val parent = keys.dropLast(1).fold(root) { node, key -> node.getAsJsonObject(key) ?: JsonObject().also { node.add(key, it) } }
            if (value.isJsonNull) parent.remove(keys.last()) else parent.add(keys.last(), resolve(path, value))
        }

        /** The server fills in times and counts. */
        private fun resolve(path: String, value: JsonElement): JsonElement {
            if (value !is JsonObject) return value
            val server = value[".sv"] ?: return JsonObject().apply { value.entrySet().forEach { (key, child) -> add(key, resolve("$path/$key", child)) } }
            return JsonPrimitive(if (server.isJsonPrimitive) System.currentTimeMillis() else at(path).asLong + 1)
        }

        fun account(uid: String) = object : CloudSketchTransport {
            override fun get(path: String, shallow: Boolean): JsonElement = at("users/$uid/$path").let { node ->
                if (shallow && node is JsonObject) JsonObject().apply { node.keySet().forEach { addProperty(it, true) } } else node
            }
            override fun create(path: String, sketch: JsonObject): JsonElement =
                sketch.also { write("users/$uid/$path", it) }.let { at("users/$uid/$path") }
            override fun record(path: String): Pair<JsonElement, String> = error("Not used")
            override fun replace(path: String, sketch: JsonObject, etag: String): JsonElement = error("Not used")

            override fun shared(path: String): JsonElement {
                val (top, id, field) = path.split('/')
                val entry = at("$top/$id") as? JsonObject
                val open = entry != null && (entry["info"].asJsonObject["limit"].asInt == 0 || !at("$top/$id/claims/$uid").isJsonNull)
                if (top != "shared_sketches" || field !in setOf("info", "used") && !(field == "files" && open)) throw CloudAccessDenied()
                if (field == "files" && broken-- > 0) throw CloudSketchFailure("Could not reach Cloud.")
                return at(path)
            }

            override fun update(path: String, changes: JsonObject) {
                // As it goes over the line, nulls included.
                val sent = JsonParser.parseString(changes.toString()).asJsonObject
                if (path.isNotEmpty()) {
                    val entry = at(path) as? JsonObject ?: throw CloudAccessDenied()
                    val limit = entry["info"].asJsonObject["limit"].asInt
                    if (sent.keySet() != setOf("used", "claims/$uid") || limit != 0 && entry["used"].asInt >= limit) throw CloudAccessDenied()
                }
                sent.entrySet().forEach { (key, value) -> write("$path/$key", value) }
            }
        }
    }

    private class Phone(uid: String, database: Database) {
        val cloud = CloudSketchClient(uid, database.account(uid))
        val claims = hashMapOf<String, Long>()
        val shared = cloud.shares(claims)
    }

    private fun upload(phone: Phone) = runBlocking {
        phone.cloud.upload("Blink", listOf(
            SketchFile("Blink.ino", blink), SketchFile("AGENTS.md", "the app's own"), SketchFile("src/h/Pins.h", "#pragma once\n"),
        ))
    }.id

    @Test
    fun anIdWorksAsOftenAsItsOwnerChose() {
        val database = Database()
        val (owner, friend) = Phone("owner", database) to Phone("friend", database)
        val sketch = upload(owner)
        val made = owner.shared.create(sketch, 2)
        assertTrue(made.id, Regex("mc-flshr-sktch-[A-Za-z0-9]{8}").matches(made.id))
        val seen = friend.shared.lookUp(made.id)
        assertEquals("Blink · 2 files\nThis ID works 2 more times. Opening it takes one.", seen.offer)
        assertEquals(0, owner.shared.list(sketch).single().used)
        repeat(2) {
            assertEquals(listOf("Blink.ino" to blink, "src/h/Pins.h" to "#pragma once\n"), friend.shared.download(seen).map { it.name to it.source })
        }
        assertEquals("Used 2 of 2 times · used up", owner.shared.list(sketch).single().uses)
        val refused = assertThrows(CloudSketchFailure::class.java) { friend.shared.lookUp(made.id) }
        assertEquals("This ID was for 2 uses, and all are used. Ask its owner for a new one.", refused.message)
        assertTrue(owner.shared.list("other").isEmpty())
    }

    @Test
    fun aPermanentIdWorksUntilItIsStopped() {
        val database = Database()
        val (owner, friend) = Phone("owner", database) to Phone("friend", database)
        val sketch = upload(owner)
        val id = owner.shared.create(sketch, PERMANENT_SHARE).id
        repeat(3) { friend.shared.download(friend.shared.lookUp(id)) }
        assertEquals("Permanent · used 3 times", owner.shared.list(sketch).single().uses)
        owner.shared.stop(id)
        assertTrue(owner.shared.list(sketch).isEmpty())
        assertThrows(CloudSketchFailure::class.java) { friend.shared.lookUp(id) }
    }

    @Test
    fun aDownloadThatBrokeOffTakesNoSecondUse() {
        val database = Database()
        val (owner, friend) = Phone("owner", database) to Phone("friend", database)
        val sketch = upload(owner)
        val found = friend.shared.lookUp(owner.shared.create(sketch, 1).id)
        database.broken = 3
        assertThrows(CloudSketchFailure::class.java) { friend.shared.download(found) }
        // The card makes a new client for each request; the account's claims stay.
        assertEquals("Blink.ino", friend.cloud.shares(friend.claims).download(found).first().name)
        assertEquals(1, owner.shared.list(sketch).single().used)
        assertThrows(CloudSketchFailure::class.java) { friend.shared.download(found) }
    }

    @Test
    fun idsAreReadOutOfWhatWasPasted() {
        for (text in listOf("mc-flshr-sktch-AbCd2345", "Here: MC-FLSHR-SKTCH-AbCd2345, enjoy")) {
            assertEquals("mc-flshr-sktch-AbCd2345", SharedSketch.idIn(text))
        }
        for (text in listOf("", "mc-flshr-sktch-AbCd234", "mc-flshr-sktch-AbCd23456", "mc-flshr-other-AbCd2345")) assertNull(SharedSketch.idIn(text))
        val phone = Phone("friend", Database())
        val refused = assertThrows(CloudSketchFailure::class.java) { phone.shared.lookUp("mc-flshr-simul-AbCd2345") }
        assertTrue(refused.message.orEmpty(), "MCU Simulator" in refused.message.orEmpty())
        assertThrows(CloudSketchFailure::class.java) { phone.shared.create("s1", MAX_SHARE_USES + 1) }
    }

    @Test
    fun aSharedSketchIsSavedAsANewSketchOfItsOwn() {
        val folder = Files.createTempDirectory("shared-sketches").toFile()
        try {
            val store = SketchStore(folder, "friend")
            val files = listOf(SketchFile("Blink.ino", blink), SketchFile("src/h/Pins.h", "#pragma once\n"))
            assertEquals("My_Blink", store.importShared(files, "My Blink").entry.name.stem)
            val second = store.importShared(files, "My Blink")
            assertEquals("My_Blink_2" to "My_Blink_2.ino", second.entry.name.stem to second.files.first().name)
            assertFalse(second.entry.cloud)
        } finally {
            folder.deleteRecursively()
        }
    }
}
