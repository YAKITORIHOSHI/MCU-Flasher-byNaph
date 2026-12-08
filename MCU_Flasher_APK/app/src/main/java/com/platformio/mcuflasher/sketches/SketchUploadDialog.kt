package com.platformio.mcuflasher.sketches

import android.content.ClipData
import android.content.ClipboardManager
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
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
import androidx.compose.runtime.DisposableEffect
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
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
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
internal fun BuildOutputDialog(state: FlashState, stale: Boolean, cancelCompile: () -> Unit, onDismiss: () -> Unit) {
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
            // One button: Cancel while the compile runs, Close once it has finished or failed.
            if (compiling) {
                GlassButton(if (state.buildCancelling) "Cancelling…" else "Cancel", cancelCompile, enabled = !state.buildCancelling)
            } else {
                GlassButton("Close", onDismiss)
            }
        },
    ) {
        GlassNotice(if (stale) "Sketch changed. Compile again." else state.buildMessage, state.buildFailed)
        Box(Modifier.fillMaxWidth().height(4.dp)) {
            if (compiling) LinearProgressIndicator(Modifier.fillMaxWidth())
        }
        BuildTranscript(state.buildOutput, Modifier.weight(1f).fillMaxWidth())
    }
}

/** A log that follows its newest line until the user scrolls up; only the lines on screen are laid out. */
@Composable
internal fun BuildTranscript(output: String, modifier: Modifier, placeholder: String = "") {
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
        if (output.isEmpty() && placeholder.isNotEmpty()) {
            Text(
                placeholder, Modifier.padding(12.dp), style = MaterialTheme.typography.bodySmall,
                fontFamily = FontFamily.Monospace, color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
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
    notifications: Boolean,
    enableNotifications: () -> Unit,
    upload: () -> Unit,
    showBuildLog: () -> Unit,
    onDismiss: () -> Unit,
) {
    if (state.board == null) return
    // The serial monitor runs while this dialog is open; Upload closes it for the write and reopens it after.
    DisposableEffect(controller, notifications) {
        controller.setMonitorOpen(true)
        onDispose { controller.setMonitorOpen(false) }
    }
    val compiling = state.uploadQueued && state.phase == FlashPhase.COMPILING
    GlassDialog(
        title = "Upload sketch",
        onDismiss = onDismiss,
        expanded = true,
        dismissible = !state.uploadRunning,
        actions = {
            if (state.failed && state.buildFailed && !state.busy) {
                TextButton(onClick = showBuildLog) { Text("Build log") }
            }
            TextButton(onClick = onDismiss, enabled = !state.uploadRunning) { Text("Close") }
            // Cancel stops only the compile that Upload started; a write is never cut off.
            if (compiling) {
                GlassButton(
                    if (state.buildCancelling) "Cancelling…" else "Cancel", controller::cancelCompile,
                    enabled = !state.buildCancelling,
                )
            } else {
                GlassButton(
                    if (state.uploadRunning) "Uploading…" else "Upload", upload,
                    enabled = state.canUpload && notifications, primary = true, icon = R.drawable.ic_glass_upload,
                )
            }
        },
    ) {
        BoxWithConstraints(Modifier.weight(1f).fillMaxWidth()) {
            // The serial monitor keeps at least half the dialog; the upload controls scroll when they need more.
            val controlsHeight = maxHeight / 2
            Column(Modifier.fillMaxSize(), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Column(
                    Modifier.fillMaxWidth().heightIn(max = controlsHeight).verticalScroll(rememberScrollState()),
                    verticalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    UploadContent(
                        state = state,
                        compiling = compiling,
                        notifications = notifications,
                        enableNotifications = enableNotifications,
                        select = controller::select,
                        grantAccess = controller::requestAccess,
                    )
                }
                SerialMonitor(state, controller::setMonitorBaud, Modifier.weight(1f).fillMaxWidth())
            }
        }
    }
}

@Composable
private fun UploadContent(
    state: FlashState,
    compiling: Boolean,
    notifications: Boolean,
    enableNotifications: () -> Unit,
    select: (UsbBridge) -> Unit,
    grantAccess: () -> Unit,
) {
    val board = state.board ?: return
    Row(
        Modifier.fillMaxWidth().glassSheet(RoundedCornerShape(14.dp)).padding(12.dp),
        horizontalArrangement = Arrangement.spacedBy(10.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Icon(painterResource(R.drawable.ic_glass_devices), contentDescription = null, tint = FlasherMint)
        Column(Modifier.weight(1f)) {
            Text(board.title, style = MaterialTheme.typography.titleMedium)
            Text(
                if (state.selected?.espUsb == true) "Native USB upload" else "${board.uploadBaud} baud upload",
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
    }
    if (state.interrupted) {
        GlassNotice("The previous upload may be incomplete. Reconnect the board and upload again.", failed = true)
    }
    if (!state.uploadRunning) {
        if (board.buildBoard == "AVR_PRO") {
            GlassNotice("Use a USB-serial adapter that matches the board's voltage, with DTR connected for automatic reset.")
        }
        UsbDevices(state, select, grantAccess)
        if (state.accessGranted && !notifications) {
            GlassButton("Enable upload notifications", enableNotifications)
        }
    }
    if (compiling) {
        GlassNotice(state.buildMessage)
        LinearProgressIndicator(Modifier.fillMaxWidth())
    } else {
        GlassNotice(state.message, state.failed)
    }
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
}

/** The board's state after a restart, and whether it needs the user's attention. */
private fun restartStatus(state: FlashState): Pair<String, Boolean> {
    val board = state.board ?: return "" to false
    return when (state.restart) {
        // Ready: the bridge has no modem lines to restart the board.
        RestartStatus.READY -> when {
            board.isAvr -> "Listening for sketch output."
            board.isEsp8266 -> "Release FLASH and press RST to run the sketch."
            else -> "Release BOOT and press EN to run the sketch."
        } to false
        RestartStatus.WAITING_FOR_OUTPUT -> "Board restarted. Waiting for serial output…" to false
        RestartStatus.NO_OUTPUT -> "No serial output received. Check the monitor baud and reset the board." to true
        RestartStatus.SERIAL_RECEIVED -> "Receiving serial output." to false
        RestartStatus.DOWNLOAD_MODE ->
            (if (board.isEsp8266) "Release FLASH and press RST again." else "Release BOOT and press EN again.") to true
        RestartStatus.BROWNOUT -> ("The board keeps restarting: its supply voltage drops (brownout). Power it from a " +
            "powered USB hub or its own supply.") to true
        RestartStatus.CRASHING -> "The board keeps restarting: the sketch crashes. The log shows the error." to true
        RestartStatus.NO_FIRMWARE -> "The board keeps restarting without valid firmware. Upload again." to true
        RestartStatus.BOOT_LOOP -> "The board keeps restarting. Check its power and the selected board." to true
        RestartStatus.NONE, RestartStatus.MONITOR_FAILED -> "" to false
    }
}

@Composable
private fun UsbDevices(state: FlashState, select: (UsbBridge) -> Unit, grantAccess: () -> Unit) {
    // The device can change while the monitor runs, never during an upload.
    val choosable = !state.uploadRunning && (state.phase == FlashPhase.READY || state.phase == FlashPhase.MONITORING)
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
                "Connect the board with a USB data cable and OTG.",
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
                                selected = selected, enabled = choosable, role = Role.RadioButton,
                                onClick = { select(bridge) },
                            ).padding(end = 10.dp, top = 4.dp, bottom = 4.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Box(Modifier.size(44.dp), contentAlignment = Alignment.Center) {
                            RadioButton(selected = selected, onClick = null, enabled = choosable)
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
private fun SerialMonitor(state: FlashState, setBaud: (Int) -> Unit, modifier: Modifier) {
    var choosingBaud by remember { mutableStateOf(false) }
    val (status, alarming) = restartStatus(state)
    Column(
        modifier.glassSheet(RoundedCornerShape(16.dp)).padding(10.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
            Icon(painterResource(R.drawable.ic_glass_serial), contentDescription = null, tint = FlasherMint, modifier = Modifier.size(18.dp))
            Column(Modifier.weight(1f)) {
                Text("Serial monitor", style = MaterialTheme.typography.titleSmall)
                if (status.isNotEmpty()) {
                    Text(
                        status,
                        style = MaterialTheme.typography.bodySmall,
                        color = if (alarming) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurfaceVariant,
                        modifier = Modifier.semantics { liveRegion = LiveRegionMode.Polite },
                    )
                }
            }
            Box {
                GlassButton("${state.monitorBaud} baud", { choosingBaud = true }, icon = R.drawable.ic_glass_chevron_down)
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
        }
        BuildTranscript(state.serial, Modifier.weight(1f).fillMaxWidth(), placeholder = "No serial output yet.")
    }
}
