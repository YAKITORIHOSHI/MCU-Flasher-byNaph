package com.platformio.mcuflasher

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
import com.hoho.android.usbserial.driver.UsbSerialDriver
import com.hoho.android.usbserial.driver.UsbSerialPort
import com.hoho.android.usbserial.driver.UsbSerialProber
import com.platformio.mcuflasher.compiler.ArduinoLibraries
import com.platformio.mcuflasher.compiler.CompiledSketch
import com.platformio.mcuflasher.compiler.Esp32Platform
import com.platformio.mcuflasher.compiler.LibraryCatalog
import com.platformio.mcuflasher.compiler.LibraryRelease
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
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

class FlasherApplication : Application() {
    internal val controller by lazy { FlashController(this) }
}

class FlashViewModel(application: Application) : AndroidViewModel(application) {
    internal val controller = (application as FlasherApplication).controller
}

internal enum class FlashPhase { RESTORING, READY, COMPILING, INSTALLING_LIBRARY, CONNECTING, FLASHING, MONITORING }

internal enum class RestartStatus { NONE, READY, WAITING_FOR_OUTPUT, NO_OUTPUT, SERIAL_RECEIVED, DOWNLOAD_MODE, MONITOR_FAILED }

internal data class UsbBridge(val path: String, val id: Int, val vendor: Int, val product: Int, val label: String)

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
    val message: String = "",
    val failed: Boolean = false,
    val interrupted: Boolean = false,
    val verified: Boolean = false,
    val writtenBytes: Int = 0,
    val restart: RestartStatus = RestartStatus.NONE,
    val serial: String = "",
    val monitorBaud: Int = 115200,
) {
    val busy get() = phase != FlashPhase.READY
    val canStartOperation get() = board != null && !busy && !permissionPending
    val uploadRunning get() = phase == FlashPhase.CONNECTING || phase == FlashPhase.FLASHING
    val canUseUsb get() = canStartOperation && usbHost && selected != null && accessGranted
}

internal data class LibraryBrowserState(
    val releases: List<LibraryRelease> = emptyList(),
    val installed: Map<String, String> = emptyMap(),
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
        val baud: Int,
        val board: SketchBoard,
        val build: CompiledSketch?,
    ) {
        val detached = AtomicBoolean()
        val stopping = AtomicBoolean()
        val outputDeadline = AtomicLong()
        var started = false
    }

    private val usb = app.getSystemService(UsbManager::class.java)
    private val attempt = FlashAttempt(app)
    private val toolchain = Toolchain(app)
    private val esp32 = Esp32Platform(app)
    private val compiler = SketchCompiler(File(app.cacheDir, "sketch-builds"), toolchain.root, toolchain::run)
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
        val board = current.board ?: return
        if (!current.usbHost) return
        val devices = usb?.deviceList?.values.orEmpty().asSequence()
            .filter { detached == null || it.deviceName != detached.deviceName || it.deviceId != detached.deviceId }
            .mapNotNull { device -> driver(device, board)?.let { device.bridge(it) } }
            .sortedBy { it.id }.toList()
        work?.let {
            if (it.bridge !in devices) it.detached.set(true)
        }
        val selection = current.selected
        val lostSelection = selection != null && selection !in devices
        if (lostSelection) retirePermissionRequest()
        state.update {
            it.copy(devices = devices, selected = if (lostSelection) null else it.selected,
                accessGranted = !lostSelection && it.accessGranted && selection?.let(::authorized) == true,
                permissionPending = !lostSelection && it.permissionPending,
                message = if (lostSelection && !it.busy) "The USB device was disconnected." else it.message)
        }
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
        if (state.value.busy || bridge !in state.value.devices || bridge == state.value.selected) return
        retirePermissionRequest()
        state.update { it.copy(selected = bridge, accessGranted = authorized(bridge),
            permissionPending = false, message = "", failed = false) }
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
                    arduinoLibraries.catalog(architecture) to arduinoLibraries.installedVersions(architecture)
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

    fun installLibrary(release: LibraryRelease) {
        val current = state.value
        val loaded = catalog ?: return
        if (!current.canStartOperation || loaded.architecture != current.board?.architecture ||
            release.key in libraryState.value.installed) return
        state.update { it.copy(phase = FlashPhase.INSTALLING_LIBRARY) }
        scope.launch {
            try {
                val installed = withContext(worker) {
                    arduinoLibraries.install(loaded, release) { message ->
                        libraryState.update { it.copy(message = message, failed = false) }
                    }
                }
                libraryState.update { it.copy(installed = installed, message = "Installed ${release.name}.") }
                state.update {
                    it.copy(compiled = null, buildFailed = false, buildMessage = "Libraries changed. Compile again.")
                }
            } catch (cancelled: CancellationException) {
                throw cancelled
            } catch (failure: Exception) {
                libraryState.update {
                    it.copy(failed = true, message = failure.message ?: "Could not install ${release.name}.")
                }
            } finally {
                state.update { it.copy(phase = FlashPhase.READY) }
            }
        }
    }

    fun compile(source: SketchSource): Boolean {
        val current = state.value
        val board = current.board ?: return false
        if (!current.canStartOperation || work != null) return false
        if (current.compiled?.matches(source.document, source.text, board) == true &&
            current.compiled.source.fileName == source.fileName) {
            appendBuildLog("Reused the compiled firmware for ${board.title}. The sketch and installed libraries are unchanged.")
            buildStatus("Reused the compiled firmware.")
            return true
        }
        state.update { it.copy(
            phase = FlashPhase.COMPILING, compiled = null, buildDocument = source.document,
            buildMessage = "Preparing ${board.title}…", buildOutput = "", buildFailed = false,
        ) }
        scope.launch {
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
                val build = withContext(worker) {
                    buildLine("Compiling ${source.fileName} for ${board.title} (${board.fqbn}).")
                    buildLine("Arduino toolchain: ${toolchain.version}.")
                    toolchain.ensureInstalled { message ->
                        buildStatus(message)
                        buildLine(message)
                    }
                    if (!board.isAvr && !esp32.installed) {
                        buildLine("Preparing Arduino-ESP32 ${Esp32Platform.VERSION} for the first build.")
                        esp32.install({ message, _ -> buildStatus(message) })
                    }
                    compiler.build(
                        source, board, if (board.isAvr) File(toolchain.root, "avr-core") else esp32.core,
                        if (board.isAvr) null else esp32.sdk, toolchain.version, ::buildStatus, ::buildLine,
                        arduinoLibraries.sources(board.architecture),
                    )
                }
                buildLine("Compile succeeded in ${elapsed(startedAt)}.")
                state.update { it.copy(compiled = build, buildMessage = "Compiled ${source.fileName}.") }
            } catch (cancelled: CancellationException) {
                throw cancelled
            } catch (failure: Exception) {
                val message = failure.message ?: "Compilation failed."
                buildLine("Compile failed after ${elapsed(startedAt)}. $message")
                state.update { it.copy(buildMessage = message, buildFailed = true) }
            } finally {
                val tail = buildOutputTail(output)
                state.update { it.copy(phase = FlashPhase.READY, buildOutput = tail) }
            }
        }
        return true
    }

    private fun buildStatus(message: String) = state.update { it.copy(buildMessage = message) }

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

    fun setMonitorBaud(baud: Int) {
        if (state.value.busy || baud !in MONITOR_BAUDS) return
        prefs.edit { putInt("baud", baud) }
        state.update { it.copy(monitorBaud = baud) }
    }

    fun upload(document: Any, text: CharSequence) {
        val current = state.value
        if (!current.canUseUsb || work != null) return
        val build = current.compiled?.takeIf { it.matches(document, text, current.board) }
        if (build == null) {
            state.update { it.copy(message = "Compile the current sketch for ${current.board?.title ?: "the selected board"} first.", failed = true) }
            return
        }
        startService(Operation.UPLOAD, build)
    }

    fun openMonitor() = startService(Operation.MONITOR)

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
        val request = Work(UUID.randomUUID().toString(), bridge, operation, current.monitorBaud, board, build)
        work = request
        if (build != null) {
            appendBuildLog("Uploading ${build.source.fileName} to ${board.title} over ${bridge.label} at ${board.uploadBaud} baud.")
        }
        state.update { it.copy(
            phase = FlashPhase.CONNECTING,
            message = if (operation == Operation.MONITOR) "Opening serial monitor…" else "Connecting to ${board.title}…",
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

    fun stopMonitor() {
        if (state.value.phase == FlashPhase.MONITORING) work?.stopping?.set(true)
    }

    fun checkRestart() {
        val request = work ?: return
        if (state.value.phase != FlashPhase.MONITORING) return
        state.update { it.copy(restart = RestartStatus.WAITING_FOR_OUTPUT) }
        request.outputDeadline.set(System.nanoTime() + 8_000_000_000L)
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
                    val beforeWrite = {
                        checkConnection(request)
                        if (!authorized(request.bridge)) throw IOException("USB access was lost before writing.")
                        attempt.begin(request.id)
                        attempted = true
                        appendBuildLog("Bootloader confirmed. Writing $total bytes.")
                        state.update { it.copy(
                            phase = FlashPhase.FLASHING, message = "Uploading at ${request.board.uploadBaud} baud…",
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
                    } else {
                        port.setParameters(CONNECT_BAUD, 8, UsbSerialPort.STOPBITS_1, UsbSerialPort.PARITY_NONE)
                        EspSerialTransport(port, { checkConnection(request) }, beforeWrite) { index, bytes, imageVerified ->
                            progress(offsets[index] + bytes)
                            if (imageVerified) {
                                appendBuildLog("Verified ${build.images[index].bytes.size} bytes at 0x${build.images[index].offset.toString(16)}.")
                            }
                        }.run(build.images, request.board.uploadBaud)
                        finish()
                    }
                }
                monitor(request, port, verified)
            }
        } catch (cancelled: CancellationException) {
            throw cancelled
        } catch (failure: Exception) {
            reportUsbFailure(request, attempted, verified, failure)
        } catch (_: LinkageError) {
            reportUsbFailure(request, attempted, verified, IOException("The ESP32 loader is unavailable on this APK or ABI."))
        }
    }

    private fun withPort(request: Work, use: (UsbSerialPort) -> Unit) {
        checkConnection(request)
        val manager = usb ?: throw IOException("This device does not support USB host mode.")
        val device = attached(request.bridge) ?: throw IOException("The USB device is disconnected.")
        if (!manager.hasPermission(device)) throw IOException("Grant USB access for this attachment.")
        val port = driver(device, request.board)?.ports?.single()
            ?: throw IOException("This USB device is incompatible with ${request.board.title}.")
        val connection = manager.openDevice(device) ?: throw IOException("Android could not open the USB device.")
        // The driver owns the USB connection after open, including when open fails.
        port.open(connection)
        port.use(use)
    }

    private fun monitor(request: Work, port: UsbSerialPort, verified: Boolean) {
        checkConnection(request)
        if (!verified || !request.board.isAvr) {
            try {
                port.purgeHwBuffers(false, true)
            } catch (_: UnsupportedOperationException) {
                // Some USB serial bridges do not expose a receive purge.
            }
        }
        if (!verified || !request.board.isAvr || request.baud != request.board.uploadBaud) {
            port.setParameters(request.baud, 8, UsbSerialPort.STOPBITS_1, UsbSerialPort.PARITY_NONE)
        }
        val receive = ByteArray(4096)
        val pending = ByteBuffer.allocate(receive.size + 4)
        val chars = CharBuffer.allocate(receive.size + 4)
        val decoder = Charsets.UTF_8.newDecoder().onMalformedInput(CodingErrorAction.REPLACE)
        val batch = StringBuilder()
        var lastPublished = System.nanoTime()
        var tail = ""
        state.update { it.copy(phase = FlashPhase.MONITORING,
            restart = if (verified || it.verified) RestartStatus.READY else RestartStatus.NONE,
            message = if (it.verified) it.message else "Listening at ${request.baud} baud.") }
        while (!request.stopping.get()) {
            if (request.detached.get()) throw IOException("The USB device was disconnected.")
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
        state.update { it.copy(message = if (it.verified) "Upload verified. Serial monitor closed." else "Serial monitor closed.") }
    }

    private fun recordSerial(request: Work, text: String, priorTail: String): String {
        val tail = (priorTail + text).takeLast(512)
        if (text.isNotBlank()) request.outputDeadline.set(0)
        state.update {
            val status = when {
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

    private fun driver(device: UsbDevice, board: SketchBoard): UsbSerialDriver? {
        if (!board.isAvr) {
            return if (device.vendorId == 0x10c4 && device.productId == 0xea60) Cp21xxSerialDriver(device) else null
        }
        val driver = prober.probeDevice(device)
        return driver?.takeIf { it.ports.size == 1 && (it is CdcAcmSerialDriver || it is Ch34xSerialDriver ||
            it is Cp21xxSerialDriver || it is FtdiSerialDriver) }
    }

    private fun UsbDevice.bridge(driver: UsbSerialDriver): UsbBridge {
        val label = when (driver) {
            is CdcAcmSerialDriver -> "USB CDC"
            is Ch34xSerialDriver -> "CH34x"
            is Cp21xxSerialDriver -> "CP210x"
            else -> "FTDI"
        }
        return UsbBridge(deviceName, deviceId, vendorId, productId, label)
    }

    companion object {
        private const val CONNECT_BAUD = 115200
        private const val BUILD_OUTPUT_LIMIT = 128 * 1024
        private const val BUILD_OUTPUT_INTERVAL_NS = 100_000_000L
        // The desktop's MONITOR_BAUD_RATES: the Arduino IDE's rates plus 1500000. Never add one here alone.
        val MONITOR_BAUDS = listOf(
            300, 600, 750, 1200, 2400, 4800, 9600, 19200, 31250, 38400, 57600, 74880,
            115200, 230400, 250000, 460800, 500000, 921600, 1000000, 1500000, 2000000,
        )
    }
}
