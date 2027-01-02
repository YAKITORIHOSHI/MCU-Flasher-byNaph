package com.platformio.mcuflasher.sketches

import androidx.compose.foundation.basicMarquee
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.platformio.mcuflasher.R
import com.platformio.mcuflasher.ui.GlassButton
import com.platformio.mcuflasher.ui.GlassDialog
import com.platformio.mcuflasher.ui.GlassSpinner
import com.platformio.mcuflasher.ui.glassFieldColors
import com.platformio.mcuflasher.ui.smokedGlass
import com.platformio.mcuflasher.ui.theme.Mist

/** The open sketch's files (add, rename, delete) and its Cloud copy (push, pull) in one card. */
@Composable
internal fun SketchFilesDialog(
    model: SketchViewModel,
    session: SketchSession,
    document: SketchDocument,
    /** A compile, upload or library change is running, so the files stay as they are. */
    locked: Boolean,
    onDismiss: () -> Unit,
) {
    var adding by rememberSaveable { mutableStateOf(false) }
    var renaming by rememberSaveable { mutableStateOf<String?>(null) }
    var deleting by rememberSaveable { mutableStateOf<String?>(null) }
    var confirmPull by rememberSaveable { mutableStateOf(false) }
    var sharing by rememberSaveable { mutableStateOf(false) }
    var cloudName by rememberSaveable(document.name) { mutableStateOf(document.name.stem) }
    val enabled = !session.busy && !locked
    val link = document.cloudLink
    val edited = document.dirty || link?.edited == true

    GlassDialog(
        title = "Files & Cloud",
        onDismiss = onDismiss,
        dismissible = !session.busy,
        status = {
            if (session.busy) GlassSpinner()
            session.filesStatus?.let {
                Text(
                    it.message,
                    color = if (it.failed) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurfaceVariant,
                    style = MaterialTheme.typography.bodySmall,
                    maxLines = 3,
                    overflow = TextOverflow.Ellipsis,
                    modifier = Modifier.semantics { liveRegion = LiveRegionMode.Polite },
                )
            }
        },
        actions = { GlassButton("Close", onDismiss, enabled = !session.busy, compact = true) },
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text("Files", Modifier.weight(1f).semantics { heading() }, style = MaterialTheme.typography.titleSmall)
            GlassButton(
                "Add file", { adding = true }, enabled = enabled && document.files.size < MAX_SKETCH_FILES,
                icon = R.drawable.ic_sketch_add, compact = true,
            )
        }
        Column(Modifier.fillMaxWidth().smokedGlass(RoundedCornerShape(14.dp))) {
            document.files.forEachIndexed { index, file ->
                if (index > 0) HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
                FileRow(
                    file, primary = index == 0, duplicate = document.duplicateMain && file.name in document.mains, enabled,
                    { renaming = file.name }, { deleting = file.name },
                )
            }
        }
        if (locked) {
            Text("Files can change once the compile or upload finishes.", style = MaterialTheme.typography.bodySmall, color = Mist)
        }

        Text("Cloud", Modifier.semantics { heading() }, style = MaterialTheme.typography.titleSmall)
        Column(
            Modifier.fillMaxWidth().smokedGlass(RoundedCornerShape(14.dp)).padding(12.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            Text(
                when {
                    !document.cloudLinkRead -> "Reading this sketch's Cloud link…"
                    link == null -> "Not in Cloud yet. Push saves this sketch and uploads it to your account."
                    edited -> "Linked to Cloud revision ${link.revision}, changed on this device since. Push uploads the changes."
                    else -> "Linked to Cloud revision ${link.revision}. Pull brings in changes pushed from another device."
                },
                style = MaterialTheme.typography.bodyMedium,
            )
            if (document.cloudLinkRead && link == null) {
                OutlinedTextField(
                    value = cloudName, onValueChange = { cloudName = it }, modifier = Modifier.fillMaxWidth(),
                    label = { Text("Cloud sketch name") }, singleLine = true, enabled = enabled,
                    colors = glassFieldColors(),
                )
            }
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp, Alignment.End)) {
                if (link != null) {
                    GlassButton("Share", { sharing = true }, enabled = enabled, compact = true)
                    GlassButton(
                        "Pull", { if (edited) confirmPull = true else model.pullFromCloud(document) },
                        enabled = enabled, compact = true,
                    )
                }
                GlassButton(
                    "Push", { model.pushToCloud(document, cloudName) },
                    enabled = enabled && document.cloudLinkRead && (link != null || cloudName.isNotBlank()),
                    primary = true, icon = R.drawable.ic_glass_upload, compact = true,
                )
            }
        }
    }

    if (sharing && link != null) {
        ShareSketchDialog(model, session, link.id, document.name.stem, edited) { sharing = false }
    }
    if (adding) {
        AddSketchFileDialog(document, { model.addFiles(document, it) }) { adding = false }
    }
    renaming?.let { from ->
        val file = document.files.firstOrNull { it.name == from }
        val primary = from == document.mainName
        val extension = from.substringAfterLast('.')
        if (file == null) {
            renaming = null
            return@let
        }
        FileNameDialog(
            title = if (primary) "Rename sketch" else "Rename $from",
            label = if (primary) "Sketch name" else "File name",
            confirm = "Rename",
            initial = if (primary) document.name.stem else from.substringAfterLast('/'),
            hint = when {
                primary && document.pythonSketch -> "The sketch's folder takes the new name; main.py keeps its own. The sketch is saved first."
                primary -> "The main .$extension names the sketch, so its folder takes the new name too. The sketch is saved first."
                document.pythonSketch -> "Keep its extension, or change it to .py, .md or .txt."
                else -> "Keep its extension, or change it to another C, C++ or note type."
            },
            check = { input ->
                val name = if (primary) SketchName.parse(input).let { if (document.pythonSketch) from else "${it.stem}.$extension" }
                else sketchFileName(input, extension, document.pythonSketch).let { if ('/' in it) it else from.substringBeforeLast('/', "").let { folder -> if (folder.isEmpty()) it else "$folder/$it" } }
                require(document.files.none { it !== file && it.name.equals(name, ignoreCase = true) }) { "$name already exists." }
            },
            onConfirm = { model.renameFile(document, file, it) },
            onDismiss = { renaming = null },
        )
    }
    deleting?.let { name ->
        val file = document.files.firstOrNull { it.name == name }
        if (file == null) {
            deleting = null
            return@let
        }
        GlassDialog(
            title = "Delete $name?",
            onDismiss = { deleting = null },
            actions = {
                TextButton(onClick = { deleting = null }) { Text("Cancel") }
                GlassButton("Delete", {
                    deleting = null
                    model.deleteFile(document, file)
                }, enabled = enabled, primary = true, compact = true)
            },
        ) {
            Text(
                if (file.dirty) "This deletes $name from the sketch on this device, with its unsaved changes."
                else "This deletes $name from the sketch on this device. The Cloud keeps it until the next push.",
            )
        }
    }
    if (confirmPull) {
        GlassDialog(
            title = "Pull from Cloud?",
            onDismiss = { confirmPull = false },
            actions = {
                TextButton(onClick = { confirmPull = false }) { Text("Cancel") }
                GlassButton("Pull", {
                    confirmPull = false
                    model.pullFromCloud(document)
                }, enabled = enabled, primary = true, compact = true)
            },
        ) {
            Text(
                "Pull replaces this sketch's files with its newest Cloud revision. " +
                    "Changes made on this device since the last push or pull are lost.",
            )
        }
    }
}

@Composable
private fun FileRow(
    file: SketchFileDocument, primary: Boolean, duplicate: Boolean, enabled: Boolean, rename: () -> Unit, delete: () -> Unit,
) {
    Row(
        Modifier.fillMaxWidth().heightIn(min = 44.dp).padding(start = 12.dp, end = 2.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Column(Modifier.weight(1f).padding(vertical = 5.dp)) {
            Text(
                file.name, Modifier.basicMarquee(), style = MaterialTheme.typography.bodyMedium,
                fontFamily = FontFamily.Monospace, maxLines = 1,
                fontWeight = if (duplicate) FontWeight.Bold else null,
                color = if (duplicate) MaterialTheme.colorScheme.error else Color.Unspecified,
            )
            val notes = listOfNotNull(
                "Duplicate main: delete this one or the other".takeIf { duplicate },
                "Main sketch file".takeIf { primary && !duplicate }, "Unsaved changes".takeIf { file.dirty },
            )
            if (notes.isNotEmpty()) Text(notes.joinToString(" · "), style = MaterialTheme.typography.labelSmall, color = Mist)
        }
        IconButton(onClick = rename, enabled = enabled) {
            Icon(painterResource(R.drawable.ic_sketch_rename), "Rename ${file.name}", Modifier.size(20.dp))
        }
        // The main file names the sketch, so it stays, unless a duplicate main makes the user choose one.
        if (!primary || duplicate) {
            IconButton(onClick = delete, enabled = enabled) {
                Icon(
                    painterResource(R.drawable.ic_sketch_delete), "Delete ${file.name}", Modifier.size(20.dp),
                    tint = if (enabled) MaterialTheme.colorScheme.error else Mist,
                )
            }
        }
    }
}

/** A small card on the Files & Cloud card that asks for one file name, checking it as it is typed. */
@Composable
private fun FileNameDialog(
    title: String,
    label: String,
    confirm: String,
    initial: String,
    hint: String,
    check: (String) -> Unit,
    onConfirm: (String) -> Unit,
    onDismiss: () -> Unit,
) {
    var input by rememberSaveable { mutableStateOf(initial) }
    val problem = if (input.isBlank()) null else runCatching { check(input) }.exceptionOrNull()?.message
    GlassDialog(
        title = title,
        onDismiss = onDismiss,
        actions = {
            TextButton(onClick = onDismiss) { Text("Cancel") }
            GlassButton(confirm, {
                onDismiss()
                onConfirm(input)
            }, enabled = input.isNotBlank() && problem == null && input.trim() != initial, primary = true, compact = true)
        },
    ) {
        OutlinedTextField(
            value = input, onValueChange = { input = it }, modifier = Modifier.fillMaxWidth(),
            label = { Text(label) }, singleLine = true, isError = problem != null,
            supportingText = { Text(problem ?: hint) }, colors = glassFieldColors(),
        )
    }
}
