package com.platformio.mcuflasher

import android.net.Network
import java.io.ByteArrayOutputStream
import java.io.IOException
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.Inet4Address
import java.net.InetAddress
import java.net.InetSocketAddress
import java.net.MulticastSocket
import java.net.NetworkInterface
import java.net.ServerSocket
import java.net.Socket
import java.net.SocketTimeoutException
import java.security.MessageDigest
import javax.crypto.Mac
import javax.crypto.spec.SecretKeySpec
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive

/** A board running ArduinoOTA on the phone's network: announced over mDNS, or typed in by address. */
internal data class WifiBoard(
    val address: String,
    val instance: String = "",
    val hostname: String = "",
    val otaPort: Int = OtaNetwork.ESP32_PORT,
    val board: String = "",
    val auth: Boolean = false,
    val gone: Boolean = false,
    val typed: Boolean = false,
) {
    val label get() = instance.ifEmpty { hostname.removeSuffix(".local").ifEmpty { address } }
}

internal open class OtaException(message: String) : IOException(message)

/** The user declined: the board keeps the firmware it runs. */
internal class OtaCancelled(message: String) : OtaException(message)

/**
 * ArduinoOTA as the desktop's main/core/ota_network.py speaks it. Boards announce `_arduino._tcp` over mDNS, the
 * service the Arduino IDE lists as network ports, and uploads follow Espressif's tools/espota.py, including its
 * PBKDF2-SHA256 and older MD5 passwords.
 */
internal object OtaNetwork {
    const val ESP32_PORT = 3232
    const val ESP8266_PORT = 8266

    /** An OTA sketch's command server, `WiFiServer server(5000)`: the Serial monitor's Wi-Fi link. */
    const val COMMAND_PORT = 5000
    private const val SERVICE = "_arduino._tcp.local"
    private const val MDNS_GROUP = "224.0.0.251"
    private const val MDNS_PORT = 5353
    private const val FLASH = 0
    private const val AUTH = 200
    private const val CHUNK = 1024
    private const val PTR = 12
    private const val TXT = 16
    private const val SRV = 33
    private const val A = 1

    /** One PTR question with the unicast-response bit, so boards answer this socket directly. */
    fun queryPacket(): ByteArray = ByteArrayOutputStream().apply {
        write(byteArrayOf(0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0))
        for (label in SERVICE.split('.')) {
            write(label.length)
            write(label.toByteArray())
        }
        write(byteArrayOf(0, 0, PTR.toByte(), 0x80.toByte(), 0x01))
    }.toByteArray()

    private fun u16(data: ByteArray, at: Int) = ((data[at].toInt() and 0xff) shl 8) or (data[at + 1].toInt() and 0xff)

    private fun readName(data: ByteArray, start: Int): Pair<String, Int> {
        val labels = mutableListOf<String>()
        var offset = start
        var end = -1
        var jumps = 0
        while (true) {
            val length = data[offset].toInt() and 0xff
            if ((length and 0xC0) == 0xC0) {
                require(++jumps <= 16) { "compressed name loops" }
                if (end < 0) end = offset + 2
                offset = u16(data, offset) and 0x3FFF
                continue
            }
            offset += 1
            if (length == 0) return labels.joinToString(".") to (if (end < 0) offset else end)
            if (offset + length > data.size) throw IndexOutOfBoundsException("truncated name")
            labels += String(data, offset, length, Charsets.UTF_8)
            offset += length
        }
    }

    private fun txt(data: ByteArray, start: Int, end: Int): Map<String, String> {
        val values = HashMap<String, String>()
        var index = start
        while (index < end) {
            val length = data[index].toInt() and 0xff
            val item = String(data, index + 1, minOf(length, end - index - 1), Charsets.UTF_8)
            index += 1 + length
            val key = item.substringBefore('=')
            if (key.isNotEmpty()) values[key.lowercase()] = item.substringAfter('=', "")
        }
        return values
    }

    /** The OTA boards one mDNS answer announces; [source] is the address it came from. */
    fun parseResponse(data: ByteArray, source: String): List<WifiBoard> {
        val instances = mutableListOf<Pair<String, Long>>()
        val services = HashMap<String, Pair<Int, String>>()
        val texts = HashMap<String, Map<String, String>>()
        val addresses = HashMap<String, String>()
        try {
            if ((u16(data, 2) and 0x8000) == 0) return emptyList()
            var offset = 12
            repeat(u16(data, 4)) { offset = readName(data, offset).second + 4 }
            repeat(u16(data, 6) + u16(data, 8) + u16(data, 10)) {
                val (owner, at) = readName(data, offset)
                val kind = u16(data, at)
                val ttl = (u16(data, at + 4).toLong() shl 16) or u16(data, at + 6).toLong()
                val length = u16(data, at + 8)
                val start = at + 10
                offset = start + length
                if (offset > data.size) throw IndexOutOfBoundsException("truncated record")
                val name = owner.lowercase()
                when {
                    kind == PTR && name == SERVICE -> instances += readName(data, start).first to ttl
                    kind == SRV -> services[name] = u16(data, start + 4) to readName(data, start + 6).first
                    kind == TXT -> texts[name] = txt(data, start, offset)
                    kind == A && length == 4 -> addresses[name] =
                        (0 until 4).joinToString(".") { (data[start + it].toInt() and 0xff).toString() }
                }
            }
        } catch (_: RuntimeException) {
            return emptyList()
        }
        return instances.map { (instance, ttl) ->
            val (port, host) = services[instance.lowercase()] ?: (0 to "")
            val values = texts[instance.lowercase()].orEmpty()
            WifiBoard(
                address = addresses[host.lowercase()] ?: source,
                instance = instance.substringBefore("._arduino"),
                hostname = host.trimEnd('.').lowercase(),
                otaPort = port.takeIf { it != 0 } ?: ESP32_PORT,
                board = values["board"].orEmpty(),
                auth = values["auth_upload"].orEmpty().lowercase() == "yes",
                gone = ttl == 0L,
            )
        }
    }

    /** Asks the networks once; collects the boards that answer within [timeoutMs]. [network] carries the sockets. */
    fun discover(network: Network?, timeoutMs: Int = 1500): List<WifiBoard> {
        val boards = LinkedHashMap<String, WifiBoard>()
        MulticastSocket().use { socket ->
            network?.bindSocket(socket)
            socket.timeToLive = 255
            val query = queryPacket()
            val packet = DatagramPacket(query, query.size, InetAddress.getByName(MDNS_GROUP), MDNS_PORT)
            var sent = false
            for (face in multicastInterfaces()) {
                try {
                    socket.networkInterface = face
                    socket.send(packet)
                    sent = true
                } catch (_: IOException) {
                    // Not reachable from this socket's network: the next interface may be.
                }
            }
            if (!sent) socket.send(packet)
            val deadline = System.nanoTime() + timeoutMs * 1_000_000L
            val buffer = ByteArray(9000)
            while (true) {
                val left = ((deadline - System.nanoTime()) / 1_000_000).toInt()
                if (left <= 0) break
                socket.soTimeout = left
                val answer = DatagramPacket(buffer, buffer.size)
                try {
                    socket.receive(answer)
                } catch (_: SocketTimeoutException) {
                    break
                }
                parseResponse(buffer.copyOf(answer.length), answer.address.hostAddress.orEmpty())
                    .forEach { boards[it.address] = it }
            }
        }
        return boards.values.filterNot { it.gone }
    }

    private fun multicastInterfaces(): List<NetworkInterface> = try {
        NetworkInterface.getNetworkInterfaces()?.toList().orEmpty().filter { face ->
            face.isUp && !face.isLoopback && face.supportsMulticast() &&
                face.inetAddresses.toList().any { it is Inet4Address && !it.isLinkLocalAddress }
        }
    } catch (_: IOException) {
        emptyList()
    }

    private fun digest(algorithm: String, bytes: ByteArray) =
        MessageDigest.getInstance(algorithm).digest(bytes).joinToString("") { "%02x".format(it) }

    /** PBKDF2-HMAC-SHA256 with one 32-byte block, as hashlib.pbkdf2_hmac returns; Android 7 lacks the JCA name. */
    private fun pbkdf2(password: ByteArray, salt: ByteArray, iterations: Int): ByteArray {
        val mac = Mac.getInstance("HmacSHA256").apply { init(SecretKeySpec(password, "HmacSHA256")) }
        var block = mac.doFinal(salt + byteArrayOf(0, 0, 0, 1))
        val key = block.copyOf()
        repeat(iterations - 1) {
            block = mac.doFinal(block)
            for (i in key.indices) key[i] = (key[i].toInt() xor block[i].toInt()).toByte()
        }
        return key
    }

    /** (cnonce, response) answering the board's AUTH challenge, computed as espota.py does. */
    fun authResponse(nonce: String, password: String, cnonceText: String, md5Password: Boolean = false): Pair<String, String> {
        if (nonce.length == 32) { // ArduinoOTA before arduino-esp32 3.3.1, and ESP8266
            val cnonce = digest("MD5", cnonceText.toByteArray())
            val secret = digest("MD5", password.toByteArray())
            return cnonce to digest("MD5", "$secret:$nonce:$cnonce".toByteArray())
        }
        val cnonce = digest("SHA-256", cnonceText.toByteArray())
        val secret = digest(if (md5Password) "MD5" else "SHA-256", password.toByteArray())
        val key = pbkdf2(secret.toByteArray(), "$nonce:$cnonce".toByteArray(), 10_000).joinToString("") { "%02x".format(it) }
        return cnonce to digest("SHA-256", "$key:$nonce:$cnonce".toByteArray())
    }

    private fun words(text: String) = text.trim().split(Regex("\\s+")).filter(String::isNotEmpty)

    /**
     * Sends [firmware] to the ArduinoOTA board at [host]; returns a short result note. [password] gives the password
     * to try when the board asks for one (retry is true after a refusal), or null to give up; [progress] follows the
     * bytes the board accepted. Failures throw [OtaException]; the board then keeps the firmware it runs.
     */
    suspend fun send(
        host: String,
        port: Int,
        firmware: ByteArray,
        network: Network?,
        password: suspend (retry: Boolean) -> String?,
        progress: (sent: Int, total: Int) -> Unit,
        log: (String) -> Unit,
        tries: Int = 10,
        inviteTimeoutMs: Int = 10_000,
    ): String {
        val size = firmware.size
        val md5 = digest("MD5", firmware)
        val remote = InetSocketAddress(InetAddress.getByName(host), port)
        return ServerSocket(0).use { server ->
            var early: Socket? = null
            try {
                val invitation = "$FLASH ${server.localPort} $size $md5\n"
                var passwordNeeded = false
                val invite: suspend (Boolean) -> String = { first ->
                    log(if (first) "Sending invitation to $host:$port…" else "Asking the board again…")
                    var answer: String? = null
                    var left = tries
                    while (answer == null && left-- > 0) {
                        answer = udpAnswer(remote, invitation, inviteTimeoutMs, network, server.takeUnless { passwordNeeded }) {
                            early = it
                        }
                    }
                    answer ?: throw OtaException(
                        "No answer from $host:$port. Check that the board is on, joined this network and runs a sketch " +
                            "that calls ArduinoOTA.handle() often.",
                    )
                }
                val answer = invite(true)
                if (answer.startsWith("AUTH")) {
                    passwordNeeded = true
                    authenticate(remote, answer, { invite(false) }, password, "firmware.bin$size$md5$host", network, log)
                } else if (answer != "OK") {
                    throw OtaException("The board refused the upload: ${answer.ifEmpty { "empty answer" }}")
                }
                log("Waiting for the board to connect…")
                val connection = early ?: try {
                    server.soTimeout = 10_000
                    server.accept()
                } catch (_: SocketTimeoutException) {
                    throw OtaException(
                        "The board accepted the upload but never connected back. Keep the phone and the board on the " +
                            "same Wi-Fi network, then upload again.",
                    )
                }
                early = null
                connection.use { transfer(it, firmware, progress) }
            } finally {
                early?.close()
            }
        }
    }

    /** Sends [message] and waits for one answer; a board that already connected back to [server] counts as OK. */
    private suspend fun udpAnswer(
        remote: InetSocketAddress,
        message: String,
        timeoutMs: Int,
        network: Network?,
        server: ServerSocket?,
        connected: (Socket) -> Unit,
    ): String? {
        val socket = DatagramSocket()
        try {
            network?.bindSocket(socket)
            val bytes = message.toByteArray()
            socket.send(DatagramPacket(bytes, bytes.size, remote))
            val deadline = System.nanoTime() + timeoutMs * 1_000_000L
            val buffer = ByteArray(128)
            while (true) {
                currentCoroutineContext().ensureActive()
                val left = (deadline - System.nanoTime()) / 1_000_000
                if (left <= 0) return null
                socket.soTimeout = left.coerceIn(1, 250).toInt()
                try {
                    val packet = DatagramPacket(buffer, buffer.size)
                    socket.receive(packet)
                    return String(buffer, 0, packet.length, Charsets.UTF_8).trim()
                } catch (_: SocketTimeoutException) {
                    // No answer yet.
                } catch (_: IOException) {
                    return null // Nothing listens at that port, so no answer.
                }
                if (server != null) {
                    server.soTimeout = 1
                    try {
                        connected(server.accept())
                        return "OK" // Its answer was lost, but it is already connecting for the data.
                    } catch (_: SocketTimeoutException) {
                        // Not connecting yet.
                    }
                }
            }
        } finally {
            socket.close()
        }
    }

    private suspend fun authenticate(
        remote: InetSocketAddress,
        firstChallenge: String,
        invite: suspend () -> String,
        password: suspend (Boolean) -> String?,
        cnonceText: String,
        network: Network?,
        log: (String) -> Unit,
    ) {
        var challenge = firstChallenge
        var retry = false
        while (true) {
            val secret = password(retry)
            if (secret == null) {
                // Return the board to idle; it would otherwise swallow the next invitation.
                DatagramSocket().use { socket ->
                    network?.bindSocket(socket)
                    val bytes = "$AUTH 0 0\n".toByteArray()
                    socket.send(DatagramPacket(bytes, bytes.size, remote))
                }
                throw OtaCancelled("The board asks for its OTA password; the upload was cancelled without one.")
            }
            var nonce = words(challenge).getOrNull(1).orEmpty()
            if (nonce.length != 32 && nonce.length != 64) throw OtaException("The board sent an unknown challenge: $challenge")
            // arduino-esp32 3.3.1+ hashes the password with SHA-256; boards that stored an MD5 hash need the second try.
            val schemes = if (nonce.length == 32) listOf(false) else listOf(false, true)
            for ((attempt, md5Password) in schemes.withIndex()) {
                if (attempt > 0) {
                    challenge = invite()
                    nonce = if (challenge.startsWith("AUTH ")) words(challenge).getOrNull(1).orEmpty() else ""
                    if (nonce.length != 64) throw OtaException("The board did not ask for the password again: $challenge")
                }
                log("Checking the OTA password…")
                val (cnonce, response) = authResponse(nonce, secret, cnonceText, md5Password)
                if (udpAnswer(remote, "$AUTH $cnonce $response\n", 10_000, network, null) {} == "OK") return
            }
            retry = true
            challenge = invite()
            if (!challenge.startsWith("AUTH")) throw OtaException("The board did not ask for the password again: $challenge")
        }
    }

    private suspend fun transfer(connection: Socket, data: ByteArray, progress: (Int, Int) -> Unit): String {
        val size = data.size
        var sent = 0
        var answer = ""
        val reply = ByteArray(64)
        try {
            connection.soTimeout = 10_000
            val output = connection.getOutputStream()
            val input = connection.getInputStream()
            while (sent < size) {
                currentCoroutineContext().ensureActive()
                val length = minOf(CHUNK, size - sent)
                output.write(data, sent, length)
                output.flush()
                val count = input.read(reply, 0, 10)
                answer = if (count > 0) String(reply, 0, count, Charsets.UTF_8) else ""
                sent += length
                progress(sent, size)
            }
            var received = answer
            val deadline = System.nanoTime() + 60_000_000_000L
            while ("OK" !in received && System.nanoTime() < deadline) {
                connection.soTimeout = ((deadline - System.nanoTime()) / 1_000_000).coerceAtLeast(100).toInt()
                val count = input.read(reply)
                if (count <= 0) break
                received += String(reply, 0, count, Charsets.UTF_8)
            }
            if ("OK" in received) return "The board checked the new firmware and is restarting with it."
            val trailing = received.trim().replace(Regex("^\\d+"), "").trim()
            if (trailing.isNotEmpty() && !trailing.all(Char::isDigit)) throw OtaException("The board rejected the firmware: $trailing")
            return "All data was sent; the board closed the link before confirming. It may already be restarting."
        } catch (_: SocketTimeoutException) {
            throw OtaException(
                "The board stopped answering after $sent of $size bytes. It keeps the firmware it was running; upload " +
                    "again when the Wi-Fi link is steady.",
            )
        } catch (failure: OtaException) {
            throw failure
        } catch (failure: IOException) {
            throw OtaException(
                "The Wi-Fi link dropped after $sent of $size bytes (${failure.message}). The board keeps the firmware it " +
                    "was running.",
            )
        }
    }

    /** Opens the Serial monitor's link to the sketch's command server; reads time out every 250 ms. */
    fun connectMonitor(host: String, network: Network?): Socket {
        val socket = network?.socketFactory?.createSocket() ?: Socket()
        try {
            socket.keepAlive = true
            socket.connect(InetSocketAddress(host, COMMAND_PORT), 3_000)
            socket.soTimeout = 250
            return socket
        } catch (failure: IOException) {
            socket.close()
            throw failure
        }
    }
}

/** What a Wi-Fi upload checks in the sketch it sends, as the desktop's main/core/ota.py does. */
internal data class OtaSketch(val ota: Boolean, val password: String?) {
    companion object {
        private const val STRING = """"((?:\\.|[^"\\\n])*)""""

        // Comments and raw strings become spaces; string literals stay, so "http://…" is never read as a comment.
        private val COMMENT = Regex(
            """\b(?:u8|[uUL])?R"([^()\\\s"]{0,16})\(.*?\)\1"|("(?:\\.|[^"\\\n])*")|//[^\n]*|/\*.*?(?:\*/|\z)""",
            RegexOption.DOT_MATCHES_ALL,
        )
        private val BEGIN = Regex("""\bArduinoOTA\s*\.\s*begin\s*\(""")
        private val DEFINE = Regex("""^[ \t]*#[ \t]*define[ \t]+(\w+)[ \t]+(?:F\(\s*)?$STRING""", RegexOption.MULTILINE)
        private val ASSIGN = Regex("""\b(\w+)\s*(?:\[[^\]\n]*\]\s*)?(?:PROGMEM\s*)?=\s*(?:F\(\s*)?$STRING""")
        private val PASSWORD = Regex(
            """\bArduinoOTA\s*\.\s*(setPassword|setPasswordHash)\s*\(\s*(?:F\(\s*$STRING\s*\)|$STRING|(\w+)(?:\s*\.\s*c_str\s*\(\s*\))?)\s*\)""",
        )

        private fun unescape(text: String) = text.replace(Regex("""\\(.)"""), "$1")

        fun read(code: String): OtaSketch {
            val clean = COMMENT.replace(code) { it.groups[2]?.value ?: " " }
            val names = HashMap<String, String>()
            DEFINE.findAll(clean).forEach { names[it.groupValues[1]] = unescape(it.groupValues[2]) }
            ASSIGN.findAll(clean).forEach { names[it.groupValues[1]] = unescape(it.groupValues[2]) }
            val call = PASSWORD.findAll(clean).lastOrNull()
            val value = call?.let { match ->
                match.groups[2]?.value?.let(::unescape) ?: match.groups[3]?.value?.let(::unescape)
                    ?: match.groups[4]?.value?.let(names::get)
            }
            return OtaSketch(BEGIN.containsMatchIn(clean), value.takeIf { call?.groupValues?.get(1) == "setPassword" })
        }
    }
}
