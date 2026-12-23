package com.platformio.mcuflasher

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class BootWatchTest {
    private val second = 1_000_000_000L
    private val banner = "ESP-ROM:esp32s3-20210327\r\nrst:0x1 (POWERON),boot:0x8 (SPI_FAST_FLASH_BOOT)\r\n"

    @Test
    fun threeBootsWithinThirtySecondsAreALoopWithTheLoggedCause() {
        val watch = BootWatch()
        assertNull(watch.read("", banner, 0))
        assertNull(watch.read("", "Connecting.\r\nBrownout detector was triggered\r\n", 1 * second))
        assertNull(watch.read("", banner, 2 * second))
        assertEquals(RestartStatus.BROWNOUT, watch.read("", banner, 4 * second))
        // It stays a loop between boots, and ends once 30 s pass without one.
        assertEquals(RestartStatus.BROWNOUT, watch.read("", "tick\r\n", 20 * second))
        assertNull(watch.read("", "tick\r\n", 40 * second))
    }

    @Test
    fun oneCrashIsSeenWithoutALoop() {
        assertTrue(BootWatch.crashed("abort() was called at PC 0x42010107 on core 1\r\n\r\nBacktrace: 0x4037ece1:0x3fca7bb0"))
        assertTrue(BootWatch.crashed("assert failed: esp_ota_get_running_partition esp_ota_ops.c:950 (it != NULL)\r\n\r\nBacktrace: 0x4037ece1"))
        assertTrue(BootWatch.crashed("\r\n--------------- CUT HERE FOR EXCEPTION DECODER ---------------\r\n\r\nAbort called\r\n"))
        assertFalse(BootWatch.crashed("IP: 192.168.1.50\r\nOTA ready\r\n"))
    }

    @Test
    fun crashesAndMissingFirmwareAreNamed() {
        val crash = BootWatch()
        repeat(3) { crash.read("", banner + "Guru Meditation Error: Core  1 panic'ed (LoadProhibited)\r\n", it * second) }
        assertEquals(RestartStatus.CRASHING, crash.read("", "", 3 * second))
        val empty = BootWatch()
        repeat(2) { empty.read("", banner + "invalid header: 0xffffffff\r\n", it * second) }
        assertEquals(RestartStatus.NO_FIRMWARE, empty.read("", " ets Jan  8 2013,rst cause:4, boot mode:(3,6)\r\n", 2 * second))
        val unknown = BootWatch()
        repeat(2) { unknown.read("", banner, it * second) }
        assertEquals(RestartStatus.BOOT_LOOP, unknown.read("", banner, 2 * second))
    }

    @Test
    fun restartsTheUserAskedForStartANewCount() {
        val watch = BootWatch()
        assertNull(watch.read("", banner, 0))
        assertNull(watch.read("", banner, second))
        // The serial monitor's RST: the next banners begin a new count.
        watch.reset()
        assertNull(watch.read("", banner, 2 * second))
        assertNull(watch.read("", banner, 3 * second))
        assertEquals(RestartStatus.BOOT_LOOP, watch.read("", banner, 4 * second))
    }

    @Test
    fun aBannerSplitAcrossReadsCountsOnceAndSlowRestartsAreNoLoop() {
        val watch = BootWatch()
        assertNull(watch.read("", "rst:0x1 (POWERON)\r\nrs", 0))
        assertNull(watch.read("rst:0x1 (POWERON)\r\nrs", "t:0x3 (SW_RESET)\r\n", second))
        assertNull(watch.read("", banner, 40 * second))
        assertNull(watch.read("", banner, 80 * second))
    }
}
