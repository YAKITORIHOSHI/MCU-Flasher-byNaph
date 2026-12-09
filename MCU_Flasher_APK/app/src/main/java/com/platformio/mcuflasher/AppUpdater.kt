package com.platformio.mcuflasher

import android.app.Activity
import android.content.Context
import android.content.Intent
import android.content.pm.ApplicationInfo
import androidx.core.content.FileProvider
import androidx.core.content.edit
import com.google.gson.JsonElement
import com.google.gson.JsonParser
import com.platformio.mcuflasher.compiler.Archives
import com.platformio.mcuflasher.compiler.Remote
import java.io.File
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL
import java.security.MessageDigest
import java.text.ParseException
import java.text.SimpleDateFormat
import java.util.Locale
import java.util.TimeZone
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

/**
 * Installs the APK published on the GitHub release `latest` when it is newer than the installed one, as the
 * desktop app follows main. Android asks the user to confirm, and its installer's Open restarts the app.
 */
internal class AppUpdater(private val context: Context) {
    private val prefs = context.getSharedPreferences("updates", Context.MODE_PRIVATE)
    private val apk = File(context.cacheDir, "updates/$ASSET")

    /** Builds from Android Studio (debuggable or test-only) are never replaced by the published one. */
    val enabled get() = context.applicationInfo.flags and
        (ApplicationInfo.FLAG_DEBUGGABLE or ApplicationInfo.FLAG_TEST_ONLY) == 0

    /** The published APK when it is newer than the installed one, or null when this build is the published one or newer. */
    suspend fun check(): Remote? = withContext(Dispatchers.IO) {
        val connection = URL(RELEASE).openConnection() as HttpURLConnection
        connection.connectTimeout = 10_000
        connection.readTimeout = 15_000
        connection.setRequestProperty("Accept", "application/vnd.github+json")
        connection.setRequestProperty("User-Agent", "MCU-Flasher-Android")
        val body = try {
            if (connection.responseCode != 200) throw IOException("GitHub answered HTTP ${connection.responseCode}.")
            connection.inputStream.bufferedReader().use { it.readText() }
        } finally {
            connection.disconnect()
        }
        val (published, uploaded) = parse(body) ?: throw IOException("The release has no $ASSET with a published SHA-256.")
        val installedAt = context.packageManager.getPackageInfo(context.packageName, 0).lastUpdateTime
        if (offers(uploaded, installedAt, published.sha256, installedSha256())) published else {
            apk.parentFile?.deleteRecursively()
            null
        }
    }

    /** Downloads [release], or keeps an earlier verified download of it. */
    suspend fun download(release: Remote, progress: (Long, Long) -> Unit): File {
        val kept = withContext(Dispatchers.IO) { apk.length() == release.size && sha256(apk).equals(release.sha256, true) }
        if (!kept) Archives.download(release, apk, progress)
        return apk
    }

    /** Opens the system installer for the downloaded APK. */
    fun install(activity: Activity) {
        val uri = FileProvider.getUriForFile(activity, "${activity.packageName}.updates", apk)
        activity.startActivity(Intent(Intent.ACTION_VIEW)
            .setDataAndType(uri, "application/vnd.android.package-archive")
            .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION))
    }

    /** The installed APK's SHA-256, hashed once per installation. */
    private fun installedSha256(): String {
        val installed = context.packageManager.getPackageInfo(context.packageName, 0).lastUpdateTime.toString()
        prefs.getString(INSTALLED, null)?.split(':')?.takeIf { it.size == 2 && it[0] == installed }?.let { return it[1] }
        return sha256(File(context.applicationInfo.sourceDir)).also { prefs.edit { putString(INSTALLED, "$installed:$it") } }
    }

    companion object {
        const val ASSET = "MCU_Flasher.apk"
        private const val RELEASE = "https://api.github.com/repos/YAKITORIHOSHI/MCU-Flasher-byNaph/releases/tags/latest"
        private const val INSTALLED = "installed_sha256"

        /**
         * The APK in a GitHub release response, with the size and SHA-256 GitHub records for it, and when it was
         * uploaded (epoch ms; 0 when GitHub does not say).
         */
        fun parse(json: String): Pair<Remote, Long>? = try {
            JsonParser.parseString(json).asJsonObject["assets"].asJsonArray.map { it.asJsonObject }
                .firstOrNull { it["name"]?.asString == ASSET }
                ?.let { asset ->
                    val digest = asset["digest"]?.takeIf { it.isJsonPrimitive }?.asString.orEmpty()
                    val url = asset["browser_download_url"].asString
                    val hex = digest.removePrefix("sha256:")
                    if (digest.startsWith("sha256:") && hex.length == 64 && url.startsWith("https://")) {
                        Remote(url, hex, asset["size"].asLong) to uploaded(asset["created_at"])
                    } else null
                }
        } catch (_: RuntimeException) {
            // Gson reports a malformed or unexpected response with runtime exceptions.
            null
        }

        /**
         * The published APK replaces the installed one only when it differs and was uploaded after that one was
         * installed: a newer build installed from a computer is never swapped for the release before it.
         */
        fun offers(uploaded: Long, installedAt: Long, publishedSha256: String, installedSha256: String) =
            !publishedSha256.equals(installedSha256, ignoreCase = true) && (uploaded == 0L || uploaded > installedAt)

        /** GitHub's UTC time stamp, such as 2026-12-09T04:24:11Z, in epoch ms; 0 when absent or unreadable. */
        private fun uploaded(value: JsonElement?): Long {
            val text = value?.takeIf { it.isJsonPrimitive }?.asString ?: return 0
            return try {
                SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ss'Z'", Locale.US).apply { timeZone = TimeZone.getTimeZone("UTC") }
                    .parse(text)?.time ?: 0
            } catch (_: ParseException) {
                0
            }
        }

        private fun sha256(file: File): String {
            val digest = MessageDigest.getInstance("SHA-256")
            file.inputStream().use { input ->
                val buffer = ByteArray(1 shl 16)
                while (true) {
                    val count = input.read(buffer)
                    if (count < 0) break
                    digest.update(buffer, 0, count)
                }
            }
            return digest.digest().joinToString("") { "%02x".format(it) }
        }
    }
}
