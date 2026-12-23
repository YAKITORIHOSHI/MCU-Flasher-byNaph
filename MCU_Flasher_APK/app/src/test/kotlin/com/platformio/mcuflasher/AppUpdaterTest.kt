package com.platformio.mcuflasher

import java.time.Instant
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class AppUpdaterTest {
    private val hex = "ab".repeat(32)

    private fun release(apk: String) = """{"tag_name":"latest","assets":[
        {"name":"MCU_Flasher.zip","size":1,"digest":"sha256:${"cd".repeat(32)}",
         "browser_download_url":"https://github.com/YAKITORIHOSHI/MCU-Flasher-byNaph/releases/download/latest/MCU_Flasher.zip"},
        $apk]}"""

    @Test
    fun theApkAssetIsReadWithItsDigestSizeAndUploadTime() {
        val url = "https://github.com/YAKITORIHOSHI/MCU-Flasher-byNaph/releases/download/latest/MCU_Flasher.apk"
        val (remote, uploaded) = AppUpdater.parse(release("""{"name":"MCU_Flasher.apk","size":430021362,"digest":"sha256:$hex",
            "created_at":"2026-12-09T04:24:11Z","browser_download_url":"$url"}"""))!!
        assertEquals(url, remote.url)
        assertEquals(hex, remote.sha256)
        assertEquals(430_021_362L, remote.size)
        assertEquals(Instant.parse("2026-12-09T04:24:11Z").toEpochMilli(), uploaded)
        // Without a readable upload time the asset is still read; its time is unknown (0).
        for (created in listOf("", ""","created_at":null""", ""","created_at":"yesterday"""")) {
            val parsed = AppUpdater.parse(release("""{"name":"MCU_Flasher.apk","size":1,"digest":"sha256:$hex"$created,
                "browser_download_url":"$url"}"""))
            assertEquals(hex, parsed?.first?.sha256)
            assertEquals(0L, parsed?.second)
        }
    }

    @Test
    fun onlyANewerPublishedApkIsOffered() {
        val installedAt = Instant.parse("2026-12-09T04:34:28Z").toEpochMilli()
        val other = "cd".repeat(32)
        // A build installed from a computer is never swapped for the release published before it.
        assertFalse(AppUpdater.offers(Instant.parse("2026-12-07T11:43:05Z").toEpochMilli(), installedAt, hex, other))
        assertTrue(AppUpdater.offers(installedAt + 60_000, installedAt, hex, other))
        assertFalse(AppUpdater.offers(installedAt + 60_000, installedAt, hex, hex.uppercase()))
        // When GitHub does not say when it was uploaded, a different APK is still offered.
        assertTrue(AppUpdater.offers(0, installedAt, hex, other))
    }

    @Test
    fun anApkWithoutAVerifiableDigestIsNotOffered() {
        val url = "https://github.com/x/y/releases/download/latest/MCU_Flasher.apk"
        assertNull(AppUpdater.parse(release("""{"name":"MCU_Flasher.apk","size":1,"digest":null,"browser_download_url":"$url"}""")))
        assertNull(AppUpdater.parse(release("""{"name":"MCU_Flasher.apk","size":1,"digest":"md5:$hex","browser_download_url":"$url"}""")))
        assertNull(AppUpdater.parse(release("""{"name":"MCU_Flasher.apk","size":1,"digest":"sha256:$hex","browser_download_url":"http://x/MCU_Flasher.apk"}""")))
        assertNull(AppUpdater.parse(release("""{"name":"Other.apk","size":1,"digest":"sha256:$hex","browser_download_url":"$url"}""")))
        assertNull(AppUpdater.parse("""{"message":"Not Found"}"""))
        assertNull(AppUpdater.parse("<html>"))
    }
}
