package com.platformio.mcuflasher.compiler

import com.google.gson.JsonArray
import com.google.gson.JsonObject
import com.google.gson.JsonParser
import com.google.gson.stream.JsonReader
import java.io.File
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL
import java.util.Locale
import java.util.UUID
import java.util.zip.GZIPInputStream
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive
import java.io.ByteArrayOutputStream
import java.io.InputStream

internal data class LibrarySource(val name: String, val version: String, val folder: File)
internal data class LibraryDependency(val name: String, val constraint: String = "")

internal data class LibraryRelease(
    val name: String,
    val version: String,
    val description: String,
    val remote: Remote,
    val dependencies: List<LibraryDependency>,
) {
    val key = name.lowercase(Locale.ROOT)
}

internal data class InstalledLibrary(val name: String, val version: String, val checksum: String)

/** One example sketch an installed library ships, by its path under examples/. */
internal data class LibraryExample(val path: String, val code: String, val truncated: Boolean)

/** An installed library's own description: library.properties, the headers to include and its examples. */
internal data class LibraryDetails(
    val name: String,
    val version: String,
    val properties: Map<String, String>,
    val includes: List<String>,
    val examples: List<LibraryExample>,
)

private const val MAX_EXAMPLES = 80
private const val MAX_EXAMPLE_BYTES = 128 * 1024

/** The catalog's newest releases of installed libraries that are newer than the installed ones. */
internal fun libraryUpdates(releases: List<LibraryRelease>, installed: Map<String, InstalledLibrary>): List<LibraryRelease> =
    releases.filter { release ->
        val current = installed[release.key] ?: return@filter false
        val newer = LibraryVersion.parse(release.version)
        val old = LibraryVersion.parse(current.version)
        if (newer != null && old != null) newer > old else release.version != current.version
    }

internal fun searchArduinoLibraries(releases: List<LibraryRelease>, query: String): List<LibraryRelease> {
    val name = query.trim().lowercase(Locale.ROOT).removeSuffix(".h").removeSuffix(".hpp")
    if (name.isEmpty()) return releases
    val ranked = List(4) { mutableListOf<LibraryRelease>() }
    for (release in releases) {
        val start = release.key.indexOf(name)
        if (start < 0) continue
        val rank = when {
            release.key == name -> 0
            start == 0 -> 1
            !release.key[start - 1].isLetter() -> 2
            else -> 3
        }
        ranked[rank].add(release)
    }
    return ranked.flatten()
}

/** The catalog before a board is chosen: every library, whatever architectures it names. */
internal const val ANY_ARCHITECTURE = "*"

internal class LibraryCatalog(val architecture: String, releases: List<LibraryRelease>) {
    private val byName = releases.groupBy(LibraryRelease::key).mapValues { (_, versions) ->
        versions.sortedByDescending { LibraryVersion.parse(it.version) }
    }
    val latest = byName.values.map { it.first() }.sortedBy(LibraryRelease::key)

    /**
     * The release of the library named [name], newest unless [version] names one. A header name (`Adafruit_NeoPixel.h`)
     * or a name written with `_` or `-` for spaces finds the library too.
     */
    fun release(name: String, version: String? = null): LibraryRelease? {
        fun pick(versions: List<LibraryRelease>) = if (version == null) versions.first() else versions.firstOrNull { it.version == version }
        val key = name.trim().lowercase(Locale.ROOT)
        byName[key]?.let { return pick(it) }
        val loose = squash(key.removeSuffix(".h").removeSuffix(".hpp"))
        return byName.entries.firstOrNull { squash(it.key) == loose }?.value?.let(::pick)
    }

    private fun squash(name: String) = name.filter(Char::isLetterOrDigit)

    fun installPlan(release: LibraryRelease, installed: Map<String, String>): List<LibraryRelease> {
        val chosen = linkedMapOf(release.key to release)
        var remainingChecks = 512
        var missing: LibraryDependency? = null

        fun resolve(pending: List<LibraryDependency>): Boolean {
            val dependency = pending.firstOrNull() ?: return true
            if (--remainingChecks < 0) throw IOException("The library has too many dependency combinations.")
            val rest = pending.drop(1)
            val key = dependency.name.lowercase(Locale.ROOT)
            val current = installed[key] ?: chosen[key]?.version
            if (current != null) {
                if (LibraryVersion.satisfies(current, dependency.constraint)) return resolve(rest)
                missing = dependency
                return false
            }
            for (candidate in byName[key].orEmpty()) {
                if (!LibraryVersion.satisfies(candidate.version, dependency.constraint)) continue
                chosen[key] = candidate
                if (resolve(candidate.dependencies + rest)) return true
                chosen.remove(key)
            }
            if (missing == null) missing = dependency
            return false
        }

        if (!resolve(release.dependencies)) {
            val dependency = checkNotNull(missing)
            val requirement = listOf(dependency.name, dependency.constraint).filter(String::isNotBlank).joinToString(" ")
            throw IOException("Could not resolve $requirement for $architecture with the installed libraries.")
        }
        return chosen.values.toList()
    }
}

/** Reads the Arduino Library Manager index and keeps one set of installed libraries that every sketch and board shares. */
internal class ArduinoLibraries(files: File, private val cache: File) {
    private val root = File(files, "arduino-libraries")
    private val packages = File(root, "packages")
    private val manifest = File(root, "installed.json")
    private val index = File(cache, "library_index.json.gz")

    suspend fun catalog(architecture: String): LibraryCatalog {
        if (index.isFile && System.currentTimeMillis() - index.lastModified() in 0..INDEX_MAX_AGE_MS) {
            readCatalogOrNull(index, architecture)?.let { return it }
        }
        if (!cache.isDirectory && !cache.mkdirs()) throw IOException("Could not create the library index cache.")
        val fresh = File.createTempFile("library-index-", ".gz", cache)
        try {
            downloadIndex(fresh)
            val catalog = readCatalog(fresh, architecture)
            if (!fresh.renameTo(index)) throw IOException("Could not save the library index.")
            return catalog
        } catch (failure: IOException) {
            return readCatalogOrNull(index, architecture) ?: throw failure
        } finally {
            fresh.delete()
        }
    }

    /** Every installed library; those made for [architecture] come first, as the Arduino IDE prefers them. */
    fun sources(architecture: String): List<LibrarySource> = installed().values.map { lib ->
        LibrarySource(lib.name, lib.version, sourceFolder(File(packages, lib.checksum)))
    }.sortedBy { !supports(it.folder, architecture) }

    /** What an installed library says about itself in library.properties, with its example sketches. */
    fun details(key: String): LibraryDetails {
        val library = installed()[key] ?: throw IOException("This library is no longer installed.")
        val folder = sourceFolder(File(packages, library.checksum))
        val properties = File(folder, "library.properties").readLines()
            .mapNotNull { line ->
                val name = line.substringBefore('=', "").trim()
                if (name.isEmpty() || line.trimStart().startsWith("#")) null else name to line.substringAfter('=').trim()
            }
            .filter { (_, value) -> value.isNotEmpty() }
            .toMap()
        val includes = properties["includes"]?.split(',')?.map(String::trim)?.filter(String::isNotEmpty)
            ?: headers(folder)
        val examples = File(folder, "examples").takeIf(File::isDirectory)?.let { root ->
            root.walkTopDown().maxDepth(6)
                .filter { it.isFile && it.extension.lowercase(Locale.ROOT) in setOf("ino", "pde") }
                .sortedBy { it.relativeTo(root).path.lowercase(Locale.ROOT) }
                .take(MAX_EXAMPLES)
                .map { file ->
                    val bytes = file.inputStream().use { it.readAtMost(MAX_EXAMPLE_BYTES + 1) }
                    val truncated = bytes.size > MAX_EXAMPLE_BYTES
                    val code = String(bytes, 0, minOf(bytes.size, MAX_EXAMPLE_BYTES), Charsets.UTF_8)
                    LibraryExample(file.relativeTo(root).path.removeSuffix(".${file.extension}"), code, truncated)
                }
                .toList()
        }.orEmpty()
        return LibraryDetails(library.name, library.version, properties, includes, examples)
    }

    /** The headers a sketch can include, for libraries whose properties do not list them. */
    private fun headers(folder: File): List<String> {
        val source = File(folder, "src").takeIf(File::isDirectory) ?: folder
        return source.listFiles { file -> file.isFile && file.extension.lowercase(Locale.ROOT) in setOf("h", "hpp") }
            ?.map(File::getName)?.sortedBy { it.lowercase(Locale.ROOT) }.orEmpty()
    }

    private fun supports(folder: File, architecture: String): Boolean {
        val line = File(folder, "library.properties").readLines()
            .firstOrNull { it.substringBefore('=').trim() == "architectures" } ?: return true
        val names = line.substringAfter('=').split(',').map { it.trim().lowercase(Locale.ROOT) }
        return "*" in names || architecture in names
    }

    /** Installs [release] with its dependencies, or replaces an installed version of it (an update). */
    suspend fun install(
        catalog: LibraryCatalog, release: LibraryRelease, status: (String) -> Unit,
    ): Map<String, InstalledLibrary> {
        val current = installed()
        val previous = current[release.key]
        if (previous?.version == release.version) return current
        val installed = (current - release.key).toMutableMap()
        val plan = catalog.installPlan(release, installed.mapValues { it.value.version })
        if (!packages.isDirectory && !packages.mkdirs()) throw IOException("Could not create the Arduino library store.")
        val staging = File(packages, ".install-${UUID.randomUUID()}")
        if (!staging.mkdir()) throw IOException("Could not stage the library installation.")
        val published = mutableListOf<File>()
        var committed = false
        try {
            plan.forEachIndexed { position, item ->
                currentCoroutineContext().ensureActive()
                val destination = File(packages, item.remote.sha256)
                val step = if (plan.size > 1) " (${position + 1}/${plan.size})" else ""
                if (!destination.isDirectory) {
                    val zip = File(staging, "library.zip")
                    val unpacked = File(staging, "library")
                    if (!unpacked.mkdir()) throw IOException("Could not prepare the library archive.")
                    status("Downloading ${item.name} ${item.version}$step…")
                    Archives.download(item.remote, zip) { _, _ -> }
                    status("Installing ${item.name}$step…")
                    zip.inputStream().use {
                        Archives.unzip(it, unpacked, limits = Archives.Limits(16_384, 256L * 1024 * 1024))
                    }
                    sourceFolder(unpacked)
                    if (!unpacked.renameTo(destination)) throw IOException("Could not publish ${item.name}.")
                    published.add(destination)
                    zip.delete()
                } else {
                    sourceFolder(destination)
                }
                installed[item.key] = InstalledLibrary(item.name, item.version, item.remote.sha256)
            }
            publish(installed.values)
            committed = true
            if (previous != null) prune(previous.checksum)
            return installed
        } finally {
            if (!committed) published.forEach(File::deleteRecursively)
            staging.deleteRecursively()
        }
    }

    /** Uninstalls the library [key] and deletes its files. */
    fun remove(key: String): Map<String, InstalledLibrary> {
        val current = installed()
        val removed = current[key] ?: return current
        val remaining = current - key
        publish(remaining.values)
        prune(removed.checksum)
        return remaining
    }

    /** Deletes a package folder the installed list no longer names; an unreadable list keeps it. */
    private fun prune(checksum: String) {
        val used = runCatching { installed().values.any { it.checksum == checksum } }.getOrDefault(true)
        if (!used) File(packages, checksum).deleteRecursively()
    }

    // shortcut: lists from builds before shared libraries (installed-<architecture>.json) are not read; such
    // phones show those libraries as not installed, and installing one again reuses its package without a download.
    fun installed(): Map<String, InstalledLibrary> {
        if (!manifest.isFile) return emptyMap()
        try {
            return manifest.reader().use { reader ->
                JsonParser.parseReader(reader).asJsonArray.associate { entry ->
                    val item = entry.asJsonObject
                    val name = item["name"].asString
                    val version = item["version"].asString
                    val checksum = item["sha256"].asString
                    if (!digest.matches(checksum)) throw IOException("Invalid installed library checksum.")
                    name.lowercase(Locale.ROOT) to InstalledLibrary(name, version, checksum)
                }
            }
        } catch (failure: RuntimeException) {
            throw IOException("Could not read the installed Arduino libraries.", failure)
        }
    }

    private fun publish(installed: Collection<InstalledLibrary>) {
        val array = JsonArray()
        installed.forEach { item ->
            array.add(JsonObject().apply {
                addProperty("name", item.name)
                addProperty("version", item.version)
                addProperty("sha256", item.checksum)
            })
        }
        val staged = File.createTempFile("libraries-", ".json", root)
        try {
            staged.writeText(array.toString())
            if (!staged.renameTo(manifest)) throw IOException("Could not save the installed libraries.")
        } finally {
            staged.delete()
        }
    }

    private fun sourceFolder(directory: File): File {
        val folder = directory.listFiles()?.singleOrNull()?.takeIf(File::isDirectory)
        if (folder == null || !File(folder, "library.properties").isFile) {
            throw IOException("The archive is missing its Arduino library folder.")
        }
        return folder
    }

    private suspend fun downloadIndex(destination: File) {
        val connection = URL(INDEX_URL).openConnection() as HttpURLConnection
        connection.connectTimeout = 15_000
        connection.readTimeout = 20_000
        try {
            if (connection.responseCode != 200) throw IOException("Arduino library index download failed (HTTP ${connection.responseCode}).")
            connection.inputStream.use { input ->
                destination.outputStream().use { output ->
                    val buffer = ByteArray(64 * 1024)
                    var total = 0
                    while (true) {
                        currentCoroutineContext().ensureActive()
                        val count = input.read(buffer)
                        if (count < 0) break
                        total += count
                        if (total > 24 * 1024 * 1024) throw IOException("The Arduino library index is too large.")
                        output.write(buffer, 0, count)
                    }
                }
            }
        } finally {
            connection.disconnect()
        }
    }

    private suspend fun readCatalogOrNull(file: File, architecture: String): LibraryCatalog? =
        if (file.isFile) try {
            readCatalog(file, architecture)
        } catch (_: IOException) {
            null
        } else null

    private suspend fun readCatalog(file: File, architecture: String): LibraryCatalog {
        val releases = mutableListOf<LibraryRelease>()
        try {
            JsonReader(GZIPInputStream(file.inputStream().buffered()).reader()).use { reader ->
                reader.beginObject()
                while (reader.hasNext()) {
                    if (reader.nextName() != "libraries") {
                        reader.skipValue()
                        continue
                    }
                    reader.beginArray()
                    while (reader.hasNext()) {
                        currentCoroutineContext().ensureActive()
                        val item = JsonParser.parseReader(reader).asJsonObject
                        release(item, architecture)?.let(releases::add)
                    }
                    reader.endArray()
                }
                reader.endObject()
            }
        } catch (failure: IllegalStateException) {
            throw IOException("The Arduino library index is invalid.", failure)
        } catch (failure: com.google.gson.JsonParseException) {
            throw IOException("The Arduino library index is invalid.", failure)
        }
        if (releases.isEmpty()) throw IOException("The Arduino library index has no $architecture releases.")
        return LibraryCatalog(architecture, releases)
    }

    private fun release(item: JsonObject, architecture: String): LibraryRelease? {
        val architectures = item.getAsJsonArray("architectures")?.map { it.asString }.orEmpty()
        if (architecture != ANY_ARCHITECTURE && architectures.isNotEmpty() && "*" !in architectures &&
            architecture !in architectures) return null
        val name = item["name"]?.asString?.takeIf(String::isNotBlank) ?: return null
        val version = item["version"]?.asString ?: return null
        if (LibraryVersion.parse(version) == null) return null
        val url = item["url"]?.asString?.takeIf { it.startsWith(LIBRARY_URL) } ?: return null
        val size = item["size"]?.asLong?.takeIf { it in 1..96L * 1024 * 1024 } ?: return null
        val checksum = item["checksum"]?.asString?.removePrefix("SHA-256:")?.lowercase(Locale.ROOT)
            ?.takeIf(digest::matches) ?: return null
        val dependencies = item.getAsJsonArray("dependencies")?.map {
            val dependency = it.asJsonObject
            LibraryDependency(dependency["name"].asString, dependency["version"]?.asString.orEmpty())
        }.orEmpty()
        return LibraryRelease(name, version, item["sentence"]?.asString.orEmpty(), Remote(url, checksum, size), dependencies)
    }

    private companion object {
        const val LIBRARY_URL = "https://downloads.arduino.cc/libraries/"
        const val INDEX_URL = LIBRARY_URL + "library_index.json.gz"
        const val INDEX_MAX_AGE_MS = 24L * 60 * 60 * 1000
        val digest = Regex("[0-9a-f]{64}")
    }
}

private class LibraryVersion(private val numbers: List<Int>, private val prerelease: List<String>) : Comparable<LibraryVersion> {
    override fun compareTo(other: LibraryVersion): Int {
        numbers.zip(other.numbers).forEach { (left, right) ->
            if (left != right) return left.compareTo(right)
        }
        if (prerelease.isEmpty() || other.prerelease.isEmpty()) {
            return prerelease.isEmpty().compareTo(other.prerelease.isEmpty())
        }
        prerelease.zip(other.prerelease).forEach { (left, right) ->
            if (left == right) return@forEach
            val leftNumber = left.toLongOrNull()
            val rightNumber = right.toLongOrNull()
            return when {
                leftNumber != null && rightNumber != null -> leftNumber.compareTo(rightNumber)
                leftNumber != null -> -1
                rightNumber != null -> 1
                else -> left.compareTo(right)
            }
        }
        return prerelease.size.compareTo(other.prerelease.size)
    }

    companion object {
        private val version = Regex("""v?(\d+)(?:\.(\d+))?(?:\.(\d+))?(?:-([\w.-]+))?(?:\+[\w.-]+)?""")
        private val comparison = Regex("""(>=|<=|!=|=|>|<)?\s*(\S+)""")

        fun parse(text: String): LibraryVersion? {
            val parts = version.matchEntire(text.trim())?.groupValues ?: return null
            val numbers = parts.subList(1, 4).map { if (it.isEmpty()) 0 else it.toIntOrNull() ?: return null }
            val prerelease = parts[4].takeIf(String::isNotEmpty)?.split('.').orEmpty()
            return LibraryVersion(numbers, prerelease)
        }

        fun satisfies(text: String, constraint: String): Boolean {
            if (constraint.isBlank() || constraint == "*") return true
            val current = parse(text) ?: return false
            return constraint.split("||").any { group ->
                group.split("&&").all { expression ->
                    val match = comparison.matchEntire(expression.trim()) ?: return@all false
                    val required = parse(match.groupValues[2]) ?: return@all false
                    val order = current.compareTo(required)
                    when (match.groupValues[1]) {
                        ">=" -> order >= 0
                        "<=" -> order <= 0
                        "!=" -> order != 0
                        ">" -> order > 0
                        "<" -> order < 0
                        else -> order == 0
                    }
                }
            }
        }
    }
}

private fun InputStream.readAtMost(limit: Int): ByteArray {
    val out = ByteArrayOutputStream()
    val buffer = ByteArray(8192)
    while (out.size() < limit) {
        val read = read(buffer, 0, minOf(buffer.size, limit - out.size()))
        if (read < 0) break
        out.write(buffer, 0, read)
    }
    return out.toByteArray()
}
