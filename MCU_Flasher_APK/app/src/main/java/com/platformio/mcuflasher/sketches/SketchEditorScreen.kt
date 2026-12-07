package com.platformio.mcuflasher.sketches

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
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
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.platformio.mcuflasher.FlashController
import com.platformio.mcuflasher.FlashPhase
import com.platformio.mcuflasher.FlashState
import com.platformio.mcuflasher.R
import com.platformio.mcuflasher.compiler.SketchBoard
import com.platformio.mcuflasher.compiler.SketchSource
import com.platformio.mcuflasher.ui.GlassButton
import com.platformio.mcuflasher.ui.GlassDialog
import com.platformio.mcuflasher.ui.GlassIconButton
import com.platformio.mcuflasher.ui.GlassMenu
import com.platformio.mcuflasher.ui.GlassMenuOption
import com.platformio.mcuflasher.ui.GlassNotice
import com.platformio.mcuflasher.ui.glassFieldColors
import com.platformio.mcuflasher.ui.glassSheet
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
    var showLibraries by rememberSaveable { mutableStateOf(false) }
    var showCloudSave by rememberSaveable { mutableStateOf(false) }
    val flash by controller.ui.collectAsStateWithLifecycle()
    val buildMatches = flash.compiled?.matches(document.identity, document.source, flash.board) == true
    val context = LocalContext.current
    var caret by remember(document) { mutableStateOf(document.content.cursor.run { leftLine to leftColumn }) }
    val editor = remember(document) {
        SketchCodeEditor(context).apply {
            setText(document.content, true, null)
            subscribeAlways(SelectionChangeEvent::class.java) { caret = it.left.line to it.left.column }
        }
    }
    DisposableEffect(editor) { onDispose { editor.release() } }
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
        goBack = goBack,
        save = { model.save() },
        pickBoard = controller::selectBoard,
        compile = {
            if (!session.busy && controller.compile(SketchSource(document.identity, document.name.fileName, document.source))) {
                editor.hideSoftInput()
                showBuild = true
            }
        },
        upload = {
            val live = controller.ui.value
            if (!session.busy && (live.canStartOperation || live.phase == FlashPhase.MONITORING)) {
                editor.hideSoftInput()
                controller.refreshDevices()
                showUpload = true
            }
        },
        showOutput = {
            editor.hideSoftInput()
            showBuild = true
        },
        addLibrary = {
            editor.hideSoftInput()
            showLibraries = true
        },
        saveToCloud = {
            if (!session.busy && controller.ui.value.phase == FlashPhase.READY) {
                editor.hideSoftInput()
                model.clearCloudSave()
                showCloudSave = true
            }
        },
    )

    if (showBuild) {
        BuildOutputDialog(
            state = flash,
            stale = flash.compiled != null && !buildMatches,
            onDismiss = { if (controller.ui.value.phase != FlashPhase.COMPILING) showBuild = false },
        )
    }
    if (showUpload) {
        SketchUploadDialog(
            state = flash,
            controller = controller,
            buildMatches = buildMatches,
            notifications = notifications,
            enableNotifications = enableNotifications,
            upload = { controller.upload(document.identity, document.source) },
            onDismiss = { if (!controller.ui.value.uploadRunning) showUpload = false },
        )
    }
    if (showLibraries) ArduinoLibraryDialog(controller, flash, onDismiss = { showLibraries = false })
    if (showCloudSave) {
        CloudSaveDialog(document, session, { model.saveToCloud(document, it) }) {
            if (!session.busy) showCloudSave = false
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
            Text("${document.name.fileName} has unsaved changes.")
            session.error?.let { GlassNotice(it, failed = true) }
        }
    }
}

@Composable
private fun CloudSaveDialog(
    document: SketchDocument,
    session: SketchSession,
    save: (String) -> Unit,
    onDismiss: () -> Unit,
) {
    var name by rememberSaveable { mutableStateOf(document.name.stem) }
    val result = session.cloudSave
    val saved = result?.failed == false
    GlassDialog(
        title = "Save to Cloud",
        onDismiss = onDismiss,
        dismissible = !session.busy,
        actions = {
            if (saved) {
                GlassButton("Close", onDismiss)
            } else {
                TextButton(onClick = onDismiss, enabled = !session.busy) { Text("Cancel") }
                GlassButton(
                    "Save to Cloud", { save(name) }, enabled = !session.busy && name.isNotBlank(),
                    primary = true,
                )
            }
        },
    ) {
        if (!saved) {
            Text("Save a snapshot of ${document.name.fileName} to your account.")
            OutlinedTextField(
                value = name, onValueChange = { name = it }, modifier = Modifier.fillMaxWidth(),
                label = { Text("Cloud sketch name") }, singleLine = true,
                enabled = !session.busy, colors = glassFieldColors(),
            )
        }
        if (session.busy) LinearProgressIndicator(Modifier.fillMaxWidth())
        result?.let { GlassNotice(it.message, it.failed) }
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
    goBack: () -> Unit,
    save: () -> Unit,
    pickBoard: (SketchBoard) -> Unit,
    compile: () -> Unit,
    upload: () -> Unit,
    showOutput: () -> Unit,
    addLibrary: () -> Unit,
    saveToCloud: () -> Unit,
) {
    val canSave = document.dirty && !saving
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
                IconButton(onClick = goBack, enabled = !saving) {
                    Icon(painterResource(R.drawable.ic_sketch_back), contentDescription = "Back to sketches")
                }
                Column(Modifier.weight(1f).padding(horizontal = 4.dp, vertical = 4.dp)) {
                    Text(
                        document.name.fileName,
                        style = if (compact) MaterialTheme.typography.titleMedium else MaterialTheme.typography.titleLarge,
                        fontFamily = FontFamily.Monospace,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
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
                GlassIconButton(
                    R.drawable.ic_glass_console, "Build Console", showOutput,
                    enabled = flash.buildDocument === document.identity,
                )
                SketchActionsMenu(
                    flash = flash,
                    enabled = !saving,
                    compact = compact,
                    pickBoard = pickBoard,
                    compile = compile,
                    upload = upload,
                    addLibrary = addLibrary,
                    saveToCloud = saveToCloud,
                    editActions = if (headerOnly) {
                        { close ->
                            DropdownMenuItem(text = { Text("Undo") }, enabled = document.canUndo && !saving, onClick = {
                                close()
                                editor.undo()
                            })
                            DropdownMenuItem(text = { Text("Redo") }, enabled = document.canRedo && !saving, onClick = {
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
            if (!compact) {
                SketchBuildActions(flash, !saving, pickBoard, compile, upload)
            }
            error?.let {
                Box(Modifier.fillMaxWidth().heightIn(max = 64.dp).verticalScroll(rememberScrollState())) {
                    GlassNotice(it, failed = true)
                }
            }
            Column(Modifier.weight(1f).fillMaxWidth().smokedGlass()) {
                if (!headerOnly) {
                    EditorTools(
                        editor, document.canUndo, document.canRedo,
                        enabled = !saving, canSave = canSave, save = save,
                    )
                    HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
                }
                AndroidView(
                    factory = { editor },
                    modifier = Modifier.weight(1f).fillMaxWidth().padding(vertical = 5.dp),
                )
                if (!headerOnly) {
                    HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
                    EditorStatus(caret.first + 1, caret.second + 1)
                }
            }
        }
    }
}

@Composable
private fun SketchBuildActions(
    flash: FlashState,
    enabled: Boolean,
    pickBoard: (SketchBoard) -> Unit,
    compile: () -> Unit,
    upload: () -> Unit,
) {
    var choosingBoard by remember { mutableStateOf(false) }
    Column(Modifier.fillMaxWidth().glassSheet().padding(8.dp)) {
        BoxWithConstraints {
            val fontScale = LocalDensity.current.fontScale
            val stacked = maxWidth < 560.dp * fontScale
            val showButtonIcons = maxWidth >= 284.dp * fontScale
            FlowRow(
                Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
                verticalArrangement = Arrangement.spacedBy(7.dp),
                itemVerticalAlignment = Alignment.CenterVertically,
            ) {
                Box(if (stacked) Modifier.fillMaxWidth() else Modifier.weight(1.6f)) {
                    Row(
                        Modifier.fillMaxWidth().heightIn(min = 48.dp).smokedGlass(RoundedCornerShape(13.dp))
                            .clickable(enabled = enabled && !flash.busy, role = Role.Button) { choosingBoard = true }
                            .padding(horizontal = 11.dp, vertical = 5.dp),
                        horizontalArrangement = Arrangement.spacedBy(9.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Icon(
                            painterResource(R.drawable.ic_glass_devices), contentDescription = null,
                            tint = FlasherMint, modifier = Modifier.size(20.dp),
                        )
                        Column(Modifier.weight(1f)) {
                            Text("Board", style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                            Text(
                                flash.board?.title ?: "Select board",
                                maxLines = 1,
                                overflow = TextOverflow.Ellipsis,
                                style = MaterialTheme.typography.titleSmall,
                            )
                        }
                        Icon(
                            painterResource(R.drawable.ic_glass_chevron_down), contentDescription = null,
                            tint = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.size(18.dp),
                        )
                    }
                    GlassMenu(choosingBoard, { choosingBoard = false }) {
                        for (board in SketchBoard.entries) {
                            GlassMenuOption(
                                board.title, board == flash.board,
                                onClick = {
                                    choosingBoard = false
                                    pickBoard(board)
                                },
                                enabled = enabled && !flash.busy,
                            )
                        }
                    }
                }
                GlassButton(
                    "Compile", compile, Modifier.weight(1f),
                    enabled = enabled && flash.canStartOperation,
                    icon = R.drawable.ic_glass_compile.takeIf { showButtonIcons },
                )
                GlassButton(
                    "Upload", upload, Modifier.weight(1f),
                    enabled = enabled && flash.canStartOperation, primary = true,
                    icon = R.drawable.ic_glass_upload.takeIf { showButtonIcons },
                )
            }
        }
    }
}

@Composable
private fun SketchActionsMenu(
    flash: FlashState,
    enabled: Boolean,
    compact: Boolean,
    pickBoard: (SketchBoard) -> Unit,
    compile: () -> Unit,
    upload: () -> Unit,
    addLibrary: () -> Unit,
    saveToCloud: () -> Unit,
    editActions: (@Composable (close: () -> Unit) -> Unit)?,
) {
    var expanded by remember { mutableStateOf(false) }
    Box {
        GlassIconButton(R.drawable.ic_glass_details, "Sketch actions", { expanded = true })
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
                enabled = enabled && (flash.canStartOperation || flash.phase == FlashPhase.INSTALLING_LIBRARY),
                leadingIcon = { Icon(painterResource(R.drawable.ic_sketch_add), contentDescription = null) },
                onClick = {
                    expanded = false
                    addLibrary()
                },
            )
            DropdownMenuItem(
                text = { Text("Save to Cloud") },
                enabled = enabled && !flash.busy,
                onClick = {
                    expanded = false
                    saveToCloud()
                },
            )
            if (flash.phase == FlashPhase.MONITORING) {
                DropdownMenuItem(text = { Text("Serial monitor") }, onClick = {
                    expanded = false
                    upload()
                })
            }
            if (editActions != null) {
                HorizontalDivider()
                editActions { expanded = false }
            }
            if (compact) {
                HorizontalDivider()
                Text(
                    "Board", Modifier.padding(start = 14.dp, top = 6.dp, bottom = 4.dp),
                    style = MaterialTheme.typography.labelLarge, color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                for (board in SketchBoard.entries) {
                    GlassMenuOption(
                        board.title, board == flash.board,
                        onClick = {
                            expanded = false
                            pickBoard(board)
                        },
                        enabled = enabled && !flash.busy,
                    )
                }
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
) {
    BoxWithConstraints(Modifier.fillMaxWidth().background(BlueInk).padding(horizontal = 3.dp, vertical = 3.dp)) {
        val iconOnlySave = maxWidth < 260.dp * LocalDensity.current.fontScale
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = editor::undo, enabled = enabled && canUndo) {
                Icon(painterResource(R.drawable.ic_sketch_undo), contentDescription = "Undo")
            }
            IconButton(onClick = editor::redo, enabled = enabled && canRedo) {
                Icon(painterResource(R.drawable.ic_sketch_redo), contentDescription = "Redo")
            }
            TabAction(editor, enabled)
            Spacer(Modifier.weight(1f))
            if (iconOnlySave) {
                IconButton(onClick = save, enabled = canSave) {
                    Icon(painterResource(R.drawable.ic_sketch_save), contentDescription = "Save")
                }
            } else {
                GlassButton("Save", save, Modifier.padding(end = 2.dp), enabled = canSave, icon = R.drawable.ic_sketch_save)
            }
        }
    }
}

@Composable
private fun TabAction(editor: SketchCodeEditor, enabled: Boolean) {
    TextButton(
        onClick = editor::indentOrCommitTab,
        enabled = enabled,
        modifier = Modifier.heightIn(min = 48.dp),
        contentPadding = PaddingValues(horizontal = 7.dp),
    ) { Text("Tab") }
}

@Composable
private fun EditorStatus(line: Int, column: Int) {
    Row(
        Modifier.fillMaxWidth().background(BlueInk).padding(horizontal = 12.dp, vertical = 6.dp),
        horizontalArrangement = Arrangement.SpaceBetween,
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text("Arduino C++", color = FlasherMint, style = MaterialTheme.typography.labelSmall)
        Text(
            "Ln $line, Col $column",
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            style = MaterialTheme.typography.labelSmall,
            fontFamily = FontFamily.Monospace,
        )
    }
}
