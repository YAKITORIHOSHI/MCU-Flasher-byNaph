package com.platformio.mcuflasher.sketches

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.ui.unit.sp
import com.platformio.mcuflasher.ui.theme.DeepNavy
import androidx.compose.foundation.basicMarquee
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LocalMinimumInteractiveComponentSize
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.platformio.mcuflasher.FlashController
import com.platformio.mcuflasher.FlashPhase
import com.platformio.mcuflasher.FlashState
import com.platformio.mcuflasher.R
import com.platformio.mcuflasher.ui.GlassButton
import com.platformio.mcuflasher.ui.GlassDialog
import com.platformio.mcuflasher.ui.GlassIconButton
import com.platformio.mcuflasher.ui.GlassMenu
import com.platformio.mcuflasher.ui.GlassNotice
import com.platformio.mcuflasher.ui.glassSheet
import com.platformio.mcuflasher.ui.liquidGlass
import com.platformio.mcuflasher.ui.theme.Frost
import com.platformio.mcuflasher.ui.smokedGlass
import com.platformio.mcuflasher.ui.theme.BlueInk
import com.platformio.mcuflasher.ui.theme.FlasherMint
import io.github.rosemoe.sora.event.SelectionChangeEvent

@Composable
internal fun SketchEditorScreen(
    model: SketchViewModel,
    session: SketchSession,
    document: SketchDocument,
    controller: FlashController,
    notifications: Boolean,
    enableNotifications: () -> Unit,
) {
    var confirmExit by rememberSaveable { mutableStateOf(false) }
    var showBuild by rememberSaveable { mutableStateOf(false) }
    var showUpload by rememberSaveable { mutableStateOf(false) }
    var uploadAfterBoard by rememberSaveable { mutableStateOf(false) }
    var showMonitor by rememberSaveable { mutableStateOf(false) }
    var showLibraries by rememberSaveable { mutableStateOf(false) }
    var showSearch by rememberSaveable { mutableStateOf(false) }
    var showFiles by rememberSaveable { mutableStateOf(false) }
    var showBoards by rememberSaveable { mutableStateOf(false) }
    var showAssistant by rememberSaveable { mutableStateOf(false) }
    var showSecrets by rememberSaveable { mutableStateOf(false) }
    var showFlavour by rememberSaveable { mutableStateOf(false) }
    val flash by controller.ui.collectAsStateWithLifecycle()
    // Builds read the sketch's Local Keys and this phone's Global Keys, so they are read once the sketch opens.
    LaunchedEffect(document) { model.loadSecrets(document) }
    // The sketch's Flavour is part of its build: a changed option makes the last compile stale.
    val flavour = remember(document, flash.board, flash.flavourEdits) { controller.flavourChoices(document.buildSource(), flash.board) }
    val buildMatches = flash.compiled?.matches(document.identity, document.buildFiles(), flash.board, flavour) == true
    val context = LocalContext.current
    var caret by remember(document) { mutableStateOf(document.file.content.cursor.run { leftLine to leftColumn }) }
    val editor = remember(document) {
        SketchCodeEditor(context).apply {
            colorFor(document.file.name)
            setText(document.file.content, true, null)
            subscribeAlways(SelectionChangeEvent::class.java) { caret = it.left.line to it.left.column }
        }
    }
    DisposableEffect(editor) { onDispose { editor.release() } }
    // Each tab keeps its own text, cursor and undo history in its Content; the editor shows the selected one, also
    // after the Files & Cloud card adds, renames or deletes a tab.
    val shown = document.file
    LaunchedEffect(editor, shown) {
        if (editor.text !== shown.content) {
            editor.colorFor(shown.name)
            editor.setText(shown.content, true, null)
            caret = shown.content.cursor.run { leftLine to leftColumn }
        }
    }
    // A search result opened this tab at a line: once the editor has laid the text out, the cursor moves there.
    val jump = shown.jumpTo
    LaunchedEffect(editor, shown, jump) {
        if (jump == null) return@LaunchedEffect
        val line = jump.coerceIn(0, shown.content.lineCount - 1)
        editor.post { editor.setSelection(line, 0) }
        shown.jumpTo = null
    }
    val selectFile = { index: Int -> document.selected = index }
    val goBack = {
        val live = controller.ui.value
        if (!session.busy && live.phase != FlashPhase.COMPILING && !live.uploadRunning) {
            if (document.dirty) confirmExit = true else model.closeSketch()
        }
    }
    BackHandler(onBack = goBack)

    SketchEditorLayout(
        document = document,
        flash = flash,
        editor = editor,
        caret = caret,
        saving = session.busy,
        error = session.error.takeUnless { confirmExit },
        notice = session.notice,
        selectFile = selectFile,
        goBack = goBack,
        save = { model.save() },
        chooseBoard = {
            editor.hideSoftInput()
            showBoards = true
        },
        compile = {
            if (!session.busy && controller.compile(document.buildSource())) {
                editor.hideSoftInput()
                showBuild = true
            }
        },
        upload = {
            if (!session.busy && controller.ui.value.canStartOperation) {
                editor.hideSoftInput()
                controller.refreshDevices()
                // Upload opens the upload card first: the board, its USB or Wi-Fi device and the Upload button.
                // Nothing is written until the user presses Upload there. With no board chosen, the board list opens.
                if (controller.ui.value.board == null) {
                    uploadAfterBoard = true
                    showBoards = true
                } else {
                    showUpload = true
                }
            }
        },
        openMonitor = {
            if (!session.busy && controller.ui.value.run { canStartOperation && attached }) {
                editor.hideSoftInput()
                controller.refreshDevices()
                showMonitor = true
            }
        },
        openSecrets = {
            editor.hideSoftInput()
            showSecrets = true
        },
        openFlavour = {
            editor.hideSoftInput()
            showFlavour = true
        },
        clean = {
            if (!session.busy) controller.clean(document.buildSource()) { session.notice = it }
        },
        showOutput = {
            editor.hideSoftInput()
            showBuild = true
        },
        aiWorking = model.assistantBusy && !showAssistant,
        showAssistant = {
            editor.hideSoftInput()
            showAssistant = true
        },
        addLibrary = {
            editor.hideSoftInput()
            showLibraries = true
        },
        searchFiles = {
            editor.hideSoftInput()
            showSearch = true
        },
        showFiles = {
            if (!session.busy) {
                editor.hideSoftInput()
                model.readCloudLink(document)
                showFiles = true
            }
        },
    )

    if (showBuild) {
        BuildOutputDialog(
            state = flash,
            stale = flash.compiled != null && !buildMatches,
            cancelCompile = controller::cancelCompile,
            onDismiss = { if (controller.ui.value.phase != FlashPhase.COMPILING) showBuild = false },
        )
    }
    if (showUpload) {
        SketchUploadDialog(
            state = flash,
            controller = controller,
            notifications = notifications,
            enableNotifications = enableNotifications,
            python = document.pythonSketch,
            log = if (flash.buildDocument === document.identity) flash.buildOutput else "",
            upload = { controller.upload(document.buildSource()) },
            // The card closes while the board list is open, so its monitor lets go of the board; it opens again after.
            chooseBoard = {
                showUpload = false
                uploadAfterBoard = true
                showBoards = true
            },
            openMonitor = {
                // The upload's session hands the board to a fresh monitor session, so Send works at once.
                controller.monitorAfterUpload()
                showUpload = false
                showMonitor = true
            },
            onDismiss = { if (!controller.ui.value.uploadRunning) showUpload = false },
        )
    }
    if (showMonitor) {
        SerialMonitorDialog(
            state = flash,
            controller = controller,
            python = document.pythonSketch,
            notifications = notifications,
            enableNotifications = enableNotifications,
            onDismiss = { showMonitor = false },
        )
    }
    if (showSecrets) {
        val secretsScope = rememberCoroutineScope()
        val secrets = remember(document) { model.secretKeys(document, secretsScope) }
        secrets?.let { SecretKeysDialog(it, document.name.stem, onDismiss = { showSecrets = false }) }
    }
    if (showFlavour) {
        FlavourDialog(
            controller, remember(document) { document.buildSource() },
            locked = flash.phase == FlashPhase.COMPILING || flash.uploadRunning,
            onDismiss = { showFlavour = false },
        )
    }
    if (showLibraries) ArduinoLibraryDialog(controller, flash, onDismiss = { showLibraries = false })
    if (showSearch) {
        SketchFileSearchCard(session.store, document, notice = { session.notice = it }) { showSearch = false }
    }
    if (showBoards) {
        // Upload with no board chosen, or Change on the upload card, comes back to the upload card after the pick.
        val closeBoards = {
            showBoards = false
            if (uploadAfterBoard) {
                uploadAfterBoard = false
                if (controller.ui.value.board != null) showUpload = true
            }
        }
        BoardPickerDialog(flash.board, enabled = !session.busy && !flash.busy, pick = { board ->
            controller.selectBoard(board)
            closeBoards()
        }, onDismiss = closeBoards)
    }
    if (showAssistant) AssistantDialog(model, document, flash.board, onDismiss = { showAssistant = false })
    if (showFiles) {
        SketchFilesDialog(model, session, document, locked = flash.working) {
            if (!session.busy) {
                model.clearFilesStatus()
                showFiles = false
            }
        }
    }
    if (confirmExit) {
        GlassDialog(
            title = "Save your changes?",
            onDismiss = { if (!session.busy) confirmExit = false },
            actions = {
                TextButton(onClick = { confirmExit = false }, enabled = !session.busy) { Text("Cancel") }
                TextButton(onClick = model::closeSketch, enabled = !session.busy) { Text("Discard") }
                GlassButton(
                    if (session.busy) "Saving…" else "Save", { model.save(close = true) },
                    enabled = !session.busy, primary = true, icon = R.drawable.ic_sketch_save,
                )
            },
        ) {
            Text("${document.title} has unsaved changes.")
            session.error?.let { GlassNotice(it, failed = true) }
        }
    }
}

@Composable
private fun SketchEditorLayout(
    document: SketchDocument,
    flash: FlashState,
    editor: SketchCodeEditor,
    caret: Pair<Int, Int>,
    saving: Boolean,
    error: String?,
    notice: String?,
    selectFile: (Int) -> Unit,
    goBack: () -> Unit,
    save: () -> Unit,
    chooseBoard: () -> Unit,
    compile: () -> Unit,
    upload: () -> Unit,
    openMonitor: () -> Unit,
    openSecrets: () -> Unit,
    openFlavour: () -> Unit,
    clean: () -> Unit,
    showOutput: () -> Unit,
    showAssistant: () -> Unit,
    aiWorking: Boolean,
    addLibrary: () -> Unit,
    searchFiles: () -> Unit,
    showFiles: () -> Unit,
) {
    val canSave = document.dirty && !saving
    // Material pads every tappable control to 48 dp; the editor's are 40 dp, to leave the code more room.
    CompositionLocalProvider(LocalMinimumInteractiveComponentSize provides 40.dp) {
        BoxWithConstraints(
            Modifier.fillMaxSize().windowInsetsPadding(WindowInsets.safeDrawing),
            contentAlignment = Alignment.TopCenter,
        ) {
            val compact = maxHeight < 390.dp
            val headerOnly = maxHeight < 220.dp
            Column(
                Modifier.widthIn(max = 900.dp).fillMaxSize()
                    .padding(horizontal = 12.dp, vertical = if (compact) 4.dp else 10.dp),
                verticalArrangement = Arrangement.spacedBy(if (compact) 5.dp else 8.dp),
            ) {
                Row(
                    Modifier.fillMaxWidth().glassSheet(RoundedCornerShape(18.dp)).padding(horizontal = 3.dp, vertical = 3.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    IconButton(onClick = goBack, enabled = !saving, modifier = Modifier.size(40.dp)) {
                        Icon(painterResource(R.drawable.ic_sketch_back), contentDescription = "Back to sketches")
                    }
                    Column(Modifier.weight(1f).padding(horizontal = 2.dp, vertical = 2.dp)) {
                        // A name too long for the header slides by, so all of it can be read.
                        Text(
                            document.title,
                            Modifier.basicMarquee(iterations = Int.MAX_VALUE, initialDelayMillis = 1_500, repeatDelayMillis = 2_000),
                            style = MaterialTheme.typography.titleMedium,
                            fontFamily = FontFamily.Monospace,
                            maxLines = 1,
                        )
                        if (!headerOnly || document.dirty || saving) {
                            Text(
                                when {
                                    saving -> "Saving…"
                                    document.dirty -> "Unsaved changes"
                                    else -> "Saved on this device"
                                },
                                style = MaterialTheme.typography.bodySmall,
                                color = if (document.dirty) FlasherMint else MaterialTheme.colorScheme.onSurfaceVariant,
                                maxLines = 1,
                                overflow = TextOverflow.Ellipsis,
                            )
                        }
                    }
                    if (headerOnly) TabAction(editor, !saving)
                    Row(horizontalArrangement = Arrangement.spacedBy(5.dp)) {
                        GlassIconButton(
                            R.drawable.ic_glass_console, "Build Console", showOutput,
                            enabled = flash.buildDocument === document.identity, size = 40.dp,
                        )
                        // While the assistant works with its window closed, its button blinks.
                        val aiAlpha = if (aiWorking) {
                            rememberInfiniteTransition(label = "ai working")
                                .animateFloat(1f, 0.3f, infiniteRepeatable(tween(650), RepeatMode.Reverse), label = "ai blink").value
                        } else 1f
                        Box(Modifier.alpha(aiAlpha)) {
                            GlassIconButton(
                                R.drawable.ic_glass_ai, if (aiWorking) "AI assistant, working" else "AI assistant",
                                showAssistant, size = 40.dp,
                            )
                        }
                        SketchActionsMenu(
                            flash = flash,
                            python = document.pythonSketch,
                            enabled = !saving,
                            compact = compact,
                            chooseBoard = chooseBoard,
                            compile = compile,
                            upload = upload,
                            openMonitor = openMonitor,
                            openSecrets = openSecrets,
                            openFlavour = openFlavour,
                            clean = clean,
                            addLibrary = addLibrary,
                            searchFiles = searchFiles,
                            showFiles = showFiles,
                            editActions = if (headerOnly) {
                                { close ->
                                    DropdownMenuItem(text = { Text("Undo") }, enabled = document.file.canUndo && !saving, onClick = {
                                        close()
                                        editor.undo()
                                    })
                                    DropdownMenuItem(text = { Text("Redo") }, enabled = document.file.canRedo && !saving, onClick = {
                                        close()
                                        editor.redo()
                                    })
                                    DropdownMenuItem(text = { Text("Save") }, enabled = canSave, onClick = {
                                        close()
                                        save()
                                    })
                                }
                            } else null,
                        )
                    }
                }
                if (!compact) {
                    SketchBuildActions(flash, !saving, chooseBoard, compile, upload)
                }
                (error ?: notice)?.let {
                    Box(Modifier.fillMaxWidth().heightIn(max = 64.dp).verticalScroll(rememberScrollState())) {
                        GlassNotice(it, failed = error != null)
                    }
                }
                Column(Modifier.weight(1f).fillMaxWidth().smokedGlass()) {
                    if (!headerOnly) {
                        EditorTools(
                            editor, document.file.canUndo, document.file.canRedo,
                            enabled = !saving, canSave = canSave, save = save, showFiles = showFiles,
                        )
                        HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
                    }
                    if (document.files.size > 1) {
                        SketchFileTabs(document, selectFile)
                        HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
                    }
                    // A Markdown tab can show its rendered text, as GitHub does; the editor stays beneath it.
                    var preview by rememberSaveable(document) { mutableStateOf(false) }
                    val markdown = SketchLayout.extension(document.file.name) == "md"
                    Box(Modifier.weight(1f).fillMaxWidth()) {
                        AndroidView(
                            factory = { editor },
                            modifier = Modifier.fillMaxSize().padding(vertical = 3.dp),
                        )
                        if (markdown && preview) {
                            Column(
                                Modifier.matchParentSize().background(DeepNavy).verticalScroll(rememberScrollState())
                                    .padding(horizontal = 14.dp, vertical = 10.dp),
                            ) { ChatMarkdown(document.file.source) }
                        }
                        if (markdown) {
                            GlassButton(
                                if (preview) "Edit" else "Preview", { preview = !preview }, compact = true,
                                modifier = Modifier.align(Alignment.TopEnd).padding(6.dp),
                            )
                        }
                    }
                    if (!headerOnly) {
                        HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
                        EditorStatus(document.file.name, caret.first + 1, caret.second + 1)
                    }
                }
            }
        }
    }
}

@Composable
private fun SketchBuildActions(
    flash: FlashState,
    enabled: Boolean,
    chooseBoard: () -> Unit,
    compile: () -> Unit,
    upload: () -> Unit,
) {
    Column(Modifier.fillMaxWidth().glassSheet().padding(6.dp)) {
        BoxWithConstraints {
            val fontScale = LocalDensity.current.fontScale
            val stacked = maxWidth < 560.dp * fontScale
            val showButtonIcons = maxWidth >= 284.dp * fontScale
            FlowRow(
                Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(6.dp),
                verticalArrangement = Arrangement.spacedBy(6.dp),
                itemVerticalAlignment = Alignment.CenterVertically,
            ) {
                Row(
                    (if (stacked) Modifier.fillMaxWidth() else Modifier.weight(1.6f))
                        .heightIn(min = 40.dp).smokedGlass(RoundedCornerShape(12.dp))
                        .clickable(enabled = enabled && !flash.busy, role = Role.Button, onClickLabel = "Choose board", onClick = chooseBoard)
                        .padding(horizontal = 10.dp, vertical = 3.dp),
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Icon(
                        painterResource(R.drawable.ic_glass_devices), contentDescription = null,
                        tint = FlasherMint, modifier = Modifier.size(18.dp),
                    )
                    Text(
                        flash.board?.title ?: "Select board",
                        Modifier.weight(1f),
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                        style = MaterialTheme.typography.titleSmall,
                    )
                    Icon(
                        painterResource(R.drawable.ic_glass_chevron_down), contentDescription = null,
                        tint = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.size(18.dp),
                    )
                }
                GlassButton(
                    "Compile", compile, Modifier.weight(1f),
                    enabled = enabled && flash.canStartOperation,
                    icon = R.drawable.ic_glass_compile.takeIf { showButtonIcons }, compact = true,
                )
                GlassButton(
                    "Upload", upload, Modifier.weight(1f),
                    enabled = enabled && flash.canStartOperation, primary = true,
                    icon = R.drawable.ic_glass_upload.takeIf { showButtonIcons }, compact = true,
                )
            }
        }
    }
}

@Composable
private fun SketchActionsMenu(
    flash: FlashState,
    /** Arduino libraries and Flavour are not MicroPython's. */
    python: Boolean,
    enabled: Boolean,
    compact: Boolean,
    chooseBoard: () -> Unit,
    compile: () -> Unit,
    upload: () -> Unit,
    openMonitor: () -> Unit,
    openSecrets: () -> Unit,
    openFlavour: () -> Unit,
    clean: () -> Unit,
    addLibrary: () -> Unit,
    searchFiles: () -> Unit,
    showFiles: () -> Unit,
    editActions: (@Composable (close: () -> Unit) -> Unit)?,
) {
    var expanded by remember { mutableStateOf(false) }
    Box {
        GlassIconButton(R.drawable.ic_glass_details, "Sketch actions", { expanded = true }, size = 40.dp)
        GlassMenu(expanded, { expanded = false }) {
            if (compact) {
                DropdownMenuItem(
                    text = { Text("Compile") }, enabled = enabled && flash.canStartOperation,
                    leadingIcon = { Icon(painterResource(R.drawable.ic_glass_compile), contentDescription = null) },
                    onClick = {
                        expanded = false
                        compile()
                    },
                )
                DropdownMenuItem(
                    text = { Text("Upload") }, enabled = enabled && flash.canStartOperation,
                    leadingIcon = { Icon(painterResource(R.drawable.ic_glass_upload), contentDescription = null) },
                    onClick = {
                        expanded = false
                        upload()
                    },
                )
            }
            DropdownMenuItem(
                text = { Text("Add library") },
                enabled = enabled && !python && (flash.canChangeLibraries || flash.phase == FlashPhase.INSTALLING_LIBRARY),
                leadingIcon = { Icon(painterResource(R.drawable.ic_sketch_add), contentDescription = null) },
                onClick = {
                    expanded = false
                    addLibrary()
                },
            )
            DropdownMenuItem(
                text = { Text("Search files") },
                enabled = enabled,
                leadingIcon = { Icon(painterResource(R.drawable.ic_glass_search), contentDescription = null) },
                onClick = {
                    expanded = false
                    searchFiles()
                },
            )
            DropdownMenuItem(
                text = { Text("Files & Cloud") },
                enabled = enabled,
                leadingIcon = { Icon(painterResource(R.drawable.ic_sketch_code), contentDescription = null) },
                onClick = {
                    expanded = false
                    showFiles()
                },
            )
            DropdownMenuItem(
                text = { Text("Serial monitor") },
                // Only a board attached by USB or found on the Wi-Fi network has output to show.
                enabled = enabled && flash.canStartOperation && flash.attached,
                leadingIcon = { Icon(painterResource(R.drawable.ic_glass_serial), contentDescription = null) },
                onClick = {
                    expanded = false
                    openMonitor()
                },
            )
            DropdownMenuItem(
                text = { Text("Secret Keys") },
                enabled = enabled,
                leadingIcon = { Icon(painterResource(R.drawable.ic_glass_setup), contentDescription = null) },
                onClick = {
                    expanded = false
                    openSecrets()
                },
            )
            DropdownMenuItem(
                // The board's Arduino IDE options for this sketch, as on the desktop's Flavour menu.
                text = { Text("Flavour") },
                enabled = enabled && !python && flash.board != null,
                leadingIcon = { Icon(painterResource(R.drawable.ic_glass_devices), contentDescription = null) },
                onClick = {
                    expanded = false
                    openFlavour()
                },
            )
            DropdownMenuItem(
                text = { Text("Clean") },
                enabled = enabled && flash.canStartOperation,
                onClick = {
                    expanded = false
                    clean()
                },
            )
            if (editActions != null) {
                HorizontalDivider()
                editActions { expanded = false }
            }
            if (compact) {
                HorizontalDivider()
                DropdownMenuItem(
                    text = { Text("Board: ${flash.board?.title ?: "none"}", maxLines = 1, overflow = TextOverflow.Ellipsis) },
                    enabled = enabled && !flash.busy,
                    leadingIcon = { Icon(painterResource(R.drawable.ic_glass_devices), contentDescription = null) },
                    onClick = {
                        expanded = false
                        chooseBoard()
                    },
                )
            }
        }
    }
}

@Composable
private fun EditorTools(
    editor: SketchCodeEditor,
    canUndo: Boolean,
    canRedo: Boolean,
    enabled: Boolean,
    canSave: Boolean,
    save: () -> Unit,
    showFiles: () -> Unit,
) {
    val tool = Modifier.size(40.dp)
    BoxWithConstraints(Modifier.fillMaxWidth().background(BlueInk).padding(horizontal = 3.dp, vertical = 2.dp)) {
        val iconOnly = maxWidth < 300.dp * LocalDensity.current.fontScale
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = editor::undo, enabled = enabled && canUndo, modifier = tool) {
                Icon(painterResource(R.drawable.ic_sketch_undo), contentDescription = "Undo", Modifier.size(20.dp))
            }
            IconButton(onClick = editor::redo, enabled = enabled && canRedo, modifier = tool) {
                Icon(painterResource(R.drawable.ic_sketch_redo), contentDescription = "Redo", Modifier.size(20.dp))
            }
            TabAction(editor, enabled)
            Spacer(Modifier.weight(1f))
            if (iconOnly) {
                IconButton(onClick = showFiles, enabled = enabled, modifier = tool) {
                    Icon(painterResource(R.drawable.ic_sketch_code), contentDescription = "Files & Cloud", Modifier.size(20.dp))
                }
                IconButton(onClick = save, enabled = canSave, modifier = tool) {
                    Icon(painterResource(R.drawable.ic_sketch_save), contentDescription = "Save", Modifier.size(20.dp))
                }
            } else {
                GlassButton("Files", showFiles, enabled = enabled, icon = R.drawable.ic_sketch_code, compact = true)
                Spacer(Modifier.size(6.dp))
                GlassButton("Save", save, Modifier.padding(end = 2.dp), enabled = canSave, icon = R.drawable.ic_sketch_save, compact = true)
            }
        }
    }
}

@Composable
private fun TabAction(editor: SketchCodeEditor, enabled: Boolean) {
    TextButton(
        onClick = editor::indentOrCommitTab,
        enabled = enabled,
        modifier = Modifier.heightIn(min = 40.dp),
        contentPadding = PaddingValues(horizontal = 7.dp),
    ) { Text("Tab") }
}

/** One tab per sketch file, the main file first; a dot marks unsaved changes. */
@Composable
private fun SketchFileTabs(document: SketchDocument, select: (Int) -> Unit) {
    val colors = MaterialTheme.colorScheme
    val chip = RoundedCornerShape(10.dp)
    Row(
        Modifier.fillMaxWidth().background(BlueInk).horizontalScroll(rememberScrollState()).selectableGroup()
            .padding(horizontal = 4.dp, vertical = 2.dp),
        horizontalArrangement = Arrangement.spacedBy(4.dp),
    ) {
        // Two main files stop every build: both names stay bold red until one of them is deleted.
        val clashing = if (document.duplicateMain) document.mains.toSet() else emptySet()
        document.files.forEachIndexed { index, file ->
            val selected = index == document.selected
            val clash = file.name in clashing
            Box(
                Modifier.heightIn(min = 36.dp)
                    .then(if (selected) Modifier.liquidGlass(chip) else Modifier.clip(chip))
                    .selectable(selected = selected, role = Role.Tab, onClick = { select(index) })
                    .semantics { if (clash) stateDescription = "One of two main files: delete one" }
                    .padding(horizontal = 11.dp, vertical = 4.dp),
                contentAlignment = Alignment.Center,
            ) {
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    FileTypeBadge(file.name)
                    Text(
                        if (file.dirty) "${file.name} •" else file.name,
                        style = MaterialTheme.typography.labelLarge,
                        fontFamily = FontFamily.Monospace,
                        fontWeight = if (clash) FontWeight.Bold else null,
                        color = when {
                            clash -> colors.error
                            selected -> Frost
                            else -> colors.onSurface.copy(alpha = 0.82f)
                        },
                        maxLines = 1,
                    )
                }
            }
        }
    }
}

/** A file type's short mark and color, as code editors tag their tabs. */
private fun fileType(name: String): Pair<String, Color> = when (SketchLayout.extension(name)) {
    "ino" -> "INO" to Color(0xFF00979D)
    "c" -> "C" to Color(0xFF5C9BD6)
    "cpp", "cc", "cxx" -> "C++" to Color(0xFFF34B7D)
    "h", "hh" -> "H" to Color(0xFFA074C4)
    "hpp", "hxx" -> "H++" to Color(0xFFA074C4)
    "s" -> "ASM" to Color(0xFFE8B83A)
    "html", "htm" -> "<>" to Color(0xFFE44D26)
    "css" -> "CSS" to Color(0xFF42A5F5)
    "js" -> "JS" to Color(0xFFF7DF1E)
    "md" -> "MD" to Color(0xFF80D9CE)
    "py" -> "PY" to Color(0xFF4B9CD3)
    else -> "TXT" to Color(0xFFADC0D3)
}

/** The file-type mark on a tab, such as INO, C++ or ASM. */
@Composable
private fun FileTypeBadge(name: String) {
    val (mark, color) = fileType(name)
    val shape = RoundedCornerShape(4.dp)
    Box(
        Modifier.heightIn(min = 16.dp).widthIn(min = 22.dp).background(color.copy(alpha = 0.16f), shape)
            .border(1.dp, color.copy(alpha = 0.7f), shape).padding(horizontal = 3.dp),
        contentAlignment = Alignment.Center,
    ) {
        Text(mark, color = color, fontSize = 9.sp, fontWeight = FontWeight.Bold, fontFamily = FontFamily.Monospace, maxLines = 1)
    }
}

@Composable
private fun EditorStatus(fileName: String, line: Int, column: Int) {
    Row(
        Modifier.fillMaxWidth().background(BlueInk).padding(horizontal = 12.dp, vertical = 4.dp),
        horizontalArrangement = Arrangement.SpaceBetween,
        verticalAlignment = Alignment.CenterVertically,
    ) {
        val language = when (fileName.substringAfterLast('.').lowercase()) {
            "txt" -> "Text"
            "md" -> "Markdown"
            "py" -> "MicroPython"
            "ino" -> "Arduino C++"
            "c" -> "Arduino C"
            "h" -> "C/C++ header"
            "hpp" -> "C++ header"
            "s" -> "AVR assembly"
            "html", "htm" -> "HTML"
            "css" -> "CSS"
            "js" -> "JavaScript"
            "json" -> "JSON"
            else -> "C++"
        }
        Text(language, color = FlasherMint, style = MaterialTheme.typography.labelSmall)
        Text(
            "Ln $line, Col $column",
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            style = MaterialTheme.typography.labelSmall,
            fontFamily = FontFamily.Monospace,
        )
    }
}
