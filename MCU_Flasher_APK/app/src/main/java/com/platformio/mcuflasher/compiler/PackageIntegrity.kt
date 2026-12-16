package com.platformio.mcuflasher.compiler

import java.io.File
import java.io.IOException
import java.util.concurrent.ExecutionException
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import java.util.concurrent.TimeoutException
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicInteger
import java.util.zip.CRC32

/** What an integrity check of one installed package found. */
internal sealed class IntegrityReport {
    /** Every recorded file is there with its recorded size, and the key files' contents match. */
    data class Intact(val files: Int) : IntegrityReport()

    /** The package was installed by a build that kept no file list; the list was recorded from what is on disk. */
    data class Baseline(val files: Int) : IntegrityReport()

    /** Not installed at all. */
    object Missing : IntegrityReport()

    /** A recorded file is gone or changed; [problem] names the first one, out of [damaged] damaged files. */
    data class Damaged(val problem: String, val damaged: Int) : IntegrityReport()
}

/**
 * Each installed package keeps a list of its files ([MANIFEST]): every file's path and size, plus a CRC-32 of the
 * key files a build reads first. Bootstrap checks the list at every start, so a file that was deleted, cut short or
 * replaced (by a storage cleaner, a full disk during an update, or a failing card) is found before a compile fails
 * on it. Checking sizes keeps the check to a few seconds for the tens of thousands of SDK files; hashing every
 * byte of the 2 GB of packages would take minutes on a phone.
 */
internal object PackageIntegrity {
    const val MANIFEST = ".files"
    private const val HEADER = "mcu-flasher-files 1"
    /** Threads that check one package's files side by side. */
    private const val VERIFY_THREADS = 4
    private const val PROGRESS_POLL_MS = 60L

    /**
     * Records [root]'s files. Files at the top whose names start with a dot (markers such as .installed) and the
     * paths in [skip] (links the app rebuilds) are left out; [critical] files also get a CRC-32.
     */
    fun record(root: File, critical: Collection<String>, skip: Set<String> = emptySet(), checkCancelled: () -> Unit = {}): Int {
        val lines = StringBuilder(HEADER).append('\n')
        var count = 0
        for ((path, file) in files(root, skip)) {
            checkCancelled()
            lines.append(path).append('\t').append(file.length())
            if (path in critical) lines.append('\t').append(crc(file))
            lines.append('\n')
            count++
        }
        val stage = File(root, "$MANIFEST.part")
        stage.writeText(lines.toString())
        if (!stage.renameTo(File(root, MANIFEST))) {
            stage.delete()
            throw IOException("Could not record the package's file list.")
        }
        return count
    }

    /**
     * Checks [root] against its file list. A package without a list (installed by an older build) gets one when
     * its [critical] files are all present, and is reported as a [IntegrityReport.Baseline]; without them it is
     * [IntegrityReport.Damaged]. [progress] runs from 0 to 1 over the files.
     */
    fun verify(
        root: File,
        critical: Collection<String>,
        skip: Set<String> = emptySet(),
        checkCancelled: () -> Unit = {},
        progress: (Float) -> Unit = {},
    ): IntegrityReport {
        if (!root.isDirectory) return IntegrityReport.Missing
        val manifest = File(root, MANIFEST)
        if (!manifest.isFile) {
            val absent = critical.firstOrNull { !File(root, it).isFile }
            if (absent != null) return IntegrityReport.Damaged("$absent is missing", 1)
            return IntegrityReport.Baseline(record(root, critical, skip, checkCancelled))
        }
        val lines = manifest.readLines()
        if (lines.firstOrNull() != HEADER) return IntegrityReport.Damaged("its file list is unreadable", 1)
        val entries = lines.drop(1).filter { it.isNotEmpty() }
        if (entries.isEmpty()) return IntegrityReport.Damaged("its file list is empty", 1)
        // The files are checked by several threads at once, each over its own slice of the list: a phone's storage
        // answers several small reads in parallel much faster than one after another. The calling thread waits,
        // reports progress and checks for cancellation; the first problem in list order is the one named.
        val problems = arrayOfNulls<String>(entries.size)
        val checked = AtomicInteger()
        val stop = AtomicBoolean(false)
        val slice = (entries.size + VERIFY_THREADS - 1) / VERIFY_THREADS
        val pool = Executors.newFixedThreadPool(VERIFY_THREADS)
        try {
            val jobs = entries.indices.chunked(slice.coerceAtLeast(1)).map { indices ->
                pool.submit {
                    for (index in indices) {
                        if (stop.get()) return@submit
                        problems[index] = problem(root, entries[index])
                        checked.incrementAndGet()
                    }
                }
            }
            for (job in jobs) {
                while (true) {
                    checkCancelled()
                    progress(checked.get().toFloat() / entries.size)
                    try {
                        job.get(PROGRESS_POLL_MS, TimeUnit.MILLISECONDS)
                        break
                    } catch (_: TimeoutException) {
                        // Still checking: report progress again.
                    } catch (failure: ExecutionException) {
                        throw failure.cause ?: failure
                    }
                }
            }
        } finally {
            stop.set(true)
            pool.shutdownNow()
        }
        progress(1f)
        val damaged = problems.count { it != null }
        return problems.firstOrNull { it != null }?.let { IntegrityReport.Damaged(it, damaged) }
            ?: IntegrityReport.Intact(entries.size)
    }

    /** What is wrong with the file one list [line] names, or null when it matches. */
    private fun problem(root: File, line: String): String? {
        val fields = line.split('\t')
        val path = fields[0]
        val size = fields.getOrNull(1)?.toLongOrNull()
        val file = File(root, path)
        return when {
            size == null || path.isEmpty() || path.split('/').any { it == ".." } -> "its file list is damaged"
            !file.isFile -> "$path is missing"
            file.length() != size -> "$path changed size (${file.length()} of $size bytes)"
            fields.size > 2 && crc(file) != fields[2] -> "$path has different contents"
            else -> null
        }
    }

    private fun files(root: File, skip: Set<String>): Sequence<Pair<String, File>> =
        root.walkTopDown()
            .filter { it.isFile }
            .map { it.relativeTo(root).invariantSeparatorsPath to it }
            .filterNot { (path, _) -> ('/' !in path && path.startsWith(".")) || path in skip }
            .sortedBy { it.first }

    private fun crc(file: File): String {
        val crc = CRC32()
        file.inputStream().use { input ->
            val buffer = ByteArray(64 * 1024)
            while (true) {
                val read = input.read(buffer)
                if (read < 0) break
                crc.update(buffer, 0, read)
            }
        }
        return crc.value.toString(16)
    }
}
