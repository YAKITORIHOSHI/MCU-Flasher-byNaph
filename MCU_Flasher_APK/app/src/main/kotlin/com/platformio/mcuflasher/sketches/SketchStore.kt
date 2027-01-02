package com.platformio.mcuflasher.sketches

import com.google.gson.JsonObject
import com.google.gson.JsonParser
import com.platformio.mcuflasher.compiler.SketchFlavour
import java.io.File
import java.io.IOException
import java.security.MessageDigest
import java.util.UUID

// The desktop's Cloud limits: 128 files (src and data included) of up to 1 MiB each, 4 MiB in all.
internal const val MAX_SKETCH_FILES = 128
internal const val MAX_SKETCH_FILE_BYTES = 1024 * 1024
internal const val MAX_SKETCH_BYTES = 4 * 1024 * 1024
// A .py file that came with a desktop's Arduino sketch is kept, never made here: only MicroPython sketches get new ones.
private val newFileTypes = setOf("ino", "cpp", "c", "h", "hpp", "s", "txt", "md")
private val newPythonFileTypes = setOf("py", "txt", "md")
private const val CLOUD_LINK = ".cloud"

/** A file a sketch keeps, at its path below the sketch folder: see [SketchLayout.isSketchPath]. */
internal fun isSketchFileName(name: String) = SketchLayout.isSketchPath(name)

/**
 * A file name typed for a new or renamed tab, with [extension] added when none was typed: the desktop's and Cloud's
 * rule (up to 240 bytes, no reserved characters) and a C, C++, note or assembly type, or in a MicroPython sketch
 * ([python]) a module or note. A name typed with a folder, such as `data/page.html`, keeps it; any other file goes
 * where the sketch layout puts its type.
 */
internal fun sketchFileName(input: String, extension: String = "ino", python: Boolean = false): String {
    val trimmed = input.trim().trim('/')
    require(trimmed.isNotEmpty()) { "Enter a file name." }
    val leaf = trimmed.substringAfterLast('/')
    val name = if ('.' in leaf) trimmed else "$trimmed.$extension"
    if ('/' in name) {
        require(SketchLayout.isSketchPath(name)) {
            "Use a path in src/ or data/ without \\ : < > \" | ? * of up to 240 bytes."
        }
        return name
    }
    require(SketchLayout.validPart(name) && name.encodeToByteArray().size in 3..240) {
        "Use a name without / \\ : < > \" | ? * of up to 240 bytes."
    }
    require(SketchLayout.extension(name) in if (python) newPythonFileTypes else newFileTypes) {
        if (python) "Use .py, .md or .txt, or a path in data/." else "Use .ino, .c, .cpp, .h, .hpp, .S, .md or .txt."
    }
    return name
}

/** Where a new file named [name] goes in the sketch: helpers in their src folder, notes and .ino tabs in the root. */
internal fun sketchFilePath(name: String): String =
    if ('/' in name) name else SketchLayout.folderFor(name)?.let { "$it/$name" } ?: name

@JvmInline
internal value class SketchName private constructor(val stem: String) {
    /** The main file's name when the sketch is Arduino C++. */
    val fileName: String get() = "$stem.ino"

    /** The main file's name when the sketch is Arduino C. */
    val cFileName: String get() = "$stem.c"

    /** The main file's name for [kind]: `.ino`, `.c`, a PLC sketch's `.S`, or always `main.py` for MicroPython. */
    fun mainFor(kind: SketchKind): String = if (kind == SketchKind.PYTHON) "main.py" else "$stem.${kind.extension}"

    companion object {
        private val extension = Regex("(?:\\.(?:ino|c|S))+$", RegexOption.IGNORE_CASE)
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

/** A saved sketch: [main] is its main file's name, [cloud] when it holds a Cloud sketch. */
internal data class SketchEntry(
    val name: SketchName,
    val savedAt: Long,
    val openedAt: Long,
    val main: String = name.fileName,
    val cloud: Boolean = false,
)

/**
 * One file of a sketch at its path below the sketch folder, such as `src/h/Led.h`. A file that is not UTF-8 text
 * (an image in the Web Bundle) is [binary]: its [source] then holds the bytes as Base64 and it is never a tab.
 */
internal data class SketchFile(val name: String, val source: String, val binary: Boolean = false)

/**
 * A sketch's files: its main .ino or .c first, then the other root files, `src` and `data` by path.
 */
internal data class StoredSketch(
    val entry: SketchEntry,
    val files: List<SketchFile>,
)

/** One file's save: the text it had when opened and the text to write. */
internal data class SketchFileSave(val name: String, val expectedSource: String, val source: String)

/** The local copy of a Cloud sketch; [edited] when its files differ from the revision it holds. */
internal data class CloudCopy(val name: SketchName, val revision: Int, val edited: Boolean)

/** The Cloud sketch a local sketch holds: [id] at [revision], [edited] when its files differ from that revision. */
internal data class CloudLinkState(val id: String, val revision: Int, val edited: Boolean)

internal class SketchSaveConflict : IOException("This sketch changed on disk. Reopen it before saving.")

/** Each sketch has a directory: its main .ino, .c or .S file has the same name, and a MicroPython sketch's is main.py. */
internal class SketchStore(storage: File, accountId: String) {
    private val accountDirectory = File(File(storage, "sketches"), accountDirectoryName(accountId))

    fun list(): List<SketchEntry> = synchronized(fileLock) {
        sketches().map { (name, folder) -> entry(name, folder) }
    }

    /** A new sketch: its main file of [kind] (`.ino`, `.c`, `.S` or `main.py`) with its template, and any [extras] by path. */
    fun create(
        name: SketchName,
        kind: SketchKind = SketchKind.INO,
        extras: List<Pair<String, String>> = emptyList(),
    ): StoredSketch =
        synchronized(fileLock) {
            val main = SketchFile(name.mainFor(kind), kind.template)
            val others = extras.map { (path, text) -> SketchFile(path, text) }
            require(others.all { SketchLayout.isSketchPath(it.name) && !it.name.equals(main.name, ignoreCase = true) }) {
                "These files cannot be added to the sketch."
            }
            createLocal(name, listOf(main) + others.sortedWith(pathOrder), null)
        }

    /** The local copy of Cloud sketch [id], if one was opened or saved here before. */
    fun cloudCopy(id: String): CloudCopy? = synchronized(fileLock) {
        sketches().firstNotNullOfOrNull { (name, folder) ->
            readLink(folder)?.takeIf { it.id == id }
                ?.let { CloudCopy(name, it.revision, hashes(readFiles(name)) != it.hashes) }
        }
    }

    /**
     * Keeps Cloud sketch [id] at [revision] in one local copy: over [replacing], its unedited copy, or in a
     * new sketch named after its main file, or after its Cloud [title] when that is `main.py`. Copies older versions
     * made of the same files, unlinked and named `Name` or `Name_2`, become that copy instead, and the identical extras go.
     */
    fun importCloud(
        id: String, revision: Int, files: List<SketchFile>, replacing: SketchName? = null, title: String = "",
    ): StoredSketch =
        synchronized(fileLock) {
            val primary = files.first()
            val others = files.drop(1)
            val link = CloudLink(id, revision, emptyMap())
            if (replacing != null && others.none { it.name.equals(mainName(replacing, primary), ignoreCase = true) }) {
                return@synchronized replaceLocal(replacing, localFiles(replacing, primary, others), link)
            }
            val named = if (SketchLayout.isPythonMain(primary.name)) title else primary.name.substringBeforeLast('.')
            val preferred = nameFrom(named) ?: SketchName.parse("CloudSketch")
            val earlier = Regex("${Regex.escape(preferred.stem)}(?:_(\\d+))?", RegexOption.IGNORE_CASE)
            val copies = sketches().filter { (name, folder) ->
                earlier.matches(name.stem) && readLink(folder) == null && readFiles(name) == localFiles(name, primary, others)
            }.sortedBy { (name, _) -> earlier.matchEntire(name.stem)?.groupValues?.get(1)?.toIntOrNull() ?: 0 }
            copies.firstOrNull()?.let { (kept, folder) ->
                // Identical copies hold nothing the kept one lacks; older versions made one per open.
                copies.drop(1).forEach { (_, extra) -> extra.deleteRecursively() }
                writeLink(folder, link.copy(hashes = hashes(readFiles(kept))))
                return@synchronized open(kept)
            }
            val name = freeName(preferred, primary, others)
            createLocal(name, localFiles(name, primary, others), link)
        }

    /** Keeps the [files] of a shared sketch, the main file first, as a new sketch of this phone's own, named after [title]. */
    fun importShared(files: List<SketchFile>, title: String): StoredSketch = synchronized(fileLock) {
        val name = freeName(nameFrom(title) ?: SketchName.parse("SharedSketch"), files.first(), files.drop(1))
        createLocal(name, localFiles(name, files.first(), files.drop(1)), null)
    }

    private fun nameFrom(title: String): SketchName? =
        runCatching { SketchName.parse(title.replace(Regex("[^A-Za-z0-9_.-]"), "_").take(59).trimEnd('.')) }.getOrNull()

    /** [preferred], numbered when a sketch has that name, or when a helper file would meet the main file's name. */
    private fun freeName(preferred: SketchName, primary: SketchFile, others: List<SketchFile>): SketchName {
        val occupied = directories().map { it.name }.toSortedSet(String.CASE_INSENSITIVE_ORDER)
        var name = preferred
        var index = 2
        while (name.stem in occupied || others.any { it.name.equals(mainName(name, primary), ignoreCase = true) }) {
            val suffix = "_${index++}"
            name = SketchName.parse(preferred.stem.take(59 - suffix.length) + suffix)
        }
        return name
    }

    /** Records that [name] now holds Cloud sketch [id] at [revision], with these [files]. */
    fun linkCloud(name: SketchName, id: String, revision: Int, files: List<SketchFile>) = synchronized(fileLock) {
        val folder = File(accountDirectory, name.stem)
        if (mainFile(folder, name) != null) writeLink(folder, CloudLink(id, revision, hashes(files)))
    }

    /** The Cloud sketch [name] is linked to, comparing [files] (the editor's text) with the linked revision. */
    fun cloudLink(name: SketchName, files: List<SketchFile>): CloudLinkState? = synchronized(fileLock) {
        readLink(File(accountDirectory, name.stem))?.let { CloudLinkState(it.id, it.revision, hashes(files) != it.hashes) }
    }

    /** Forgets [name]'s Cloud link, once its Cloud sketch was deleted: the next Push makes a new one. */
    fun unlinkCloud(name: SketchName) = synchronized(fileLock) {
        val link = File(File(accountDirectory, name.stem), CLOUD_LINK)
        if (link.exists() && !link.delete()) throw IOException("Could not unlink the sketch from Cloud.")
    }

    /** Adds an empty file at [path] beside [name]'s other files. */
    fun addFile(name: SketchName, path: String, content: String = "") = addFiles(name, listOf(path to content))

    /** Adds new files by path with their text, such as a header with its source, or files imported from the phone. */
    fun addFiles(name: SketchName, added: List<Pair<String, String>>) = synchronized(fileLock) {
        val folder = File(accountDirectory, name.stem)
        val files = readFiles(name)
        require(files.size + added.size <= MAX_SKETCH_FILES) { "A sketch holds up to $MAX_SKETCH_FILES files." }
        val sizes = added.map { (_, content) -> content.encodeToByteArray().size.toLong() }
        require(sizes.all { it <= MAX_SKETCH_FILE_BYTES } &&
            files.sumOf { SketchLayout.bytesOf(it).size.toLong() } + sizes.sum() <= MAX_SKETCH_BYTES) {
            "A sketch holds files of up to 1 MiB each, 4 MiB in all."
        }
        added.forEachIndexed { index, (path, _) ->
            require(files.none { it.name.equals(path, ignoreCase = true) } &&
                added.withIndex().none { (other, entry) -> other != index && entry.first.equals(path, ignoreCase = true) }) {
                "$path already exists in this sketch."
            }
        }
        val written = mutableListOf<File>()
        try {
            added.forEach { (path, content) ->
                val file = sketchChild(folder, path)
                file.parentFile?.mkdirs()
                if (!file.createNewFile()) throw IOException("Could not add $path.")
                written.add(file)
                if (content.isNotEmpty()) file.writeText(content)
            }
        } catch (failure: Exception) {
            // All or nothing: a pair or an import never leaves half its files behind.
            written.forEach(File::delete)
            throw failure
        }
    }

    /**
     * Renames one of [name]'s files, [to] being its new path. The main file names the sketch, so renaming it renames
     * the sketch's folder too; the sketch's name afterwards is returned.
     */
    fun renameFile(name: SketchName, from: String, to: String): SketchName = synchronized(fileLock) {
        val folder = File(accountDirectory, name.stem)
        val main = mainFile(folder, name)?.name
        if (from == main) {
            require(to.substringAfterLast('.').equals(from.substringAfterLast('.'), ignoreCase = true)) {
                "The main sketch file keeps its .${from.substringAfterLast('.')} extension."
            }
            return@synchronized renameSketch(name, SketchName.parse(to))
        }
        val source = sketchChild(folder, from)
        val target = sketchChild(folder, to)
        if (!source.isFile) throw IOException("This file is unavailable.")
        if (from == to) return@synchronized name
        require(readFiles(name).none { it.name.equals(to, ignoreCase = true) && !it.name.equals(from, ignoreCase = true) }) {
            "$to already exists in this sketch."
        }
        target.parentFile?.mkdirs()
        if (!source.renameTo(target)) throw IOException("Could not rename $from.")
        name
    }

    /**
     * Deletes one of [name]'s files. The main file names the sketch and stays, except while the sketch has a
     * duplicate main: then either main can go, and the one left becomes the main file. Returns the sketch's
     * main file name afterwards.
     */
    fun deleteFile(name: SketchName, path: String): String = synchronized(fileLock) {
        val folder = File(accountDirectory, name.stem)
        val files = readFiles(name)
        val mains = SketchLayout.mainFiles(files)
        val main = files.first().name
        require(path != main || mains.size > 1) { "The main sketch file names the sketch and stays." }
        val file = sketchChild(folder, path)
        if (!file.isFile || !file.delete()) throw IOException("Could not delete $path.")
        if (path != main) return@synchronized main
        // The other main takes the sketch's name, so the sketch still opens.
        val kept = mains.first { it != path }
        val renamed = "${name.stem}.${kept.substringAfterLast('.')}"
        if (kept != renamed && !File(folder, kept).renameTo(File(folder, renamed))) {
            throw IOException("Could not rename $kept to $renamed.")
        }
        renamed
    }

    /** Removes [name] from the Recent list; the sketch itself stays. */
    fun forgetOpened(name: SketchName) = synchronized(fileLock) {
        File(File(accountDirectory, name.stem), ".opened").delete()
    }

    /** Empties the Recent list; every sketch stays in Sketches. */
    fun clearRecent() = synchronized(fileLock) {
        sketches().forEach { (_, folder) -> File(folder, ".opened").delete() }
    }

    /** Clean: removes [name]'s saved builds (compiled firmware); its files, keys and Cloud link stay. */
    fun cleanBuilds(name: SketchName) = synchronized(fileLock) {
        val folder = File(accountDirectory, name.stem)
        if (mainFile(folder, name) == null) throw IOException("This sketch is unavailable.")
        val build = buildFolder(name)
        if (build.exists() && !build.deleteRecursively()) throw IOException("Could not clean the sketch.")
    }

    /** Deletes [name] and everything in its folder from this device; its Cloud copy, if any, stays. */
    fun deleteSketch(name: SketchName) = synchronized(fileLock) {
        val folder = File(accountDirectory, name.stem)
        if (mainFile(folder, name) == null) throw IOException("This sketch is unavailable.")
        val retired = File(accountDirectory, ".old-${UUID.randomUUID()}")
        if (!folder.renameTo(retired)) throw IOException("Could not delete the sketch.")
        retired.deleteRecursively()
    }

    /** One of [folder]'s own sketch files by path: never a path out of the sketch. */
    private fun sketchChild(folder: File, path: String): File {
        val file = File(folder, path)
        if (!SketchLayout.isSketchPath(path) || !file.canonicalPath.startsWith(folder.canonicalPath + File.separator)) {
            throw IOException("This file name cannot be used.")
        }
        return file
    }

    /** Renames the sketch: its folder and its main file, which share the name. */
    fun renameSketch(name: SketchName, to: SketchName): SketchName = synchronized(fileLock) {
        if (to.stem == name.stem) return@synchronized name
        val folder = File(accountDirectory, name.stem)
        val primary = mainFile(folder, name) ?: throw IOException("This sketch is unavailable.")
        require(directories().none { it.name.equals(to.stem, ignoreCase = true) && it.name != name.stem }) {
            "A sketch with that name already exists."
        }
        val renamed = File(folder, mainName(to, SketchFile(primary.name, "")))
        require(folder.listFiles().orEmpty().none { it.name.equals(renamed.name, ignoreCase = true) && it != primary }) {
            "${renamed.name} already exists in this sketch."
        }
        if (renamed != primary && !primary.renameTo(renamed)) throw IOException("Could not rename the sketch.")
        if (!folder.renameTo(File(accountDirectory, to.stem))) {
            renamed.renameTo(primary)
            throw IOException("Could not rename the sketch.")
        }
        to
    }

    /**
     * Every file each sketch keeps, in any folder below it, for the search card: hidden files and folders (the
     * build output, the Cloud link) are left out. Read under the store's lock, so a save never half-shows.
     */
    fun searchSketches(query: String): List<SketchSearchResult> = synchronized(fileLock) {
        val files = sketches().flatMap { (name, folder) ->
            searchableFiles(folder).map { file ->
                val path = file.relativeTo(folder).invariantSeparatorsPath
                // A sketch's text files are tabs in the editor; anything else is found but opens the sketch only.
                SearchableFile(name, path, SketchLayout.isSketchPath(path)) { readSearchable(file) }
            }
        }
        searchFiles(query, files)
    }

    /**
     * The editor's search over one sketch: its tabs as [tabs] hold them now, unsaved edits included, and every other
     * file kept with it on disk (in any folder below it, hidden ones left out), which are found but are not tabs.
     */
    fun searchSketch(name: SketchName, query: String, tabs: List<SketchFile>): List<SketchSearchResult> = synchronized(fileLock) {
        val folder = File(accountDirectory, name.stem)
        val tabNames = tabs.map { it.name }.toSet()
        val others = if (!folder.isDirectory) emptyList() else searchableFiles(folder)
            .map { it.relativeTo(folder).invariantSeparatorsPath to it }
            .filter { (path, _) -> path !in tabNames }
            .map { (path, file) -> SearchableFile(name, path, false) { readSearchable(file) } }
        val open = tabs.map { tab -> SearchableFile(name, tab.name, true) { tab.source } }
        searchFiles(query, open + others)
    }

    /**
     * Opens [name]. Root helper files move into their `src` folder first, as on the desktop, and every quoted include
     * of them follows.
     */
    fun open(name: SketchName): StoredSketch = synchronized(fileLock) {
        val folder = File(accountDirectory, name.stem)
        var files = readFiles(name)
        val moves = SketchLayout.organizePlan(files, files.first().name)
        if (moves.isNotEmpty()) {
            val organized = SketchLayout.organize(files, moves)
            // Moving files into their folders is no edit: an unedited Cloud copy stays unedited.
            val link = readLink(folder)?.takeIf { it.hashes == hashes(files) }
            files.zip(organized).forEach { (before, after) ->
                if (before == after) return@forEach
                val target = sketchChild(folder, after.name)
                target.parentFile?.mkdirs()
                writeAtomically(target, SketchLayout.bytesOf(after))
                if (before.name != after.name) File(folder, before.name).delete()
            }
            files = organized.sortedWith(compareBy<SketchFile> { it.name != organized.first().name }.then(pathOrder))
            link?.let { writeLink(folder, it.copy(hashes = hashes(files))) }
        }
        recordOpen(folder)
        StoredSketch(entry(name, folder), files)
    }

    /** Saves every changed file, or none if any of them changed on disk since it was read. */
    fun save(name: SketchName, saves: List<SketchFileSave>): SketchEntry = synchronized(fileLock) {
        val folder = File(accountDirectory, name.stem)
        val changed = saves.mapNotNull { save ->
            val file = runCatching { sketchChild(folder, save.name) }.getOrNull()
            if (file == null || !file.isFile) throw IOException("This sketch is unavailable.")
            val currentBytes = file.readBytes()
            val updatedBytes = save.source.encodeToByteArray()
            when {
                currentBytes.contentEquals(updatedBytes) -> null
                !currentBytes.contentEquals(save.expectedSource.encodeToByteArray()) -> throw SketchSaveConflict()
                else -> file to updatedBytes
            }
        }
        changed.forEach { (file, bytes) -> writeAtomically(file, bytes) }
        entry(name, folder)
    }

    private fun writeAtomically(file: File, bytes: ByteArray) {
        val stage = File.createTempFile(".save-", ".tmp", file.parentFile)
        try {
            stage.outputStream().use { output ->
                output.write(bytes)
                output.fd.sync()
            }
            if (!stage.renameTo(file)) throw IOException("Could not save the sketch.")
        } finally {
            stage.delete()
        }
    }

    private fun mainName(name: SketchName, primary: SketchFile) =
        when {
            SketchLayout.isPythonMain(primary.name) -> primary.name
            SketchLayout.isAsmMain(primary.name) -> name.mainFor(SketchKind.PLC)
            SketchLayout.extension(primary.name) == "c" -> name.cFileName
            else -> name.fileName
        }

    private fun localFiles(name: SketchName, primary: SketchFile, others: List<SketchFile>) =
        listOf(primary.copy(name = mainName(name, primary))) + others

    private fun createLocal(name: SketchName, files: List<SketchFile>, link: CloudLink?): StoredSketch {
        if (!accountDirectory.isDirectory && !accountDirectory.mkdirs()) {
            throw IOException("Could not prepare sketch storage.")
        }
        require(directories().none { it.name.equals(name.stem, ignoreCase = true) }) {
            "A sketch with that name already exists."
        }
        val destination = File(accountDirectory, name.stem)
        val stage = stageFiles(files, link)
        try {
            if (destination.exists() || !stage.renameTo(destination)) {
                throw IOException("Could not create the sketch.")
            }
        } finally {
            stage.deleteRecursively()
        }
        return open(name)
    }

    /** Swaps an unedited Cloud copy's folder for the newer revision's files. */
    private fun replaceLocal(name: SketchName, files: List<SketchFile>, link: CloudLink): StoredSketch {
        val destination = File(accountDirectory, name.stem)
        val stage = stageFiles(files, link)
        val retired = File(accountDirectory, ".old-${UUID.randomUUID()}")
        try {
            if (!destination.renameTo(retired)) throw IOException("Could not update the sketch.")
            if (!stage.renameTo(destination)) {
                retired.renameTo(destination)
                throw IOException("Could not update the sketch.")
            }
            // The firmware built from the older revision stays with the sketch, as before.
            File(retired, ".build").takeIf { it.isDirectory }?.renameTo(File(destination, ".build"))
            // Local Secret Keys are this phone's, never in Cloud, so they stay with the sketch too.
            File(retired, SECRET_KEYS_FILE).takeIf { it.isFile }?.renameTo(File(destination, SECRET_KEYS_FILE))
            // The sketch's board options stay on this phone, as its saved builds do.
            File(retired, SketchFlavour.FILE).takeIf { it.isFile }?.renameTo(File(destination, SketchFlavour.FILE))
            // The app's agent notes are never in Cloud, so a pull keeps this phone's copy.
            retired.listFiles()?.filter { it.isFile && SketchLayout.isAppNote(it.name) && !File(destination, it.name).exists() }
                ?.forEach { it.renameTo(File(destination, it.name)) }
        } finally {
            stage.deleteRecursively()
            retired.deleteRecursively()
        }
        return open(name)
    }

    private fun stageFiles(files: List<SketchFile>, link: CloudLink?): File {
        val stage = File(accountDirectory, ".new-${UUID.randomUUID()}")
        if (!stage.mkdir()) throw IOException("Could not prepare the sketch.")
        try {
            files.forEach { file ->
                if (!SketchLayout.isSketchPath(file.name)) throw IOException("${file.name} cannot be part of a sketch.")
                val target = File(stage, file.name)
                target.parentFile?.mkdirs()
                target.outputStream().use { output ->
                    output.write(SketchLayout.bytesOf(file))
                    output.fd.sync()
                }
            }
            link?.let { writeLink(stage, it.copy(hashes = hashes(files))) }
        } catch (failure: Exception) {
            stage.deleteRecursively()
            throw failure
        }
        return stage
    }

    /** A sketch folder's files below it, hidden files and folders left out. */
    private fun visibleFiles(folder: File): List<File> = folder.walkTopDown()
        .onEnter { it == folder || !it.name.startsWith(".") }
        .filter { it.isFile && !it.name.startsWith(".") }
        .toList()

    /** The files the user can find: [visibleFiles] but the app's own agent notes (AGENTS.md), which only the AI reads. */
    private fun searchableFiles(folder: File): List<File> =
        visibleFiles(folder).filterNot { SketchLayout.isAppNote(it.relativeTo(folder).invariantSeparatorsPath) }

    /** The main file, then the root's other files, then `src` and `data`, each by path. */
    private fun readFiles(name: SketchName): List<SketchFile> {
        val folder = File(accountDirectory, name.stem)
        val primary = mainFile(folder, name) ?: throw IOException("This sketch is unavailable.")
        val others = visibleFiles(folder)
            .map { it to it.relativeTo(folder).invariantSeparatorsPath }
            .filter { (file, path) ->
                file != primary && path.count { it == '/' } < SketchLayout.MAX_DEPTH &&
                    (SketchLayout.isSketchPath(path) || SketchLayout.flatNamePath(path) != null)
            }
        val all = listOf(primary to primary.name) + others
        require(all.size <= MAX_SKETCH_FILES && all.all { (file, _) -> file.length() <= MAX_SKETCH_FILE_BYTES } &&
            all.sumOf { (file, _) -> file.length() } <= MAX_SKETCH_BYTES) {
            "This sketch is larger than Android opens: 128 files of up to 1 MiB each, 4 MiB in all."
        }
        val main = SketchLayout.fileOf(primary.name, primary.readBytes())
        return listOf(main) + others.map { (file, path) -> SketchLayout.fileOf(path, file.readBytes()) }.sortedWith(pathOrder)
    }

    /** The sketch's main file: `<Name>.ino`, else `<Name>.c`, `<Name>.S` or `main.py`. */
    private fun mainFile(folder: File, name: SketchName): File? =
        SketchKind.entries.firstNotNullOfOrNull { kind -> File(folder, name.mainFor(kind)).takeIf(File::isFile) }

    private fun sketches(): List<Pair<SketchName, File>> = directories().mapNotNull { folder ->
        val name = runCatching { SketchName.parse(folder.name) }.getOrNull() ?: return@mapNotNull null
        if (name.stem == folder.name && mainFile(folder, name) != null) name to folder else null
    }

    private fun directories(): List<File> {
        if (!accountDirectory.exists()) return emptyList()
        return accountDirectory.listFiles()?.filter { it.isDirectory && !it.name.startsWith(".") }
            ?: throw IOException("Could not read saved sketches.")
    }

    /** Where [name]'s compiled firmware is kept; hidden, so it is never one of the sketch's files. */
    fun buildFolder(name: SketchName): File = File(File(accountDirectory, name.stem), ".build")

    /**
     * [name]'s Local Secret Keys, in the desktop's file format. Hidden, so it is never a tab, a build file or part of
     * the sketch in Cloud, and it moves with the sketch when the sketch is renamed.
     */
    fun localSecretsFile(name: SketchName): File = File(File(accountDirectory, name.stem), SECRET_KEYS_FILE)

    /** This account's Global Secret Keys on this phone: every sketch's builds can read them. */
    fun globalSecretsFile(): File = File(accountDirectory, ".secret-keys-global.json")

    /** This phone's copy of the account's Secret Keys password check, so the window still opens offline. */
    fun secretsCheckFile(): File = File(accountDirectory, ".secret-keys-check")

    /** Where [name]'s Local Secret Keys are kept, sealed; hidden, so never a sketch file or in Cloud. */
    fun secretsFile(name: SketchName): File = File(File(accountDirectory, name.stem), ".secret-keys")

    private fun entry(name: SketchName, folder: File): SketchEntry {
        val main = mainFile(folder, name) ?: File(folder, name.fileName)
        return SketchEntry(name, main.lastModified(), File(folder, ".opened").lastModified(), main.name, readLink(folder) != null)
    }

    private fun recordOpen(folder: File) {
        val marker = File(folder, ".opened")
        // A recent-list update should never prevent reading a complete sketch.
        try {
            if (!marker.createNewFile()) marker.setLastModified(System.currentTimeMillis())
        } catch (_: IOException) {
            // The source file is still available if recent activity could not be recorded.
        }
    }

    private data class CloudLink(val id: String, val revision: Int, val hashes: Map<String, String>)

    private fun readLink(folder: File): CloudLink? = try {
        val json = JsonParser.parseString(File(folder, CLOUD_LINK).readText()).asJsonObject
        CloudLink(
            json["id"].asString, json["revision"].asInt,
            json["files"].asJsonObject.entrySet().filterNot { SketchLayout.isAppNote(it.key) }
                .associate { (name, digest) -> name to digest.asString },
        )
    } catch (_: IOException) {
        null
    } catch (_: RuntimeException) {
        // A damaged link only means the copy is treated as unlinked.
        null
    }

    private fun writeLink(folder: File, link: CloudLink) {
        val json = JsonObject().apply {
            addProperty("id", link.id)
            addProperty("revision", link.revision)
            add("files", JsonObject().apply { link.hashes.forEach { (name, digest) -> addProperty(name, digest) } })
        }
        val stage = File.createTempFile(".cloud-", ".tmp", folder)
        try {
            stage.writeText(json.toString())
            if (!stage.renameTo(File(folder, CLOUD_LINK))) throw IOException("Could not link the Cloud sketch.")
        } finally {
            stage.delete()
        }
    }

    // The app's own agent notes (AGENTS.md) never go to Cloud, so they never make a copy differ from it.
    private fun hashes(files: List<SketchFile>): Map<String, String> =
        files.filterNot { SketchLayout.isAppNote(it.name) }.associate { it.name to sha256(it.source) }

    companion object {
        private val fileLock = Any()
        private const val SECRET_KEYS_FILE = ".secret-keys.json"

        /** Root files first, then `src`, then `data`; by path within each, ignoring case. */
        internal val pathOrder: Comparator<SketchFile> = compareBy<SketchFile> {
            when {
                SketchLayout.isRoot(it.name) -> 0
                it.name.startsWith("src/") -> 1
                else -> 2
            }
        }.thenBy(String.CASE_INSENSITIVE_ORDER) { it.name }

        private fun sha256(text: String): String = MessageDigest.getInstance("SHA-256")
            .digest(text.encodeToByteArray())
            .joinToString("") { (it.toInt() and 0xFF).toString(16).padStart(2, '0') }

        private fun accountDirectoryName(accountId: String): String = sha256(accountId)
    }
}
