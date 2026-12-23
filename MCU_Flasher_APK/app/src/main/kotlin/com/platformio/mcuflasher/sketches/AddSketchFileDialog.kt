package com.platformio.mcuflasher.sketches

import android.content.Context
import android.net.Uri
import android.provider.OpenableColumns
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Checkbox
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.unit.dp
import com.platformio.mcuflasher.R
import com.platformio.mcuflasher.ui.GlassButton
import com.platformio.mcuflasher.ui.GlassDialog
import com.platformio.mcuflasher.ui.GlassNotice
import com.platformio.mcuflasher.ui.glassFieldColors
import com.platformio.mcuflasher.ui.glassSheet
import com.platformio.mcuflasher.ui.liquidGlass
import com.platformio.mcuflasher.ui.theme.Frost
import com.platformio.mcuflasher.ui.theme.Mist
import java.io.IOException
import java.nio.ByteBuffer
import java.nio.charset.CharacterCodingException
import java.nio.charset.CodingErrorAction
import java.util.Locale
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.ByteArrayOutputStream
import java.io.InputStream

/** What Add file makes: each choice sets the extensions a name without one gets, and a starter text. */
private enum class NewFileKind(val label: String, val extensions: List<String>, val note: String) {
    PYTHON(".py module", listOf("py"), "Python code that main.py imports by the file's name."),
    TAB(".ino tab", listOf("ino"), "Another Arduino tab. It is joined to the main sketch when it compiles."),
    HEADER(".h header", listOf("h"), "Declarations, constants and pin maps that other files include."),
    SOURCE(".cpp source", listOf("cpp"), "C++ code compiled on its own, such as a class's functions."),
    PAIR(".h + .cpp", listOf("h", "cpp"), "A header and its matching source, ready for a class or module."),
    C(".c source", listOf("c"), "Plain C code."),
    HPP(".hpp header", listOf("hpp"), "A C++-only header."),
    ASM(".S assembly", listOf("S"), "AVR assembly, such as a PLC sketch's helpers. It is kept in src/S."),
    MARKDOWN(".md note", listOf("md"), "Markdown notes kept beside the main file, such as a README. It is never compiled."),
    NOTE(".txt note", listOf("txt"), "Notes kept with the sketch. It is never compiled.");

    companion object {
        fun of(python: Boolean) = if (python) listOf(PYTHON, MARKDOWN, NOTE) else entries - PYTHON
    }
}

private fun typesText(python: Boolean) = if (python) ".py, .md or .txt" else ".ino, .h, .hpp, .cpp, .c, .S, .md or .txt"

/** A starter text for a new file: a header guard, or an include of the file's own header. */
private fun starterText(name: String, headers: Set<String>): String {
    val stem = name.substringBeforeLast('.')
    return when (name.substringAfterLast('.').lowercase(Locale.ROOT)) {
        "h", "hpp" -> "#pragma once\n\n#include <Arduino.h>\n\n"
        "cpp" -> {
            val own = headers.firstOrNull { it.substringBeforeLast('.').equals(stem, ignoreCase = true) }
            if (own != null) "#include \"$own\"\n\n" else "#include <Arduino.h>\n\n"
        }
        "c" -> "#include <stdint.h>\n\n"
        "s" -> "#include <avr/io.h>\n\n"
        "md" -> "# $stem\n\n"
        else -> ""
    }
}

private fun isHeader(name: String) = name.substringAfterLast('.').lowercase(Locale.ROOT) in setOf("h", "hpp")

/**
 * Adds files to the open sketch: a type picker for .ino, .h, .cpp, .c, .hpp, .S, .md and .txt files (or a header with
 * its source), or for a MicroPython sketch's .py modules and notes; optional starter text; and an import of text files
 * already on the phone.
 */
@Composable
internal fun AddSketchFileDialog(
    document: SketchDocument,
    add: (List<Pair<String, String>>) -> Unit,
    onDismiss: () -> Unit,
) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    val python = document.pythonSketch
    var kind by rememberSaveable { mutableStateOf(NewFileKind.of(python).first()) }
    var input by rememberSaveable { mutableStateOf("") }
    var starter by rememberSaveable { mutableStateOf(true) }
    var importing by rememberSaveable { mutableStateOf(false) }
    var importProblem by rememberSaveable { mutableStateOf<String?>(null) }
    val existing = document.files.map { it.name }
    // A typed extension wins over the picked type, as the hint says.
    val names = input.trim().let { typed ->
        when {
            typed.isEmpty() -> emptyList()
            '.' in typed -> listOf(typed)
            else -> kind.extensions.map { "$typed.$it" }
        }
    }
    val problem = if (names.isEmpty()) null else runCatching {
        require(existing.size + names.size <= MAX_SKETCH_FILES) { "A sketch holds up to $MAX_SKETCH_FILES files." }
        names.map { sketchFileName(it, python = python) }.forEach { name ->
            require(existing.none { it.equals(name, ignoreCase = true) }) { "$name already exists." }
        }
    }.exceptionOrNull()?.message
    val headers = (existing + names).filter(::isHeader).toSet()
    val create = {
        add(names.map { it to if (starter) starterText(it, headers) else "" })
        onDismiss()
    }
    val picker = rememberLauncherForActivityResult(ActivityResultContracts.OpenMultipleDocuments()) { uris ->
        if (uris.isEmpty()) return@rememberLauncherForActivityResult
        importing = true
        importProblem = null
        scope.launch {
            val (files, problems) = withContext(Dispatchers.IO) { readImports(context, uris, existing, python) }
            importing = false
            if (files.isNotEmpty()) add(files)
            if (problems.isEmpty()) onDismiss() else importProblem = problems.joinToString("\n")
        }
    }

    GlassDialog(
        title = "Add file",
        onDismiss = onDismiss,
        actions = {
            TextButton(onClick = onDismiss) { Text("Cancel") }
            GlassButton(
                if (names.size > 1) "Add ${names.size} files" else "Add",
                create,
                enabled = names.isNotEmpty() && problem == null && !importing,
                primary = true,
                compact = true,
            )
        },
    ) {
        Text("Type", color = Mist, style = MaterialTheme.typography.labelMedium)
        FlowRow(
            Modifier.fillMaxWidth().selectableGroup(),
            horizontalArrangement = Arrangement.spacedBy(6.dp),
            verticalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            NewFileKind.of(python).forEach { option ->
                KindChip(option.label, option == kind) { kind = option }
            }
        }
        Text(kind.note, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        OutlinedTextField(
            value = input, onValueChange = { input = it }, modifier = Modifier.fillMaxWidth(),
            label = { Text("File name") }, singleLine = true, isError = problem != null,
            supportingText = {
                Text(
                    problem ?: if (names.isEmpty()) "Type a name; ${kind.extensions.joinToString(" and ") { ".$it" }} is added for you."
                    else "Creates ${names.joinToString(" and ")}",
                )
            },
            textStyle = MaterialTheme.typography.bodyLarge.copy(fontFamily = FontFamily.Monospace),
            colors = glassFieldColors(),
        )
        Row(
            Modifier.fillMaxWidth().heightIn(min = 44.dp)
                .toggleable(value = starter, role = Role.Checkbox, onValueChange = { starter = it }),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Checkbox(checked = starter, onCheckedChange = null)
            Text(
                if (python) "Start Markdown notes with a title"
                else "Start with a template (#pragma once for headers, an #include for sources, a title for notes)",
                Modifier.padding(start = 8.dp),
                style = MaterialTheme.typography.bodyMedium,
            )
        }
        Column(
            Modifier.fillMaxWidth().glassSheet(RoundedCornerShape(14.dp)).padding(12.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            Text(
                "Already have the file? Import ${typesText(python)} files from this phone. " +
                    "Each is copied into the sketch with its own name.",
                style = MaterialTheme.typography.bodySmall,
            )
            GlassButton(
                if (importing) "Importing…" else "Import from phone",
                { picker.launch(arrayOf("*/*")) },
                enabled = !importing,
                icon = R.drawable.ic_sketch_open,
                compact = true,
            )
        }
        importProblem?.let { GlassNotice(it, failed = true) }
    }
}

/** One choice of a few: the chosen one is liquid glass, as the tabs are. */
@Composable
internal fun KindChip(label: String, selected: Boolean, enabled: Boolean = true, select: () -> Unit) {
    val shape = RoundedCornerShape(12.dp)
    Box(
        Modifier.heightIn(min = 40.dp)
            .then(if (selected) Modifier.liquidGlass(shape) else Modifier.glassSheet(shape))
            .selectable(selected = selected, enabled = enabled, role = Role.RadioButton, onClick = select)
            .padding(horizontal = 12.dp, vertical = 8.dp),
        contentAlignment = Alignment.Center,
    ) {
        Text(
            label,
            color = (if (selected) Frost else Mist).copy(alpha = if (enabled) 1f else 0.45f),
            style = MaterialTheme.typography.labelLarge,
            fontFamily = FontFamily.Monospace,
        )
    }
}

/** Reads picked files as UTF-8 text; each file that cannot join the sketch is named with the reason. */
private fun readImports(
    context: Context, uris: List<Uri>, existing: List<String>, python: Boolean,
): Pair<List<Pair<String, String>>, List<String>> {
    val files = mutableListOf<Pair<String, String>>()
    val problems = mutableListOf<String>()
    val taken = existing.toMutableList()
    var total = 0L
    for (uri in uris.take(MAX_SKETCH_FILES)) {
        val name = displayName(context, uri) ?: "A file"
        try {
            val checked = sketchFileName(name, python = python)
            require(name.contains('.')) { "$name has no file type. Use ${typesText(python)}." }
            require(taken.none { it.equals(checked, ignoreCase = true) }) { "$checked already exists in this sketch." }
            require(taken.size < MAX_SKETCH_FILES) { "A sketch holds up to $MAX_SKETCH_FILES files." }
            val bytes = context.contentResolver.openInputStream(uri)?.use { it.readAtMost(MAX_SKETCH_FILE_BYTES + 1) }
                ?: throw IOException("Could not open $name.")
            require(bytes.size <= MAX_SKETCH_FILE_BYTES) { "$name is larger than 1 MiB." }
            total += bytes.size
            require(total <= MAX_SKETCH_BYTES) { "$name would make the sketch larger than 4 MiB." }
            val text = try {
                Charsets.UTF_8.newDecoder().onMalformedInput(CodingErrorAction.REPORT)
                    .onUnmappableCharacter(CodingErrorAction.REPORT).decode(ByteBuffer.wrap(bytes)).toString()
            } catch (_: CharacterCodingException) {
                throw IllegalArgumentException("$name is not a UTF-8 text file.")
            }
            require('\u0000' !in text) { "$name is not a text file." }
            files.add(checked to text.removePrefix("\uFEFF"))
            taken.add(checked)
        } catch (failure: IllegalArgumentException) {
            problems.add(failure.message ?: "$name cannot be imported.")
        } catch (failure: IOException) {
            problems.add(failure.message ?: "Could not read $name.")
        } catch (_: SecurityException) {
            problems.add("This phone did not allow reading $name.")
        }
    }
    return files to problems
}

private fun displayName(context: Context, uri: Uri): String? = try {
    context.contentResolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use { cursor ->
        if (cursor.moveToFirst()) cursor.getString(0)?.trim()?.takeIf(String::isNotEmpty) else null
    }
} catch (_: Exception) {
    null
} ?: uri.lastPathSegment?.substringAfterLast('/')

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
