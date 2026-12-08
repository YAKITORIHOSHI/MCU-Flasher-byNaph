package com.platformio.mcuflasher

/** Spots a board that keeps restarting in its serial output, and names the cause its log shows. */
internal class BootWatch {
    private val boots = ArrayDeque<Long>()
    private var cause = RestartStatus.BOOT_LOOP
    private var looping = false

    /**
     * [text] follows [before], the output already read. Returns the loop's status from the third boot within
     * 30 s until 30 s pass without one; null otherwise.
     */
    fun read(before: String, text: String, nowNs: Long): RestartStatus? {
        val window = before + text
        // A banner split across reads counts once, when its last character arrives.
        repeat(BANNER.findAll(window).count { it.range.last >= before.length }) { boots.addLast(nowNs) }
        while (boots.isNotEmpty() && nowNs - boots.first() > WINDOW_NS) boots.removeFirst()
        cause = when {
            cause == RestartStatus.BROWNOUT || window.contains("brownout", ignoreCase = true) -> RestartStatus.BROWNOUT
            cause == RestartStatus.CRASHING || CRASH.containsMatchIn(window) -> RestartStatus.CRASHING
            NO_FIRMWARE.containsMatchIn(window) -> RestartStatus.NO_FIRMWARE
            else -> cause
        }
        if (boots.size >= 3) looping = true else if (boots.isEmpty()) looping = false
        return if (looping) cause else null
    }

    private companion object {
        const val WINDOW_NS = 30_000_000_000L
        // The ROM's reset line: ESP32 family "rst:0x1 (POWERON)…", ESP8266 "rst cause:2, boot mode:(3,6)".
        val BANNER = Regex("""rst:0x|rst cause:""")
        val CRASH = Regex("""Guru Meditation|panic'ed|abort\(\) was called|Backtrace:|Exception \(\d+\)""", RegexOption.IGNORE_CASE)
        val NO_FIRMWARE = Regex("""invalid header|No bootable app|Checksum failed|flash read err""", RegexOption.IGNORE_CASE)
    }
}
