package com.platformio.mcuflasher

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.ByteArrayOutputStream

class StartupNoiseTest {
    private val message = "\n ets Jan  8 2013,rst cause:2, boot mode:(3,6)\n\nload 0x4010f000, len 3424, room 16 \ntail 0\n" +
        "chksum 0x2e\nload 0x3fff20b8, len 40, room 8 \ntail 0\nchksum 0x2b\ncsum 0x2b\nv00084c40\n~ld\n"
    private val line = Regex("(?m)^\\[ESP8266 startup message skipped: sent at 74880 baud\\]\n")
    private val rates = listOf(9600, 38400, 57600, 115200, 250000, 460800, 921600, 2000000)
    private var now = 0L

    /** What a serial adapter at [rate] baud reads from a line on which [text] passes at [sent] baud (8N1), as text. */
    private fun received(text: String, sent: Int, rate: Int): String {
        val bits = text.encodeToByteArray().flatMap { byte -> listOf(0) + (0..7).map { byte.toInt() shr it and 1 } + 1 }
        fun level(seconds: Double) = bits.getOrElse((seconds * sent).toInt()) { 1 }
        val result = ByteArrayOutputStream()
        val step = minOf(1.0 / rate, 1.0 / sent) / 16
        var at = 0.0
        while (at < bits.size.toDouble() / sent) {
            if (level(at) == 1) {
                at += step
                continue
            }
            result.write((0..7).sumOf { level(at + (it + 1.5) / rate) shl it })
            at += 9.5 / rate
            while (level(at) == 0) at += step
        }
        return result.toByteArray().decodeToString()
    }

    /** Feeds text and lets seconds pass, as the monitor does. */
    private fun StartupNoise.play(vararg parts: Any): String = buildString {
        for (part in parts) {
            if (part is String) {
                for (chunk in part.chunked(64)) {
                    append(read(chunk, now))
                    now += 2_000_000
                }
            } else {
                repeat(((part as Double) / 0.05).toInt()) {
                    now += 50_000_000
                    append(quiet(now))
                }
            }
        }
    }

    private fun monitor(rate: Int) = StartupNoise().apply { monitor(true, rate) }

    @Test
    fun aRestartShowsOneLineAndTheWholeSketchOutputAtEveryRate() {
        for (rate in rates) for (output in listOf("Serial Print Only\r\nHello! Count: 1\r\n", "Hi\r\n")) {
            val startup = monitor(rate)
            assertEquals("Hello! Count: 7\r\n", startup.play("Hello! Count: 7\r\n"))
            startup.restarted(now)
            val shown = startup.play(received(message, 74880, rate), 0.15, output, 1.0)
            assertEquals("$rate: $shown", 1, line.findAll(shown).count())
            assertEquals("$rate", output, line.replace(shown, ""))
        }
    }

    @Test
    fun theBoardsOwnResetButtonShowsOneLineToo() {
        val startup = monitor(460800)
        val log = (1..8).joinToString("") { "Hello! Count: $it\r\n" }
        val noise = received(message, 74880, 460800)
        val shown = startup.play(noise, 0.15, log, 2.0, noise, 0.15, log)
        assertEquals(shown, 2, line.findAll(shown).count())
        assertEquals(log + log, line.replace(shown, ""))
    }

    @Test
    fun aWrongBaudRateStaysVisible() {
        for ((sketch, rate) in listOf(115200 to 460800, 9600 to 115200, 115200 to 250000)) {
            val startup = monitor(rate)
            startup.restarted(now)
            val wrong = received("Temperature: 24.1 C, humidity: 61 %, uptime: 1234 s\r\n", sketch, rate)
            val shown = startup.play(received(message, 74880, rate), 0.2, wrong, 1.0, wrong, 1.0, wrong, 1.0)
            assertTrue("$sketch at $rate: $shown", shown.contains(wrong))
            assertTrue(shown, "startup message".toRegex().findAll(shown).count() <= 1)
        }
    }

    @Test
    fun otherBoardsTheChipsOwnRateAndSilenceAreLeftAlone() {
        val noise = received(message, 74880, 460800)
        for ((esp8266, rate) in listOf(false to 460800, true to 74880)) {
            val startup = StartupNoise().apply { monitor(esp8266, rate) }
            startup.restarted(now)
            assertEquals(noise, startup.play(noise, 1.0))
        }
        // No restart that the app knows of, and no text after it: that may be a wrong rate.
        assertEquals(noise, monitor(460800).play(noise, 1.0))
        val restarted = monitor(460800)
        restarted.restarted(now)
        assertTrue(restarted.play(noise, 1.0).endsWith("If no text follows, check the baud rate]\n"))
        // What still waits shows when the monitor closes.
        val closing = monitor(460800)
        closing.restarted(now)
        assertEquals("", closing.read("Hi", now))
        assertEquals("Hi", closing.end())
        assertFalse(closing.end().isNotEmpty())
    }
}
