package com.platformio.mcuflasher.sketches

import java.io.File
import java.util.Locale

/** The search card reads files up to this size; a larger one is matched by its name only. */
internal const val SEARCH_FILE_BYTES = 2 * 1024 * 1024
/** Matching lines kept per file, and files listed, so a common word never floods the card. */
internal const val SEARCH_LINES_PER_FILE = 50
internal const val SEARCH_RESULTS = 200

/** One file the search reads: [read] gives its text, or null when it is binary or too large. */
internal class SearchableFile(val sketch: SketchName, val path: String, val tab: Boolean, val read: () -> String?)

/** One matching line: its 0-based [line], the line's text and where each term matched in it. */
internal data class SearchLine(val line: Int, val text: String, val matches: List<IntRange>)

/** A file that matched: by its name or its sketch's name, and by the lines listed. */
internal data class SketchSearchResult(
    val sketch: SketchName,
    val path: String,
    /** True when the file opens as a tab in the editor. */
    val tab: Boolean,
    val nameMatch: Boolean,
    val lines: List<SearchLine>,
    /** Every matching line in the file, also those past [SEARCH_LINES_PER_FILE]. */
    val lineCount: Int,
)

internal fun searchTerms(query: String): List<String> =
    query.trim().split(Regex("\\s+")).filter { it.isNotEmpty() }.map { it.lowercase(Locale.ROOT) }.distinct()

/** Where each term appears in [text], case ignored; null unless every term appears. */
internal fun matchAll(text: String, terms: List<String>): List<IntRange>? {
    if (terms.isEmpty()) return null
    val lower = text.lowercase(Locale.ROOT)
    val ranges = mutableListOf<IntRange>()
    for (term in terms) {
        var at = lower.indexOf(term)
        if (at < 0) return null
        while (at >= 0) {
            ranges += at until at + term.length
            at = lower.indexOf(term, at + term.length)
        }
    }
    return ranges.sortedBy { it.first }
}

/**
 * Like a search engine over the sketches' files: a file is listed when its path or sketch name holds every word
 * of [query], or when lines in it do. Files whose name matches come first, then those with the most matching lines.
 */
internal fun searchFiles(query: String, files: List<SearchableFile>): List<SketchSearchResult> {
    val terms = searchTerms(query)
    if (terms.isEmpty()) return emptyList()
    val results = files.mapNotNull { file ->
        val nameMatch = matchAll("${file.sketch.stem}/${file.path}", terms) != null
        val text = runCatching(file.read).getOrNull()
        val lines = mutableListOf<SearchLine>()
        var lineCount = 0
        text?.lineSequence()?.forEachIndexed { index, line ->
            val matches = matchAll(line, terms) ?: return@forEachIndexed
            lineCount++
            if (lines.size < SEARCH_LINES_PER_FILE) lines += SearchLine(index, line, matches)
        }
        if (nameMatch || lineCount > 0) SketchSearchResult(file.sketch, file.path, file.tab, nameMatch, lines, lineCount)
        else null
    }
    return results.sortedWith(
        compareByDescending<SketchSearchResult> { it.nameMatch }
            .thenByDescending { it.lineCount }
            .thenBy(String.CASE_INSENSITIVE_ORDER) { it.sketch.stem }
            .thenBy(String.CASE_INSENSITIVE_ORDER) { it.path },
    ).take(SEARCH_RESULTS)
}

/** The file's text, or null when it is larger than the search reads or looks binary. */
internal fun readSearchable(file: File): String? {
    if (file.length() > SEARCH_FILE_BYTES) return null
    val bytes = file.readBytes()
    if (bytes.take(8192).any { it == 0.toByte() }) return null
    return bytes.decodeToString().removePrefix("\uFEFF")
}
