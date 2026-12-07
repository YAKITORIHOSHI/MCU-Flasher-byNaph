package com.platformio.mcuflasher.sketches

import java.io.File
import java.io.IOException
import java.security.MessageDigest
import java.util.UUID

internal const val NEW_SKETCH_SOURCE = "void setup() {\n$CODE_INDENT\n}\n\nvoid loop() {\n$CODE_INDENT\n}\n"

@JvmInline
internal value class SketchName private constructor(val stem: String) {
    val fileName: String get() = "$stem.ino"

    companion object {
        private val extension = Regex("(?:\\.ino)+$", RegexOption.IGNORE_CASE)
        private val whitespace = Regex("\\s+")
        private val portableName = Regex("[A-Za-z0-9_][A-Za-z0-9_.-]{0,58}")
        private val reservedName = Regex("CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9]", RegexOption.IGNORE_CASE)

        fun parse(input: String): SketchName {
            val stem = input.trim().replace(extension, "").trimEnd().replace(whitespace, "_")
            require(stem.isNotEmpty()) { "Enter a sketch name." }
            require(portableName.matches(stem) && !stem.endsWith('.')) {
                "Use up to 59 letters, numbers, underscores, dots, or dashes. Start with a letter, number, or underscore."
            }
            require(!reservedName.matches(stem.substringBefore('.'))) { "Choose a different sketch name." }
            return SketchName(stem)
        }
    }
}

internal data class SketchEntry(val name: SketchName, val savedAt: Long, val openedAt: Long)

internal data class StoredSketch(val entry: SketchEntry, val source: String)

internal class SketchSaveConflict : IOException("This sketch changed on disk. Reopen it before saving.")

/** Each Arduino sketch has a directory with the same name as its primary .ino file. */
internal class SketchStore(storage: File, accountId: String) {
    private val accountDirectory = File(File(storage, "sketches"), accountDirectoryName(accountId))

    fun list(): List<SketchEntry> = synchronized(fileLock) {
        directories().mapNotNull { folder ->
            val name = runCatching { SketchName.parse(folder.name) }.getOrNull() ?: return@mapNotNull null
            if (name.stem != folder.name) return@mapNotNull null
            val file = File(folder, name.fileName)
            if (file.isFile) entry(name, file) else null
        }
    }

    fun create(name: SketchName): StoredSketch = synchronized(fileLock) { createLocal(name, NEW_SKETCH_SOURCE) }

    fun importCloud(copy: CloudSketchSource): StoredSketch = synchronized(fileLock) {
        val stem = copy.fileName.substringBeforeLast('.').replace(Regex("[^A-Za-z0-9_.-]"), "_")
            .take(59).trimEnd('.')
        val preferred = runCatching { SketchName.parse(stem) }.getOrNull() ?: SketchName.parse("CloudSketch")
        val occupied = directories().map { it.name }.toSortedSet(String.CASE_INSENSITIVE_ORDER)
        var name = preferred
        var index = 2
        while (name.stem in occupied) {
            val suffix = "_${index++}"
            name = SketchName.parse(preferred.stem.take(59 - suffix.length) + suffix)
        }
        createLocal(name, copy.source)
    }

    private fun createLocal(name: SketchName, source: String): StoredSketch {
        if (!accountDirectory.isDirectory && !accountDirectory.mkdirs()) {
            throw IOException("Could not prepare sketch storage.")
        }
        require(directories().none { it.name.equals(name.stem, ignoreCase = true) }) {
            "A sketch with that name already exists."
        }
        val destination = File(accountDirectory, name.stem)
        val stage = File(accountDirectory, ".new-${UUID.randomUUID()}")
        if (!stage.mkdir()) throw IOException("Could not prepare the new sketch.")
        val stagedFile = File(stage, name.fileName)
        try {
            stagedFile.outputStream().use { output ->
                output.write(source.encodeToByteArray())
                output.fd.sync()
            }
            if (destination.exists() || !stage.renameTo(destination)) {
                throw IOException("Could not create the sketch.")
            }
        } finally {
            stagedFile.delete()
            stage.delete()
        }
        val file = sketchFile(name)
        recordOpen(file)
        return StoredSketch(entry(name, file), source)
    }

    fun open(name: SketchName): StoredSketch = synchronized(fileLock) {
        val file = sketchFile(name)
        if (!file.isFile) throw IOException("This sketch is unavailable.")
        val source = file.readText()
        recordOpen(file)
        StoredSketch(entry(name, file), source)
    }

    fun save(name: SketchName, expectedSource: String, source: String): SketchEntry = synchronized(fileLock) {
        val file = sketchFile(name)
        if (!file.isFile) throw IOException("This sketch is unavailable.")
        val currentBytes = file.readBytes()
        val updatedBytes = source.encodeToByteArray()
        if (currentBytes.contentEquals(updatedBytes)) return@synchronized entry(name, file)
        if (!currentBytes.contentEquals(expectedSource.encodeToByteArray())) throw SketchSaveConflict()
        val stage = File.createTempFile(".save-", ".tmp", file.parentFile)
        try {
            stage.outputStream().use { output ->
                output.write(updatedBytes)
                output.fd.sync()
            }
            if (!stage.renameTo(file)) throw IOException("Could not save the sketch.")
        } finally {
            stage.delete()
        }
        entry(name, file)
    }

    private fun directories(): List<File> {
        if (!accountDirectory.exists()) return emptyList()
        return accountDirectory.listFiles()?.filter(File::isDirectory)
            ?: throw IOException("Could not read saved sketches.")
    }

    private fun sketchFile(name: SketchName): File = File(File(accountDirectory, name.stem), name.fileName)

    private fun entry(name: SketchName, file: File): SketchEntry =
        SketchEntry(name, file.lastModified(), File(file.parentFile, ".opened").lastModified())

    private fun recordOpen(file: File) {
        val marker = File(file.parentFile, ".opened")
        // A recent-list update should never prevent reading a complete sketch.
        try {
            if (!marker.createNewFile()) marker.setLastModified(System.currentTimeMillis())
        } catch (_: IOException) {
            // The source file is still available if recent activity could not be recorded.
        }
    }

    companion object {
        private val fileLock = Any()

        private fun accountDirectoryName(accountId: String): String = MessageDigest.getInstance("SHA-256")
            .digest(accountId.encodeToByteArray())
            .joinToString("") { (it.toInt() and 0xFF).toString(16).padStart(2, '0') }
    }
}
