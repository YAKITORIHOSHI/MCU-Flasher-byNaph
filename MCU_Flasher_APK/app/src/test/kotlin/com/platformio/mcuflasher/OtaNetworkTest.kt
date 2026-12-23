package com.platformio.mcuflasher

import java.io.ByteArrayOutputStream
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.InetAddress
import java.net.Socket
import java.security.MessageDigest
import java.util.concurrent.atomic.AtomicReference
import kotlin.concurrent.thread
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test

class OtaNetworkTest {
    private fun bytes(hex: String) = hex.chunked(2).map { it.toInt(16).toByte() }.toByteArray()

    // The desktop's verify_ota.py mdns_answer(): what ArduinoOTA's MDNS.enableArduino() answers, with compressed names.
    private val records = "085f61726475696e6f045f746370056c6f63616c00000c000100000078000e0b4761726167652d446f6f72c00cc02b" +
        "00210001000000780014000000000ca00b6761726167652d646f6f72c01ac02b0010000100000078002b0d626f6172643d65737033" +
        "3273330c7463705f636865636b3d6e6f0f617574685f75706c6f61643d796573"
    private val answer = bytes("000084000000000100000003" + records + "c04b00010001000000780004c0a80132")
    private val withoutAddress = bytes("000084000000000100000002$records")

    @Test
    fun theQuestionIsTheDesktopsAndAsksForADirectAnswer() {
        assertEquals(
            "000000000001000000000000085f61726475696e6f045f746370056c6f63616c00000c8001",
            OtaNetwork.queryPacket().joinToString("") { "%02x".format(it) },
        )
    }

    @Test
    fun answersResolveCompressedNames() {
        assertEquals(
            listOf(WifiBoard("192.168.1.50", "Garage-Door", "garage-door.local", 3232, "esp32s3", auth = true)),
            OtaNetwork.parseResponse(answer, "192.168.1.1"),
        )
        assertEquals("10.0.0.7", OtaNetwork.parseResponse(withoutAddress, "10.0.0.7").single().address)
        // The same answer with every TTL 0: the board says goodbye.
        val goodbye = bytes(
            "000084000000000100000003085f61726475696e6f045f746370056c6f63616c00000c000100000000000e0b4761726167652d446f" +
                "6f72c00cc02b00210001000000000014000000000ca00b6761726167652d646f6f72c01ac02b0010000100000000002b0d626f61" +
                "72643d657370333273330c7463705f636865636b3d6e6f0f617574685f75706c6f61643d796573c04b00010001000000000004c0a80132",
        )
        assertTrue("A goodbye drops the board", OtaNetwork.parseResponse(goodbye, "x").single().gone)
    }

    @Test
    fun damagedOrForeignPacketsAreIgnored() {
        val looping = bytes("000084000000000100000000c00c") + ByteArray(10)
        assertEquals(emptyList<WifiBoard>(), OtaNetwork.parseResponse(looping, "x"))
        assertEquals(emptyList<WifiBoard>(), OtaNetwork.parseResponse(answer.copyOf(60), "x"))
        assertEquals(emptyList<WifiBoard>(), OtaNetwork.parseResponse(OtaNetwork.queryPacket(), "x"))
    }

    @Test
    fun passwordAnswersMatchTheDesktopsEspota() {
        // Values from main/core/ota_network.py auth_response.
        val nonce = "0123456789abcdef0123456789abcdef"
        val text = "firmware.bin1048576d41d8cd98f00b204e9800998ecf8427e192.168.1.50"
        assertEquals(
            "a7174c5b4635d8cd64125efeb2a4447a" to "febe1bf988bdee95fbe03a0d0400d0fc",
            OtaNetwork.authResponse(nonce, "admin", text),
        )
        val cnonce = "74865110ddd974e0f8e497ea4bd73f2211dd3846a3d0b88d86b22ac844255f90"
        assertEquals(
            cnonce to "646438251aa24caa4be7d2a3f41f15c2d83fea1c2e07cc821f3ce3f70dbd9721",
            OtaNetwork.authResponse(nonce + nonce, "admin", text),
        )
        assertEquals(
            cnonce to "89e04265fc257f5786a0567b9bc2366ca922dd58685a63933382de42f42dc359",
            OtaNetwork.authResponse(nonce + nonce, "admin", text, md5Password = true),
        )
    }

    @Test
    fun theSketchCheckFindsArduinoOtaAndItsPassword() {
        assertEquals(OtaSketch(true, "admin"), OtaSketch.read("void setup() { ArduinoOTA.setPassword(\"admin\"); ArduinoOTA.begin(); }"))
        assertEquals(
            OtaSketch(true, "s3cret"),
            OtaSketch.read("#define OTA_PASS \"s3cret\"\nvoid setup() { ArduinoOTA.setPassword(OTA_PASS); ArduinoOTA.begin(); }"),
        )
        assertEquals(OtaSketch(true, "p\"w"), OtaSketch.read("const char* pw = \"p\\\"w\";\nArduinoOTA.setPassword(pw);\nArduinoOTA.begin();"))
        assertEquals(
            OtaSketch(true, null),
            OtaSketch.read("ArduinoOTA.setPasswordHash(\"21232f297a57a5a743894a0e4a801fc3\");\nArduinoOTA.begin();"),
        )
        assertEquals(OtaSketch(false, null), OtaSketch.read("// ArduinoOTA.begin();\n/* ArduinoOTA.begin(); */\nvoid setup() {}"))
    }

    @Test
    fun uploadsWithoutAPassword() {
        FakeBoard().use { board ->
            val firmware = ByteArray(5000) { (it * 7).toByte() }
            val progress = mutableListOf<Int>()
            val note = runBlocking {
                OtaNetwork.send(
                    "127.0.0.1", board.port, firmware, null, password = { error("No password was asked for.") },
                    progress = { sent, _ -> progress += sent }, log = {}, tries = 2, inviteTimeoutMs = 2_000,
                )
            }
            assertEquals("The board checked the new firmware and is restarting with it.", note)
            assertArrayEquals(firmware, board.received.get())
            assertEquals(5000, progress.last())
        }
    }

    @Test
    fun uploadsWithTheBoardsPassword() {
        FakeBoard(password = "admin").use { board ->
            val firmware = ByteArray(3000) { it.toByte() }
            val asked = mutableListOf<Boolean>()
            runBlocking {
                OtaNetwork.send(
                    "127.0.0.1", board.port, firmware, null,
                    password = { retry ->
                        asked += retry
                        "admin"
                    },
                    progress = { _, _ -> }, log = {}, tries = 2, inviteTimeoutMs = 2_000,
                )
            }
            assertEquals(listOf(false), asked)
            assertArrayEquals(firmware, board.received.get())
        }
    }

    @Test
    fun noPasswordCancelsAndReturnsTheBoardToIdle() {
        FakeBoard(password = "admin").use { board ->
            try {
                runBlocking {
                    OtaNetwork.send(
                        "127.0.0.1", board.port, ByteArray(100), null, password = { null },
                        progress = { _, _ -> }, log = {}, tries = 2, inviteTimeoutMs = 2_000,
                    )
                }
                fail("The upload went on without a password.")
            } catch (_: OtaCancelled) {
            }
            board.close()
            assertEquals("200 0 0", board.lastAuth.get())
            assertNull(board.received.get())
        }
    }

    /** A board on this computer that answers like ArduinoOTA: OK or AUTH over UDP, then takes the firmware over TCP. */
    private class FakeBoard(private val password: String? = null) : AutoCloseable {
        private val udp = DatagramSocket(0, InetAddress.getLoopbackAddress())
        val received = AtomicReference<ByteArray?>()
        val lastAuth = AtomicReference<String?>()
        private val failure = AtomicReference<Throwable?>()
        private val worker = thread(isDaemon = true) {
            try {
                serve()
            } catch (error: Throwable) {
                if (!udp.isClosed) failure.set(error)
            }
        }
        val port get() = udp.localPort

        private fun receive(): Pair<String, DatagramPacket> {
            val buffer = ByteArray(512)
            val packet = DatagramPacket(buffer, buffer.size)
            udp.receive(packet)
            return String(buffer, 0, packet.length).trim() to packet
        }

        private fun reply(to: DatagramPacket, text: String) {
            val data = text.toByteArray()
            udp.send(DatagramPacket(data, data.size, to.socketAddress))
        }

        private fun serve() {
            val (invitation, from) = receive()
            val (_, tcpPort, size, firmwareDigest) = invitation.split(" ")
            if (password != null) {
                val nonce = "ab".repeat(32)
                reply(from, "AUTH $nonce")
                val (auth, sender) = receive()
                lastAuth.set(auth)
                val (_, cnonce, response) = auth.split(" ")
                if (cnonce == "0") return
                val expected = OtaNetwork.authResponse(nonce, password, "firmware.bin$size${firmwareDigest}127.0.0.1")
                reply(sender, if (expected == cnonce to response) "OK" else "Authentication Failed")
            } else {
                reply(from, "OK")
            }
            Socket(InetAddress.getLoopbackAddress(), tcpPort.toInt()).use { socket ->
                val input = socket.getInputStream()
                val output = socket.getOutputStream()
                val data = ByteArrayOutputStream()
                val buffer = ByteArray(1460)
                while (data.size() < size.toInt()) {
                    val count = input.read(buffer)
                    if (count < 0) break
                    data.write(buffer, 0, count)
                    output.write(count.toString().toByteArray())
                }
                val digest = MessageDigest.getInstance("MD5").digest(data.toByteArray()).joinToString("") { "%02x".format(it) }
                received.set(data.toByteArray())
                output.write((if (digest == firmwareDigest) "OK" else "MD5 Failed").toByteArray())
                output.flush()
            }
        }

        override fun close() {
            worker.join(5_000)
            udp.close()
            failure.get()?.let { throw AssertionError("The fake board failed.", it) }
        }
    }
}
