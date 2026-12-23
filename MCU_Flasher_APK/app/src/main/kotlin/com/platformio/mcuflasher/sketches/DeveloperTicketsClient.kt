package com.platformio.mcuflasher.sketches

import com.google.android.gms.tasks.Tasks
import com.google.firebase.FirebaseApp
import com.google.firebase.auth.FirebaseAuth
import com.google.gson.JsonObject
import com.google.gson.JsonParseException
import com.google.gson.JsonParser
import java.io.ByteArrayOutputStream
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLEncoder
import java.security.SecureRandom
import java.text.DateFormat
import java.text.SimpleDateFormat
import java.util.Calendar
import java.util.Date
import java.util.Locale
import java.util.TimeZone
import java.util.concurrent.TimeUnit

/** The desktop Developer Access lists: owner_tickets.py's statuses, severities and default categories. */
internal val TICKET_STATUSES = listOf("Open", "In Progress", "Resolved", "Closed")
internal val TICKET_SEVERITIES = listOf("Critical", "High", "Medium", "Low")
internal val TICKET_CATEGORIES = listOf(
    "GUI / Interface", "Monaco Code Editor", "Serial Monitor",
    "PlatformIO / Toolchain", "Hardware & COM Port", "Low-End & HDD", "General Defect",
)

private const val MAX_TICKET_RESPONSE_BYTES = 4 * 1024 * 1024
private val ticketKey = Regex("[A-Za-z0-9_-]{1,128}")
private val isoTime = Regex("""(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2}):(\d{2})(?:\.(\d+))?(Z|[+-]\d{2}:?\d{2})?""")

internal class TicketFailure(message: String) : IOException(message)

/** One developer ticket, in the desktop's schema at /owner/{uid}/tickets/{id}. */
internal data class DeveloperTicket(
    val id: String,
    val title: String,
    val category: String,
    val severity: String,
    val status: String,
    val description: String,
    val author: String,
    val createdAt: String,
    val updatedAt: String,
) {
    val createdMillis: Long get() = isoMillis(createdAt)
    val updatedMillis: Long get() = isoMillis(updatedAt).takeIf { it > 0 } ?: createdMillis

    /** When the ticket last changed, in the phone's date and time format. */
    val updatedLabel: String
        get() = updatedMillis.takeIf { it > 0 }
            ?.let { DateFormat.getDateTimeInstance(DateFormat.MEDIUM, DateFormat.SHORT).format(Date(it)) } ?: "unknown"

    fun json() = JsonObject().apply {
        addProperty("id", id)
        addProperty("title", title)
        addProperty("category", category)
        addProperty("severity", severity)
        addProperty("status", status)
        addProperty("description", description)
        addProperty("author", author)
        addProperty("created_at", createdAt)
        addProperty("updated_at", updatedAt)
    }

    companion object {
        fun from(key: String, value: JsonObject): DeveloperTicket? {
            fun text(name: String) = value.get(name)?.takeIf { it.isJsonPrimitive }?.asString.orEmpty()
            val id = text("id").ifEmpty { key }
            if (!ticketKey.matches(id)) return null
            return DeveloperTicket(
                id = id,
                title = text("title").ifEmpty { "Untitled Defect" },
                category = text("category").ifEmpty { "General Defect" },
                severity = text("severity").ifEmpty { "Medium" },
                status = text("status").ifEmpty { "Open" },
                description = text("description"),
                author = text("author"),
                createdAt = text("created_at"),
                updatedAt = text("updated_at"),
            )
        }

        /** A new ticket ID in the desktop's form: tkt_{epoch seconds}_{6 hex digits}. */
        fun newId(): String {
            val random = ByteArray(3).also(SecureRandom()::nextBytes)
            return "tkt_${System.currentTimeMillis() / 1000}_" + random.joinToString("") { "%02x".format(it) }
        }

        /** Now as the desktop writes it: an ISO 8601 UTC time with microseconds. */
        fun now(): String = SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ss.SSS'000+00:00'", Locale.US)
            .apply { timeZone = TimeZone.getTimeZone("UTC") }.format(Date())
    }
}

private fun isoMillis(value: String): Long {
    val match = isoTime.matchEntire(value.trim()) ?: return 0L
    val (year, month, day, hour, minute, second) = match.destructured
    val calendar = Calendar.getInstance(TimeZone.getTimeZone("UTC"), Locale.US).apply {
        clear()
        set(year.toInt(), month.toInt() - 1, day.toInt(), hour.toInt(), minute.toInt(), second.toInt())
    }
    val fraction = match.groupValues[7].take(3).padEnd(3, '0').ifEmpty { "0" }.toLong()
    val zone = match.groupValues[8]
    val offset = if (zone.isEmpty() || zone == "Z") 0L else {
        val digits = zone.substring(1).replace(":", "")
        val minutes = digits.take(2).toLong() * 60 + digits.drop(2).toLong()
        (if (zone[0] == '-') -minutes else minutes) * 60_000
    }
    return calendar.timeInMillis + fraction - offset
}

/** The signed-in account's developer tickets over the Firebase Database REST API, as the desktop keeps them. */
internal class DeveloperTicketsClient(private val uid: String, token: String) {
    private val auth = URLEncoder.encode(token, "UTF-8")

    init {
        if (!ticketKey.matches(uid) || token.isBlank()) throw TicketFailure("Sign in to open the developer tickets.")
    }

    fun list(): List<DeveloperTicket> {
        val body = request("tickets", "GET", null)
        if (body.isEmpty() || body == "null") return emptyList()
        val root = try {
            JsonParser.parseString(body)
        } catch (_: JsonParseException) {
            throw TicketFailure("The ticket list is invalid.")
        }
        if (!root.isJsonObject) return emptyList()
        return root.asJsonObject.entrySet().mapNotNull { (key, value) ->
            if (value.isJsonObject) DeveloperTicket.from(key, value.asJsonObject) else null
        }.sortedByDescending { it.createdMillis }
    }

    fun save(ticket: DeveloperTicket) {
        request("tickets/${checked(ticket.id)}", "PUT", ticket.json().toString())
    }

    /** Changes only [fields] (and updated_at), as the desktop's PATCH does, so other fields stay as stored. */
    fun patch(id: String, fields: Map<String, String>) {
        val body = JsonObject().apply { fields.forEach { (name, value) -> addProperty(name, value) } }
        request("tickets/${checked(id)}", "PATCH", body.toString())
    }

    fun delete(id: String) {
        request("tickets/${checked(id)}", "DELETE", null)
    }

    private fun checked(id: String) = id.also { if (!ticketKey.matches(it)) throw TicketFailure("This ticket ID is invalid.") }

    private fun request(path: String, method: String, body: String?): String {
        val connection = URL("$CLOUD_DATABASE/owner/$uid/$path.json?auth=$auth").openConnection() as HttpURLConnection
        connection.instanceFollowRedirects = false
        connection.connectTimeout = 8_000
        connection.readTimeout = 12_000
        connection.setRequestProperty("Accept", "application/json")
        try {
            // HttpURLConnection has no PATCH; Firebase accepts it as a POST with this override.
            connection.requestMethod = if (method == "PATCH") "POST" else method
            if (method == "PATCH") connection.setRequestProperty("X-HTTP-Method-Override", "PATCH")
            if (body != null) {
                val bytes = body.encodeToByteArray()
                connection.doOutput = true
                connection.setRequestProperty("Content-Type", "application/json; charset=utf-8")
                connection.setFixedLengthStreamingMode(bytes.size)
                connection.outputStream.use { it.write(bytes) }
            }
            when (val status = connection.responseCode) {
                200, 204 -> Unit
                401 -> throw TicketExpired()
                403 -> throw TicketFailure("This account cannot open developer tickets.")
                else -> throw TicketFailure("The ticket request failed (HTTP $status).")
            }
            val output = ByteArrayOutputStream()
            connection.inputStream.use { input ->
                val buffer = ByteArray(16 * 1024)
                while (true) {
                    val count = input.read(buffer)
                    if (count < 0) break
                    if (output.size() + count > MAX_TICKET_RESPONSE_BYTES) throw TicketFailure("The ticket list is too large.")
                    output.write(buffer, 0, count)
                }
            }
            return output.toString("UTF-8")
        } catch (failure: TicketFailure) {
            throw failure
        } catch (expired: TicketExpired) {
            throw expired
        } catch (_: IOException) {
            throw TicketFailure("Could not reach the cloud. Check your connection and try again.")
        } finally {
            connection.disconnect()
        }
    }

    companion object {
        /** Runs [action] with a client for the signed-in account [uid]; an expired token is renewed once. */
        fun <T> withClient(uid: String, action: (DeveloperTicketsClient) -> T): T {
            if (FirebaseApp.getInstance().options.databaseUrl?.trimEnd('/') != CLOUD_DATABASE) {
                throw TicketFailure("Developer tickets are unavailable for this Firebase project.")
            }
            val auth = FirebaseAuth.getInstance()
            fun client(refresh: Boolean): DeveloperTicketsClient {
                val user = auth.currentUser?.takeIf { it.uid == uid } ?: throw TicketFailure("Sign in to open the developer tickets.")
                val token = try {
                    Tasks.await(user.getIdToken(refresh), 15, TimeUnit.SECONDS)?.token
                } catch (_: Exception) {
                    null
                }
                if (token == null || auth.currentUser?.uid != uid) {
                    throw TicketFailure("Could not verify the account. Sign in again and retry.")
                }
                return DeveloperTicketsClient(uid, token)
            }
            return try {
                action(client(refresh = false))
            } catch (_: TicketExpired) {
                try {
                    action(client(refresh = true))
                } catch (_: TicketExpired) {
                    throw TicketFailure("Cloud access was denied. Sign in again and retry.")
                }
            }
        }
    }
}

private class TicketExpired : IOException("The sign-in expired.")
