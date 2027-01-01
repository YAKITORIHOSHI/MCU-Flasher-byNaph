package com.platformio.mcuflasher

/**
 * An ESP8266's boot ROM prints at 74880 baud at every reset, whatever rate the sketch uses: a monitor at another rate
 * reads its message as unreadable characters before the sketch's first line. One line that says so takes their place,
 * as on the desktop (main/core/serial_stream.py). Anything longer, slower or repeated stays as it arrived, so a wrong
 * baud rate still shows.
 */
internal class StartupNoise {
    private var rate = 0.0                 // The most bytes this monitor reads for a character of the message; 0 for none.
    private val burst = StringBuilder()    // What may be the message, and the text after it.
    private var noise = 0                  // Unreadable characters in it.
    private var textFrom = 0               // Where the text after it starts.
    private var paused = false             // A pause has shown where the sketch's text starts.
    private var began = 0L
    private var lastNoise = 0L
    private var seen = 0L
    private var readable = CLEAN           // Readable characters since the last unreadable one; a new monitor starts clean.
    private var restartUntil = Long.MIN_VALUE
    private var lineOpen = false

    /** The board and the monitor's rate; only an ESP8266 read at another rate than its own has such a message. */
    fun monitor(esp8266: Boolean, baud: Int) {
        val ratio = baud / BOOT_BAUD
        rate = if (esp8266 && ratio !in 0.96..1.04) ratio else 0.0
    }

    /** The app restarted the board just now: unreadable characters that follow are its message. */
    fun restarted(nowNs: Long) {
        restartUntil = nowNs + EXPECTED_NS
    }

    /** [text] as the monitor shows it; characters that may be the message wait until what follows tells. */
    fun read(text: String, nowNs: Long): String {
        if (rate == 0.0 && burst.isEmpty()) return text
        val shown = StringBuilder()
        for (char in text) {
            val bad = char == '\uFFFD' || (char.isISOControl() && char !in "\r\n\t\u0007\u001B")
            if (burst.isEmpty()) {
                if (nowNs >= restartUntil && !(bad && readable >= CLEAN)) {
                    readable = if (bad) 0 else readable + 1
                    shown.append(char)
                    continue
                }
                noise = 0
                textFrom = 0
                paused = false
                began = nowNs
                seen = nowNs
            }
            if (!bad && noise > 0 && !paused && nowNs - seen > PAUSE_NS) {
                // Some of the message looks readable: the few characters right before the pause are its last ones,
                // unless they make a line, which the sketch sent while this reader was held up.
                val tail = burst.substring(textFrom)
                if ('\n' !in tail || tail.trim().length <= 1) textFrom = burst.length
                paused = true
            }
            burst.append(char)
            seen = nowNs
            if (bad) {
                noise++
                textFrom = burst.length
                paused = false
                lastNoise = nowNs
            }
            if (noise > maxOf(64.0, MOST * rate) || (noise > 0 && nowNs - began > LONGEST_NS)) {
                replay(shown)
            } else if (burst.length - textFrom >= READABLE_RUN) {
                settle(shown)
            }
        }
        return shown.toString().also(::remember)
    }

    /** What to show when nothing arrived for a while. */
    fun quiet(nowNs: Long): String {
        if (burst.isEmpty() || nowNs - (if (noise > 0) lastNoise else seen) < QUIET_NS) return ""
        return end()
    }

    /** What still waits, when the monitor closes. */
    fun end(): String {
        if (burst.isEmpty()) return ""
        return buildString { settle(this) }.also(::remember)
    }

    private fun settle(shown: StringBuilder) {
        val restarted = began < restartUntil
        val followed = burst.length - textFrom >= READABLE_RUN
        val least = if (restarted) 1.0 else maxOf(9.0, LEAST * minOf(rate, 1.0))
        if (noise < least || !(restarted || followed)) {
            replay(shown)
            return
        }
        val head = burst.takeWhile { it != '\uFFFD' && !(it.isISOControl() && it !in "\r\n\t\u0007\u001B") }
        if (head.length > 2) shown.append(head) // The old program's last words, still on their way at the restart.
        val text = burst.substring(textFrom).removePrefix("\r").removePrefix("\n")
        burst.clear()
        restartUntil = Long.MIN_VALUE // A restart has one message.
        readable = text.length
        if (if (shown.isEmpty()) lineOpen else shown.last() != '\n') shown.append('\n')
        // Without text after it, the same characters could also be a sketch's only line at another rate.
        val hint = if (text.trim().length > 1) "" else ". If no text follows, check the baud rate"
        shown.append("[ESP8266 startup message skipped: sent at 74880 baud").append(hint).append("]\n").append(text)
    }

    private fun replay(shown: StringBuilder) {
        shown.append(burst)
        readable = if (noise > 0) burst.length - textFrom else readable + burst.length
        burst.clear()
    }

    private fun remember(shown: String) {
        if (shown.isNotEmpty()) lineOpen = shown.last() != '\n'
    }

    private companion object {
        const val BOOT_BAUD = 74880.0
        const val LEAST = 100              // The message is about 220 characters: room on both sides.
        const val MOST = 400
        const val CLEAN = 64               // Readable characters that come first when the app did not restart the board.
        const val READABLE_RUN = 12        // Consecutive readable characters that end the message.
        const val PAUSE_NS = 30_000_000L
        const val QUIET_NS = 400_000_000L
        const val LONGEST_NS = 1_000_000_000L
        const val EXPECTED_NS = 3_000_000_000L
    }
}
