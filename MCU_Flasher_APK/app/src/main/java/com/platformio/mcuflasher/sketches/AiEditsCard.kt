package com.platformio.mcuflasher.sketches

import android.text.format.DateUtils
import androidx.compose.animation.animateContentSize
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.IntrinsicSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.width
import androidx.compose.ui.graphics.Color
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.rotate
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.platformio.mcuflasher.R
import com.platformio.mcuflasher.assistant.AiEdit
import com.platformio.mcuflasher.assistant.AiFileChange
import com.platformio.mcuflasher.assistant.AiRevert
import com.platformio.mcuflasher.assistant.DiffRow
import com.platformio.mcuflasher.assistant.RevertMode
import com.platformio.mcuflasher.assistant.RevertPlan
import com.platformio.mcuflasher.ui.GlassButton
import com.platformio.mcuflasher.ui.GlassDialog
import com.platformio.mcuflasher.ui.GlassSpinner
import com.platformio.mcuflasher.ui.smokedGlass
import com.platformio.mcuflasher.ui.theme.FlasherMint
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

/**
 * The open sketch's AI edits, newest first, as the desktop's AI Changes panel lists them: what was asked, which
 * files changed and how, and a way to take one edit back or go back to before it. They are kept on this phone for
 * this sketch only.
 */
@Composable
internal fun ColumnScope.AiEditList(model: SketchViewModel, document: SketchDocument) {
    var open by rememberSaveable { mutableStateOf<String?>(null) }
    var revertId by rememberSaveable { mutableStateOf<String?>(null) }
    var revertMode by rememberSaveable { mutableStateOf(RevertMode.ONLY_THIS) }
    var clearing by rememberSaveable { mutableStateOf(false) }
    LaunchedEffect(document.name) { model.loadAiEdits(document) }
    val edits = model.aiEdits
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Text(
            when (edits.size) {
                0 -> "No AI edits to ${document.name.stem} yet. Each change the assistant makes to this sketch is kept here, on this phone."
                1 -> "1 AI edit to ${document.name.stem}, kept on this phone. Tap it to see the change or take it back."
                else -> "${edits.size} AI edits to ${document.name.stem}, kept on this phone. Tap one to see the change or take it back."
            },
            Modifier.weight(1f),
            style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
        if (edits.isNotEmpty()) {
            TextButton(onClick = { clearing = true }, enabled = !model.assistantBusy) {
                Text("Clear", color = MaterialTheme.colorScheme.error)
            }
        }
    }
    LazyColumn(
        Modifier.weight(1f).fillMaxWidth().smokedGlass(),
        contentPadding = PaddingValues(6.dp),
        verticalArrangement = Arrangement.spacedBy(4.dp),
    ) {
        items(edits, key = { it.id }) { edit ->
            AiEditRow(
                edit,
                expanded = open == edit.id,
                busy = model.assistantBusy,
                toggle = { open = if (open == edit.id) null else edit.id },
                revert = { mode -> revertMode = mode; revertId = edit.id },
            )
        }
    }
    revertId?.let { id -> RevertCard(model, document, id, revertMode) { revertId = null } }
    if (clearing) {
        GlassDialog(
            title = "Clear the AI edits?",
            onDismiss = { clearing = false },
            actions = {
                GlassButton("Cancel", { clearing = false }, compact = true)
                GlassButton("Clear", { model.clearAiEdits(document); clearing = false }, primary = true, compact = true)
            },
        ) {
            Text(
                "The record of ${edits.size} AI edits to ${document.name.stem} is deleted from this phone. The sketch's " +
                    "files stay as they are, but these edits can no longer be taken back from here.",
            )
        }
    }
}

@Composable
private fun AiEditRow(edit: AiEdit, expanded: Boolean, busy: Boolean, toggle: () -> Unit, revert: (RevertMode) -> Unit) {
    Column(
        Modifier.fillMaxWidth()
            .then(if (expanded) Modifier.background(FlasherMint.copy(alpha = 0.08f), RoundedCornerShape(10.dp)) else Modifier)
            .animateContentSize(),
    ) {
        Row(
            Modifier.fillMaxWidth().heightIn(min = 56.dp)
                .clickable(role = Role.Button, onClickLabel = if (expanded) "Hide the edit" else "Show the edit", onClick = toggle)
                .padding(horizontal = 10.dp, vertical = 6.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Column(Modifier.weight(1f)) {
                Text(
                    edit.request.lineSequence().firstOrNull { it.isNotBlank() } ?: "An edit from the assistant",
                    maxLines = 2, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.titleSmall,
                )
                Text(
                    buildString {
                        append(DateUtils.getRelativeTimeSpanString(edit.time))
                        append(" · ")
                        append(edit.changes.joinToString { if (it.before == null) "${it.file} (new)" else it.file })
                        if (edit.reverted != null) append(" · Reverted")
                    },
                    maxLines = 2, overflow = TextOverflow.Ellipsis,
                    style = MaterialTheme.typography.bodySmall,
                    color = if (edit.reverted != null) MaterialTheme.colorScheme.onSurfaceVariant else FlasherMint,
                )
            }
            Icon(
                painterResource(R.drawable.ic_glass_chevron_down), contentDescription = null,
                tint = MaterialTheme.colorScheme.onSurfaceVariant,
                modifier = Modifier.size(16.dp).rotate(if (expanded) 180f else 0f),
            )
        }
        if (expanded) {
            Column(Modifier.padding(start = 10.dp, end = 10.dp, bottom = 10.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                for (change in edit.changes) ChangePreview(change)
                Text(
                    "Undo only this takes this edit's lines back out and keeps what changed after it. Go back to " +
                        "before it puts these files back as they were before this edit, later changes included.",
                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    GlassButton("Undo only this", { revert(RevertMode.ONLY_THIS) }, enabled = !busy, compact = true)
                    GlassButton("Go back to before it", { revert(RevertMode.GO_BACK) }, enabled = !busy, compact = true)
                }
            }
        }
    }
}

/** One file of an edit: its name, the lines removed and added, worked out off the main thread. */
@Composable
private fun ChangePreview(change: AiFileChange) {
    val rows by produceState<List<DiffRow>?>(null, change) {
        value = withContext(Dispatchers.Default) {
            if (change.before == null) AiRevert.lines(change.after).take(DIFF_ROWS).map { DiffRow('+', it.trimEnd('\n', '\r')) }
            else AiRevert.diff(change.before, change.after, DIFF_ROWS)
        }
    }
    Column(Modifier.fillMaxWidth().smokedGlass(RoundedCornerShape(10.dp)).padding(8.dp)) {
        Text(
            if (change.before == null) "${change.file}: new file" else change.file,
            color = FlasherMint, style = MaterialTheme.typography.labelMedium, fontFamily = FontFamily.Monospace,
            fontWeight = FontWeight.SemiBold,
        )
        val shown = rows
        if (shown == null) {
            GlassSpinner(Modifier.padding(4.dp), size = 18.dp, description = "Reading the change")
        } else {
            Column(
                Modifier.heightIn(max = 240.dp).verticalScroll(rememberScrollState()).horizontalScroll(rememberScrollState())
                    .width(IntrinsicSize.Max),
            ) {
                for (row in shown) {
                    val ink = diffInk[row.kind]
                    when {
                        ink != null -> Text(
                            "${if (row.kind == '~') '±' else row.kind} ${row.text}",
                            Modifier.fillMaxWidth().background(ink.first.copy(alpha = 0.22f)).padding(horizontal = 4.dp),
                            color = ink.second,
                            fontFamily = FontFamily.Monospace, style = MaterialTheme.typography.bodySmall, softWrap = false,
                        )
                        else -> Text(
                            row.text.ifEmpty { "⋯" },
                            color = MaterialTheme.colorScheme.onSurfaceVariant, style = MaterialTheme.typography.bodySmall,
                        )
                    }
                }
            }
        }
    }
}

/** Shows what a revert would do before anything is written, then writes it on Revert. */
@Composable
private fun RevertCard(model: SketchViewModel, document: SketchDocument, id: String, mode: RevertMode, close: () -> Unit) {
    val plan by produceState<RevertPlan?>(null, id, mode) { value = model.planAiRevert(document, id, mode) }
    val edit = remember(id, model.aiEdits) { model.aiEdits.firstOrNull { it.id == id } }
    val later = remember(id, model.aiEdits) { model.aiEdits.indexOfFirst { it.id == id } }
    val ready = plan
    GlassDialog(
        title = if (mode == RevertMode.ONLY_THIS) "Undo this AI edit?" else "Go back to before this edit?",
        onDismiss = close,
        actions = {
            GlassButton("Cancel", close, compact = true)
            GlassButton(
                "Revert",
                { ready?.let { model.applyAiRevert(document, it) }; close() },
                enabled = ready != null && ready.writes.isNotEmpty() && !model.assistantBusy,
                primary = true, compact = true,
            )
        },
    ) {
        Column(Modifier.heightIn(max = 360.dp).verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            edit?.request?.takeIf { it.isNotBlank() }?.let {
                Text("\"${it.lineSequence().first().take(160)}\"", style = MaterialTheme.typography.bodyMedium, fontWeight = FontWeight.SemiBold)
            }
            if (mode == RevertMode.GO_BACK && later > 0) {
                Text(
                    if (later == 1) "The 1 AI edit made after it is taken back too." else "The $later AI edits made after it are taken back too.",
                    style = MaterialTheme.typography.bodySmall,
                )
            }
            when {
                ready == null -> GlassSpinner(size = 22.dp, description = "Working out the revert")
                else -> {
                    for (file in ready.files) {
                        Text(
                            "${file.name} ${file.note}",
                            style = MaterialTheme.typography.bodySmall,
                            color = if (file.text != null) MaterialTheme.colorScheme.onSurface else MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                    Text(
                        if (ready.writes.isEmpty()) "Nothing needs changing."
                        else "The change goes into the editor as one step per tab: Undo in a tab brings the AI's text back, and Save keeps the revert.",
                        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
            }
        }
    }
}

private const val DIFF_ROWS = 200

/**
 * Light highlights on the dark glass, the desktop's AI review colors: removed lines red, changed lines blue, added
 * lines green. Each kind's tint (shown at 0.22) and its light text color.
 */
private val diffInk = mapOf(
    '-' to (Color(0xFFFF7B72) to Color(0xFFFFDCD7)),
    '~' to (Color(0xFF79C0FF) to Color(0xFFDBEEFF)),
    '+' to (Color(0xFF7EE787) to Color(0xFFD2F8D6)),
)
