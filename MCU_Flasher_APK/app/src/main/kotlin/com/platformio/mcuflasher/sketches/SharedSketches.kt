package com.platformio.mcuflasher.sketches

import com.google.gson.JsonObject
import com.google.gson.JsonPrimitive
import java.security.SecureRandom

/** The limit of an ID that always works. */
internal const val PERMANENT_SHARE = 0
internal const val MAX_SHARE_USES = 100_000
private const val MAX_SHARES = 100
// Without the characters that read alike: 0 and O, 1, l and I.
private const val ID_LETTERS = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789"
private val sharedId = Regex("(?<![A-Za-z0-9])mc-flshr-(sktch|simul)-([A-Za-z0-9]{8})(?![A-Za-z0-9])", RegexOption.IGNORE_CASE)
// The rules give out the files for two minutes after a use.
private const val CLAIM_MS = 100_000L

/** An ID of a shared sketch: what it opens, for how many uses ([limit], or [PERMANENT_SHARE]), and how many it had. */
internal data class SharedSketch(
    val id: String, val name: String, val fileCount: Int, val createdAt: Long, val limit: Int, val used: Int,
) {
    val usedUp: Boolean get() = limit != PERMANENT_SHARE && used >= limit

    /** What the ID gives, as the person who entered it reads it before it takes a use. */
    val offer: String
        get() = "$name · $fileCount ${if (fileCount == 1) "file" else "files"}\n" +
            if (limit == PERMANENT_SHARE) "This ID is permanent."
            else "This ID works ${limit - used} more ${times(limit - used)}. Opening it takes one."

    /** How far the ID is used, as its owner reads it. */
    val uses: String
        get() = when {
            limit != PERMANENT_SHARE -> "Used $used of $limit ${times(limit)}" + if (usedUp) " · used up" else ""
            used == 0 -> "Permanent · not used yet"
            else -> "Permanent · used $used ${times(used)}"
        }

    private fun times(count: Int) = if (count == 1) "time" else "times"

    companion object {
        /** The ID in what a person typed or pasted, also from the middle of a message, or null. */
        fun idIn(text: String): String? = sharedId.find(text)?.let { "mc-flshr-${it.groupValues[1].lowercase()}-${it.groupValues[2]}" }
    }
}

/**
 * Shared Sketch, as the desktop's `main/core/shared_sketches.py` keeps it: a copy of one Cloud revision at
 * `/shared_sketches/<ID>`, apart from its owner's account. The Database's rules count the uses and keep the limit.
 */
internal class SharedSketchClient(
    private val uid: String,
    private val transport: CloudSketchTransport,
    private val cloud: CloudSketchClient,
    /** When this account's use of an ID was counted, so that a download that broke off takes no second use. */
    private val claims: MutableMap<String, Long>,
    private val now: () -> Long = System::currentTimeMillis,
) {
    /** Shares the revision that Cloud holds of sketch [sketchId] under a new ID that works [limit] times. */
    fun create(sketchId: String, limit: Int): SharedSketch {
        if (limit !in PERMANENT_SHARE..MAX_SHARE_USES) {
            throw CloudSketchFailure("Choose between 1 and $MAX_SHARE_USES uses, or a permanent ID.")
        }
        val sketch = cloud.latest(sketchId)
        val files = cloud.cloudFiles(cloud.download(sketch))
        if (index().size >= MAX_SHARES) {
            throw CloudSketchFailure("This account already shares $MAX_SHARES IDs. Stop sharing one first.")
        }
        val random = SecureRandom()
        val id = "mc-flshr-sktch-" + String(CharArray(8) { ID_LETTERS[random.nextInt(ID_LETTERS.length)] })
        val shared = SharedSketch(id, sketch.name, files.size, now(), limit, used = 0)
        change(JsonObject().apply {
            add("shared_sketches/$id", JsonObject().apply {
                addProperty("owner", uid)
                add("info", JsonObject().apply {
                    addProperty("name", shared.name)
                    addProperty("file_count", shared.fileCount)
                    addProperty("created_at", shared.createdAt)
                    addProperty("limit", limit)
                })
                addProperty("used", 0)
                add("files", cloud.fileEntries(files))
            })
            add("users/$uid/shared_ids/$id", JsonObject().apply {
                addProperty("sketch_id", sketchId)
                addProperty("created_at", shared.createdAt)
            })
        })
        return shared
    }

    /** The IDs of Cloud sketch [sketchId], newest first. */
    fun list(sketchId: String): List<SharedSketch> =
        index().filterValues { it == sketchId }.keys.mapNotNull(::read).sortedByDescending(SharedSketch::createdAt)

    /** Removes the shared copy: [id] opens nothing from now on. Copies that people already have stay theirs. */
    fun stop(id: String) = change(JsonObject().apply {
        add("shared_sketches/$id", null)
        add("users/$uid/shared_ids/$id", null)
    })

    /** What [id] opens. Uses nothing. */
    fun lookUp(id: String): SharedSketch {
        if ("-simul-" in id) {
            throw CloudSketchFailure("This ID opens a project of MCU Simulator. Enter it under Shared Sketch there, on a computer.")
        }
        val found = read(id) ?: throw CloudSketchFailure(
            "No shared sketch has this ID. Check its letters, capitals included, or ask for a new ID: " +
                "its owner may have stopped sharing it.",
        )
        if (found.usedUp && !claimed(id)) {
            throw CloudSketchFailure(
                (if (found.limit == 1) "This ID was for 1 use, and it is used." else "This ID was for ${found.limit} uses, and all are used.") +
                    " Ask its owner for a new one.",
            )
        }
        return found
    }

    /** Uses the ID of [sketch] once and gives its files, the main file first. */
    fun download(sketch: SharedSketch): List<SketchFile> {
        val id = sketch.id
        val latest = lookUp(id)
        if (!claimed(id)) {
            try {
                transport.update("shared_sketches/$id", JsonObject().apply {
                    add("used", server("increment", JsonPrimitive(1)))
                    add("claims/$uid", JsonObject().apply { addProperty(".sv", "timestamp") })
                })
            } catch (_: CloudAccessDenied) {
                lookUp(id) // Says that it was stopped, or that someone else had its last use.
                notReady()
            }
            claims[id] = now()
        }
        val files = (1..3).firstNotNullOf { attempt ->
            try {
                transport.shared("shared_sketches/$id/files")
            } catch (failure: CloudAccessDenied) {
                throw failure
            } catch (_: CloudSketchFailure) {
                if (attempt == 3) {
                    throw CloudSketchFailure(
                        "The download stopped before it was complete. Try the same ID again now: " +
                            "for a short while that takes no second use.",
                    )
                }
                null
            }
        }
        return cloud.verified(files, latest.name).also { claims.remove(id) }
    }

    private fun claimed(id: String) = claims[id]?.let { now() - it < CLAIM_MS } == true

    private fun server(name: String, value: JsonPrimitive) = JsonObject().apply {
        add(".sv", JsonObject().apply { add(name, value) })
    }

    private fun read(id: String): SharedSketch? = try {
        val info = transport.shared("shared_sketches/$id/info")
        if (info.isJsonNull) null else info.objectValue().let {
            val used = JsonObject().apply { add("used", transport.shared("shared_sketches/$id/used")) }.number("used")
            SharedSketch(
                id, it.string("name"), it.number("file_count").toInt(), it.number("created_at"),
                it.number("limit").toInt(), used.toInt(),
            )
        }
    } catch (_: CloudAccessDenied) {
        notReady()
    }

    /** The account's IDs, each with the Cloud sketch it shares. */
    private fun index(): Map<String, String> {
        val rows = transport.get("shared_ids")
        return if (rows.isJsonNull) emptyMap() else rows.objectValue().entrySet()
            .filter { (id, row) -> SharedSketch.idIn(id) == id && row.isJsonObject }
            .associate { (id, row) -> id to row.objectValue().string("sketch_id") }
    }

    private fun change(changes: JsonObject) = try {
        transport.update("", changes)
    } catch (_: CloudAccessDenied) {
        notReady()
    }

    private fun notReady(): Nothing = throw CloudSketchFailure("Shared sketches are not switched on in the cloud yet. Try again later.")
}
