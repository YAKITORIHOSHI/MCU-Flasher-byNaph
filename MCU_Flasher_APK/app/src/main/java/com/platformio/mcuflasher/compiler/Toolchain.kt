package com.platformio.mcuflasher.compiler

import android.content.Context
import android.system.Os
import com.google.gson.JsonParser
import java.io.File
import java.io.IOException
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.async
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

    @Synchronized
    fun ensureInstalled(progress: (String) -> Unit = {}) {
        val farm = File(manifest["farm"].asString)
        if (farm.canonicalPath != root.canonicalPath) {
            throw IOException("The compiler runs only in the device owner's profile.")
        }
        val native = context.applicationInfo.nativeLibraryDir
        val updated = context.packageManager.getPackageInfo(context.packageName, 0).lastUpdateTime
        val stamp = "${manifest["stamp"].asString}|$native|$updated"
        val marker = File(root, ".installed")
        if (marker.isFile && marker.readText() == stamp) return
        progress("Preparing the Arduino compilers…")
        root.deleteRecursively()
        root.mkdirs()
        context.assets.open("toolchain/" + manifest["target"].asString).use { Archives.unzip(it, root) }
        for ((path, library) in manifest["links"].asJsonObject.entrySet()) {
            val target = File(native, library.asString)
            if (!target.isFile) throw IOException("The APK is missing $library. Reinstall the app.")
            val link = File(root, path)
            link.parentFile?.mkdirs()
            Os.symlink(target.path, link.path)
        }
        marker.writeText(stamp)
    }

    /** Runs a compiler program and streams its merged output, line by line. */
    suspend fun run(args: List<String>, directory: File, onLine: (String) -> Unit): Int = withContext(Dispatchers.IO) {
        tmp.mkdirs()
        val program = File(args.first()).name
        val builder = ProcessBuilder(args).directory(directory).redirectErrorStream(true)
        builder.environment().apply {
            remove("LD_PRELOAD")
            remove("LD_LIBRARY_PATH")
            remove("XTENSA_GNU_CONFIG")
            put("PATH", "${root.path}/bin:${root.path}/avr/bin:/system/bin")
            put("LANG", "C")
            put("HOME", context.filesDir.path)
            put("TMPDIR", tmp.path)
            if (program.startsWith("xtensa-esp-elf-")) {
                // GCC selects its ESP32 multilib by the -mdynconfig basename. Use that same name
                // for assembler and linker and let glibc find the installed symlink in lib/.
                put("XTENSA_GNU_CONFIG", ESP32_XTENSA_CONFIG)
                put("LD_LIBRARY_PATH", File(root, "lib").path)
            }
        }
        val process = try {
            builder.start()
        } catch (failure: IOException) {
            throw IOException("Could not start $program: ${failure.message}", failure)
        }
        // Reading a pipe ignores interrupts: on cancellation kill the process so the reader sees EOF.
        val output = async {
            process.inputStream.bufferedReader().useLines { lines -> lines.forEach(onLine) }
            process.waitFor()
        }
        try {
            output.await()
        } catch (cancelled: CancellationException) {
            process.destroy()
            throw cancelled
        }
    }
}
