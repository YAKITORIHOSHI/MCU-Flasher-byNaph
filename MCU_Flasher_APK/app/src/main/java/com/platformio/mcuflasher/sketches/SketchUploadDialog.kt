package com.platformio.mcuflasher.sketches

import android.content.ClipData
import android.content.ClipboardManager
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Icon
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.runtime.snapshotFlow
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.unit.dp
import com.platformio.mcuflasher.FlashController
import com.platformio.mcuflasher.FlashPhase
import com.platformio.mcuflasher.FlashState
import com.platformio.mcuflasher.R
import com.platformio.mcuflasher.RestartStatus
import com.platformio.mcuflasher.UsbBridge
import com.platformio.mcuflasher.ui.GlassButton
import com.platformio.mcuflasher.ui.GlassDialog
import com.platformio.mcuflasher.ui.GlassMenu
import com.platformio.mcuflasher.ui.GlassMenuOption
import com.platformio.mcuflasher.ui.GlassNotice
import com.platformio.mcuflasher.ui.glassSheet
import com.platformio.mcuflasher.ui.smokedGlass
import com.platformio.mcuflasher.ui.theme.FlasherMint

@Composable
internal fun BuildOutputDialog(state: FlashState, stale: Boolean, onDismiss: () -> Unit) {
    val compiling = state.phase == FlashPhase.COMPILING
    val context = LocalContext.current
    GlassDialog(
        title = "Build Console",
        onDismiss = onDismiss,
        expanded = true,
        dismissible = !compiling,
        actions = {
            TextButton(
                onClick = {
                    context.getSystemService(ClipboardManager::class.java)
                        ?.setPrimaryClip(ClipData.newPlainText("Build Console", state.buildOutput))
                },
                enabled = state.buildOutput.isNotEmpty(),
            ) { Text("Copy log") }
            GlassButton("Close", onDismiss, enabled = !compiling)
        },
    ) {
        GlassNotice(if (stale) "Sketch changed. Compile again." else state.buildMessage, state.buildFailed)
        Box(Modifier.fillMaxWidth().height(4.dp)) {
            if (compiling) LinearProgressIndicator(Modifier.fillMaxWidth())
        }
        BuildTranscript(state.buildOutput, Modifier.weight(1f).fillMaxWidth())
    }
}

@Composable
private fun BuildTranscript(output: String, modifier: Modifier) {
    val lines = remember(output) { output.trimEnd('\n').lines() }
    val scroll = rememberLazyListState()
    var follow by remember { mutableStateOf(true) }
    LaunchedEffect(scroll) {
        snapshotFlow { scroll.isScrollInProgress }.collect { scrolling ->
            if (!scrolling) follow = !scroll.canScrollForward
        }
    }
    LaunchedEffect(output) {
        if (follow && !scroll.isScrollInProgress) scroll.scrollToItem(lines.lastIndex)
    }
    SelectionContainer(modifier.smokedGlass(RoundedCornerShape(13.dp))) {
        LazyColumn(
            state = scroll,
            modifier = Modifier.fillMaxWidth(),
            contentPadding = PaddingValues(12.dp),
        ) {
            items(lines) { line ->
                Text(line, fontFamily = FontFamily.Monospace, style = MaterialTheme.typography.bodySmall)
            }
        }
    }
}

@Composable
internal fun SketchUploadDialog(
    state: FlashState,
    controller: FlashController,
    buildMatches: Boolean,
    notifications: Boolean,
    enableNotifications: () -> Unit,
    upload: () -> Unit,
    onDismiss: () -> Unit,
) {
    val canUseUsb = state.canUseUsb && notifications
    val canUpload = canUseUsb && buildMatches
    val monitoring = state.phase == FlashPhase.MONITORING
    if (state.board == null) return
    GlassDialog(
        title = if (monitoring) "Serial monitor" else "Upload sketch",
        onDismiss = onDismiss,
        dismissible = !state.uploadRunning,
        actions = {
            TextButton(onClick = onDismiss, enabled = !state.uploadRunning) { Text("Close") }
            if (!monitoring) {
                GlassButton("Upload", upload, enabled = canUpload, primary = true, icon = R.drawable.ic_glass_upload)
            }
        },
    ) {
        UploadContent(
            state = state,
            buildMatches = buildMatches,
            canUpload = canUpload,
            notifications = notifications,
            enableNotifications = enableNotifications,
            select = controller::select,
            grantAccess = controller::requestAccess,
        ) {
            MonitorControls(
                state = state,
                available = canUseUsb,
                setBaud = controller::setMonitorBaud,
                openMonitor = controller::openMonitor,
                stopMonitor = controller::stopMonitor,
                checkRestart = controller::checkRestart,
            )
        }
    }
}

@Composable
private fun UploadContent(
    state: FlashState,
    buildMatches: Boolean,
    canUpload: Boolean,
    notifications: Boolean,
    enableNotifications: () -> Unit,
    select: (UsbBridge) -> Unit,
    grantAccess: () -> Unit,
    monitorControls: @Composable () -> Unit,
) {
    val board = state.board ?: return
    val monitoring = state.phase == FlashPhase.MONITORING
    Row(
        Modifier.fillMaxWidth().glassSheet(RoundedCornerShape(14.dp)).padding(12.dp),
        horizontalArrangement = Arrangement.spacedBy(10.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Icon(painterResource(R.drawable.ic_glass_devices), contentDescription = null, tint = FlasherMint)
        Column(Modifier.weight(1f)) {
            Text(board.title, style = MaterialTheme.typography.titleMedium)
            Text(
                if (monitoring) "${state.monitorBaud} baud" else "${board.uploadBaud} baud upload",
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
    }
    if (!buildMatches && !state.busy) {
        GlassNotice("Compile the current sketch for this board to upload it.")
    }
    if (state.interrupted) {
        GlassNotice("The previous upload may be incomplete. Reconnect the board and upload again.", failed = true)
    }
    if (!monitoring && !state.uploadRunning) {
        if (canUpload) {
            GlassNotice(
                when {
                    board.buildBoard == "AVR_PRO" ->
                        "Use a USB-serial adapter that matches the board's voltage, with DTR connected for automatic reset."
                    board.isAvr -> "Upload resets the board to start its bootloader."
                    else -> "Hold BOOT, press and release EN, then release BOOT before uploading."
                },
            )
        }
        UsbDevices(state, select, grantAccess)
        if (state.accessGranted && !notifications) {
            GlassButton("Enable upload notifications", enableNotifications)
        }
    }
    GlassNotice(state.message, state.failed)
    if (state.phase == FlashPhase.CONNECTING) LinearProgressIndicator(Modifier.fillMaxWidth())
    if (state.phase == FlashPhase.FLASHING) {
        val total = state.compiled?.images?.sumOf { it.bytes.size } ?: 0
        if (total > 0) {
            LinearProgressIndicator(
                progress = { (state.writtenBytes.toFloat() / total).coerceIn(0f, 1f) },
                modifier = Modifier.fillMaxWidth(),
            )
            Text("${state.writtenBytes} of $total bytes", style = MaterialTheme.typography.bodySmall)
        }
    }
    if (!state.uploadRunning && (state.accessGranted || monitoring)) monitorControls()
    val restartMessage = when (state.restart) {
        RestartStatus.READY -> if (board.isAvr) "Listening for sketch output." else "Release BOOT and press EN to run the sketch."
        RestartStatus.WAITING_FOR_OUTPUT -> "Waiting for serial output…"
        RestartStatus.NO_OUTPUT -> "No serial output received. Check the monitor baud and reset the board."
        RestartStatus.SERIAL_RECEIVED -> "Serial output received."
        RestartStatus.DOWNLOAD_MODE -> "Release BOOT and press EN again."
        else -> ""
    }
    GlassNotice(restartMessage)
    if (state.serial.isNotEmpty()) OutputText(state.serial)
}

@Composable
private fun UsbDevices(state: FlashState, select: (UsbBridge) -> Unit, grantAccess: () -> Unit) {
    Column(
        Modifier.fillMaxWidth().glassSheet(RoundedCornerShape(16.dp)).padding(11.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
            Icon(painterResource(R.drawable.ic_glass_usb), contentDescription = null, tint = FlasherMint, modifier = Modifier.size(18.dp))
            Text("USB device", style = MaterialTheme.typography.titleSmall)
        }
        if (!state.usbHost) {
            GlassNotice("Connect using a phone or tablet with USB host support.", failed = true)
            return@Column
        }
        if (state.devices.isEmpty()) {
            Text(
                if (state.board?.isAvr == true) "Connect the board with a USB data cable and OTG."
                else "Connect the CP210x bridge with a USB data cable and OTG.",
                style = MaterialTheme.typography.bodyMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        } else {
            Column(Modifier.selectableGroup(), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                for (bridge in state.devices) {
                    val selected = bridge == state.selected
                    val shape = RoundedCornerShape(11.dp)
                    Row(
                        Modifier.fillMaxWidth().heightIn(min = 48.dp).smokedGlass(shape)
                            .background(if (selected) FlasherMint.copy(alpha = 0.10f) else Color.Transparent)
                            .selectable(
                                selected = selected, enabled = !state.busy, role = Role.RadioButton,
                                onClick = { select(bridge) },
                            ).padding(end = 10.dp, top = 4.dp, bottom = 4.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Box(Modifier.size(44.dp), contentAlignment = Alignment.Center) {
                            RadioButton(selected = selected, onClick = null, enabled = !state.busy)
                        }
                        Column(Modifier.weight(1f)) {
                            Text(bridge.label, style = MaterialTheme.typography.titleSmall)
                            Text(
                                "%04X:%04X  ·  USB #%d".format(bridge.vendor, bridge.product, bridge.id),
                                style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant,
                            )
                        }
                    }
                }
            }
        }
        if (state.selected != null && !state.accessGranted) {
            GlassButton(
                if (state.permissionPending) "Waiting for Android…" else "Grant USB access",
                grantAccess, enabled = !state.busy && !state.permissionPending,
                modifier = Modifier.fillMaxWidth(),
            )
        }
    }
}

@Composable
private fun MonitorControls(
    state: FlashState,
    available: Boolean,
    setBaud: (Int) -> Unit,
    openMonitor: () -> Unit,
    stopMonitor: () -> Unit,
    checkRestart: () -> Unit,
) {
    var choosingBaud by remember { mutableStateOf(false) }
    FlowRow(
        horizontalArrangement = Arrangement.spacedBy(8.dp),
        verticalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        if (state.phase == FlashPhase.MONITORING) {
            GlassButton("Close monitor", stopMonitor)
            if (state.restart != RestartStatus.NONE && state.restart != RestartStatus.WAITING_FOR_OUTPUT) {
                GlassButton("Wait for output", checkRestart)
            }
        } else {
            Box {
                GlassButton(
                    "${state.monitorBaud} baud", { choosingBaud = true }, enabled = !state.busy,
                    icon = R.drawable.ic_glass_chevron_down,
                )
                GlassMenu(choosingBaud, { choosingBaud = false }) {
                    for (baud in FlashController.MONITOR_BAUDS) {
                        GlassMenuOption(
                            "$baud baud", baud == state.monitorBaud,
                            onClick = {
                                choosingBaud = false
                                setBaud(baud)
                            },
                        )
                    }
                }
            }
            GlassButton("Serial monitor", openMonitor, enabled = available, icon = R.drawable.ic_glass_serial)
        }
    }
}

@Composable
private fun OutputText(output: String) {
    val scroll = rememberScrollState()
    LaunchedEffect(output) { scroll.scrollTo(scroll.maxValue) }
    Box(Modifier.fillMaxWidth().smokedGlass(RoundedCornerShape(13.dp))) {
        SelectionContainer {
            Text(
                output,
                modifier = Modifier.fillMaxWidth().heightIn(max = 245.dp).verticalScroll(scroll).padding(12.dp),
                fontFamily = FontFamily.Monospace,
                style = MaterialTheme.typography.bodySmall,
            )
        }
    }
}
