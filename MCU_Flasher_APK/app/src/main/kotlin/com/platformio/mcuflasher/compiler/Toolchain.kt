package com.platformio.mcuflasher.compiler

import android.content.Context
import android.system.ErrnoException
import android.system.Os
import android.system.OsConstants
import com.google.gson.JsonParser
import java.io.File
import java.io.IOException
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicInteger
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.async
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.withContext

/**
 * The Arduino compilers are installed from the APK. tools/prepare_toolchain.py patched the
 * programs to load glibc from files/xt/glibc; the farm of symlinks into the native library
 * folder is (re)built and the headers and target libraries are unpacked next to them.
 */
internal class Toolchain(private val context: Context) {
    val root = File(context.filesDir, "xt")
    private val tmp = File(context.cacheDir, "tmp")
    private val manifest by lazy {
        context.assets.open("toolchain/toolchain.json").reader().use { JsonParser.parseReader(it).asJsonObject }
    }

    val version: String get() = manifest["version"].asString

    /** Written once the archive is unpacked; holds the manifest stamp of what was unpacked. */
    private val marker = File(root, ".installed")
    /** Holds the native library folder the compiler links point into. */
    private val linked = File(root, ".linked")

    /**
     * The compilers are unpacked and linked for this installation of the APK. Reinstalling the same APK build moves
     * the native library folder, which only needs the links rebuilt, not the 506 MB archive unpacked again.
     */
    fun installed() = unpacked() && linksCurrent()

    private fun unpacked(): Boolean {
        val written = marker.takeIf(File::isFile)?.readText() ?: return false
        val stamp = manifest["stamp"].asString
        // Older builds wrote "stamp|native folder|install time"; the stamp alone says what was unpacked.
        return written == stamp || written.startsWith("$stamp|")
    }

    /** False when only the links need rebuilding, which takes no extra storage. */
    fun unpackNeeded() = !unpacked()

    private fun linksCurrent() = linked.isFile && linked.readText() == context.applicationInfo.nativeLibraryDir

    /** The compiler programs, which are links into the native library folder that [link] rebuilds. */
    private fun linkPaths(): Set<String> = manifest["links"].asJsonObject.keySet()

    /**
     * Checks the unpacked compilers against the file list kept at unpack time. A damaged unpack loses its marker,
     * so [ensureInstalled] unpacks the archive again; a broken link only means the links are rebuilt.
     */
    @Synchronized
    fun check(checkCancelled: () -> Unit = {}, progress: (Float) -> Unit = {}): IntegrityReport {
        if (!unpacked()) return IntegrityReport.Missing
        val report = PackageIntegrity.verify(root, emptyList(), linkPaths(), checkCancelled, progress)
        if (report is IntegrityReport.Damaged) {
            marker.delete()
        } else if (linkPaths().any { !File(root, it).isFile }) {
            // A link whose library is gone points nowhere: rebuilding the links fixes it without unpacking.
            linked.delete()
        }
        return report
    }

    @Synchronized
    fun ensureInstalled(
        progress: (String) -> Unit = {}, checkCancelled: () -> Unit = {}, unpacked: (Float) -> Unit = {},
    ) {
        checkCancelled()
        val farm = File(manifest["farm"].asString)
        if (farm.canonicalPath != root.canonicalPath) {
            throw IOException("The compiler runs only in the device owner's profile.")
        }
        if (unpacked()) {
            if (!linksCurrent()) {
                progress("Linking the Arduino compilers…")
                link(checkCancelled)
            }
            unpacked(1f)
            return
        }
        progress("Preparing the Arduino compilers…")
        root.deleteRecursively()
        root.mkdirs()
        val archive = "toolchain/" + manifest["target"].asString
        // The APK stores ZIP assets uncompressed, so the length is known; without it the unpack reports nothing.
        val size = runCatching { context.assets.openFd(archive).use { it.length } }.getOrDefault(0L)
        Archives.counting(context.assets.open(archive), size, unpacked).use {
            Archives.unzip(it, root, checkCancelled = checkCancelled)
        }
        link(checkCancelled)
        // The file list lets every later start check that nothing was deleted or changed since.
        PackageIntegrity.record(root, emptyList(), linkPaths(), checkCancelled)
        marker.writeText(manifest["stamp"].asString)
    }

    /** Points every compiler program at its library in this installation's native library folder. */
    private fun link(checkCancelled: () -> Unit) {
        val native = context.applicationInfo.nativeLibraryDir
        linked.delete()
        for ((path, library) in manifest["links"].asJsonObject.entrySet()) {
            checkCancelled()
            val target = File(native, library.asString)
            if (!target.isFile) throw IOException("The APK is missing $library. Reinstall the app.")
            val link = File(root, path)
            link.parentFile?.mkdirs()
            // A link into the previous installation's folder is dangling, so exists() is false; delete() still removes it.
            link.delete()
            Os.symlink(target.path, link.path)
        }
        linked.writeText(native)
    }

    /** Runs a compiler program and streams its merged output, line by line. */
    suspend fun run(args: List<String>, directory: File, onLine: (String) -> Unit): Int = withContext(Dispatchers.IO) {
        tmp.mkdirs()
        val program = File(args.first()).name
        val launcher = listOf(
            "/system/bin/setsid", "/system/bin/sh", "-c",
            """
                printf '%s\n' "${'$'}${'$'}"
                IFS= read -r start || exit 1
                exec "${'$'}@"
            """.trimIndent(),
            "mcu-compiler",
        )
        val builder = ProcessBuilder(launcher + args).directory(directory).redirectErrorStream(true)
        builder.environment().apply {
            remove("LD_PRELOAD")
            remove("LD_LIBRARY_PATH")
            remove("XTENSA_GNU_CONFIG")
            put("PATH", "${root.path}/bin:${root.path}/riscv/bin:${root.path}/esp8266/bin:${root.path}/avr/bin:/system/bin")
            put("LANG", "C")
            put("HOME", context.filesDir.path)
            put("TMPDIR", tmp.path)
            val dynamicConfig = args.firstOrNull { it.startsWith("-mdynconfig=") }
            if (program.startsWith("xtensa-esp-elf-") && dynamicConfig != null) {
                // GCC selects its ESP32 multilib by the -mdynconfig basename. Use that same name
                // for assembler and linker and let glibc find the installed symlink in lib/.
                put("XTENSA_GNU_CONFIG", dynamicConfig.substringAfter('='))
                put("LD_LIBRARY_PATH", File(root, "lib").path)
            }
        }
        val process = try {
            builder.start()
        } catch (failure: IOException) {
            throw IOException("Could not start $program: ${failure.message}", failure)
        }
        val group = AtomicInteger()
        val finished = AtomicBoolean()
        val output = async {
            process.inputStream.bufferedReader().use { reader ->
                val session = reader.readLine()?.toIntOrNull()?.takeIf { it > 1 }
                    ?: throw IOException("Could not start the isolated $program process.")
                group.set(session)
                // The shell waits until its PID is recorded before it can launch a compiler.
                currentCoroutineContext().ensureActive()
                process.outputStream.bufferedWriter().use { it.write("start\n") }
                reader.lineSequence().forEach(onLine)
            }
            process.waitFor().also { finished.set(true) }
        }
        try {
            output.await()
        } finally {
            if (!finished.get()) {
                val session = group.get()
                if (session > 1) {
                    try {
                        // GCC's assembler/linker children share this new session and group.
                        Os.kill(-session, OsConstants.SIGKILL)
                    } catch (_: ErrnoException) {
                        process.destroy()
                    }
                } else {
                    process.destroy()
                }
            }
        }
    }
}
