package com.platformio.mcuflasher.sketches

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.platformio.mcuflasher.R
import com.platformio.mcuflasher.ui.GlassButton
import com.platformio.mcuflasher.ui.GlassDialog
import com.platformio.mcuflasher.ui.GlassNotice
import com.platformio.mcuflasher.ui.GlassSpinner
import com.platformio.mcuflasher.ui.glassFieldColors
import com.platformio.mcuflasher.ui.glassSheet
import com.platformio.mcuflasher.ui.theme.FlasherMint
import com.platformio.mcuflasher.ui.theme.Mist
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.withContext

/** Lines a result shows before "Show all"; the rest stay one tap away. */
private const val PREVIEW_LINES = 3
/** Characters of a long line shown around its first match. */
private const val SNIPPET_CHARS = 110

/**
 * The search card: every word typed is looked for in every file of every sketch on this phone, and in the files'
 * and sketches' names, like a search engine. Tapping a line opens its sketch at that file and line.
 */
@Composable
internal fun SketchSearchCard(
    store: SketchStore,
    openAt: (SketchName, String?, Int?) -> Unit,
    onDismiss: () -> Unit,
) {
    FileSearchCard(
        title = "Search sketches",
        intro = "Searches every file of every sketch on this phone: code, headers, notes and any other file " +
            "kept with a sketch. Every word you type must appear on the line or in the file's name.",
        failure = "Could not read the saved sketches.",
        showSketch = true,
        search = { query -> { store.searchSketches(query) } },
        open = { result, line ->
            onDismiss()
            openAt(result.sketch, result.path.takeIf { result.tab || '/' !in it }, line)
        },
        onDismiss = onDismiss,
    )
}

/**
 * The editor's search, from the sketch's menu: every file of the open sketch, its tabs as they are now (unsaved
 * edits included) and any other file kept with it. Tapping a line shows that tab with the cursor on the line.
 */
@Composable
internal fun SketchFileSearchCard(
    store: SketchStore,
    document: SketchDocument,
    notice: (String) -> Unit,
    onDismiss: () -> Unit,
) {
    FileSearchCard(
        title = "Search this sketch",
        intro = "Searches every file of ${document.name.fileName}: each tab, unsaved changes included, and any other " +
            "file kept with the sketch. Every word you type must appear on the line or in the file's name.",
        failure = "Could not read this sketch's files.",
        showSketch = false,
        // The tabs are read here, on the main thread; the files on disk are read off it.
        search = { query ->
            val tabs = document.currentFiles()
            ({ store.searchSketch(document.name, query, tabs) })
        },
        open = { result, line ->
            val index = document.files.indexOfFirst { it.name == result.path }
            if (index >= 0) {
                document.selected = index
                document.files[index].jumpTo = line ?: 0
            } else {
                notice("${result.path} is kept with the sketch but is not a tab in the editor.")
            }
            onDismiss()
        },
        onDismiss = onDismiss,
    )
}

/**
 * A search card over files. [search] runs on the main thread with the query and returns the work that reads the
 * files, which runs off it; [open] is called with a result and the 0-based line tapped, if any.
 */
@Composable
private fun FileSearchCard(
    title: String,
    intro: String,
    failure: String,
    showSketch: Boolean,
    search: (String) -> (() -> List<SketchSearchResult>),
    open: (SketchSearchResult, Int?) -> Unit,
    onDismiss: () -> Unit,
) {
    var query by rememberSaveable { mutableStateOf("") }
    var results by remember { mutableStateOf<List<SketchSearchResult>?>(null) }
    var searching by remember { mutableStateOf(false) }
    var failed by remember { mutableStateOf(false) }
    val focus = remember { FocusRequester() }
    val focusManager = LocalFocusManager.current
    LaunchedEffect(Unit) { focus.requestFocus() }
    LaunchedEffect(query) {
        if (searchTerms(query).isEmpty()) {
            results = null
            searching = false
            return@LaunchedEffect
        }
        delay(250)
        searching = true
        val work = search(query)
        val found = withContext(Dispatchers.IO) { runCatching { work() } }
        failed = found.isFailure
        results = found.getOrNull()
        searching = false
    }
    val terms = remember(query) { searchTerms(query) }

    GlassDialog(
        title = title,
        onDismiss = onDismiss,
        expanded = true,
        actions = { GlassButton("Close", onDismiss) },
        status = {
            if (searching) GlassSpinner(description = "Searching")
            else results?.let { found ->
                val lines = found.sumOf { it.lineCount }
                Text(
                    when {
                        found.isEmpty() -> "No matches"
                        lines == 0 -> "${found.size} ${plural(found.size, "file")} by name"
                        else -> "$lines ${plural(lines, "line")} in ${found.size} ${plural(found.size, "file")}"
                    },
                    style = MaterialTheme.typography.labelMedium,
                    color = Mist,
                )
            }
        },
    ) {
        Column(Modifier.fillMaxSize(), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            OutlinedTextField(
                value = query,
                onValueChange = { query = it },
                placeholder = { Text("Words, names, functions…") },
                leadingIcon = { Icon(painterResource(R.drawable.ic_glass_search), contentDescription = null) },
                singleLine = true,
                shape = RoundedCornerShape(14.dp),
                colors = glassFieldColors(),
                keyboardOptions = KeyboardOptions(imeAction = ImeAction.Search),
                keyboardActions = KeyboardActions(onSearch = { focusManager.clearFocus() }),
                modifier = Modifier.fillMaxWidth().focusRequester(focus),
            )
            when {
                failed -> GlassNotice(failure, failed = true)
                results == null -> Text(intro, style = MaterialTheme.typography.bodyMedium, color = Mist)
                results?.isEmpty() == true && !searching -> Text(
                    "Nothing matched \"${query.trim()}\".",
                    style = MaterialTheme.typography.bodyMedium,
                    color = Mist,
                )
            }
            LazyColumn(
                Modifier.weight(1f).fillMaxWidth().clip(RoundedCornerShape(16.dp)),
                verticalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                items(results.orEmpty(), key = { "${it.sketch.stem}/${it.path}" }) { result ->
                    SearchResultCard(result, terms, showSketch, open)
                }
            }
        }
    }
}

@Composable
private fun SearchResultCard(
    result: SketchSearchResult,
    terms: List<String>,
    showSketch: Boolean,
    open: (SketchSearchResult, Int?) -> Unit,
) {
    var showAll by rememberSaveable(result.sketch.stem, result.path) { mutableStateOf(false) }
    val shown = if (showAll) result.lines else result.lines.take(PREVIEW_LINES)
    Column(Modifier.fillMaxWidth().glassSheet(RoundedCornerShape(16.dp))) {
        Column(
            Modifier.fillMaxWidth().clickable(role = Role.Button) { open(result, result.lines.firstOrNull()?.line) }
                .padding(horizontal = 12.dp, vertical = 10.dp),
        ) {
            Text(
                highlighted(result.path, terms),
                style = MaterialTheme.typography.titleSmall,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
            )
            Text(
                buildAnnotatedString {
                    val parts = mutableListOf<String>()
                    if (showSketch) append(highlighted(result.sketch.fileName, terms))
                    parts += when {
                        result.lineCount > 0 -> "${result.lineCount} ${plural(result.lineCount, "match", "matches")}"
                        else -> "name matches"
                    }
                    if (!result.tab) parts += if (showSketch) "opens the sketch" else "not a tab"
                    append((if (showSketch) " · " else "") + parts.joinToString(" · "))
                },
                style = MaterialTheme.typography.labelMedium,
                color = Mist,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
            )
        }
        shown.forEach { line ->
            Row(
                Modifier.fillMaxWidth().clickable(role = Role.Button) { open(result, line.line) }
                    .padding(horizontal = 12.dp, vertical = 5.dp),
                horizontalArrangement = Arrangement.spacedBy(10.dp),
                verticalAlignment = Alignment.Top,
            ) {
                Text(
                    "${line.line + 1}",
                    style = MaterialTheme.typography.labelSmall.copy(fontFamily = FontFamily.Monospace),
                    color = Mist,
                    modifier = Modifier.widthIn(min = 28.dp).padding(top = 2.dp),
                )
                Text(
                    snippet(line),
                    style = MaterialTheme.typography.bodySmall.copy(fontFamily = FontFamily.Monospace),
                    maxLines = 2,
                    overflow = TextOverflow.Ellipsis,
                    modifier = Modifier.weight(1f),
                )
            }
        }
        val hidden = result.lines.size - shown.size
        if (hidden > 0 || (showAll && result.lines.size > PREVIEW_LINES)) {
            TextButton(onClick = { showAll = !showAll }, modifier = Modifier.padding(start = 4.dp)) {
                Text(if (showAll) "Show fewer" else "Show $hidden more")
            }
        } else if (shown.isNotEmpty()) {
            Box(Modifier.size(4.dp))
        }
        if (showAll && result.lineCount > result.lines.size) {
            Text(
                "Showing the first ${result.lines.size} of ${result.lineCount} matching lines.",
                style = MaterialTheme.typography.labelSmall,
                color = Mist,
                modifier = Modifier.padding(start = 12.dp, end = 12.dp, bottom = 10.dp),
            )
        }
    }
}

private val matchStyle = SpanStyle(color = FlasherMint, fontWeight = FontWeight.Bold, background = FlasherMint.copy(alpha = 0.14f))

/** [text] with every term marked, case ignored. */
private fun highlighted(text: String, terms: List<String>): AnnotatedString =
    marked(text, matchAll(text, terms).orEmpty().ifEmpty { termRanges(text, terms) })

/** A line trimmed to a window around its first match, with the matches marked. */
private fun snippet(line: SearchLine): AnnotatedString {
    val text = line.text
    val trimmed = text.trimStart()
    val indent = text.length - trimmed.length
    val first = line.matches.firstOrNull()?.first ?: 0
    val start = maxOf(indent, minOf(first - 30, text.length - SNIPPET_CHARS)).coerceAtLeast(indent)
    val end = minOf(text.length, start + SNIPPET_CHARS)
    val window = text.substring(start, end)
    val shifted = line.matches.mapNotNull { range ->
        val from = maxOf(range.first, start) - start
        val to = minOf(range.last, end - 1) - start
        if (from <= to) from..to else null
    }
    return buildAnnotatedString {
        if (start > indent) append("…")
        append(marked(window, shifted))
        if (end < text.length) append("…")
    }
}

/** Terms marked one by one, for a name that holds only some of them. */
private fun termRanges(text: String, terms: List<String>): List<IntRange> =
    terms.flatMap { term -> matchAll(text, listOf(term)).orEmpty() }.sortedBy { it.first }

private fun marked(text: String, ranges: List<IntRange>) = buildAnnotatedString {
    append(text)
    ranges.forEach { addStyle(matchStyle, it.first, it.last + 1) }
}

private fun plural(count: Int, one: String, many: String = "${one}s") = if (count == 1) one else many
