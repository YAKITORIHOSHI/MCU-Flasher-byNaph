package com.platformio.mcuflasher.sketches

import android.net.Uri
import android.text.format.DateUtils
import androidx.annotation.DrawableRes
import androidx.compose.animation.animateContentSize
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.content.ReceiveContentListener
import androidx.compose.foundation.content.consume
import androidx.compose.foundation.content.contentReceiver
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
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.text.input.TextFieldLineLimits
import androidx.compose.foundation.text.input.TextFieldState
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Checkbox
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.snapshotFlow
import androidx.compose.runtime.withFrameNanos
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.rotate
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.mikepenz.markdown.m3.Markdown
import com.mikepenz.markdown.m3.markdownTypography
import com.mikepenz.markdown.model.markdownAnimations
import com.mikepenz.markdown.model.rememberMarkdownState
import com.platformio.mcuflasher.R
import com.platformio.mcuflasher.assistant.ChatFile
import com.platformio.mcuflasher.assistant.ChatMessage
import com.platformio.mcuflasher.assistant.ConversationId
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
import com.platformio.mcuflasher.ui.liquidGlass
import com.platformio.mcuflasher.ui.smokedGlass
import com.platformio.mcuflasher.ui.theme.FlasherMint
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

/**
 * This sketch's AI chat through NVIDIA NIM: it reads every tab and the board, edits the tabs directly, and keeps
 * each conversation in the sketch's history.
 */
@Composable
internal fun AssistantDialog(model: SketchViewModel, document: SketchDocument, board: SketchBoard?, onDismiss: () -> Unit) {
    var choosingModel by rememberSaveable { mutableStateOf(false) }
    /** The model list shows only models that read pictures, as the notice beside an attached picture asks. */
    var forPictures by rememberSaveable { mutableStateOf(false) }
    var showingHistory by rememberSaveable { mutableStateOf(false) }
    var showDisclaimer by rememberSaveable { mutableStateOf(false) }
    var showingEdits by rememberSaveable { mutableStateOf(false) }
    LaunchedEffect(model.assistantKeySaved) {
        if (model.assistantKeySaved && model.assistantModels.isEmpty()) model.loadAssistantModels()
    }
    GlassDialog(
        title = when {
            showingEdits -> "AI edits"
            showingHistory -> "Conversations"
            else -> "AI assistant"
        },
        onDismiss = onDismiss,
        // The key form is a small card; the chat and model list take the full height.
        expanded = model.assistantKeySaved,
        status = {
            // Once the reply's bubble is up it carries the loader, so the bar shows one only before that (loading the
            // model list, or compacting a long conversation).
            val replying = model.assistantBusy && document.assistant.lastOrNull()?.role == "assistant"
            if (model.assistantLoadingModels || (model.assistantBusy && !replying)) GlassSpinner(description = "Working")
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
                (choosingModel || showingHistory || showingEdits) && model.assistantKeySaved ->
                    GlassButton("Back", { choosingModel = false; showingHistory = false; showingEdits = false })
                model.assistantKeySaved && document.assistant.isNotEmpty() && !model.assistantBusy ->
                    GlassButton("New chat", { model.newConversation(document) }, icon = R.drawable.ic_sketch_add)
            }
            GlassButton("Close", onDismiss)
        },
        titleAction = {
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                if (model.assistantKeySaved && !showingEdits) {
                    GlassIconButton(
                        R.drawable.ic_glass_edit, "AI edits of this sketch",
                        { choosingModel = false; showingHistory = false; showingEdits = true }, size = 40.dp,
                    )
                }
                if (model.assistantKeySaved && !showingHistory) {
                    GlassIconButton(
                        R.drawable.ic_glass_time, "Past conversations of this sketch",
                        { choosingModel = false; showingEdits = false; showingHistory = true }, enabled = !model.assistantBusy, size = 40.dp,
                    )
                }
                GlassIconButton(R.drawable.ic_glass_info, "About these AI models", { showDisclaimer = true }, size = 40.dp)
            }
        },
    ) {
        when {
            !model.assistantKeySaved -> KeySetup(model::saveAssistantKey)
            showingEdits -> AiEditList(model, document)
            showingHistory -> ConversationHistory(model, document) { showingHistory = false }
            choosingModel -> ModelChooser(model, forPictures, { forPictures = it }) { choosingModel = false }
            else -> AssistantChat(model, document, board) { pictures ->
                forPictures = pictures
                choosingModel = true
            }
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
            "MCU Flasher only sends your question, the files you attach, the sketch's tabs and the board to NVIDIA " +
                "with your own API key. You use each model under its owner's and NVIDIA's own terms, with your own account.",
            style = MaterialTheme.typography.bodySmall, fontWeight = FontWeight.SemiBold,
        )
        Text(
            "The values of this sketch's Secret Keys are taken out of the text of attached files. A picture goes as it " +
                "is, without its place and camera: cover a password in it first.",
            style = MaterialTheme.typography.bodySmall,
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
private fun ColumnScope.ModelChooser(model: SketchViewModel, forPictures: Boolean, setForPictures: (Boolean) -> Unit, done: () -> Unit) {
    var filter by rememberSaveable { mutableStateOf("") }
    val shown = remember(model.assistantModels, filter, forPictures) {
        model.assistantModels.filter {
            it.contains(filter.trim(), ignoreCase = true) && (!forPictures || NimClient.readsPictures(it))
        }
    }
    OutlinedTextField(
        value = filter, onValueChange = { filter = it }, modifier = Modifier.fillMaxWidth(),
        label = { Text("Search NVIDIA's models") }, singleLine = true, colors = glassFieldColors(),
    )
    Row(
        Modifier.fillMaxWidth().clip(RoundedCornerShape(10.dp))
            .toggleable(forPictures, role = Role.Checkbox, onValueChange = setForPictures).padding(vertical = 4.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Checkbox(forPictures, onCheckedChange = null, modifier = Modifier.padding(horizontal = 8.dp))
        Text("Only models that read pictures", style = MaterialTheme.typography.bodyMedium)
    }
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
            }, detail = if (NimClient.readsPictures(id)) "Reads pictures" else null)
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

/** This sketch's saved conversations: open one, delete one, or delete them all. */
@Composable
private fun ColumnScope.ConversationHistory(model: SketchViewModel, document: SketchDocument, opened: () -> Unit) {
    var deleting by rememberSaveable { mutableStateOf<String?>(null) }
    var deletingAll by rememberSaveable { mutableStateOf(false) }
    LaunchedEffect(document.name) { model.loadConversations(document) }
    val conversations = model.conversations
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Text(
            when (conversations.size) {
                0 -> "No saved conversations for ${document.name.stem} yet."
                1 -> "1 conversation for ${document.name.stem}"
                else -> "${conversations.size} conversations for ${document.name.stem}"
            },
            Modifier.weight(1f),
            style = MaterialTheme.typography.bodyMedium,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
        if (conversations.isNotEmpty()) {
            TextButton(onClick = { deletingAll = true }, enabled = !model.assistantBusy) {
                Text("Delete all", color = MaterialTheme.colorScheme.error)
            }
        }
    }
    LazyColumn(
        Modifier.weight(1f).fillMaxWidth().smokedGlass(),
        contentPadding = PaddingValues(6.dp),
        verticalArrangement = Arrangement.spacedBy(4.dp),
    ) {
        items(conversations, key = { it.id }) { conversation ->
            val current = conversation.id == document.conversationId
            Row(
                Modifier.fillMaxWidth().heightIn(min = 56.dp)
                    .then(if (current) Modifier.background(FlasherMint.copy(alpha = 0.10f), RoundedCornerShape(10.dp)) else Modifier)
                    .clickable(enabled = !model.assistantBusy, role = Role.Button, onClickLabel = "Open the conversation") {
                        model.openConversation(document, conversation.id)
                        opened()
                    }
                    .padding(start = 10.dp, top = 6.dp, bottom = 6.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Column(Modifier.weight(1f)) {
                    Text(conversation.title, maxLines = 2, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.titleSmall)
                    Text(
                        buildString {
                            append(if (conversation.messages == 1) "1 message" else "${conversation.messages} messages")
                            append(" · ")
                            append(DateUtils.getRelativeTimeSpanString(conversation.updatedAt))
                            if (current) append(" · Open now")
                        },
                        style = MaterialTheme.typography.bodySmall,
                        color = if (current) FlasherMint else MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                    ConversationIdLine(conversation.id)
                }
                IconButton(onClick = { deleting = conversation.id }, enabled = !model.assistantBusy) {
                    Icon(
                        painterResource(R.drawable.ic_sketch_delete), contentDescription = "Delete ${conversation.title}",
                        modifier = Modifier.size(20.dp), tint = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
            }
        }
    }
    deleting?.let { id ->
        val title = conversations.firstOrNull { it.id == id }?.title ?: "this conversation"
        GlassDialog(
            title = "Delete conversation?",
            onDismiss = { deleting = null },
            actions = {
                GlassButton("Cancel", { deleting = null }, compact = true)
                GlassButton("Delete", { model.deleteConversation(document, id); deleting = null }, primary = true, compact = true)
            },
        ) { Text("\"$title\" will be deleted from this phone. This cannot be undone.") }
    }
    if (deletingAll) {
        GlassDialog(
            title = "Delete every conversation?",
            onDismiss = { deletingAll = false },
            actions = {
                GlassButton("Cancel", { deletingAll = false }, compact = true)
                GlassButton("Delete all", { model.deleteAllConversations(document); deletingAll = false }, primary = true, compact = true)
            },
        ) { Text("All ${conversations.size} conversations of ${document.name.stem} will be deleted from this phone. This cannot be undone.") }
    }
}

@Composable
private fun ColumnScope.AssistantChat(model: SketchViewModel, document: SketchDocument, board: SketchBoard?, chooseModel: (pictures: Boolean) -> Unit) {
    /** The message the user is going back to, while the card asks. */
    var restoring by rememberSaveable { mutableStateOf<Int?>(null) }
    val messages = document.assistant
    val list = rememberLazyListState()
    // The list follows a reply as it grows only while the user stays at its newest line. Scrolling up to read stops
    // that, and the text then stays where it is while more arrives; scrolling back to the end follows again.
    var follow by remember { mutableStateOf(true) }
    LaunchedEffect(list) {
        snapshotFlow { list.isScrollInProgress }.collect { moving ->
            if (!moving) follow = list.firstVisibleItemIndex == 0 && list.firstVisibleItemScrollOffset < FOLLOW_SLACK_PX
        }
    }
    // The list runs bottom-up, so item 0 is the newest message; a new one scrolls into view.
    LaunchedEffect(messages.size) {
        follow = true
        list.scrollToItem(0)
    }
    PickerRow(
        R.drawable.ic_glass_ai, "NVIDIA model", model.assistantModel ?: "Choose a model",
        enabled = !model.assistantBusy, onClick = { chooseModel(false) },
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
                        "unsaved changes included, and the selected board, then edits the tabs directly. Undo in a tab " +
                        "takes a change back, and every AI edit of this sketch is kept under the pencil above. Past " +
                        "conversations are under the clock. The arrow beside a message you sent goes back to it. The " +
                        "paper clip attaches files and pictures. To continue another conversation here, write its ID, " +
                        "such as ${ConversationId.PREFIX}…, in your message.",
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    style = MaterialTheme.typography.bodyMedium,
                )
            }
        }
        items(
            messages.size,
            key = { messages.size - 1 - it },
            // Same-kind rows reuse each other's layout as the list scrolls.
            contentType = { messages.getOrNull(messages.lastIndex - it)?.role },
        ) { position ->
            val index = messages.lastIndex - position
            val stored = messages[index]
            // Only the newest row reads the streaming text, so a reply coming in redraws that row alone.
            val live = if (index == messages.lastIndex && stored.role == "assistant") document.streamingReply else null
            val message = if (live != null) stored.copy(content = live) else stored
            // The bottom-up list keeps the newest message's bottom edge in place, so a growing reply pushed the text
            // being read upward. While the user reads above the end, each new line moves the view down with it.
            var height by remember { mutableIntStateOf(-1) }
            val growth = if (index == messages.lastIndex) Modifier.onSizeChanged { size ->
                val grew = size.height - height
                if (height >= 0 && grew > 0 && !follow && list.firstVisibleItemIndex == 0) {
                    list.requestScrollToItem(0, list.firstVisibleItemScrollOffset + grew)
                }
                height = size.height
            } else Modifier
            Box(growth) { when (message.role) {
                "user" -> UserMessage(
                    message, { model.chatFile(document, it) },
                    restore = if (model.assistantBusy) null else ({ restoring = index }),
                )
                SketchAssistant.SUMMARY_ROLE -> SummaryMarker(message.content)
                SketchAssistant.CONTINUED_ROLE -> ContinuedMarker(message.note.orEmpty(), message.content)
                else -> AssistantMessage(
                    message,
                    streaming = model.assistantBusy && index == messages.lastIndex,
                    busy = model.assistantBusy,
                    apply = { model.applyAssistantEdits(document, index) },
                )
            } }
        }
    }
    restoring?.let { index ->
        val edits = remember(index, messages.size) { model.editsAfter(document, index) }
        var takeBack by rememberSaveable(index) { mutableStateOf(true) }
        val later = (messages.size - index - 1).coerceAtLeast(0)
        GlassDialog(
            title = "Go back to this message?",
            onDismiss = { restoring = null },
            actions = {
                GlassButton("Cancel", { restoring = null }, compact = true)
                GlassButton(
                    "Go back",
                    {
                        model.restoreConversation(document, index, takeBack && edits > 0)
                        restoring = null
                    },
                    enabled = !model.assistantBusy, primary = true, compact = true,
                )
            },
        ) {
            Text(
                buildString {
                    append("This message")
                    if (later > 0) append(if (later == 1) " and the 1 message after it" else " and the $later messages after it")
                    append(" leave the conversation. Your message and its files go back into the box so you can change it and send it again.")
                },
                style = MaterialTheme.typography.bodyMedium,
            )
            if (edits > 0) {
                Row(
                    Modifier.fillMaxWidth().clip(RoundedCornerShape(10.dp))
                        .toggleable(takeBack, role = Role.Checkbox, onValueChange = { takeBack = it })
                        .padding(vertical = 4.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Checkbox(takeBack, onCheckedChange = null)
                    Text(
                        if (edits == 1) "Also take back the AI edit made after this message"
                        else "Also take back the $edits AI edits made after this message",
                        style = MaterialTheme.typography.bodyMedium,
                    )
                }
                Text(
                    "The files go back to how they were before those edits. Undo in a tab brings the AI's text back; " +
                        "AI edits above keeps every edit.",
                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
        }
    }
    document.conversationId?.takeIf { messages.isNotEmpty() }?.let { ConversationIdLine(it) }
    ContextMeter(document)
    AttachedRow(document, model.assistantModel, { model.detachFile(document, it) }, { chooseModel(true) })
    val written by remember(document) { derivedStateOf { document.question.text.isNotBlank() } }
    Composer(
        document.question,
        busy = model.assistantBusy,
        canSend = (written || document.attached.isNotEmpty()) && document.attaching == 0 && model.assistantModel != null,
        attach = { uris, source -> model.attachFiles(document, uris, source) },
        send = { model.askAssistant(document, board?.let { "${it.title} (${it.fqbn})" }) },
        stop = model::stopAssistant,
    )
}

/** How much of the 400k-token budget the conversation fills; it is summarised when full. */
@Composable
private fun ContextMeter(document: SketchDocument) {
    val messages = document.assistant.toList()
    val sources = document.files.map { it.source }
    // Counted off the main thread, and only when the conversation or a tab changes: a long chat with large tabs made
    // this count a noticeable pause on every redraw.
    val counted by produceState<Int?>(null, messages, sources) {
        value = withContext(Dispatchers.Default) {
            SketchAssistant.tokens(SketchAssistant.sinceSummary(messages)) + sources.sumOf { SketchAssistant.tokens(it) }
        }
    }
    val used = counted ?: return
    if (messages.isEmpty()) return
    Text(
        "About ${used / 1000}k of ${SketchAssistant.COMPACT_AT_TOKENS / 1000}k tokens used. The conversation is " +
            "summarised when it is full.",
        style = MaterialTheme.typography.labelSmall,
        color = MaterialTheme.colorScheme.onSurfaceVariant,
    )
}

/**
 * The message box: one compact line that grows with the text up to five lines and then scrolls, with the paper clip at
 * its left and a round Send (or Stop) button inside its rim. A picture pasted into the text, from the clipboard or the
 * keyboard, is attached.
 */
@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun Composer(
    text: TextFieldState, busy: Boolean, canSend: Boolean, attach: (List<Uri>, Any?) -> Unit, send: () -> Unit, stop: () -> Unit,
) {
    val shape = RoundedCornerShape(20.dp)
    val style = MaterialTheme.typography.bodyMedium
    val currentAttach by rememberUpdatedState(attach)
    val paste = remember {
        ReceiveContentListener { content ->
            val files = content.clipEntry.clipData.fileUris()
            if (files.isEmpty()) content else {
                currentAttach(files, content)
                // Any text that came along still goes into the box.
                content.consume { it.uri in files }
            }
        }
    }
    Row(
        Modifier.fillMaxWidth().smokedGlass(shape).border(1.dp, FlasherMint.copy(alpha = 0.35f), shape).padding(4.dp),
        verticalAlignment = Alignment.Bottom,
    ) {
        AttachButton(enabled = !busy) { attach(it, null) }
        BasicTextField(
            state = text,
            modifier = Modifier.weight(1f).contentReceiver(paste).padding(top = 9.dp, bottom = 9.dp, end = 8.dp),
            textStyle = style.copy(color = MaterialTheme.colorScheme.onSurface),
            cursorBrush = SolidColor(FlasherMint),
            lineLimits = TextFieldLineLimits.MultiLine(minHeightInLines = 1, maxHeightInLines = 5),
            keyboardOptions = KeyboardOptions(imeAction = ImeAction.Default),
            decorator = { field ->
                Box {
                    if (text.text.isEmpty()) {
                        Text(
                            "Ask, or describe a change to make", style = style,
                            color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1, overflow = TextOverflow.Ellipsis,
                        )
                    }
                    field()
                }
            },
        )
        SendStopButton(busy = busy, canSend = canSend, send = send, stop = stop)
    }
}

/**
 * The composer's round glass button, drawn like the app's chosen tabs: the desktop's paper plane while
 * a message can go, its stop octagon while a reply streams. The rim takes mint for a send, red for a stop.
 */
@Composable
private fun SendStopButton(busy: Boolean, canSend: Boolean, send: () -> Unit, stop: () -> Unit) {
    val enabled = busy || canSend
    val accent = when {
        busy -> MaterialTheme.colorScheme.error
        canSend -> FlasherMint
        else -> MaterialTheme.colorScheme.onSurfaceVariant
    }
    Box(
        Modifier.size(40.dp)
            .then(
                if (enabled) {
                    Modifier.liquidGlass(CircleShape)
                        .border(1.dp, accent.copy(alpha = 0.7f), CircleShape)
                        .background(accent.copy(alpha = 0.12f), CircleShape)
                } else {
                    Modifier.smokedGlass(CircleShape).border(1.dp, accent.copy(alpha = 0.22f), CircleShape)
                },
            )
            .clip(CircleShape)
            .clickable(enabled = enabled, role = Role.Button, onClickLabel = if (busy) "Stop the reply" else "Send") {
                if (busy) stop() else send()
            }
            .semantics { contentDescription = if (busy) "Stop" else "Send" },
        contentAlignment = Alignment.Center,
    ) {
        Icon(
            painterResource(if (busy) R.drawable.ic_glass_stop else R.drawable.ic_glass_send), contentDescription = null,
            tint = if (enabled) accent else accent.copy(alpha = 0.55f),
            modifier = Modifier.size(20.dp),
        )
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
private fun UserMessage(message: ChatMessage, read: suspend (ChatFile) -> ByteArray?, restore: (() -> Unit)?) {
    Row(
        Modifier.fillMaxWidth().padding(start = if (restore == null) 40.dp else 0.dp),
        horizontalArrangement = Arrangement.spacedBy(2.dp, Alignment.End),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        // A restore point: goes back to this message so it can be changed and sent again.
        if (restore != null) {
            IconButton(onClick = restore, modifier = Modifier.size(40.dp)) {
                Icon(
                    painterResource(R.drawable.ic_sketch_undo), contentDescription = "Go back to this message",
                    modifier = Modifier.size(16.dp), tint = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
        }
        Column(
            Modifier.weight(1f, fill = false), horizontalAlignment = Alignment.End, verticalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            SelectionContainer {
                Text(
                    message.content,
                    Modifier.background(FlasherMint.copy(alpha = 0.14f), RoundedCornerShape(14.dp)).padding(horizontal = 12.dp, vertical = 8.dp),
                    style = MaterialTheme.typography.bodyMedium,
                )
            }
            if (message.files.isNotEmpty()) SentFiles(message.files, read)
        }
    }
}

/** Where a compaction folded the earlier messages into a summary, which opens on a tap. */
@Composable
private fun SummaryMarker(summary: String) {
    FoldedNote(
        "The messages above were summarised to keep the conversation under " +
            "${SketchAssistant.COMPACT_AT_TOKENS / 1000}k tokens. ",
        "summary",
    ) { ChatMarkdown(summary) }
}

/** A note of the app's own in the chat; a tap opens [content], which [what] names. */
@Composable
internal fun FoldedNote(label: String, what: String, content: @Composable () -> Unit) {
    var open by rememberSaveable(label) { mutableStateOf(false) }
    Column(
        Modifier.fillMaxWidth().smokedGlass(RoundedCornerShape(12.dp))
            .clickable(role = Role.Button, onClickLabel = if (open) "Hide $what" else "Show $what") { open = !open }
            .padding(10.dp)
            .animateContentSize(),
        verticalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        Text(label + "${if (open) "Hide" else "Show"} $what", style = MaterialTheme.typography.labelMedium, color = FlasherMint)
        if (open) content()
    }
}

@Composable
private fun AssistantMessage(message: ChatMessage, streaming: Boolean, busy: Boolean, apply: () -> Unit) {
    val parts = remember(message.content) { SketchAssistant.parts(message.content) }
    val thoughts = remember(message.content) { SketchAssistant.thoughts(message.content) }
    val thinkingNow = streaming && SketchAssistant.stillThinking(message.content)
    val edits = remember(message.content) { !streaming && SketchAssistant.changesFiles(message.content) }
    // Each reply sits in its own bubble beside MCU Flasher's mark, as each question sits in the user's.
    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        FlasherMark(30.dp)
        Column(
            Modifier.weight(1f, fill = false).glassSheet(RoundedCornerShape(14.dp)).padding(horizontal = 12.dp, vertical = 8.dp),
            verticalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            if (thoughts != null || thinkingNow) Thoughts(thoughts.orEmpty(), thinkingNow)
            // Waiting for the model's first words is not thinking: it shows a plain circular loader. The model's own
            // reasoning, when it sends one, shows in the Thinking section above.
            if (parts.isEmpty() && streaming && !thinkingNow) {
                GlassSpinner(Modifier.padding(vertical = 4.dp), size = 22.dp, description = "Waiting for the reply")
            }
            SelectionContainer {
                Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    for (part in parts) {
                        when {
                            !part.code -> ProseBlocks(part.text)
                            part.edit -> EditBlock(part)
                            part.file != null -> FileBlock(part)
                            else -> CodeBlock(part)
                        }
                    }
                }
            }
            when {
                message.note != null -> Text(
                    message.note,
                    color = if (message.note.contains("did not match") || message.note.contains("is not a tab")) {
                        MaterialTheme.colorScheme.error
                    } else FlasherMint,
                    style = MaterialTheme.typography.bodySmall,
                )
                edits && !message.applied -> GlassButton("Apply edits", apply, enabled = !busy, primary = true)
            }
        }
    }
}

/** The model's thinking, open while it thinks and folded once the answer starts. */
@Composable
private fun Thoughts(text: String, thinking: Boolean) {
    var open by rememberSaveable { mutableStateOf<Boolean?>(null) }
    val shown = open ?: thinking
    Column(
        Modifier.fillMaxWidth().background(Color.White.copy(alpha = 0.04f), RoundedCornerShape(10.dp))
            .clickable(role = Role.Button, onClickLabel = if (shown) "Hide the thinking" else "Show the thinking") { open = !shown }
            .padding(horizontal = 10.dp, vertical = 7.dp)
            // Animating every streamed line made the reply jump; the section only animates opening and closing.
            .then(if (thinking) Modifier else Modifier.animateContentSize()),
        verticalArrangement = Arrangement.spacedBy(4.dp),
    ) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            // The model's own reasoning pulses; the circular loader is kept for waiting on a reply.
            val pulse = if (thinking) {
                rememberInfiniteTransition(label = "thinking")
                    .animateFloat(1f, 0.45f, infiniteRepeatable(tween(700), RepeatMode.Reverse), label = "pulse").value
            } else 1f
            Text(
                if (thinking) "Thinking" else "Thought process",
                style = MaterialTheme.typography.labelMedium,
                color = if (thinking) FlasherMint.copy(alpha = pulse) else MaterialTheme.colorScheme.onSurfaceVariant,
                // The label takes the row, so the arrow sits at the end.
                modifier = Modifier.weight(1f)
                    .semantics { if (thinking) contentDescription = "The model is thinking" },
            )
            Icon(
                painterResource(R.drawable.ic_glass_chevron_down), contentDescription = null,
                tint = MaterialTheme.colorScheme.onSurfaceVariant,
                modifier = Modifier.size(16.dp).rotate(if (shown) 180f else 0f),
            )
        }
        if (shown && text.isNotBlank()) {
            // While the model thinks, the box follows its newest line until the user scrolls up to read; scrolling
            // back to the end follows again.
            val scroll = rememberScrollState()
            var follow by remember { mutableStateOf(true) }
            LaunchedEffect(scroll) {
                snapshotFlow { scroll.isScrollInProgress }.collect { moving ->
                    if (!moving) follow = scroll.value >= scroll.maxValue - FOLLOW_SLACK_PX
                }
            }
            LaunchedEffect(text, thinking) {
                if (thinking && follow) {
                    withFrameNanos { }
                    scroll.scrollTo(scroll.maxValue)
                }
            }
            Text(
                text,
                Modifier.heightIn(max = 260.dp).verticalScroll(scroll),
                style = MaterialTheme.typography.bodySmall,
                fontStyle = FontStyle.Italic,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
    }
}

/**
 * Long prose in separate Markdown blocks, split at paragraph breaks. While a long reply streams in, only its last
 * block changes, so only that block is parsed again instead of the whole reply on every frame.
 */
@Composable
private fun ProseBlocks(text: String) {
    val blocks = remember(text) { proseBlocks(text) }
    if (blocks.size == 1) {
        ChatMarkdown(text)
        return
    }
    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        blocks.forEachIndexed { index, block -> key(index) { ChatMarkdown(block) } }
    }
}

/** A reply's prose as Markdown: headings, lists, tables, quotes, links and code. The editor's .md preview uses it too. */
@Composable
internal fun ChatMarkdown(text: String) {
    val type = MaterialTheme.typography
    val mono = type.bodySmall.copy(fontFamily = FontFamily.Monospace)
    // Markdown(text) drops to an empty "loading" state on every new piece of a streamed reply, so the bubble
    // collapsed and regrew many times a second and the whole chat shook. This state keeps the last parse on screen
    // until the next one is ready, and parses a finished message at once so it never pops in.
    val state = rememberMarkdownState(text, retainState = true, immediate = true)
    Markdown(
        markdownState = state,
        typography = markdownTypography(
            h1 = type.titleLarge.copy(fontWeight = FontWeight.Bold),
            h2 = type.titleMedium.copy(fontWeight = FontWeight.Bold),
            h3 = type.titleSmall.copy(fontWeight = FontWeight.Bold),
            h4 = type.titleSmall,
            h5 = type.labelLarge,
            h6 = type.labelMedium,
            text = type.bodyMedium,
            paragraph = type.bodyMedium,
            code = mono,
            inlineCode = type.bodyMedium.copy(fontFamily = FontFamily.Monospace, color = FlasherMint),
            quote = type.bodyMedium.copy(fontStyle = FontStyle.Italic),
            ordered = type.bodyMedium,
            bullet = type.bodyMedium,
            list = type.bodyMedium,
            table = type.bodySmall,
        ),
        // The library animates every text block's size change; with a reply growing several times a second those
        // animations overlapped and the bubble wobbled, so text simply takes its new size.
        animations = markdownAnimations(animateTextSize = { this }),
        modifier = Modifier.fillMaxWidth(),
    )
}

/** An edit block: the file, how many changes it makes, and the removed and added lines on a tap. */
@Composable
private fun EditBlock(part: ReplyPart) {
    val changes = remember(part.text) { SketchAssistant.changes(part.text) }
    var open by rememberSaveable(part.text) { mutableStateOf(false) }
    Column(Modifier.fillMaxWidth().smokedGlass(RoundedCornerShape(10.dp)).animateContentSize()) {
        Row(
            Modifier.fillMaxWidth()
                .clickable(role = Role.Button, onClickLabel = if (open) "Hide the changes" else "Show the changes") { open = !open }
                .padding(horizontal = 10.dp, vertical = 8.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(
                when {
                    !part.complete -> "Editing ${part.file ?: "a file"}…"
                    changes.size == 1 -> "Edit to ${part.file ?: "a file"}: 1 change"
                    else -> "Edit to ${part.file ?: "a file"}: ${changes.size} changes"
                },
                Modifier.weight(1f),
                color = FlasherMint, style = MaterialTheme.typography.labelMedium, fontFamily = FontFamily.Monospace,
            )
            Icon(
                painterResource(R.drawable.ic_glass_chevron_down), contentDescription = null,
                tint = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.size(16.dp).rotate(if (open) 180f else 0f),
            )
        }
        if (open) {
            Column(Modifier.horizontalScroll(rememberScrollState()).padding(start = 10.dp, end = 10.dp, bottom = 10.dp)) {
                changes.forEachIndexed { index, change ->
                    if (index > 0) Text("⋯", color = MaterialTheme.colorScheme.onSurfaceVariant, style = MaterialTheme.typography.bodySmall)
                    change.search.lines().filter { change.search.isNotEmpty() }.forEach { DiffLine("- $it", removed = true) }
                    change.replace.lines().filter { change.replace.isNotEmpty() }.forEach { DiffLine("+ $it", removed = false) }
                }
            }
        }
    }
}

@Composable
private fun DiffLine(text: String, removed: Boolean) {
    Text(
        text,
        Modifier.background((if (removed) MaterialTheme.colorScheme.error else FlasherMint).copy(alpha = 0.12f)),
        color = if (removed) MaterialTheme.colorScheme.error else FlasherMint,
        fontFamily = FontFamily.Monospace, style = MaterialTheme.typography.bodySmall, softWrap = false,
    )
}

/** A whole file the reply writes: folded to its name and size, so the chat does not fill with code. */
@Composable
private fun FileBlock(part: ReplyPart) {
    var open by rememberSaveable(part.file) { mutableStateOf(false) }
    val lines = part.text.lines().size
    Column(Modifier.fillMaxWidth().smokedGlass(RoundedCornerShape(10.dp)).animateContentSize()) {
        Row(
            Modifier.fillMaxWidth()
                .clickable(role = Role.Button, onClickLabel = if (open) "Hide the file" else "Show the file") { open = !open }
                .padding(horizontal = 10.dp, vertical = 8.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(
                if (part.complete) "${part.file}: whole file, $lines lines" else "Writing ${part.file}… $lines lines",
                Modifier.weight(1f),
                color = FlasherMint, style = MaterialTheme.typography.labelMedium, fontFamily = FontFamily.Monospace,
            )
            Icon(
                painterResource(R.drawable.ic_glass_chevron_down), contentDescription = null,
                tint = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.size(16.dp).rotate(if (open) 180f else 0f),
            )
        }
        if (open) {
            Text(
                part.text,
                Modifier.horizontalScroll(rememberScrollState()).padding(start = 10.dp, end = 10.dp, bottom = 10.dp),
                fontFamily = FontFamily.Monospace, style = MaterialTheme.typography.bodySmall, softWrap = false,
            )
        }
    }
}

@Composable
private fun CodeBlock(part: ReplyPart) {
    Column(Modifier.fillMaxWidth().smokedGlass(RoundedCornerShape(10.dp))) {
        Text(
            part.text,
            Modifier.horizontalScroll(rememberScrollState()).padding(10.dp),
            fontFamily = FontFamily.Monospace, style = MaterialTheme.typography.bodySmall, softWrap = false,
        )
    }
}

/**
 * Splits long prose at blank lines into Markdown blocks that each render alone. A short text stays whole, and a
 * break is skipped where the next block continues a list or an indented paragraph, so lists and their items stay
 * in one block.
 */
internal fun proseBlocks(text: String): List<String> {
    if (text.length < PROSE_SPLIT_CHARS) return listOf(text)
    val blocks = ArrayList<String>()
    val current = StringBuilder()
    for (chunk in text.split("\n\n")) {
        val continues = chunk.isEmpty() || chunk.first().isWhitespace() || LIST_ITEM.containsMatchIn(chunk.take(8))
        if (current.isNotEmpty() && (continues || current.length < PROSE_BLOCK_CHARS)) {
            current.append("\n\n").append(chunk)
        } else {
            if (current.isNotEmpty()) blocks += current.toString()
            current.setLength(0)
            current.append(chunk)
        }
    }
    if (current.isNotEmpty() || blocks.isEmpty()) blocks += current.toString()
    return blocks
}

/** How close to the newest line, in pixels, still counts as reading it, so the chat keeps following. */
private const val FOLLOW_SLACK_PX = 48

/** Prose shorter than this is one block. */
private const val PROSE_SPLIT_CHARS = 1500
/** Paragraphs are gathered until a block is at least this long, so a reply has a few blocks, not dozens. */
private const val PROSE_BLOCK_CHARS = 600
private val LIST_ITEM = Regex("^\\s*([-*+]|\\d+[.)])\\s")
