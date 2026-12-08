package com.platformio.mcuflasher.compiler

import java.io.File
import java.io.FilterInputStream
import java.io.IOException
import java.io.InputStream
import java.net.HttpURLConnection
import java.net.URL
import java.security.MessageDigest
import java.util.zip.ZipInputStream
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.async
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive

/** A pinned download: Arduino package indexes publish the size and SHA-256 of every archive. */
internal data class Remote(val url: String, val sha256: String, val size: Long)

internal object Archives {
    data class Limits(val entries: Int, val uncompressedBytes: Long)

    /** Downloads to [target] while hashing; a wrong size or digest deletes the file. */
    suspend fun download(remote: Remote, target: File, progress: (Long, Long) -> Unit) = coroutineScope {
        val connection = URL(remote.url).openConnection() as HttpURLConnection
        connection.connectTimeout = 20_000
        connection.readTimeout = 30_000
        val request = async(Dispatchers.IO) { download(connection, remote, target, progress) }
        try {
            request.await()
        } finally {
            connection.disconnect()
        }
    }

    private suspend fun download(
        connection: HttpURLConnection, remote: Remote, target: File, progress: (Long, Long) -> Unit,
    ) {
        target.parentFile?.mkdirs()
        val partial = File(target.path + ".part")
        val digest = MessageDigest.getInstance("SHA-256")
        try {
            if (connection.responseCode !in 200..299) throw IOException("Download failed (HTTP ${connection.responseCode}).")
            val total = connection.contentLengthLong.takeIf { it > 0 } ?: remote.size
            var done = 0L
            connection.inputStream.use { input ->
                partial.outputStream().use { output ->
                    val buffer = ByteArray(1 shl 16)
                    while (true) {
                        currentCoroutineContext().ensureActive()
                        val count = input.read(buffer)
                        if (count < 0) break
                        output.write(buffer, 0, count)
                        digest.update(buffer, 0, count)
                        done += count
                        if (remote.size > 0 && done > remote.size) throw IOException("The download is larger than published.")
                        progress(done, total)
                    }
                }
            }
            val hex = digest.digest().joinToString("") { "%02x".format(it) }
            if ((remote.size > 0 && done != remote.size) || !hex.equals(remote.sha256, ignoreCase = true)) {
                throw IOException("The download does not match its published checksum.")
            }
            currentCoroutineContext().ensureActive()
            if (!partial.renameTo(target)) throw IOException("Could not store the download.")
        } finally {
            partial.delete()
        }
    }

    /** Extracts entries under [strip] into [target], refusing paths that escape it. */
    fun unzip(
        input: InputStream, target: File, strip: String = "", keep: (String) -> Boolean = { true },
        limits: Limits? = null,
        checkCancelled: () -> Unit = {},
    ) {
        val base = target.canonicalFile
        val paths = limits?.let { hashSetOf<String>() }
        var unpacked = 0L
        ZipInputStream(input.buffered(1 shl 16)).use { zip ->
            val buffer = ByteArray(1 shl 16)
            while (true) {
                checkCancelled()
                val entry = zip.nextEntry ?: break
                val name = entry.name.replace('\\', '/')
                if (!name.startsWith(strip)) continue
                val relative = name.removePrefix(strip)
                if (relative.isEmpty() || !keep(relative)) continue
                val out = File(base, relative).canonicalFile
                if (!out.path.startsWith(base.path + File.separator)) throw IOException("Unsafe archive entry $name.")
                if (paths != null) {
                    val parts = relative.removeSuffix("/").split('/')
                    if (parts.any { it.isEmpty() || it == "." || it == ".." } || !paths.add(out.path)) {
                        throw IOException("Invalid or repeated archive entry $name.")
                    }
                    if (paths.size > limits.entries) throw IOException("The library archive has too many files.")
                }
                if (entry.isDirectory) {
                    if (limits != null && zip.read() != -1) throw IOException("Data in an archive directory entry.")
                    out.mkdirs()
                    continue
                }
                out.parentFile?.mkdirs()
                out.outputStream().use { output ->
                    while (true) {
                        checkCancelled()
                        val count = zip.read(buffer)
                        if (count < 0) break
                        if (limits != null) {
                            unpacked += count
                            if (unpacked > limits.uncompressedBytes) throw IOException("The unpacked library is too large.")
                        }
                        output.write(buffer, 0, count)
                    }
                }
            }
        }
    }

    /** Reports the share of [size] bytes read through the stream, once per whole percent; quiet without a size. */
    fun counting(input: InputStream, size: Long, progress: (Float) -> Unit): InputStream = object : FilterInputStream(input) {
        private var consumed = 0L
        private var shown = -1L

        override fun read(b: ByteArray, off: Int, len: Int): Int = super.read(b, off, len).also { count ->
            if (count <= 0 || size <= 0) return@also
            consumed += count
            val percent = consumed * 100 / size
            if (percent != shown) {
                shown = percent
                progress((consumed.toFloat() / size).coerceAtMost(1f))
            }
        }
    }

    /** The single top-level folder of a ZIP, as Arduino library archives have, with a trailing slash. */
    fun topFolder(file: File): String {
        val roots = java.util.zip.ZipFile(file).use { zip ->
            zip.entries().asSequence().map { it.name.replace('\\', '/').substringBefore('/', "") }.filter { it.isNotEmpty() }.toSet()
        }
        return roots.singleOrNull()?.let { "$it/" } ?: ""
    }
}
