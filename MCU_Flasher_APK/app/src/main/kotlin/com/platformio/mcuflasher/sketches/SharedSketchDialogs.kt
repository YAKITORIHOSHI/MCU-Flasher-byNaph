package com.platformio.mcuflasher.sketches

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.RowScope
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.Checkbox
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import com.platformio.mcuflasher.ui.GlassButton
import com.platformio.mcuflasher.ui.GlassDialog
import com.platformio.mcuflasher.ui.GlassSpinner
import com.platformio.mcuflasher.ui.glassFieldColors
import com.platformio.mcuflasher.ui.smokedGlass
import com.platformio.mcuflasher.ui.theme.Mist
import java.text.DateFormat
import java.util.Date
import kotlinx.coroutines.delay

/** Enter an ID from someone else: the sketch shows first, and opening it makes this phone's own copy. */
@Composable
internal fun SharedSketchDialog(model: SketchViewModel, session: SketchSession, dismiss: () -> Unit) {
    var input by rememberSaveable { mutableStateOf("") }
    val id = SharedSketch.idIn(input)
    val found = session.sharedFound?.takeIf { it.id == id }
    val status = session.sharedStatus?.takeIf { session.sharedAsked == id }
    val close = {
        model.clearShared()
        dismiss()
    }
    val open = { found?.let(model::openShared) ?: id?.let(model::lookUpShared) ?: Unit }
    LaunchedEffect(id, session.busy) {
        // A short rest in typing; a refused ID waits for a change or for a press on the button.
        if (id != null && found == null && status == null && !session.busy) {
            delay(350)
            model.lookUpShared(id)
        }
    }
    GlassDialog(
        title = "Shared Sketch",
        onDismiss = close,
        dismissible = !session.busy,
        status = { ShareStatus(session.busy, status) },
        actions = {
            TextButton(onClick = close, enabled = !session.busy) { Text("Cancel") }
            GlassButton(if (found == null) "Look it up" else "Open sketch", open, enabled = !session.busy && id != null, primary = true)
        },
    ) {
        Text("Enter the ID that you got. You get your own copy, and it opens in the editor.")
        OutlinedTextField(
            value = input,
            onValueChange = {
                input = it
                model.clearShared()
            },
            modifier = Modifier.fillMaxWidth(),
            label = { Text("ID of the shared sketch") },
            placeholder = { Text("mc-flshr-sktch-AbCd2345") },
            singleLine = true,
            enabled = !session.busy || found == null,
            shape = RoundedCornerShape(14.dp),
            colors = glassFieldColors(),
            keyboardOptions = KeyboardOptions(
                capitalization = KeyboardCapitalization.None, autoCorrectEnabled = false,
                keyboardType = KeyboardType.Ascii, imeAction = ImeAction.Done,
            ),
            keyboardActions = KeyboardActions(onDone = { if (!session.busy) open() }),
        )
        if (found != null) Text(found.offer, Modifier.semantics { liveRegion = LiveRegionMode.Polite })
    }
}

/** Make IDs for the Cloud sketch [sketchId], and see, copy or stop the ones it has. */
@Composable
internal fun ShareSketchDialog(
    model: SketchViewModel, session: SketchSession, sketchId: String, name: String, edited: Boolean, dismiss: () -> Unit,
) {
    val context = LocalContext.current
    var count by rememberSaveable { mutableStateOf("1") }
    var permanent by rememberSaveable { mutableStateOf(false) }
    var stopping by rememberSaveable { mutableStateOf<String?>(null) }
    val limit = if (permanent) PERMANENT_SHARE else count.toIntOrNull()?.takeIf { it in 1..MAX_SHARE_USES }
    LaunchedEffect(sketchId) {
        session.shares = null
        model.loadShares(sketchId)
    }
    GlassDialog(
        title = "Share $name",
        onDismiss = dismiss,
        dismissible = !session.busy,
        status = { ShareStatus(session.busy, session.sharesStatus) },
        actions = {
            TextButton(onClick = dismiss, enabled = !session.busy) { Text("Close") }
            GlassButton("Generate ID", {
                limit?.let { uses -> model.share(sketchId, uses) { copyText(context, "Shared sketch ID", it) } }
            }, enabled = !session.busy && limit != null, primary = true)
        },
    ) {
        Text(
            "Make an ID and send it to someone. They enter it under Shared Sketch and get their own copy of this sketch, as " +
                "your Cloud holds it now." + if (edited) " Push first if it should have your latest changes." else "",
        )
        OutlinedTextField(
            value = count,
            onValueChange = { text -> count = text.filter(Char::isDigit).take(6) },
            modifier = Modifier.fillMaxWidth(),
            label = { Text("How many times the ID works") },
            singleLine = true,
            enabled = !session.busy && !permanent,
            isError = limit == null,
            supportingText = if (limit == null) ({ Text("Enter a number from 1 to $MAX_SHARE_USES.") }) else null,
            shape = RoundedCornerShape(14.dp),
            colors = glassFieldColors(),
            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number, imeAction = ImeAction.Done),
        )
        Row(
            Modifier.fillMaxWidth().heightIn(min = 44.dp).toggleable(
                value = permanent, enabled = !session.busy, role = Role.Checkbox, onValueChange = { permanent = it },
            ),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Checkbox(checked = permanent, onCheckedChange = null, enabled = !session.busy)
            Text("Permanent: works until you stop sharing it", Modifier.padding(start = 8.dp))
        }
        Text(
            "Your Secret Keys stay with you. Anything typed in the sketch itself goes along.",
            style = MaterialTheme.typography.bodySmall, color = Mist,
        )
        val shares = session.shares.orEmpty()
        if (shares.isNotEmpty()) {
            Text("IDs of this sketch", Modifier.semantics { heading() }, style = MaterialTheme.typography.titleSmall)
            Column(Modifier.fillMaxWidth().smokedGlass(RoundedCornerShape(14.dp))) {
                shares.forEachIndexed { index, share ->
                    if (index > 0) HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
                    Column(Modifier.fillMaxWidth().padding(12.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                        Text(share.id, style = MaterialTheme.typography.bodyMedium, fontFamily = FontFamily.Monospace)
                        val made = DateFormat.getDateInstance(DateFormat.MEDIUM).format(Date(share.createdAt))
                        Text("${share.uses} · made $made", style = MaterialTheme.typography.bodySmall, color = Mist)
                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp, Alignment.End)) {
                            GlassButton("Stop sharing", { stopping = share.id }, enabled = !session.busy, compact = true)
                            CopyButton(share.id, "Shared sketch ID")
                        }
                    }
                }
            }
        }
    }
    stopping?.let { id ->
        GlassDialog(
            title = "Stop sharing?",
            onDismiss = { stopping = null },
            actions = {
                TextButton(onClick = { stopping = null }) { Text("Keep") }
                GlassButton("Stop sharing", {
                    stopping = null
                    model.stopSharing(sketchId, id)
                }, enabled = !session.busy, primary = true)
            },
        ) { Text("$id opens nothing from now on. Copies that people already have stay with them.") }
    }
}

@Composable
private fun RowScope.ShareStatus(busy: Boolean, status: CardStatus?) {
    if (busy) GlassSpinner()
    status?.let {
        Text(
            it.message,
            color = if (it.failed) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurfaceVariant,
            style = MaterialTheme.typography.bodySmall,
            modifier = Modifier.weight(1f, fill = false).semantics { liveRegion = LiveRegionMode.Polite },
        )
    }
}
