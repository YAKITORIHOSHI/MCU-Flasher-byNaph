package com.platformio.mcuflasher.sketches

import android.Manifest
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.provider.Settings
import androidx.activity.compose.LocalActivity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.annotation.RequiresApi
import android.content.ClipData
import android.content.ClipboardManager
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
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
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.text.input.TextFieldState
import androidx.compose.foundation.text.input.TextObfuscationMode
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedSecureTextField
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.saveable.rememberSaveable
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
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import com.platformio.mcuflasher.FlashController
import com.platformio.mcuflasher.FlashPhase
import com.platformio.mcuflasher.FlashState
import com.platformio.mcuflasher.LineEnding
import com.platformio.mcuflasher.OtaQuestion
import com.platformio.mcuflasher.R
import com.platformio.mcuflasher.RestartStatus
import com.platformio.mcuflasher.UsbBridge
import com.platformio.mcuflasher.ui.GlassButton
import com.platformio.mcuflasher.ui.GlassDialog
import com.platformio.mcuflasher.ui.GlassMenu
import com.platformio.mcuflasher.ui.GlassMenuOption
import com.platformio.mcuflasher.ui.GlassNotice
import com.platformio.mcuflasher.ui.GlassSpinner
import com.platformio.mcuflasher.ui.glassFieldColors
import com.platformio.mcuflasher.ui.glassSheet
import com.platformio.mcuflasher.ui.smokedGlass
import com.platformio.mcuflasher.ui.theme.FlasherMint
import kotlinx.coroutines.delay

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
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
            if (compiling) GlassSpinner(description = "Compiling")
            Box(Modifier.weight(1f)) {
                GlassNotice(if (stale) "Sketch changed. Compile again." else state.buildMessage, state.buildFailed)
            }
        }
        BuildTranscript(state.buildOutput, Modifier.weight(1f).fillMaxWidth())
    }
}

/** A log that follows its newest line until the user scrolls up; only the lines on screen are laid out. */
@Composable
internal fun BuildTranscript(output: String, modifier: Modifier, placeholder: String = "", styled: Boolean = false) {
    // Serial output is styled like the desktop monitor: ANSI colors, log levels and links that open in the browser.
    val lines = remember(output, styled) {
        if (styled) SerialFormatting.lines(output) else output.trimEnd('\n').lines().map(::AnnotatedString)
    }
    val scroll = rememberLazyListState()
    var follow by remember { mutableStateOf(true) }
    LaunchedEffect(scroll) {
        snapshotFlow { scroll.isScrollInProgress }.collect { scrolling ->
            if (!scrolling) follow = !scroll.canScrollForward
        }
    }
    LaunchedEffect(output) {
        if (follow && !scroll.isScrollInProgress && lines.isNotEmpty()) scroll.scrollToItem(lines.lastIndex)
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
    python: Boolean,
    /** This sketch's compile and upload messages, or "" while the console holds another sketch's. */
    log: String,
    notifications: Boolean,
    enableNotifications: () -> Unit,
    upload: () -> Unit,
    /** Opens the board list; the card's board row is tappable while nothing runs. */
    chooseBoard: () -> Unit,
    openMonitor: () -> Unit,
    onDismiss: () -> Unit,
) {
    if (state.board == null) return
    // The board is read while this dialog is open, so it can tell how the sketch starts after the write.
    DisposableEffect(controller, notifications) {
        controller.setMonitorOpen(true)
        onDispose { controller.setMonitorOpen(false) }
    }
    val compiling = state.uploadQueued && state.phase == FlashPhase.COMPILING
    // After a successful upload the upload log stays for 3 s, then the Serial monitor opens; Close stays here.
    val latest by rememberUpdatedState(state)
    var wasRunning by remember { mutableStateOf(state.uploadRunning) }
    var opensIn by remember { mutableIntStateOf(0) }
    LaunchedEffect(state.uploadRunning) {
        val now = latest
        if (now.uploadRunning) opensIn = 0
        else if (wasRunning && !now.failed && (now.verified || now.uploadBytes in 1..now.writtenBytes)) opensIn = 3
        wasRunning = now.uploadRunning
    }
    LaunchedEffect(opensIn) {
        if (opensIn > 0) {
            delay(1_000)
            opensIn -= 1
            if (opensIn == 0 && latest.attached && !latest.uploadRunning) openMonitor()
        }
    }
    GlassDialog(
        title = "Upload sketch",
        onDismiss = onDismiss,
        expanded = true,
        dismissible = !state.uploadRunning,
        status = if (opensIn > 0) {
            {
                GlassSpinner(progress = (3 - opensIn + 1) / 3f, description = "Opening the Serial monitor")
                Text(
                    "Serial monitor in $opensIn s…", style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
        } else null,
        actions = {
            if (state.attached && !state.uploadRunning) {
                TextButton(onClick = openMonitor) { Text("Serial monitor") }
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
                    // Only a USB session runs as a foreground service with its notification.
                    enabled = state.canUpload && (notifications || state.wifiSelected != null),
                    primary = true, icon = R.drawable.ic_glass_upload,
                )
            }
        },
    ) {
        BoxWithConstraints(Modifier.weight(1f).fillMaxWidth()) {
            // The compile and upload log keeps at least half the dialog; the upload controls scroll when they need more.
            val controlsHeight = maxHeight / 2
            Column(Modifier.fillMaxSize(), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Column(
                    Modifier.fillMaxWidth().heightIn(max = controlsHeight).verticalScroll(rememberScrollState()),
                    verticalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    UploadContent(
                        state, compiling, notifications, enableNotifications, controller,
                        holding = opensIn > 0, chooseBoard = chooseBoard, python = python,
                    )
                }
                BuildTranscript(log, Modifier.weight(1f).fillMaxWidth(), placeholder = "Compile and upload messages appear here.")
            }
        }
    }
    state.otaQuestion?.let { OtaQuestionDialog(it, controller::answerOta) }
}

/** The board's output, and Send, over USB or the sketch's Wi-Fi command server. */
@Composable
internal fun SerialMonitorDialog(
    state: FlashState,
    controller: FlashController,
    python: Boolean,
    notifications: Boolean,
    enableNotifications: () -> Unit,
    onDismiss: () -> Unit,
) {
    if (state.board == null) return
    DisposableEffect(controller, notifications) {
        controller.setMonitorOpen(true)
        onDispose { controller.setMonitorOpen(false) }
    }
    GlassDialog(
        title = "Serial monitor",
        onDismiss = onDismiss,
        expanded = true,
        actions = { GlassButton("Close", onDismiss) },
    ) {
        BoxWithConstraints(Modifier.weight(1f).fillMaxWidth()) {
            // The log keeps at least two thirds of the dialog; the board choice scrolls when it needs more.
            val controlsHeight = maxHeight / 3
            Column(Modifier.fillMaxSize(), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Column(
                    Modifier.fillMaxWidth().heightIn(max = controlsHeight).verticalScroll(rememberScrollState()),
                    verticalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    BoardDevices(state, controller)
                    if (state.wifiSelected == null && state.accessGranted && !notifications) {
                        GlassButton("Enable notifications for the monitor", enableNotifications)
                    }
                    if (state.failed) GlassNotice(state.message, failed = true)
                }
                SerialMonitor(state, controller, python, Modifier.weight(1f).fillMaxWidth())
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
    controller: FlashController,
    /** The upload just succeeded: its view stays as it was until the Serial monitor opens. */
    holding: Boolean,
    chooseBoard: () -> Unit,
    python: Boolean,
) {
    val board = state.board ?: return
    val wifi = state.wifiSelected
    val settled = !state.uploadRunning && !holding
    // The board can change while the card only listens to the board (the monitor), never during a compile or write.
    val canChangeBoard = settled && !state.uploadQueued &&
        (state.phase == FlashPhase.READY || state.phase == FlashPhase.MONITORING)
    Row(
        Modifier.fillMaxWidth().glassSheet(RoundedCornerShape(14.dp))
            .clickable(enabled = canChangeBoard, role = Role.Button, onClickLabel = "Change board", onClick = chooseBoard)
            .padding(12.dp),
        horizontalArrangement = Arrangement.spacedBy(10.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Icon(painterResource(R.drawable.ic_glass_devices), contentDescription = null, tint = FlasherMint)
        Column(Modifier.weight(1f)) {
            Text(board.title, style = MaterialTheme.typography.titleMedium)
            Text(
                when {
                    python -> "MicroPython upload over USB"
                    wifi != null -> "Wi-Fi upload (ArduinoOTA) to ${wifi.address}"
                    state.selected?.espUsb == true -> "Native USB upload"
                    // The firmware's own speed: a sketch's Flavour may change the board's.
                    else -> "${state.compiled?.takeIf { it.board == board }?.tuning?.uploadBaud ?: board.uploadBaud} baud upload"
                },
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
        if (canChangeBoard) {
            Text("Change", style = MaterialTheme.typography.labelLarge, color = FlasherMint)
        }
    }
    if (state.interrupted) {
        GlassNotice("The previous upload may be incomplete. Reconnect the board and upload again.", failed = true)
    }
    if (settled) {
        if (board.buildBoard == "AVR_PRO" && wifi == null) {
            GlassNotice("Use a USB-serial adapter that matches the board's voltage, with DTR connected for automatic reset.")
        }
        BoardDevices(state, controller)
        if (wifi == null && state.accessGranted && !notifications) {
            GlassButton("Enable upload notifications", enableNotifications)
        }
    }
    val progress = state.uploadBytes.takeIf { state.phase == FlashPhase.FLASHING && it > 0 }
        ?.let { (state.writtenBytes.toFloat() / it).coerceIn(0f, 1f) }
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
        if (compiling || state.phase == FlashPhase.CONNECTING || progress != null) {
            GlassSpinner(progress = progress, size = 18.dp, description = if (compiling) "Compiling" else "Uploading")
        }
        Box(Modifier.weight(1f)) {
            if (compiling) GlassNotice(state.buildMessage) else GlassNotice(state.message, state.failed)
        }
    }
    if (settled) {
        val (status, alarming) = restartStatus(state)
        GlassNotice(status, alarming)
    }
    if (progress != null) {
        Text(
            "${(progress * 100).toInt()}%  ·  ${state.writtenBytes} of ${state.uploadBytes} bytes",
            style = MaterialTheme.typography.bodySmall,
        )
    }
}

/** The board's state after a restart, and whether it needs the user's attention. */
private fun restartStatus(state: FlashState): Pair<String, Boolean> {
    val board = state.board ?: return "" to false
    if (state.wifiSelected != null) return "" to false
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
        RestartStatus.CRASHING -> "The board keeps restarting: the sketch crashes. The Serial monitor shows the error." to true
        RestartStatus.CRASHED -> "The sketch crashed and the board restarted. The Serial monitor shows the error." to true
        RestartStatus.NO_FIRMWARE -> "The board keeps restarting without valid firmware. Upload again." to true
        RestartStatus.BOOT_LOOP -> "The board keeps restarting. Check its power and the selected board." to true
        RestartStatus.NONE, RestartStatus.MONITOR_FAILED -> "" to false
    }
}

/** The USB devices attached to the phone, then the boards on its Wi-Fi network. */
@Composable
private fun BoardDevices(state: FlashState, controller: FlashController) {
    UsbDevices(state, controller::select, controller::requestAccess)
    if (state.board?.supportsOta == true) WifiBoards(state, controller)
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
                    DeviceRow(
                        bridge.label, "%04X:%04X  ·  USB #%d".format(bridge.vendor, bridge.product, bridge.id),
                        selected = bridge == state.selected, enabled = choosable,
                    ) { select(bridge) }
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
private fun WifiBoards(state: FlashState, controller: FlashController) {
    val choosable = !state.uploadRunning && (state.phase == FlashPhase.READY || state.phase == FlashPhase.MONITORING)
    var addingAddress by rememberSaveable { mutableStateOf(false) }
    Column(
        Modifier.fillMaxWidth().glassSheet(RoundedCornerShape(16.dp)).padding(11.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
            Icon(painterResource(R.drawable.ic_glass_wifi), contentDescription = null, tint = FlasherMint, modifier = Modifier.size(18.dp))
            Text("Wi-Fi (OTA)", style = MaterialTheme.typography.titleSmall, modifier = Modifier.weight(1f))
            if (state.wifiSearching) {
                GlassSpinner(Modifier.padding(horizontal = 12.dp), description = "Looking for boards")
            } else {
                TextButton(onClick = { controller.findWifiBoards() }, enabled = choosable) { Text("Refresh") }
            }
            GlassButton("Manual", { addingAddress = true }, enabled = choosable, compact = true)
        }
        if (!state.localNetwork && Build.VERSION.SDK_INT >= 37) {
            LocalNetworkAccess(controller)
            return@Column
        }
        if (state.wifiBoards.isEmpty()) {
            Text(
                if (state.wifiSearching) "Looking for boards on this Wi-Fi network…"
                else "No board answered. It must share this Wi-Fi network and run a sketch with ArduinoOTA.",
                style = MaterialTheme.typography.bodyMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        } else {
            Column(Modifier.selectableGroup(), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                for (target in state.wifiBoards) {
                    val detail = listOfNotNull(
                        target.address, target.board.takeIf(String::isNotEmpty),
                        "password".takeIf { target.auth }, "typed in".takeIf { target.typed },
                    ).joinToString("  ·  ")
                    DeviceRow(target.label, detail, selected = target == state.wifiSelected, enabled = choosable) {
                        controller.selectWifi(target)
                    }
                }
            }
        }
    }
    if (addingAddress) WifiAddressDialog(controller) { addingAddress = false }
}

/** A board that mDNS does not find, typed by its IPv4 address. */
@Composable
private fun WifiAddressDialog(controller: FlashController, onDismiss: () -> Unit) {
    var address by rememberSaveable { mutableStateOf("") }
    var refused by rememberSaveable { mutableStateOf(false) }
    val add = { if (controller.addWifiBoard(address)) onDismiss() else refused = true }
    GlassDialog(
        title = "Add IP manually",
        onDismiss = onDismiss,
        actions = {
            TextButton(onClick = onDismiss) { Text("Cancel") }
            GlassButton("Add", add, enabled = address.isNotBlank(), primary = true, compact = true)
        },
    ) {
        OutlinedTextField(
            value = address,
            onValueChange = {
                address = it
                refused = false
            },
            modifier = Modifier.fillMaxWidth(),
            label = { Text("Board IP address") },
            placeholder = { Text("192.168.1.50") },
            supportingText = {
                Text(
                    if (refused) "Enter the board's IPv4 address, such as 192.168.1.50."
                    else "The board must share this Wi-Fi network and run a sketch with ArduinoOTA.",
                )
            },
            isError = refused,
            singleLine = true,
            colors = glassFieldColors(),
            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri, imeAction = ImeAction.Done),
            keyboardActions = KeyboardActions(onDone = { add() }),
        )
    }
}

/** Android 17 lets the app reach boards on the Wi-Fi network only once the user allows it. */
@RequiresApi(37)
@Composable
private fun LocalNetworkAccess(controller: FlashController) {
    val activity = LocalActivity.current
    var blocked by rememberSaveable { mutableStateOf(false) }
    val request = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        // Android stops asking after repeated refusals; the app's settings page still can grant it.
        blocked = !granted && activity?.shouldShowRequestPermissionRationale(Manifest.permission.ACCESS_LOCAL_NETWORK) == false
        controller.refreshDevices()
    }
    Text(
        "Allow local network access to find boards on this Wi-Fi network and upload to them.",
        style = MaterialTheme.typography.bodyMedium,
        color = MaterialTheme.colorScheme.onSurfaceVariant,
    )
    GlassButton(
        if (blocked) "Open app settings" else "Allow local network access",
        {
            if (blocked) {
                activity?.startActivity(
                    Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.fromParts("package", activity.packageName, null)),
                )
            } else {
                request.launch(Manifest.permission.ACCESS_LOCAL_NETWORK)
            }
        },
        modifier = Modifier.fillMaxWidth(),
    )
}

@Composable
private fun DeviceRow(title: String, detail: String, selected: Boolean, enabled: Boolean, choose: () -> Unit) {
    val shape = RoundedCornerShape(11.dp)
    Row(
        Modifier.fillMaxWidth().heightIn(min = 48.dp).smokedGlass(shape)
            .background(if (selected) FlasherMint.copy(alpha = 0.10f) else Color.Transparent)
            .selectable(selected = selected, enabled = enabled, role = Role.RadioButton, onClick = choose)
            .padding(end = 10.dp, top = 4.dp, bottom = 4.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Box(Modifier.size(44.dp), contentAlignment = Alignment.Center) {
            RadioButton(selected = selected, onClick = null, enabled = enabled)
        }
        Column(Modifier.weight(1f)) {
            Text(title, style = MaterialTheme.typography.titleSmall)
            Text(detail, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
    }
}

@Composable
private fun SerialMonitor(state: FlashState, controller: FlashController, python: Boolean, modifier: Modifier) {
    var choosingBaud by remember { mutableStateOf(false) }
    var choosingEnding by remember { mutableStateOf(false) }
    var command by rememberSaveable { mutableStateOf("") }
    val wifi = state.wifiSelected != null
    val (status, alarming) = if (wifi) state.wifiStatus to false else restartStatus(state)
    val send = {
        if (state.canSend) {
            controller.sendSerial(command)
            command = ""
        }
    }
    Column(
        modifier.glassSheet(RoundedCornerShape(16.dp)).padding(10.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
            Icon(painterResource(R.drawable.ic_glass_serial), contentDescription = null, tint = FlasherMint, modifier = Modifier.size(18.dp))
            Column(Modifier.weight(1f)) {
                Text(if (wifi) "Board output over Wi-Fi" else "Board output", style = MaterialTheme.typography.titleSmall)
                if (status.isNotEmpty()) {
                    Text(
                        status,
                        style = MaterialTheme.typography.bodySmall,
                        color = if (alarming) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurfaceVariant,
                        modifier = Modifier.semantics { liveRegion = LiveRegionMode.Polite },
                    )
                }
            }
            // A Wi-Fi link has no baud rate.
            if (!wifi) {
                Box {
                    GlassButton("${state.monitorBaud} baud", { choosingBaud = true }, icon = R.drawable.ic_glass_chevron_down, compact = true)
                    GlassMenu(choosingBaud, { choosingBaud = false }) {
                        for (baud in FlashController.MONITOR_BAUDS) {
                            GlassMenuOption(
                                "$baud baud", baud == state.monitorBaud,
                                onClick = {
                                    choosingBaud = false
                                    controller.setMonitorBaud(baud)
                                },
                            )
                        }
                    }
                }
            }
        }
        Row(
            Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
            horizontalArrangement = Arrangement.spacedBy(6.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            GlassButton("Clear", controller::clearSerial, enabled = state.serial.isNotEmpty(), compact = true)
            // The modem lines exist only on a USB connection.
            if (!wifi) {
                val live = state.phase == FlashPhase.MONITORING
                GlassButton("RST", { controller.pulse(FlashController.ModemSignal.RESET) }, enabled = live, compact = true)
                GlassButton("DTR", { controller.pulse(FlashController.ModemSignal.DTR) }, enabled = live, compact = true)
                // Stops the running program, so the board answers at MicroPython's >>> prompt.
                if (python) GlassButton("Ctrl+C", controller::interrupt, enabled = live, compact = true)
            }
        }
        BuildTranscript(state.serial, Modifier.weight(1f).fillMaxWidth(), placeholder = "No serial output yet.", styled = true)
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
            OutlinedTextField(
                value = command,
                onValueChange = { command = it },
                modifier = Modifier.weight(1f),
                placeholder = { Text("Send to the board") },
                singleLine = true,
                colors = glassFieldColors(),
                keyboardOptions = KeyboardOptions(imeAction = ImeAction.Send),
                keyboardActions = KeyboardActions(onSend = { send() }),
            )
            Box {
                GlassButton(state.lineEnding.label, { choosingEnding = true }, compact = true)
                GlassMenu(choosingEnding, { choosingEnding = false }) {
                    for (ending in LineEnding.entries) {
                        GlassMenuOption(
                            ending.label, ending == state.lineEnding,
                            onClick = {
                                choosingEnding = false
                                controller.setLineEnding(ending)
                            },
                        )
                    }
                }
            }
            GlassButton("Send", send, enabled = state.canSend && command.isNotEmpty(), primary = true, compact = true)
        }
    }
}

/** What a Wi-Fi upload asks: the board's OTA password, or whether to send a sketch without ArduinoOTA. */
@Composable
private fun OtaQuestionDialog(question: OtaQuestion, answer: (String?) -> Unit) {
    val password = remember(question) { TextFieldState() }
    GlassDialog(
        title = if (question.password) "OTA password" else "Check your sketch",
        onDismiss = { answer(null) },
        actions = {
            TextButton(onClick = { answer(null) }) { Text("Cancel") }
            GlassButton(
                if (question.password) "Upload" else "Upload anyway",
                { answer(if (question.password) password.text.toString() else "") },
                enabled = !question.password || password.text.isNotEmpty(), primary = true,
            )
        },
    ) {
        Text(question.message, style = MaterialTheme.typography.bodyMedium)
        if (question.password) {
            OutlinedSecureTextField(
                state = password,
                modifier = Modifier.fillMaxWidth(),
                label = { Text("Password") },
                colors = glassFieldColors(),
                textObfuscationMode = TextObfuscationMode.Hidden,
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password, imeAction = ImeAction.Done),
                onKeyboardAction = { if (password.text.isNotEmpty()) answer(password.text.toString()) },
            )
        }
    }
}
