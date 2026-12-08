package com.platformio.mcuflasher

import android.app.ActivityManager
import android.app.Application
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.PackageManager
import android.hardware.usb.UsbDevice
import android.hardware.usb.UsbManager
import android.net.Uri
import androidx.core.content.ContextCompat
import androidx.core.content.IntentCompat
import androidx.core.content.edit
import androidx.core.net.toUri
import androidx.lifecycle.AndroidViewModel
import com.hoho.android.usbserial.driver.CdcAcmSerialDriver
import com.hoho.android.usbserial.driver.Ch34xSerialDriver
import com.hoho.android.usbserial.driver.Cp21xxSerialDriver
import com.hoho.android.usbserial.driver.FtdiSerialDriver
import com.hoho.android.usbserial.driver.ProlificSerialDriver
import com.hoho.android.usbserial.driver.UsbSerialDriver
import com.hoho.android.usbserial.driver.UsbSerialPort
import com.hoho.android.usbserial.driver.UsbSerialProber
import com.platformio.mcuflasher.compiler.ArduinoLibraries
import com.platformio.mcuflasher.compiler.BoardPackage
import com.platformio.mcuflasher.compiler.CompiledSketch
import com.platformio.mcuflasher.compiler.Esp32Platform
import com.platformio.mcuflasher.compiler.EspPlatform
import com.platformio.mcuflasher.compiler.InstalledLibrary
import com.platformio.mcuflasher.compiler.LibraryCatalog
import com.platformio.mcuflasher.compiler.LibraryRelease
import com.platformio.mcuflasher.compiler.SavedBuild
import com.platformio.mcuflasher.compiler.libraryUpdates
import com.platformio.mcuflasher.compiler.SketchBoard
import com.platformio.mcuflasher.compiler.SketchCompiler
import com.platformio.mcuflasher.compiler.SketchSource
import com.platformio.mcuflasher.compiler.Toolchain
import java.io.File
import java.io.IOException
import java.nio.ByteBuffer
import java.nio.CharBuffer
import java.nio.charset.CodingErrorAction
import java.util.Locale
import java.util.UUID
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicLong
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.CoroutineStart
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull

class FlasherApplication : Application() {
    internal val controller by lazy { FlashController(this) }
}

class FlashViewModel(application: Application) : AndroidViewModel(application) {
    internal val controller = (application as FlasherApplication).controller
}

internal enum class FlashPhase { RESTORING, READY, COMPILING, INSTALLING_LIBRARY, CONNECTING, FLASHING, MONITORING }

internal enum class RestartStatus {
    NONE, READY, WAITING_FOR_OUTPUT, NO_OUTPUT, SERIAL_RECEIVED, DOWNLOAD_MODE, MONITOR_FAILED,
    /** The board keeps restarting ([BootWatch]): a brownout, a crashing sketch, no valid firmware or no cause shown. */
    BROWNOUT, CRASHING, NO_FIRMWARE, BOOT_LOOP;

    val looping get() = this == BROWNOUT || this == CRASHING || this == NO_FIRMWARE || this == BOOT_LOOP
}

internal data class UsbBridge(val path: String, val id: Int, val vendor: Int, val product: Int, val label: String) {
    val espUsb get() = vendor == 0x303a && product == 0x1001
}

internal data class FlashState(
    val usbHost: Boolean,
    val phase: FlashPhase = FlashPhase.RESTORING,
    val devices: List<UsbBridge> = emptyList(),
    val selected: UsbBridge? = null,
    val accessGranted: Boolean = false,
    val permissionPending: Boolean = false,
    val board: SketchBoard? = null,
    val compiled: CompiledSketch? = null,
    val buildDocument: Any? = null,
    val buildMessage: String = "",
    val buildOutput: String = "",
    val buildFailed: Boolean = false,
    val buildCancelling: Boolean = false,
    val message: String = "",
    val failed: Boolean = false,
    val interrupted: Boolean = false,
    val verified: Boolean = false,
    val writtenBytes: Int = 0,
    val restart: RestartStatus = RestartStatus.NONE,
    val serial: String = "",
    val monitorBaud: Int = 115200,
    /** Upload was pressed: the monitor is closing or the sketch is compiling before the write. */
    val uploadQueued: Boolean = false,
) {
    val busy get() = phase != FlashPhase.READY
    val canStartOperation get() = board != null && !busy && !permissionPending
    val uploadRunning get() = uploadQueued || phase == FlashPhase.CONNECTING || phase == FlashPhase.FLASHING
    val usbReady get() = board != null && usbHost && selected != null && accessGranted && !permissionPending
    val canUseUsb get() = !busy && usbReady
    /** Upload closes a running serial monitor itself, and compiles a missing or stale build first. */
    val canUpload get() = usbReady && !uploadQueued && (phase == FlashPhase.READY || phase == FlashPhase.MONITORING)
}

internal data class LibraryBrowserState(
    val releases: List<LibraryRelease> = emptyList(),
    val installed: Map<String, InstalledLibrary> = emptyMap(),
    val loading: Boolean = false,
    val message: String = "",
    val failed: Boolean = false,
)

internal class FlashController(private val app: FlasherApplication) {
    private enum class Operation { UPLOAD, MONITOR }

    private class Work(
        val id: String,
        val bridge: UsbBridge,
        val operation: Operation,
        val board: SketchBoard,
        val build: CompiledSketch?,
    ) {
        val detached = AtomicBoolean()
        val stopping = AtomicBoolean()
        /** The app closed the serial monitor: its end is no failure. */
        val closed = AtomicBoolean()
        val outputDeadline = AtomicLong()
        val boots = BootWatch()
        var started = false
    }

    private val usb = app.getSystemService(UsbManager::class.java)
    private val attempt = FlashAttempt(app)
    private val toolchain = Toolchain(app)
    private val esp32 = Esp32Platform(app)
    private val compiler = SketchCompiler(File(app.cacheDir, "sketch-builds"), toolchain.root, toolchain::run, ::compileJobs)

    /** Compilers to run at once: one per CPU core while free memory lasts, read at each build. */
    private fun compileJobs(): Int {
        val memory = ActivityManager.MemoryInfo()
        app.getSystemService(ActivityManager::class.java).getMemoryInfo(memory)
        // shortcut: 400 MB per compiler is a cautious guess at ESP32's heaviest cc1plus; measure it on phones to tighten.
        val byMemory = (memory.availMem - 512L * 1024 * 1024) / (400L * 1024 * 1024)
        return byMemory.toInt().coerceIn(1, Runtime.getRuntime().availableProcessors())
    }
    private val arduinoLibraries = ArduinoLibraries(app.filesDir, app.cacheDir)
    private val libraryState = MutableStateFlow(LibraryBrowserState())
    val libraries = libraryState.asStateFlow()
    private var catalog: LibraryCatalog? = null
    private var libraryLoad: Job? = null
    private val prefs = app.getSharedPreferences("serial", Context.MODE_PRIVATE)
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    private val worker = Dispatchers.IO.limitedParallelism(1)
    private val state = MutableStateFlow(FlashState(
        usbHost = usb != null && app.packageManager.hasSystemFeature(PackageManager.FEATURE_USB_HOST),
        monitorBaud = prefs.getInt("baud", CONNECT_BAUD).takeIf { it in MONITOR_BAUDS } ?: CONNECT_BAUD,
    ))
    val ui = state.asStateFlow()
    private val permissionAction = "${app.packageName}.USB_PERMISSION"
    private var permissionRequest: PendingIntent? = null
    private var permissionNonce: Uri? = null
    private var work: Work? = null
    private var compileJob: Job? = null
    private var uploadJob: Job? = null
    /** The upload dialog shows the serial monitor, so it reopens whenever the USB device is free. */
    @Volatile private var monitorWanted = false

    init {
        FlashService.ensureChannel(app)
        if (state.value.usbHost) {
            ContextCompat.registerReceiver(app, object : BroadcastReceiver() {
                override fun onReceive(context: Context, intent: Intent) {
                    if (intent.data != permissionNonce) return
                    retirePermissionRequest()
                    val selected = state.value.selected
                    val granted = selected != null && authorized(selected)
                    state.update { it.copy(accessGranted = granted, permissionPending = false,
                        message = if (granted) "USB access granted." else "USB access was denied or the bridge was removed.",
                        failed = !granted) }
                    refreshDevices()
                    openMonitor()
                }
            }, IntentFilter(permissionAction).apply { addDataScheme("mcuflasher") }, ContextCompat.RECEIVER_NOT_EXPORTED)
            ContextCompat.registerReceiver(app, object : BroadcastReceiver() {
                override fun onReceive(context: Context, intent: Intent) {
                    val detached = if (intent.action == UsbManager.ACTION_USB_DEVICE_DETACHED) {
                        IntentCompat.getParcelableExtra(intent, UsbManager.EXTRA_DEVICE, UsbDevice::class.java)
                    } else null
                    refreshDevices(detached)
                }
            }, IntentFilter().apply {
                addAction(UsbManager.ACTION_USB_DEVICE_ATTACHED)
                addAction(UsbManager.ACTION_USB_DEVICE_DETACHED)
            }, ContextCompat.RECEIVER_NOT_EXPORTED)
            refreshDevices()
        }
        scope.launch {
            val interrupted = withContext(worker) { attempt.wasInterrupted() }
            state.update { it.copy(phase = FlashPhase.READY, interrupted = interrupted) }
        }
    }

    fun refreshDevices() = refreshDevices(null)

    private fun refreshDevices(detached: UsbDevice?) {
        val current = state.value
        if (current.board == null || !current.usbHost) return
        val devices = usb?.deviceList?.values.orEmpty().asSequence()
            .filter { detached == null || it.deviceName != detached.deviceName || it.deviceId != detached.deviceId }
            .mapNotNull { device -> driver(device)?.let { device.bridge(it) } }
            .sortedBy { it.id }.toList()
        work?.let {
            if (it.bridge !in devices) it.detached.set(true)
        }
        val selection = current.selected
        val kept = selection != null && selection in devices
        if (selection != null && !kept) retirePermissionRequest()
        // One attached board is chosen for the user; with several, the user picks one.
        val chosen = if (kept) selection else devices.singleOrNull()
        state.update {
            it.copy(devices = devices, selected = chosen,
                accessGranted = if (kept) it.accessGranted && authorized(selection) else chosen != null && authorized(chosen),
                permissionPending = kept && it.permissionPending,
                message = if (selection != null && !kept && !it.busy) "The USB device was disconnected." else it.message)
        }
        if (!kept && chosen != null) openMonitor()
    }

    fun selectBoard(board: SketchBoard) {
        val current = state.value
        if (current.busy || current.board == board) return
        if (current.board?.architecture != board.architecture) {
            libraryLoad?.cancel()
            catalog = null
            libraryState.value = LibraryBrowserState()
        }
        retirePermissionRequest()
        state.update { it.copy(
            board = board, compiled = null, buildDocument = null, devices = emptyList(),
            selected = null, accessGranted = false, permissionPending = false,
            message = "", failed = false, verified = false, writtenBytes = 0,
            restart = RestartStatus.NONE, serial = "",
        ) }
        refreshDevices()
    }

    fun select(bridge: UsbBridge) {
        val current = state.value
        if (bridge !in current.devices || bridge == current.selected || current.uploadRunning) return
        if (current.phase != FlashPhase.READY && current.phase != FlashPhase.MONITORING) return
        retirePermissionRequest()
        state.update { it.copy(selected = bridge, accessGranted = authorized(bridge),
            permissionPending = false, message = "", failed = false) }
        // A running monitor closes, then reopens on the chosen device.
        work?.let(::closeMonitor) ?: openMonitor()
    }

    fun requestAccess() {
        val selected = state.value.selected ?: return
        if (state.value.busy || state.value.permissionPending) return
        val device = attached(selected) ?: run { refreshDevices(); return }
        val intent = Intent(permissionAction).setPackage(app.packageName)
            .setData("mcuflasher://usb/${UUID.randomUUID()}".toUri())
        val callback = PendingIntent.getBroadcast(app, 0, intent, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_ONE_SHOT)
        permissionRequest = callback
        permissionNonce = intent.data
        state.update { it.copy(permissionPending = true, accessGranted = false, message = "", failed = false) }
        try {
            // Android owns the grant. The immutable callback carries our nonce;
            // only hasPermission on the live attachment decides the result.
            usb?.requestPermission(device, callback)
        } catch (_: RuntimeException) {
            retirePermissionRequest()
            state.update { it.copy(permissionPending = false, message = "Android could not request USB access.", failed = true) }
        }
    }

    private fun retirePermissionRequest() {
        permissionRequest?.cancel()
        permissionRequest = null
        permissionNonce = null
    }

    fun loadLibraries() {
        val architecture = state.value.board?.architecture ?: return
        if (catalog?.architecture == architecture || libraryLoad?.isActive == true) return
        libraryState.value = LibraryBrowserState(loading = true, message = "Loading the Arduino library index…")
        libraryLoad = scope.launch {
            try {
                val (loaded, installed) = withContext(Dispatchers.IO) {
                    arduinoLibraries.catalog(architecture) to arduinoLibraries.installed()
                }
                catalog = loaded
                libraryState.value = LibraryBrowserState(loaded.latest, installed)
            } catch (cancelled: CancellationException) {
                throw cancelled
            } catch (failure: Exception) {
                libraryState.value = LibraryBrowserState(
                    failed = true, message = failure.message ?: "Could not load the Arduino library index.",
                )
            }
        }
    }

    /** Installs [release], or updates the installed version of it to [release]. */
    fun installLibrary(release: LibraryRelease) {
        val previous = libraryState.value.installed[release.key]
        if (previous?.version == release.version) return
        changeLibraries("Could not install ${release.name}.") { loaded, status ->
            arduinoLibraries.install(loaded, release, status) to
                if (previous == null) "Installed ${release.name}." else "Updated ${release.name} to ${release.version}."
        }
    }

    fun removeLibrary(key: String) {
        val library = libraryState.value.installed[key] ?: return
        changeLibraries("Could not delete ${library.name}.") { _, _ ->
            arduinoLibraries.remove(key) to "Deleted ${library.name}."
        }
    }

    fun updateLibraries() {
        val updates = libraryState.value.let { libraryUpdates(it.releases, it.installed) }
        if (updates.isEmpty()) return
        changeLibraries("Could not update the libraries.") { loaded, status ->
            var installed = libraryState.value.installed
            updates.forEachIndexed { index, release ->
                status("Updating ${release.name} (${index + 1} of ${updates.size})…")
                installed = arduinoLibraries.install(loaded, release, status)
            }
            installed to "Updated ${updates.size} ${if (updates.size == 1) "library" else "libraries"}."
        }
    }

    /** Runs one change to the installed libraries; builds must compile again afterwards. */
    private fun changeLibraries(
        failure: String,
        change: suspend (LibraryCatalog, (String) -> Unit) -> Pair<Map<String, InstalledLibrary>, String>,
    ) {
        val current = state.value
        val loaded = catalog ?: return
        if (!current.canStartOperation || loaded.architecture != current.board?.architecture) return
        val before = libraryState.value.installed
        state.update { it.copy(phase = FlashPhase.INSTALLING_LIBRARY) }
        scope.launch {
            try {
                val (installed, done) = withContext(worker) {
                    change(loaded) { message -> libraryState.update { it.copy(message = message, failed = false) } }
                }
                libraryState.update { it.copy(installed = installed, message = done, failed = false) }
                state.update {
                    it.copy(compiled = null, buildFailed = false, buildMessage = "Libraries changed. Compile again.")
                }
            } catch (cancelled: CancellationException) {
                throw cancelled
            } catch (error: Exception) {
                // Update all can fail part way, after some libraries changed: show what is installed now.
                val now = withContext(worker) { runCatching { arduinoLibraries.installed() }.getOrDefault(before) }
                libraryState.update { it.copy(installed = now, failed = true, message = error.message ?: failure) }
                if (now != before) {
                    state.update {
                        it.copy(compiled = null, buildFailed = false, buildMessage = "Libraries changed. Compile again.")
                    }
                }
            } finally {
                state.update { it.copy(phase = FlashPhase.READY) }
            }
        }
    }

    /** The compilers, then every board package, as Bootstrap prepares them before the first compile. */
    fun boardPackages(): List<BoardPackage> = listOf(
        // shortcut: 506 MB is what tools/prepare_toolchain.py's archive unpacks to; remeasure when the toolchain changes.
        BoardPackage("Arduino compilers", 0, 506_267_941L, toolchain::installed) { report ->
            val operation = currentCoroutineContext()
            toolchain.ensureInstalled(checkCancelled = operation::ensureActive) { share ->
                report("Unpacking the Arduino compilers… ${(share * 100).toInt()}%", share)
            }
        },
    ) + esp32.packages()

    fun compile(source: SketchSource): Boolean {
        val current = state.value
        val board = current.board ?: return false
        if (!current.canStartOperation || work != null || compileJob != null) return false
        if (current.compiled?.matches(source.document, source.files, board) == true) {
            appendBuildLog("Reused the compiled firmware for ${board.title}. The sketch and installed libraries are unchanged.")
            buildStatus("Reused the compiled firmware.")
            return true
        }
        state.update { it.copy(
            phase = FlashPhase.COMPILING, compiled = null, buildDocument = source.document,
            buildMessage = "Preparing ${board.title}…", buildOutput = "", buildFailed = false, buildCancelling = false,
        ) }
        val job = scope.launch(start = CoroutineStart.LAZY) {
            val startedAt = System.nanoTime()
            val output = StringBuilder()
            var lastPublished = System.nanoTime() - BUILD_OUTPUT_INTERVAL_NS
            fun buildLine(line: String) {
                val start = (line.length - BUILD_OUTPUT_LIMIT + 1).coerceAtLeast(0)
                output.append(line, start, line.length).append('\n')
                if (output.length >= 2 * BUILD_OUTPUT_LIMIT) {
                    val tail = buildOutputTail(output)
                    output.clear()
                    output.append(tail)
                }
                val now = System.nanoTime()
                if (now - lastPublished >= BUILD_OUTPUT_INTERVAL_NS) {
                    val text = buildOutputTail(output)
                    state.update { it.copy(buildOutput = text) }
                    lastPublished = now
                }
            }

            try {
                var saved = false
                val build = withContext(worker) {
                    val folder = source.folder
                    val fingerprint = folder?.let { savedFingerprint(board, source.files) }
                    if (folder != null && fingerprint != null) {
                        SavedBuild.read(folder, board, fingerprint)?.let { images ->
                            saved = true
                            buildLine("Reused the saved firmware of ${source.fileName} for ${board.title}. Clean the sketch to compile it again.")
                            return@withContext CompiledSketch(source, board, images)
                        }
                    }
                    buildLine("Compiling ${source.fileName} for ${board.title} (${board.fqbn}).")
                    buildLine("Arduino toolchain: ${toolchain.version}.")
                    val operation = currentCoroutineContext()
                    toolchain.ensureInstalled(progress = { message ->
                        buildStatus(message)
                        buildLine(message)
                    }, checkCancelled = operation::ensureActive)
                    val platform = if (board.isAvr) EspPlatform(File(toolchain.root, "avr-core"), null)
                    else esp32.prepare(board, ::buildStatus)
                    compiler.build(
                        source, board, platform.core, platform.sdk, toolchain.version, ::buildStatus, ::buildLine,
                        arduinoLibraries.sources(board.architecture),
                    ).also { build ->
                        if (folder != null && fingerprint != null) {
                            try {
                                SavedBuild.write(folder, board, fingerprint, build.images)
                            } catch (failure: IOException) {
                                buildLine("Could not save the firmware for the next upload. ${failure.message.orEmpty()}")
                            }
                        }
                    }
                }
                if (!saved) buildLine("Compile succeeded in ${elapsed(startedAt)}.")
                state.update { it.copy(compiled = build,
                    buildMessage = if (saved) "Reused the saved firmware." else "Compiled ${source.fileName}.") }
            } catch (cancelled: CancellationException) {
                buildLine("Compile canceled after ${elapsed(startedAt)}.")
                state.update { it.copy(compiled = null, buildMessage = "Compile canceled.") }
                throw cancelled
            } catch (failure: Exception) {
                val message = failure.message ?: "Compilation failed."
                buildLine("Compile failed after ${elapsed(startedAt)}. $message")
                state.update { it.copy(buildMessage = message, buildFailed = true) }
            } finally {
                val tail = buildOutputTail(output)
                compileJob = null
                state.update { it.copy(phase = FlashPhase.READY, buildOutput = tail, buildCancelling = false) }
            }
        }
        compileJob = job
        job.start()
        return true
    }

    fun cancelCompile() {
        val job = compileJob ?: return
        if (state.value.phase != FlashPhase.COMPILING || state.value.buildCancelling) return
        state.update { it.copy(buildCancelling = true, buildMessage = "Canceling compile…") }
        job.cancel()
    }

    /** What a saved build depends on: the board, this install of the app and its tools, the libraries and the files. */
    private fun savedFingerprint(board: SketchBoard, files: List<Pair<String, String>>): String {
        val installedAt = app.packageManager.getPackageInfo(app.packageName, 0).lastUpdateTime
        return SavedBuild.fingerprint(board, "${toolchain.version}|$installedAt", arduinoLibraries.installed().values, files)
    }

    /** Deletes [source]'s saved firmware, so its next Compile or Upload compiles it again. */
    fun clean(source: SketchSource, done: (String) -> Unit) {
        val folder = source.folder ?: return
        if (!state.value.canStartOperation || work != null || compileJob != null || uploadJob != null) return
        state.update { it.copy(compiled = null) }
        scope.launch {
            val cleaned = withContext(Dispatchers.IO) { !folder.exists() || folder.deleteRecursively() }
            done(if (cleaned) "Cleaned ${source.fileName}. The next Compile or Upload builds it again."
                else "Could not delete the saved firmware of ${source.fileName}.")
        }
    }

    private fun buildStatus(message: String) = state.update {
        if (it.buildCancelling) it else it.copy(buildMessage = message)
    }

    private fun appendBuildLog(line: String) = state.update {
        it.copy(buildOutput = buildOutputTail(it.buildOutput + line + '\n'))
    }

    private fun buildOutputTail(output: CharSequence): String {
        if (output.length <= BUILD_OUTPUT_LIMIT) return output.toString()
        val limit = output.length - BUILD_OUTPUT_LIMIT
        val newline = output.indexOf('\n', limit).takeIf { it in limit until output.lastIndex }
        return "[Earlier build output omitted]\n" + output.substring(newline?.plus(1) ?: limit)
    }

    private fun elapsed(start: Long) = String.format(Locale.ROOT, "%.2f s", (System.nanoTime() - start) / 1_000_000_000.0)

    /** The running monitor switches to [baud] at once. */
    fun setMonitorBaud(baud: Int) {
        if (baud !in MONITOR_BAUDS) return
        prefs.edit { putInt("baud", baud) }
        state.update { it.copy(monitorBaud = baud) }
    }

    /** Uploads [source]: closes the serial monitor, compiles when no build matches, then writes the board. */
    fun upload(source: SketchSource) {
        if (!state.value.canUpload || uploadJob != null || compileJob != null) return
        if (!FlashService.notificationsEnabled(app)) {
            state.update { it.copy(message = "Enable flash activity notifications to start this USB session.", failed = true) }
            return
        }
        state.update { it.copy(uploadQueued = true, message = "Preparing the upload…", failed = false) }
        val job = scope.launch(start = CoroutineStart.LAZY) {
            try {
                work?.let(::closeMonitor)
                if (withTimeoutOrNull(5_000) { state.first { it.phase == FlashPhase.READY } } == null || !compile(source)) {
                    state.update { it.copy(message = "The USB device is busy. Try again.", failed = true) }
                    return@launch
                }
                compileJob?.join()
                val current = state.value
                val build = current.compiled?.takeIf { it.matches(source.document, source.files, current.board) }
                when {
                    build == null -> state.update { it.copy(message = it.buildMessage, failed = it.buildFailed) }
                    !current.canUseUsb -> state.update {
                        it.copy(message = "The USB device is unavailable. Connect it and upload again.", failed = true)
                    }
                    else -> startService(Operation.UPLOAD, build)
                }
            } finally {
                uploadJob = null
                state.update { it.copy(uploadQueued = false) }
                if (work == null) openMonitor()
            }
        }
        uploadJob = job
        job.start()
    }

    /** The upload dialog shows the serial monitor: it runs while the dialog is open and the USB device is free. */
    fun setMonitorOpen(open: Boolean) {
        monitorWanted = open
        if (open) {
            // A newly opened dialog starts without the last session's notices.
            state.update { if (it.busy || it.uploadQueued) it else it.copy(message = "", failed = false, restart = RestartStatus.NONE) }
            openMonitor()
        } else {
            work?.takeIf { it.operation == Operation.MONITOR }?.let(::closeMonitor)
        }
    }

    private fun openMonitor() {
        if (monitorWanted && uploadJob == null && FlashService.notificationsEnabled(app)) startService(Operation.MONITOR)
    }

    /** Ends a running monitor without reporting a failure; the session's end reopens it while the dialog wants it. */
    private fun closeMonitor(request: Work) {
        if (request.operation != Operation.MONITOR && state.value.phase != FlashPhase.MONITORING) return
        request.closed.set(true)
        request.stopping.set(true)
    }

    private fun startService(operation: Operation, build: CompiledSketch? = null) {
        if (!state.value.canUseUsb || work != null) return
        if (!FlashService.notificationsEnabled(app)) {
            state.update { it.copy(message = "Enable flash activity notifications to start this USB session.", failed = true) }
            return
        }
        val request = reserve(operation, build) ?: return
        try {
            ContextCompat.startForegroundService(app, Intent(app, FlashService::class.java).putExtra(FlashService.TOKEN, request.id))
        } catch (_: RuntimeException) {
            serviceStartFailed(request.id)
        }
    }

    private fun reserve(operation: Operation, build: CompiledSketch?): Work? {
        val current = state.value
        if (!current.canUseUsb || work != null) return null
        val board = current.board ?: return null
        val bridge = current.selected ?: return null
        if (!authorized(bridge)) {
            refreshDevices()
            state.update { it.copy(accessGranted = false, message = "Grant USB access for the current attachment.", failed = true) }
            return null
        }
        val request = Work(UUID.randomUUID().toString(), bridge, operation, board, build)
        work = request
        if (build == null) {
            // The monitor leaves the last upload's result and output on screen.
            state.update { it.copy(phase = FlashPhase.MONITORING) }
            return request
        }
        val transport = if (bridge.espUsb) bridge.label else "${bridge.label} at ${board.uploadBaud} baud"
        appendBuildLog("Uploading ${build.source.fileName} to ${board.title} over $transport.")
        state.update { it.copy(
            phase = FlashPhase.CONNECTING, message = "Connecting to ${board.title}…",
            failed = false, verified = false, writtenBytes = 0, serial = "", restart = RestartStatus.NONE,
        ) }
        return request
    }

    fun isServiceRequest(token: String): Boolean = work?.let { it.id == token && !it.started } == true

    fun startServiceWork(token: String, finished: () -> Unit): Boolean {
        val request = work?.takeIf { it.id == token && !it.started } ?: return false
        execute(request, finished)
        return true
    }

    fun serviceStartFailed(token: String) {
        if (!isServiceRequest(token)) return
        if (work?.operation == Operation.UPLOAD) appendBuildLog("Upload failed. Android could not start the USB session.")
        work = null
        state.update { it.copy(phase = FlashPhase.READY,
            message = "Android could not start the USB session. Check USB access and notifications, then try again.", failed = true) }
        refreshDevices()
    }

    fun serviceStopped(token: String) {
        work?.takeIf { it.id == token }?.stopping?.set(true)
    }

    private fun execute(request: Work, finished: () -> Unit) {
        request.started = true
        scope.launch {
            try {
                withContext(worker) { runUsb(request) }
            } finally {
                if (work === request) {
                    work = null
                    state.update { it.copy(phase = FlashPhase.READY) }
                }
                finished()
                refreshDevices()
                // The dialog's monitor returns after an upload or a close by the app, never after a monitor failure.
                if (request.operation == Operation.UPLOAD || request.closed.get()) openMonitor()
            }
        }
    }

    private fun runUsb(request: Work) {
        var attempted = false
        var verified = false
        try {
            withPort(request) { port ->
                val build = request.build
                if (request.operation == Operation.UPLOAD && build != null) {
                    val startedAt = System.nanoTime()
                    val offsets = IntArray(build.images.size + 1)
                    build.images.forEachIndexed { index, image -> offsets[index + 1] = offsets[index] + image.bytes.size }
                    val total = offsets.last()
                    var lastProgress = startedAt - BUILD_OUTPUT_INTERVAL_NS
                    val uploadBaud = if (request.bridge.espUsb) CONNECT_BAUD else request.board.uploadBaud
                    val beforeWrite = {
                        checkConnection(request)
                        if (!authorized(request.bridge)) throw IOException("USB access was lost before writing.")
                        attempt.begin(request.id)
                        attempted = true
                        appendBuildLog("Bootloader confirmed. Writing $total bytes.")
                        state.update { it.copy(
                            phase = FlashPhase.FLASHING,
                            message = if (request.bridge.espUsb) "Uploading over native USB…" else "Uploading at $uploadBaud baud…",
                        ) }
                    }
                    val progress: (Int) -> Unit = { bytes ->
                        val now = System.nanoTime()
                        if (bytes == total || now - lastProgress >= BUILD_OUTPUT_INTERVAL_NS) {
                            lastProgress = now
                            state.update { it.copy(writtenBytes = bytes) }
                        }
                    }
                    val finish = {
                        verified = true
                        attempt.finish()
                        appendBuildLog("Upload verified in ${elapsed(startedAt)}.")
                        state.update { it.copy(verified = true, interrupted = false, writtenBytes = total, message = "Upload verified.") }
                    }
                    if (request.board.isAvr) {
                        port.setParameters(request.board.uploadBaud, 8, UsbSerialPort.STOPBITS_1, UsbSerialPort.PARITY_NONE)
                        AvrSerialTransport(port) { checkConnection(request) }.upload(
                            build.images.single().bytes, request.board.applicationLimit, beforeWrite, progress, finish,
                            request.board.uploadBaud,
                        )
                        // The bootloader starts the sketch itself after the write.
                        state.update { it.copy(restart = RestartStatus.READY) }
                        monitor(request, port, request.board.uploadBaud)
                    } else {
                        port.setParameters(CONNECT_BAUD, 8, UsbSerialPort.STOPBITS_1, UsbSerialPort.PARITY_NONE)
                        val transport = EspSerialTransport(port, request.bridge.espUsb, { checkConnection(request) }, beforeWrite) {
                                index, bytes, imageVerified ->
                            progress(offsets[index] + bytes)
                            if (imageVerified) {
                                appendBuildLog("Verified ${build.images[index].bytes.size} bytes at 0x${build.images[index].offset.toString(16)}.")
                            }
                        }
                        transport.run(build.images, request.board, uploadBaud)
                        finish()
                        // Listen at the monitor's rate before the restart, so the sketch's first lines are kept.
                        val baud = state.value.monitorBaud
                        port.setParameters(baud, 8, UsbSerialPort.STOPBITS_1, UsbSerialPort.PARITY_NONE)
                        purgeInput(port)
                        if (transport.hardReset()) {
                            appendBuildLog("Board restarted (DTR/RTS).")
                            request.outputDeadline.set(System.nanoTime() + OUTPUT_WAIT_NS)
                            state.update { it.copy(restart = RestartStatus.WAITING_FOR_OUTPUT) }
                        } else {
                            state.update { it.copy(restart = RestartStatus.READY) }
                        }
                        monitor(request, port, baud)
                    }
                } else {
                    purgeInput(port)
                    monitor(request, port, 0)
                }
            }
        } catch (cancelled: CancellationException) {
            throw cancelled
        } catch (failure: Exception) {
            if (!request.closed.get()) reportUsbFailure(request, attempted, verified, failure)
        } catch (_: LinkageError) {
            reportUsbFailure(request, attempted, verified, IOException("The ESP32 loader is unavailable on this APK or ABI."))
        }
    }

    private fun withPort(request: Work, use: (UsbSerialPort) -> Unit) {
        checkConnection(request)
        val manager = usb ?: throw IOException("This device does not support USB host mode.")
        val device = attached(request.bridge) ?: throw IOException("The USB device is disconnected.")
        if (!manager.hasPermission(device)) throw IOException("Grant USB access for this attachment.")
        val port = driver(device)?.ports?.single() ?: throw IOException("This USB device is not a supported serial port.")
        val connection = manager.openDevice(device) ?: throw IOException("Android could not open the USB device.")
        // The driver owns the USB connection after open, including when open fails.
        port.open(connection)
        port.use(use)
    }

    private fun purgeInput(port: UsbSerialPort) {
        try {
            port.purgeHwBuffers(false, true)
        } catch (_: UnsupportedOperationException) {
            // Some USB serial bridges do not expose a receive purge.
        }
    }

    /** Reads the board while the dialog shows the monitor; [portBaud] is the port's current rate (0 when unset). */
    private fun monitor(request: Work, port: UsbSerialPort, portBaud: Int) {
        checkConnection(request)
        var baud = portBaud
        val receive = ByteArray(4096)
        val pending = ByteBuffer.allocate(receive.size + 4)
        val chars = CharBuffer.allocate(receive.size + 4)
        val decoder = Charsets.UTF_8.newDecoder().onMalformedInput(CodingErrorAction.REPLACE)
        val batch = StringBuilder()
        var lastPublished = System.nanoTime()
        var tail = ""
        state.update { it.copy(phase = FlashPhase.MONITORING) }
        while (!request.stopping.get() && monitorWanted) {
            if (request.detached.get()) throw IOException("The USB device was disconnected.")
            val wanted = state.value.monitorBaud
            if (wanted != baud) {
                port.setParameters(wanted, 8, UsbSerialPort.STOPBITS_1, UsbSerialPort.PARITY_NONE)
                baud = wanted
            }
            val count = port.read(receive, 150)
            if (count > 0) {
                pending.put(receive, 0, count).flip()
                decoder.decode(pending, chars, false)
                pending.compact()
                chars.flip()
                batch.append(chars.filter { !it.isISOControl() || it in "\r\n\t" })
                chars.clear()
            }
            val now = System.nanoTime()
            val deadline = request.outputDeadline.get()
            if (batch.isNotEmpty() && (count == 0 || now - lastPublished >= 50_000_000L)) {
                if (state.value.restart == RestartStatus.WAITING_FOR_OUTPUT) tail = ""
                tail = recordSerial(request, batch.toString(), tail)
                batch.clear()
                lastPublished = now
            }
            if (deadline != 0L && now >= deadline && request.outputDeadline.compareAndSet(deadline, 0)) {
                state.update { it.copy(restart = RestartStatus.NO_OUTPUT) }
            }
        }
        if (batch.isNotEmpty()) recordSerial(request, batch.toString(), tail)
    }

    private fun recordSerial(request: Work, text: String, priorTail: String): String {
        val tail = (priorTail + text).takeLast(512)
        if (text.isNotBlank()) request.outputDeadline.set(0)
        val loop = request.boots.read(priorTail, text, System.nanoTime())
        state.update {
            val status = when {
                loop != null -> loop
                // The loop has stopped: no restart for 30 s.
                it.restart.looping -> RestartStatus.SERIAL_RECEIVED
                it.restart == RestartStatus.NONE || text.isBlank() -> it.restart
                tail.contains("waiting for download", ignoreCase = true) ||
                    tail.contains("(DOWNLOAD_BOOT", ignoreCase = true) -> RestartStatus.DOWNLOAD_MODE
                else -> RestartStatus.SERIAL_RECEIVED
            }
            it.copy(serial = (it.serial + text).takeLast(24_576), restart = status)
        }
        return tail
    }

    private fun reportUsbFailure(request: Work, attempted: Boolean, verified: Boolean, failure: Exception) {
        val gone = request.detached.get() || attached(request.bridge) == null
        val reason = if (gone) "The USB device was disconnected." else failure.message ?: "USB communication failed."
        val duringMonitor = state.value.phase == FlashPhase.MONITORING
        if (request.operation == Operation.UPLOAD) {
            val stage = if (duringMonitor) "Serial monitor ended." else "USB session failed."
            appendBuildLog("$stage $reason")
        }
        state.update {
            it.copy(failed = true, accessGranted = it.accessGranted && !gone && !attempted,
                interrupted = it.interrupted || (attempted && !verified),
                restart = if (duringMonitor) RestartStatus.MONITOR_FAILED else it.restart,
                message = when {
                    verified && duringMonitor -> "Upload verified. The serial monitor ended. $reason"
                    verified -> "Upload verified. Could not finish the bootloader session. $reason"
                    else -> reason
                })
        }
    }

    private fun checkConnection(request: Work) {
        if (request.detached.get()) throw IOException("The USB device was disconnected.")
        if (request.stopping.get()) throw IOException("Android stopped the USB session.")
    }

    private fun authorized(bridge: UsbBridge): Boolean = attached(bridge)?.let { usb?.hasPermission(it) } == true

    private fun attached(bridge: UsbBridge): UsbDevice? =
        usb?.deviceList?.get(bridge.path)?.takeIf {
            it.deviceId == bridge.id && it.vendorId == bridge.vendor && it.productId == bridge.product
        }

    private val prober get() = UsbSerialProber.getDefaultProber()

    /** One-port USB serial devices for every board: CDC ACM (CH343, CH9102, native USB, 16U2), CH34x, CP210x, FTDI, PL2303. */
    private fun driver(device: UsbDevice): UsbSerialDriver? = prober.probeDevice(device)?.takeIf {
        it.ports.size == 1 && (it is CdcAcmSerialDriver || it is Ch34xSerialDriver || it is Cp21xxSerialDriver ||
            it is FtdiSerialDriver || it is ProlificSerialDriver)
    }

    private fun UsbDevice.bridge(driver: UsbSerialDriver): UsbBridge {
        val label = when (driver) {
            is CdcAcmSerialDriver -> if (vendorId == 0x303a && productId == 0x1001) "Espressif USB" else "USB CDC"
            is Ch34xSerialDriver -> "CH34x"
            is Cp21xxSerialDriver -> "CP210x"
            is ProlificSerialDriver -> "PL2303"
            else -> "FTDI"
        }
        return UsbBridge(deviceName, deviceId, vendorId, productId, label)
    }

    companion object {
        private const val CONNECT_BAUD = 115200
        private const val OUTPUT_WAIT_NS = 8_000_000_000L
        private const val BUILD_OUTPUT_LIMIT = 128 * 1024
        private const val BUILD_OUTPUT_INTERVAL_NS = 100_000_000L
        // The desktop's MONITOR_BAUD_RATES: the Arduino IDE's rates plus 1500000. Never add one here alone.
        val MONITOR_BAUDS = listOf(
            300, 600, 750, 1200, 2400, 4800, 9600, 19200, 31250, 38400, 57600, 74880,
            115200, 230400, 250000, 460800, 500000, 921600, 1000000, 1500000, 2000000,
        )
    }
}
