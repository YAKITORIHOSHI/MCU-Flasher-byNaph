package com.platformio.mcuflasher.sketches

import androidx.annotation.DrawableRes
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.text.selection.SelectionContainer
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
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.dp
import com.platformio.mcuflasher.R
import com.platformio.mcuflasher.assistant.ChatMessage
import com.platformio.mcuflasher.assistant.NimClient
import com.platformio.mcuflasher.assistant.ReplyPart
import com.platformio.mcuflasher.assistant.SketchAssistant
import com.platformio.mcuflasher.compiler.SketchBoard
import com.platformio.mcuflasher.ui.FlasherMark
import com.platformio.mcuflasher.ui.GlassButton
import com.platformio.mcuflasher.ui.GlassDialog
import com.platformio.mcuflasher.ui.GlassIconButton
import com.platformio.mcuflasher.ui.GlassMenu
import com.platformio.mcuflasher.ui.GlassMenuOption
import com.platformio.mcuflasher.ui.GlassSpinner
import com.platformio.mcuflasher.ui.glassFieldColors
import com.platformio.mcuflasher.ui.glassSheet
import com.platformio.mcuflasher.ui.smokedGlass
import com.platformio.mcuflasher.ui.theme.FlasherMint

/** This sketch's AI chat through NVIDIA NIM: it reads every tab and the board, and its file changes apply on request. */
@Composable
internal fun AssistantDialog(model: SketchViewModel, document: SketchDocument, board: SketchBoard?, onDismiss: () -> Unit) {
    var choosingModel by rememberSaveable { mutableStateOf(false) }
    var showDisclaimer by rememberSaveable { mutableStateOf(false) }
    LaunchedEffect(model.assistantKeySaved) {
        if (model.assistantKeySaved && model.assistantModels.isEmpty()) model.loadAssistantModels()
    }
    GlassDialog(
        title = "AI assistant",
        onDismiss = onDismiss,
        // The key form is a small card; the chat and model list take the full height.
        expanded = model.assistantKeySaved,
        status = {
            if (model.assistantBusy || model.assistantLoadingModels) GlassSpinner(description = "Working")
            model.assistantStatus?.let { status ->
                Text(
                    status,
                    color = if (model.assistantFailed) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurfaceVariant,
                    style = MaterialTheme.typography.bodySmall,
                    maxLines = 2,
                    overflow = TextOverflow.Ellipsis,
                    modifier = Modifier.semantics { liveRegion = LiveRegionMode.Polite },
                )
            }
        },
        actions = {
            when {
                choosingModel && model.assistantKeySaved -> GlassButton("Back", { choosingModel = false })
                model.assistantKeySaved && document.assistant.isNotEmpty() && !model.assistantBusy ->
                    TextButton(onClick = { model.clearAssistant(document) }) { Text("Clear chat") }
            }
            GlassButton("Close", onDismiss)
        },
        titleAction = {
            GlassIconButton(R.drawable.ic_glass_info, "About these AI models", { showDisclaimer = true }, size = 40.dp)
        },
    ) {
        when {
            !model.assistantKeySaved -> KeySetup(model::saveAssistantKey)
            choosingModel -> ModelChooser(model) { choosingModel = false }
            else -> AssistantChat(model, document, board) { choosingModel = true }
        }
    }
    // The notice opens as a card over the chat, which keeps its place.
    if (showDisclaimer) {
        GlassDialog(
            title = "About these AI models",
            onDismiss = { showDisclaimer = false },
            actions = { GlassButton("OK", { showDisclaimer = false }, primary = true, compact = true) },
        ) { Disclaimer() }
    }
}

/** Who owns the models: their makers, never MCU Flasher; adapted from the desktop assistant list's disclaimer. */
@Composable
private fun Disclaimer() {
    Column(
        Modifier.fillMaxWidth().glassSheet(RoundedCornerShape(14.dp)).padding(12.dp),
        verticalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        Text(
            "The AI models on this list were not created by, and do not belong to, the developer of MCU Flasher.",
            style = MaterialTheme.typography.bodyMedium, fontWeight = FontWeight.SemiBold,
        )
        Text(
            "Each one, with its name and software, is owned solely by its rightful owner, named before the slash " +
                "in its ID (meta/ is Meta). NVIDIA serves them through NVIDIA NIM.",
            style = MaterialTheme.typography.bodySmall,
        )
        Text(
            "MCU Flasher only sends your question, the sketch's tabs and the board to NVIDIA with your own API key. " +
                "You use each model under its owner's and NVIDIA's own terms, with your own account.",
            style = MaterialTheme.typography.bodySmall, fontWeight = FontWeight.SemiBold,
        )
    }
}

@Composable
private fun KeySetup(save: (String) -> Unit) {
    // remember, not rememberSaveable: the key never goes into saved instance state.
    var key by remember { mutableStateOf("") }
    Text("The assistant runs on NVIDIA NIM with your own API key. Create a free key at build.nvidia.com, then paste it here.")
    Text(
        "The key is encrypted with this phone's Android Keystore and sent only to NVIDIA.",
        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
    )
    OutlinedTextField(
        value = key,
        onValueChange = { key = it.trim() },
        modifier = Modifier.fillMaxWidth(),
        label = { Text("NVIDIA API key") },
        singleLine = true,
        colors = glassFieldColors(),
        visualTransformation = PasswordVisualTransformation(),
        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password, imeAction = ImeAction.Done),
        keyboardActions = KeyboardActions(onDone = { if (key.isNotEmpty()) save(key) }),
    )
    GlassButton("Save key", { save(key) }, enabled = key.isNotEmpty(), primary = true)
}

@Composable
private fun ColumnScope.ModelChooser(model: SketchViewModel, done: () -> Unit) {
    var filter by rememberSaveable { mutableStateOf("") }
    val shown = remember(model.assistantModels, filter) {
        model.assistantModels.filter { it.contains(filter.trim(), ignoreCase = true) }
    }
    OutlinedTextField(
        value = filter, onValueChange = { filter = it }, modifier = Modifier.fillMaxWidth(),
        label = { Text("Search NVIDIA's models") }, singleLine = true, colors = glassFieldColors(),
    )
    LazyColumn(Modifier.weight(1f).fillMaxWidth().smokedGlass().selectableGroup()) {
        if (shown.isEmpty() && !model.assistantLoadingModels) {
            item {
                Text(if (model.assistantModels.isEmpty()) "No models loaded." else "No matching models.", Modifier.padding(12.dp))
            }
        }
        items(shown, key = { it }) { id ->
            GlassMenuOption(id, id == model.assistantModel, {
                model.chooseAssistantModel(id)
                done()
            })
        }
    }
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        TextButton(onClick = model::loadAssistantModels, enabled = !model.assistantLoadingModels) { Text("Reload list") }
        TextButton(onClick = {
            model.forgetAssistantKey()
            done()
        }) { Text("Remove API key") }
    }
}

@Composable
private fun ColumnScope.AssistantChat(model: SketchViewModel, document: SketchDocument, board: SketchBoard?, chooseModel: () -> Unit) {
    var question by rememberSaveable { mutableStateOf("") }
    val messages = document.assistant
    val list = rememberLazyListState()
    // The list runs bottom-up, so item 0 is the newest message; a new one scrolls into view.
    LaunchedEffect(messages.size) { list.scrollToItem(0) }
    PickerRow(
        R.drawable.ic_glass_ai, "NVIDIA model", model.assistantModel ?: "Choose a model",
        enabled = !model.assistantBusy, onClick = chooseModel,
    )
    ThinkingRow(model)
    LazyColumn(
        Modifier.weight(1f).fillMaxWidth().smokedGlass(),
        state = list,
        reverseLayout = true,
        contentPadding = PaddingValues(10.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp, Alignment.Bottom),
    ) {
        if (messages.isEmpty()) {
            item {
                Text(
                    "Ask about this sketch or ask for a change. The assistant reads every tab as it is in the editor, " +
                        "unsaved changes included, and the selected board. A reply that rewrites files shows Apply; " +
                        "Undo in a tab takes an applied change back.",
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    style = MaterialTheme.typography.bodyMedium,
                )
            }
        }
        items(messages.size, key = { messages.size - 1 - it }) { position ->
            val index = messages.lastIndex - position
            val message = messages[index]
            if (message.role == "user") {
                UserMessage(message.content)
            } else {
                AssistantMessage(
                    message, document,
                    streaming = model.assistantBusy && index == messages.lastIndex,
                    busy = model.assistantBusy,
                    apply = { model.applyAssistantEdits(document, index) },
                )
            }
        }
    }
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.Bottom, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        OutlinedTextField(
            value = question,
            onValueChange = { question = it },
            modifier = Modifier.weight(1f),
            placeholder = { Text("Ask or describe a change") },
            maxLines = 5,
            colors = glassFieldColors(),
        )
        if (model.assistantBusy) {
            GlassButton("Stop", model::stopAssistant)
        } else {
            GlassButton(
                "Send",
                { if (model.askAssistant(document, board?.let { "${it.title} (${it.fqbn})" }, question)) question = "" },
                enabled = question.isNotBlank() && model.assistantModel != null,
                primary = true,
            )
        }
    }
}

/** The chosen model's thinking or effort level; a model without such a setting shows what it does. */
@Composable
private fun ThinkingRow(model: SketchViewModel) {
    val id = model.assistantModel ?: return
    val levels = remember(id) { NimClient.thinkingLevels(id) }
    var choosing by remember { mutableStateOf(false) }
    Box {
        PickerRow(
            R.drawable.ic_glass_settings, "Thinking level",
            when {
                levels.size > 1 -> model.assistantThinking.label
                NimClient.alwaysThinks(id) -> "Always on for this model"
                else -> "Set by the model"
            },
            enabled = !model.assistantBusy,
            onClick = if (levels.size > 1) ({ choosing = true }) else null,
        )
        GlassMenu(choosing, { choosing = false }) {
            for (level in levels) {
                GlassMenuOption(level.label, level == model.assistantThinking, {
                    choosing = false
                    model.chooseAssistantThinking(level)
                })
            }
        }
    }
}

@Composable
private fun PickerRow(@DrawableRes icon: Int, label: String, value: String, enabled: Boolean, onClick: (() -> Unit)?) {
    Row(
        Modifier.fillMaxWidth().heightIn(min = 48.dp).smokedGlass(RoundedCornerShape(13.dp))
            .then(
                if (onClick == null) Modifier
                else Modifier.clickable(enabled = enabled, role = Role.Button, onClickLabel = "Change $label", onClick = onClick),
            )
            .padding(horizontal = 11.dp, vertical = 5.dp),
        horizontalArrangement = Arrangement.spacedBy(9.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Icon(painterResource(icon), contentDescription = null, tint = FlasherMint, modifier = Modifier.size(20.dp))
        Column(Modifier.weight(1f)) {
            Text(label, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            Text(value, maxLines = 1, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.titleSmall)
        }
        if (onClick != null) {
            Icon(
                painterResource(R.drawable.ic_glass_chevron_down), contentDescription = null,
                tint = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.size(18.dp),
            )
        }
    }
}

@Composable
private fun UserMessage(text: String) {
    Row(Modifier.fillMaxWidth().padding(start = 40.dp), horizontalArrangement = Arrangement.End) {
        SelectionContainer {
            Text(
                text,
                Modifier.background(FlasherMint.copy(alpha = 0.14f), RoundedCornerShape(14.dp)).padding(horizontal = 12.dp, vertical = 8.dp),
                style = MaterialTheme.typography.bodyMedium,
            )
        }
    }
}

@Composable
private fun AssistantMessage(message: ChatMessage, document: SketchDocument, streaming: Boolean, busy: Boolean, apply: () -> Unit) {
    val parts = remember(message.content) { SketchAssistant.parts(message.content) }
    // Only files this sketch has; the prompt asks for no others.
    val targets = remember(message.content) {
        SketchAssistant.fileEdits(message.content).mapNotNull { edit ->
            document.files.firstOrNull { it.name.equals(edit.name, ignoreCase = true) }?.name
        }
    }
    // Each reply sits in its own bubble beside MCU Flasher's mark, as each question sits in the user's.
    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        FlasherMark(30.dp)
        Column(
            Modifier.weight(1f, fill = false).glassSheet(RoundedCornerShape(14.dp)).padding(horizontal = 12.dp, vertical = 8.dp),
            verticalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            if (parts.isEmpty() && streaming) {
                Text("Thinking…", color = MaterialTheme.colorScheme.onSurfaceVariant, style = MaterialTheme.typography.bodyMedium)
            }
            SelectionContainer {
                Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    for (part in parts) {
                        if (part.code) CodeBlock(part) else Text(inlineMarkdown(part.text), style = MaterialTheme.typography.bodyMedium)
                    }
                }
            }
            if (targets.isNotEmpty() && !streaming) {
                if (message.applied) {
                    Text(
                        "Applied to ${targets.joinToString()}. Undo in a tab takes it back; Save keeps it.",
                        color = FlasherMint, style = MaterialTheme.typography.bodySmall,
                    )
                } else {
                    GlassButton("Apply to ${targets.joinToString()}", apply, enabled = !busy, primary = true)
                }
            }
        }
    }
}

@Composable
private fun CodeBlock(part: ReplyPart) {
    Column(Modifier.fillMaxWidth().smokedGlass(RoundedCornerShape(10.dp))) {
        part.file?.let { file ->
            Text(
                if (part.complete) file else "$file (unfinished)",
                Modifier.padding(start = 10.dp, top = 6.dp),
                color = FlasherMint, style = MaterialTheme.typography.labelMedium, fontFamily = FontFamily.Monospace,
            )
        }
        Text(
            part.text,
            Modifier.horizontalScroll(rememberScrollState()).padding(10.dp),
            fontFamily = FontFamily.Monospace, style = MaterialTheme.typography.bodySmall, softWrap = false,
        )
    }
}

private val inlineMark = Regex("""\*\*(.+?)\*\*|`([^`\n]+)`""")
private val headingMark = Regex("""^#{1,6}\s+""")

/** A reply's prose with its bold, inline code and heading marks shown as styles instead of symbols. */
private fun inlineMarkdown(text: String): AnnotatedString = buildAnnotatedString {
    text.lines().forEachIndexed { number, raw ->
        if (number > 0) append('\n')
        val heading = headingMark.find(raw)
        val line = if (heading == null) raw else raw.substring(heading.range.last + 1)
        val start = length
        var at = 0
        for (match in inlineMark.findAll(line)) {
            append(line, at, match.range.first)
            val (bold, code) = match.destructured
            if (bold.isNotEmpty()) {
                withStyle(SpanStyle(fontWeight = FontWeight.SemiBold)) { append(bold) }
            } else {
                withStyle(SpanStyle(fontFamily = FontFamily.Monospace, color = FlasherMint)) { append(code) }
            }
            at = match.range.last + 1
        }
        append(line, at, line.length)
        if (heading != null) addStyle(SpanStyle(fontWeight = FontWeight.Bold), start, length)
    }
}
