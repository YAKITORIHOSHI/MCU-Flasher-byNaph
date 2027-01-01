package com.platformio.mcuflasher

import android.Manifest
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
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import android.net.Uri
import android.os.Build
import android.os.SystemClock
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
import com.platformio.mcuflasher.compiler.searchArduinoLibraries
import com.platformio.mcuflasher.compiler.ANY_ARCHITECTURE
import com.platformio.mcuflasher.compiler.ArduinoLibraries
import com.platformio.mcuflasher.compiler.BoardImage
import com.platformio.mcuflasher.compiler.BoardPackage
import com.platformio.mcuflasher.compiler.BoardTuning
import com.platformio.mcuflasher.compiler.CompiledSketch
import com.platformio.mcuflasher.compiler.Esp32Platform
import com.platformio.mcuflasher.compiler.EspChip
import com.platformio.mcuflasher.compiler.EspPlatform
import com.platformio.mcuflasher.assistant.FlavourRequest
import com.platformio.mcuflasher.compiler.FlavourFailure
import com.platformio.mcuflasher.compiler.FlavourMenus
import com.platformio.mcuflasher.compiler.SketchFlavour
import com.platformio.mcuflasher.compiler.InstalledLibrary
import com.platformio.mcuflasher.compiler.LibraryCatalog
import com.platformio.mcuflasher.compiler.LibraryDetails
import com.platformio.mcuflasher.compiler.LibraryRelease
import com.platformio.mcuflasher.compiler.MicroPythonFirmware
import com.platformio.mcuflasher.compiler.SavedBuild
import com.platformio.mcuflasher.compiler.buildMicroPython
import com.platformio.mcuflasher.compiler.libraryUpdates
import com.platformio.mcuflasher.compiler.SketchBoard
import com.platformio.mcuflasher.compiler.SketchCompiler
import com.platformio.mcuflasher.compiler.SketchSource
import com.platformio.mcuflasher.compiler.Toolchain
import java.io.File
import java.io.IOException
import java.net.Socket
import java.net.SocketTimeoutException
import java.nio.ByteBuffer
import java.nio.CharBuffer
import java.nio.charset.CodingErrorAction
import java.util.Locale
import java.util.UUID
import java.util.concurrent.ConcurrentLinkedQueue
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicLong
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.CoroutineStart
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.delay
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull

class FlasherApplication : Application() {
    internal val controller by lazy { FlashController(this) }
    internal val work by lazy { BackgroundWork(this) }

    override fun onCreate() {
        super.onCreate()
        registerActivityLifecycleCallbacks(work)
    }
}

class FlashViewModel(application: Application) : AndroidViewModel(application) {
    internal val controller = (application as FlasherApplication).controller
}

internal enum class FlashPhase { RESTORING, READY, COMPILING, INSTALLING_LIBRARY, CONNECTING, FLASHING, MONITORING }

internal enum class RestartStatus {
    NONE, READY, WAITING_FOR_OUTPUT, NO_OUTPUT, SERIAL_RECEIVED, DOWNLOAD_MODE, MONITOR_FAILED,
    /** The board keeps restarting ([BootWatch]): a brownout, a crashing sketch, no valid firmware or no cause shown. */
    BROWNOUT, CRASHING, NO_FIRMWARE, BOOT_LOOP,
    /** The sketch crashed once: a panic, abort or exception in the output. */
    CRASHED;

    val looping get() = this == BROWNOUT || this == CRASHING || this == NO_FIRMWARE || this == BOOT_LOOP
}

internal data class UsbBridge(val path: String, val id: Int, val vendor: Int, val product: Int, val label: String) {
    val espUsb get() = vendor == 0x303a && product == 0x1001
    /** MicroPython's own USB on an ESP32-S2, S3 or P4: it sends only while DTR is on, and no line resets the chip. */
    val micropythonUsb get() = vendor == 0x303a && product == 0x4001
}

/** A question a Wi-Fi upload waits on: the board's OTA password, or whether to send a sketch without ArduinoOTA. */
internal data class OtaQuestion(val message: String, val password: Boolean)

/** What Send adds after the typed text, as the desktop Serial Monitor offers. */
internal enum class LineEnding(val label: String, val chars: String) {
    NONE("None", ""), LF("LF", "\n"), CR("CR", "\r"), CRLF("CRLF", "\r\n")
}

internal data class FlashState(
    val usbHost: Boolean,
    val phase: FlashPhase = FlashPhase.RESTORING,
    val devices: List<UsbBridge> = emptyList(),
    val selected: UsbBridge? = null,
    /** Boards announcing ArduinoOTA on the phone's Wi-Fi network, and the one chosen instead of a USB device. */
    val wifiBoards: List<WifiBoard> = emptyList(),
    val wifiSelected: WifiBoard? = null,
    val wifiSearching: Boolean = false,
    /** The Serial monitor's Wi-Fi link to the sketch's command server: connecting, connected or retrying. */
    val wifiStatus: String = "",
    val wifiLinked: Boolean = false,
    val otaQuestion: OtaQuestion? = null,
    /** Android 17 and later let the app reach Wi-Fi boards only once the user allows local network access. */
    val localNetwork: Boolean = true,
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
    /** The bytes the running upload writes: every image over USB, the application over Wi-Fi. */
    val uploadBytes: Int = 0,
    val restart: RestartStatus = RestartStatus.NONE,
    val serial: String = "",
    val monitorBaud: Int = 115200,
    val lineEnding: LineEnding = LineEnding.CRLF,
    /** Upload was pressed: the monitor is closing or the sketch is compiling before the write. */
    val uploadQueued: Boolean = false,
    /** Counts Flavour changes, so screens read a sketch's choices again. */
    val flavourEdits: Int = 0,
) {
    val busy get() = phase != FlashPhase.READY
    val canStartOperation get() = board != null && !busy && !permissionPending
    val uploadRunning get() = uploadQueued || phase == FlashPhase.CONNECTING || phase == FlashPhase.FLASHING
    val usbReady get() = board != null && usbHost && selected != null && accessGranted && !permissionPending
    val canUseUsb get() = !busy && usbReady
    val wifiReady get() = board?.supportsOta == true && wifiSelected != null
    /** Upload closes a running serial monitor itself, and compiles a missing or stale build first. */
    val canUpload get() = (usbReady || wifiReady) && !uploadQueued && (phase == FlashPhase.READY || phase == FlashPhase.MONITORING)
    /** A board is attached by USB or announced on the Wi-Fi network: the Serial monitor has something to read. */
    val attached get() = devices.isNotEmpty() || wifiBoards.isNotEmpty()
    /** Libraries are shared by every board, so they change without one. */
    val canChangeLibraries get() = !busy && !permissionPending
    /** Compiling, writing a board or changing libraries: the screen stays on. */
    val working get() = uploadQueued || phase == FlashPhase.COMPILING || phase == FlashPhase.INSTALLING_LIBRARY ||
        phase == FlashPhase.CONNECTING || phase == FlashPhase.FLASHING
    val canSend get() = if (wifiSelected != null) wifiLinked else selected != null && phase == FlashPhase.MONITORING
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
        /** Lines Send queued for the monitor loop to write. */
        val outgoing = ConcurrentLinkedQueue<ByteArray>()
        /** RST and DTR presses queued for the monitor loop. */
        val signals = ConcurrentLinkedQueue<ModemSignal>()
        var started = false
        /** What the upload has done, for the message a failure leaves: firmware writes begun, all of it verified. */
        var attempted = false
        var verified = false
        /** The last firmware write put MicroPython on the board whole: the sketch's files come next. */
        var installed = false
    }

    /** The serial monitor's RST (the board's own reset) and DTR (a plain DTR pulse) buttons. */
    enum class ModemSignal { RESET, DTR }

    private val usb = app.getSystemService(UsbManager::class.java)
    private val attempt = FlashAttempt(app)
    private val toolchain = Toolchain(app)
    private val esp32 = Esp32Platform(app)
    private val micropython = MicroPythonFirmware(File(app.filesDir, "micropython/${MicroPythonFirmware.VERSION}"))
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
    private val sender = Dispatchers.IO.limitedParallelism(1)
    private val state = MutableStateFlow(FlashState(
        usbHost = usb != null && app.packageManager.hasSystemFeature(PackageManager.FEATURE_USB_HOST),
        monitorBaud = prefs.getInt("baud", CONNECT_BAUD).takeIf { it in MONITOR_BAUDS } ?: CONNECT_BAUD,
        lineEnding = LineEnding.entries.firstOrNull { it.name == prefs.getString("line_ending", null) } ?: LineEnding.CRLF,
        localNetwork = localNetworkAllowed(),
    ))
    val ui = state.asStateFlow()
    private val permissionAction = "${app.packageName}.USB_PERMISSION"
    private var permissionRequest: PendingIntent? = null
    private var permissionNonce: Uri? = null
    private var work: Work? = null
    private var compileJob: Job? = null
    private var uploadJob: Job? = null
    /** A dialog that reads the board is open, so the serial monitor reopens whenever the board is free. */
    @Volatile private var monitorWanted = false
    private var wifiSearch: Job? = null
    private var wifiSearchedAt = 0L
    private var wifiMonitor: Job? = null
    @Volatile private var wifiLink: Socket? = null
    @Volatile private var otaAnswer: CompletableDeferred<String?>? = null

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

    fun refreshDevices() {
        state.update { it.copy(localNetwork = localNetworkAllowed()) }
        refreshDevices(null)
        findWifiBoards(fresh = false)
    }

    private fun localNetworkAllowed() = Build.VERSION.SDK_INT < 37 ||
        ContextCompat.checkSelfPermission(app, Manifest.permission.ACCESS_LOCAL_NETWORK) == PackageManager.PERMISSION_GRANTED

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
        // One attached board is chosen for the user, unless a Wi-Fi board is; with several, the user picks one.
        val chosen = if (kept) selection else devices.singleOrNull().takeIf { current.wifiSelected == null }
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
        wifiSearch?.cancel()
        state.update { it.copy(
            board = board, compiled = null, buildDocument = null, devices = emptyList(),
            selected = null, accessGranted = false, permissionPending = false,
            message = "", failed = false, verified = false, writtenBytes = 0,
            restart = RestartStatus.NONE, serial = "",
            wifiBoards = emptyList(), wifiSelected = null, wifiSearching = false,
        ) }
        refreshDevices(null)
        findWifiBoards()
    }

    fun select(bridge: UsbBridge) {
        val current = state.value
        if (bridge !in current.devices || bridge == current.selected || current.uploadRunning) return
        if (current.phase != FlashPhase.READY && current.phase != FlashPhase.MONITORING) return
        retirePermissionRequest()
        state.update { it.copy(selected = bridge, wifiSelected = null, accessGranted = authorized(bridge),
            permissionPending = false, message = "", failed = false) }
        restartMonitor()
    }

    /** Chooses a board on the Wi-Fi network: uploads go over ArduinoOTA and the monitor reads its command server. */
    fun selectWifi(target: WifiBoard) {
        val current = state.value
        if (target !in current.wifiBoards || target == current.wifiSelected || current.uploadRunning) return
        if (current.phase != FlashPhase.READY && current.phase != FlashPhase.MONITORING) return
        retirePermissionRequest()
        state.update { it.copy(wifiSelected = target, selected = null, accessGranted = false,
            permissionPending = false, message = "", failed = false) }
        restartMonitor()
    }

    /** Adds a board by its IPv4 address, for networks where it cannot announce itself, and chooses it. */
    fun addWifiBoard(address: String): Boolean {
        val board = state.value.board?.takeIf { it.supportsOta } ?: return false
        val ip = address.trim()
        if (!IPV4.matches(ip)) {
            state.update { it.copy(message = "Enter the board's IPv4 address, such as 192.168.1.50.", failed = true) }
            return false
        }
        val target = state.value.wifiBoards.firstOrNull { it.address == ip } ?: WifiBoard(ip, otaPort = board.otaPort, typed = true)
        state.update { it.copy(wifiBoards = (it.wifiBoards.filterNot { known -> known.address == ip } + target).sortedWith(BY_ADDRESS)) }
        selectWifi(target)
        return true
    }

    /** Looks for ArduinoOTA boards on the Wi-Fi network; without [fresh], a search from the last 10 s stands. */
    fun findWifiBoards(fresh: Boolean = true) {
        if (state.value.board?.supportsOta != true || !state.value.localNetwork || wifiSearch?.isActive == true) return
        if (!fresh && SystemClock.elapsedRealtime() - wifiSearchedAt < 10_000) return
        wifiSearch = scope.launch {
            state.update { it.copy(wifiSearching = true) }
            try {
                val found = withContext(Dispatchers.IO) {
                    try {
                        OtaNetwork.discover(wifiNetwork())
                    } catch (_: IOException) {
                        emptyList()
                    } catch (_: RuntimeException) {
                        emptyList()
                    }
                }
                wifiSearchedAt = SystemClock.elapsedRealtime()
                state.update { current ->
                    // Boards typed in, and the chosen one, stay listed when one search misses them.
                    val kept = current.wifiBoards.filter { known ->
                        (known.typed || known == current.wifiSelected) && found.none { it.address == known.address }
                    }
                    val boards = (found + kept).sortedWith(BY_ADDRESS)
                    current.copy(wifiBoards = boards, wifiSelected = current.wifiSelected?.let { chosen ->
                        boards.firstOrNull { it.address == chosen.address }
                    })
                }
            } finally {
                state.update { it.copy(wifiSearching = false) }
            }
        }
    }

    /** The phone's Wi-Fi network, so OTA traffic stays on it when mobile data carries the internet. */
    private fun wifiNetwork(): Network? {
        val connectivity = app.getSystemService(ConnectivityManager::class.java) ?: return null
        @Suppress("DEPRECATION") // allNetworks also lists a Wi-Fi network without internet, which the default network skips.
        val networks = connectivity.allNetworks
        return networks.firstOrNull {
            connectivity.getNetworkCapabilities(it)?.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) == true
        }
    }

    /** A running monitor closes, then reopens on the chosen device. */
    private fun restartMonitor() {
        val wifi = wifiMonitor
        when {
            wifi?.isActive == true -> scope.launch {
                stopWifiMonitor()
                openMonitor()
            }
            work != null -> work?.let(::closeMonitor)
            else -> openMonitor()
        }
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
        val architecture = state.value.board?.architecture ?: ANY_ARCHITECTURE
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

    /** An installed library's properties and example sketches, read on the library worker beside installs. */
    suspend fun libraryDetails(key: String): LibraryDetails = withContext(worker) { arduinoLibraries.details(key) }

    /** Installs [release], or updates the installed version of it to [release]. */
    fun installLibrary(release: LibraryRelease) {
        val previous = libraryState.value.installed[release.key]
        if (previous?.version == release.version) return
        changeLibraries("Could not install ${release.name}.") { loaded, status ->
            arduinoLibraries.install(loaded, release, status) to
                if (previous == null) "Installed ${release.name}." else "Updated ${release.name} to ${release.version}."
        }
    }

    /**
     * Installs the Arduino libraries the AI assistant named after the user asked for them, by exact Library Manager
     * name, one after another, each with its dependencies. Returns one line on what happened.
     */
    suspend fun installLibrariesFor(names: List<String>): String {
        if (names.isEmpty()) return ""
        loadLibraries()
        libraryLoad?.join()
        val loaded = catalog
            ?: return libraryState.value.message.ifBlank { "Could not load the Arduino library index." }
        val results = mutableListOf<String>()
        for (request in names) {
            // NAME or NAME@VERSION, where NAME may also be one of the library's headers, as on the desktop.
            val name = request.substringBefore('@').trim()
            val version = request.substringAfter('@', "").trim().ifEmpty { null }
            val release = loaded.release(name, version)
            if (release == null) {
                val suggestions = searchArduinoLibraries(loaded.latest, name).take(3).map(LibraryRelease::name)
                results += when {
                    version != null && loaded.release(name) != null -> "$name has no version $version in the Arduino Library Manager."
                    suggestions.isNotEmpty() -> "No library is named $name exactly. Did you mean ${suggestions.joinToString(" or ")}?"
                    else -> "The Arduino Library Manager has no library named $name."
                }
                continue
            }
            if (libraryState.value.installed[release.key]?.version == release.version) {
                results += "${release.name} ${release.version} is already installed."
                continue
            }
            if (!state.value.canChangeLibraries) {
                results += "Libraries can't change while a board is compiling or uploading; install ${release.name} later."
                break
            }
            installLibrary(release)
            // An install that could not start (the index was loaded for another board) leaves the phase as it was;
            // say so rather than report the last install's message as this one's.
            if (state.value.phase != FlashPhase.INSTALLING_LIBRARY) {
                results += "Could not start installing ${release.name}. Open Libraries in the sketch's menu and install it there."
                continue
            }
            state.first { it.phase != FlashPhase.INSTALLING_LIBRARY }
            val after = libraryState.value
            results += if (after.failed) after.message.ifBlank { "Could not install ${release.name}." } else after.message
        }
        return results.joinToString(" ")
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
        if (!current.canChangeLibraries || loaded.architecture != (current.board?.architecture ?: ANY_ARCHITECTURE)) return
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
        // A reinstall of the same build only relinks the compilers, which needs no storage.
        BoardPackage(
            "Arduino compilers", 0, if (toolchain.unpackNeeded()) 506_267_941L else 0L, toolchain::installed,
            { progress ->
                val operation = currentCoroutineContext()
                toolchain.check(checkCancelled = operation::ensureActive, progress = progress)
            },
        ) { report ->
            val operation = currentCoroutineContext()
            toolchain.ensureInstalled(checkCancelled = operation::ensureActive) { share ->
                report("Unpacking the Arduino compilers… ${(share * 100).toInt()}%", share)
            }
        },
    ) + esp32.packages() + micropython.bootstrapPackage()

    fun compile(source: SketchSource): Boolean {
        val current = state.value
        val board = current.board ?: return false
        if (!current.canStartOperation || work != null || compileJob != null) return false
        val flavour = flavourChoices(source, board)
        // A MicroPython sketch is checked again: that takes a moment, and there is no firmware to reuse.
        if (!source.python && current.compiled?.matches(source.document, source.files, board, flavour) == true) {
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
                    if (source.python) {
                        buildLine("Checking this MicroPython sketch for ${board.title}.")
                        return@withContext buildMicroPython(
                            source, board, File(app.cacheDir, "sketch-builds"),
                            File(app.applicationInfo.nativeLibraryDir, "libmpy_cross.so").path, toolchain::run, ::buildStatus, ::buildLine,
                        )
                    }
                    val folder = source.folder
                    val fingerprint = folder?.let { savedFingerprint(board, source.files, flavour) }
                    // A saved build with a Flavour needs its upload settings, read from the installed board package.
                    val savedTuning = runCatching { SketchFlavour.tuning(board, platformFolder(board), flavour).first }.getOrNull()
                    if (folder != null && fingerprint != null && savedTuning != null) {
                        SavedBuild.read(folder, board, fingerprint)?.let { images ->
                            saved = true
                            buildLine("Reused the saved firmware of ${source.fileName} for ${board.title}. Clean the sketch to compile it again.")
                            return@withContext CompiledSketch(source, board, images, savedTuning)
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
                    val (tuning, notes) = SketchFlavour.tuning(board, platform.core, flavour)
                    notes.forEach(::buildLine)
                    compiler.build(
                        source, board, platform.core, platform.sdk, toolchain.version, ::buildStatus, ::buildLine,
                        arduinoLibraries.sources(board.architecture), tuning,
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
    private fun savedFingerprint(board: SketchBoard, files: List<Pair<String, String>>, flavour: Map<String, String>): String {
        val installedAt = app.packageManager.getPackageInfo(app.packageName, 0).lastUpdateTime
        return SavedBuild.fingerprint(board, "${toolchain.version}|$installedAt", arduinoLibraries.installed().values, files, flavour)
    }

    /** Where [board]'s Arduino core is; its boards.txt lists the Flavour options. */
    private fun platformFolder(board: SketchBoard): File =
        if (board.isAvr) File(toolchain.root, "avr-core") else esp32.coreFolder(board)

    /** The Flavour choices [source]'s sketch keeps for [board]; they set an Arduino build, so MicroPython has none. */
    fun flavourChoices(source: SketchSource, board: SketchBoard? = state.value.board): Map<String, String> =
        board?.takeUnless { source.python }?.let { SketchFlavour.read(source.sketchFolder, it) }.orEmpty()

    /** The selected board's menus for [source]'s sketch. Reads files: call it off the main thread. */
    fun flavour(source: SketchSource): FlavourMenus? {
        val board = state.value.board?.takeUnless { source.python } ?: return null
        return SketchFlavour.describe(board, platformFolder(board), flavourChoices(source, board))
    }

    /** Picks [option] in [menu] for [source]'s sketch. Reads and writes files: call it off the main thread. */
    fun setFlavour(source: SketchSource, menu: String, option: String): FlavourMenus? = changeFlavour(source) { sketch, board ->
        SketchFlavour.choose(sketch, board, platformFolder(board), menu, option)
    }

    /** Restore to default: [source]'s sketch builds the selected board as the app defines it. */
    fun restoreFlavour(source: SketchSource): FlavourMenus? = changeFlavour(source) { sketch, board ->
        SketchFlavour.restore(sketch, board, platformFolder(board))
    }

    /**
     * The selected board's Flavour menus for [source]'s sketch as the assistant reads them, one menu a line with its
     * current and default choice and every choice this compiler can build; null when the board has none. Reads files.
     */
    fun flavourForAssistant(source: SketchSource): String? {
        val menus = runCatching { flavour(source) }.getOrNull() ?: return null
        if (menus.menus.isEmpty()) return null
        return menus.menus.joinToString("\n") { menu ->
            val choices = menu.options.filter { it.supported }.joinToString(", ") { "${it.id}=${it.label}" }
            "- ${menu.id} (${menu.title}): current ${menu.selected}, default ${menu.default}; choices $choices"
        }
    }

    /**
     * Makes the assistant's Flavour [request] for [source]'s sketch, as the Flavour dialog would: Restore to default
     * first when asked, then each choice by its menu and choice id (or title and label). Says what changed and what
     * could not. Reads and writes files: call it off the main thread.
     */
    fun applyFlavourRequest(source: SketchSource, request: FlavourRequest): String {
        if (source.python) return "MicroPython sketches have no Flavour options."
        val notes = mutableListOf<String>()
        var menus = try {
            if (request.restore) restoreFlavour(source)?.also { notes += "Every Flavour option is back at its default." }
            else flavour(source)
        } catch (failure: FlavourFailure) {
            return failure.message ?: "Could not change the Flavour."
        } ?: return "Choose a board first: the Flavour belongs to the selected board."
        if (request.choices.isNotEmpty() && menus.reason.isNotEmpty()) return (notes + menus.reason).joinToString(" ")
        for ((wantedMenu, wantedOption) in request.choices) {
            val menu = menus.menus.firstOrNull { it.id.equals(wantedMenu, ignoreCase = true) || it.title.equals(wantedMenu, ignoreCase = true) }
            if (menu == null) {
                notes += "${menus.board.title} has no $wantedMenu option."
                continue
            }
            val option = menu.options.firstOrNull { it.id.equals(wantedOption, ignoreCase = true) || it.label.equals(wantedOption, ignoreCase = true) }
            if (option == null) {
                notes += "${menu.title} has no $wantedOption choice."
                continue
            }
            menus = try {
                setFlavour(source, menu.id, option.id) ?: menus
            } catch (failure: FlavourFailure) {
                notes += failure.message ?: "Could not change ${menu.title}."
                continue
            }
            notes += "Flavour: ${menu.title} is now ${option.label}."
        }
        return notes.joinToString(" ").ifEmpty { "The Flavour was left as it was." }
    }

    private fun changeFlavour(source: SketchSource, change: (File, SketchBoard) -> FlavourMenus): FlavourMenus? {
        val current = state.value
        val board = current.board ?: return null
        val sketch = source.sketchFolder ?: throw FlavourFailure("Save the sketch first: its Flavour is kept with it.")
        if (current.phase == FlashPhase.COMPILING || current.uploadRunning) {
            throw FlavourFailure("Wait for the compile or upload to finish, then change the Flavour.")
        }
        val menus = change(sketch, board)
        state.update { it.copy(flavourEdits = it.flavourEdits + 1) }
        return menus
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
        val wifi = state.value.wifiSelected?.takeIf { state.value.wifiReady }
        if (wifi != null && source.python) {
            state.update { it.copy(message = "MicroPython sketches upload over USB on Android. Choose the board's USB device.", failed = true) }
            return
        }
        if (wifi == null && !FlashService.notificationsEnabled(app)) {
            state.update { it.copy(message = "Enable flash activity notifications to start this USB session.", failed = true) }
            return
        }
        state.update {
            it.copy(uploadQueued = true, message = "Preparing the upload…", failed = false, verified = false, writtenBytes = 0, uploadBytes = 0)
        }
        val job = scope.launch(start = CoroutineStart.LAZY) {
            try {
                work?.let(::closeMonitor)
                stopWifiMonitor()
                if (withTimeoutOrNull(5_000) { state.first { it.phase == FlashPhase.READY } } == null || !compile(source)) {
                    val busy = if (wifi != null) "The board is busy. Try again." else "The USB device is busy. Try again."
                    state.update { it.copy(message = busy, failed = true) }
                    return@launch
                }
                compileJob?.join()
                val current = state.value
                val build = current.compiled?.takeIf {
                    it.matches(source.document, source.files, current.board, flavourChoices(source, current.board))
                }
                when {
                    build == null -> state.update { it.copy(message = it.buildMessage, failed = it.buildFailed) }
                    wifi != null -> uploadOverWifi(wifi, build)
                    !current.canUseUsb -> state.update {
                        it.copy(message = "The USB device is unavailable. Connect it and upload again.", failed = true)
                    }
                    else -> {
                        if (source.python) fetchMicroPython(build.board)
                        startService(Operation.UPLOAD, build)
                    }
                }
            } finally {
                uploadJob = null
                state.update { it.copy(uploadQueued = false) }
                // ArduinoOTA restarts the board about a second after its final OK.
                if (work == null) openMonitor(if (wifi != null) MONITOR_RESTART_MS else 0)
            }
        }
        uploadJob = job
        job.start()
    }

    /** Downloads the MicroPython firmware [board] may need before its USB session opens; a board that runs it needs none. */
    private suspend fun fetchMicroPython(board: SketchBoard) = try {
        // Only the board itself tells which kind of PSRAM an ESP32-S3 has.
        for (octal in if (board.esp?.chip == EspChip.ESP32S3) listOf(false, true) else listOf(false)) {
            withContext(Dispatchers.IO) {
                micropython.fetch(board, octal) { done, total ->
                    state.update { it.copy(message = "Downloading MicroPython… ${done * 100 / total.coerceAtLeast(1)}%") }
                }
            }
        }
    } catch (failure: IOException) {
        appendBuildLog("Could not download MicroPython. ${failure.message.orEmpty()} A board that already runs it can go on.")
    }

    /**
     * The Serial monitor and Upload dialogs read the board: the monitor runs while one is open and the board is free.
     * Upload shows what the board does after the write, the Serial monitor its output.
     */
    fun setMonitorOpen(open: Boolean) {
        monitorWanted = open
        if (open) {
            // A newly opened dialog starts without the last session's notices.
            state.update { if (it.busy || it.uploadQueued) it else it.copy(message = "", failed = false, restart = RestartStatus.NONE) }
            openMonitor()
            findWifiBoards(fresh = false)
        } else {
            work?.takeIf { it.operation == Operation.MONITOR }?.let(::closeMonitor)
            wifiMonitor?.cancel()
        }
    }

    private fun openMonitor(delayMs: Long = 0) {
        if (!monitorWanted || uploadJob != null) return
        val target = state.value.wifiSelected
        when {
            target != null -> if (state.value.wifiReady) startWifiMonitor(target, delayMs)
            FlashService.notificationsEnabled(app) -> startService(Operation.MONITOR)
        }
    }

    /**
     * The Serial monitor takes the board over from the upload card. The upload's own USB session ends and a plain
     * monitor session reopens on the same device, as choosing the device again does, so Send reaches the board: the
     * session that wrote the firmware kept reading but its writes could go nowhere until the device was chosen again.
     */
    fun monitorAfterUpload() {
        val current = work ?: return
        if (current.operation == Operation.UPLOAD && state.value.phase == FlashPhase.MONITORING) closeMonitor(current)
    }

    /** Sends [text] and the chosen line ending to the board, over USB or the Wi-Fi link. */
    fun sendSerial(text: String) {
        val current = state.value
        if (!current.canSend) return
        // A USB line goes only to a session that is reading the board; otherwise the monitor starts again first.
        if (current.wifiSelected == null && work?.let { it.started && !it.stopping.get() } != true) {
            restartMonitor()
            state.update { it.copy(message = "The serial monitor is reconnecting. Send again in a moment.", failed = false) }
            return
        }
        val bytes = (text + current.lineEnding.chars).toByteArray()
        if (current.wifiSelected != null) {
            val link = wifiLink ?: return
            scope.launch(sender) {
                try {
                    link.getOutputStream().apply {
                        write(bytes)
                        flush()
                    }
                } catch (failure: IOException) {
                    state.update { it.copy(wifiStatus = "Could not send: ${failure.message}") }
                }
            }
        } else {
            work?.outgoing?.add(bytes) ?: return
        }
        state.update { it.copy(serial = (it.serial + "> $text\n").takeLast(SERIAL_LIMIT)) }
    }

    /** Sends Ctrl+C: a running MicroPython program stops at its prompt, where Send runs Python lines. */
    fun interrupt() {
        if (state.value.canSend && state.value.wifiSelected == null) work?.outgoing?.add(byteArrayOf(3))
    }

    /** Empties the serial monitor's log. */
    fun clearSerial() = state.update { it.copy(serial = "") }

    /** Pulses the USB monitor's modem lines, as the desktop's RST and DTR buttons do; an upload's session monitors too. */
    fun pulse(signal: ModemSignal) {
        if (state.value.phase != FlashPhase.MONITORING || state.value.wifiSelected != null) return
        work?.signals?.add(signal)
    }

    fun setLineEnding(ending: LineEnding) {
        prefs.edit { putString("line_ending", ending.name) }
        state.update { it.copy(lineEnding = ending) }
    }

    /** The user's answer to [FlashState.otaQuestion]: the password, "" for yes, or null to cancel. */
    fun answerOta(answer: String?) {
        otaAnswer?.complete(answer)
    }

    private suspend fun ask(question: OtaQuestion): String? {
        val answer = CompletableDeferred<String?>()
        otaAnswer = answer
        state.update { it.copy(otaQuestion = question) }
        try {
            return withTimeoutOrNull(PROMPT_MS) { answer.await() }
        } finally {
            otaAnswer = null
            state.update { it.copy(otaQuestion = null) }
        }
    }

    /** Sends [build]'s application to [target] over ArduinoOTA; the board keeps its firmware when this fails. */
    private suspend fun uploadOverWifi(target: WifiBoard, build: CompiledSketch) {
        val firmware = build.images.single { it.offset == if (build.board.isEsp8266) 0 else 0x10000 }.bytes
        val sketch = OtaSketch.read(build.source.files.joinToString("\n") { it.second })
        if (!sketch.ota) {
            val note = "This sketch does not start ArduinoOTA (no ArduinoOTA.begin()). After this upload the board at " +
                "${target.address} cannot take another Wi-Fi upload; you will need its USB cable."
            if (ask(OtaQuestion("$note\n\nUpload anyway?", password = false)) == null) {
                appendBuildLog("Wi-Fi upload cancelled. The board keeps the sketch it is running.")
                state.update { it.copy(message = "Wi-Fi upload cancelled. The board keeps the sketch it is running.", failed = false) }
                return
            }
        }
        val startedAt = System.nanoTime()
        appendBuildLog("Uploading ${build.source.fileName} to ${target.label} (${target.address}) over Wi-Fi.")
        // As a USB upload does, the Serial monitor starts empty: it shows only what the new firmware prints.
        state.update { it.copy(
            phase = FlashPhase.CONNECTING, message = "Contacting ${target.label} over Wi-Fi…", failed = false,
            verified = false, writtenBytes = 0, uploadBytes = firmware.size, restart = RestartStatus.NONE, serial = "",
        ) }
        // The sketch's own password first: the board usually runs an earlier version of it.
        val passwords = ArrayDeque(listOfNotNull(sketch.password))
        var typed = false
        var lastProgress = startedAt - BUILD_OUTPUT_INTERVAL_NS
        try {
            val result = withContext(Dispatchers.IO) {
                OtaNetwork.send(
                    target.address, target.otaPort, firmware, wifiNetwork(),
                    password = { retry ->
                        passwords.removeFirstOrNull() ?: ask(OtaQuestion(
                            when {
                                !retry -> "${target.label} asks for its OTA password."
                                typed -> "That password did not work. Enter ${target.label}'s OTA password."
                                else -> "The password in this sketch did not work. Enter ${target.label}'s OTA password."
                            },
                            password = true,
                        )).also { typed = true }
                    },
                    progress = { sent, total ->
                        val now = System.nanoTime()
                        if (sent == total || now - lastProgress >= BUILD_OUTPUT_INTERVAL_NS) {
                            lastProgress = now
                            state.update { it.copy(phase = FlashPhase.FLASHING, writtenBytes = sent, message = "Uploading over Wi-Fi…") }
                        }
                    },
                    log = ::appendBuildLog,
                )
            }
            appendBuildLog("$result Upload finished in ${elapsed(startedAt)}.")
            state.update { it.copy(verified = result.startsWith("The board checked"), writtenBytes = firmware.size, message = result) }
        } catch (cancelled: CancellationException) {
            throw cancelled
        } catch (declined: OtaCancelled) {
            appendBuildLog(declined.message.orEmpty())
            state.update { it.copy(message = declined.message.orEmpty(), failed = false) }
        } catch (failure: Exception) {
            val reason = failure.message ?: "The Wi-Fi upload failed."
            appendBuildLog("Upload failed. $reason")
            state.update { it.copy(message = reason, failed = true) }
        } finally {
            state.update { it.copy(phase = FlashPhase.READY) }
        }
    }

    /** Reads the sketch's command server on port 5000, reconnecting every 3 s while the board is chosen. */
    private fun startWifiMonitor(target: WifiBoard, delayMs: Long) {
        if (wifiMonitor?.isActive == true || state.value.busy) return
        wifiMonitor = scope.launch {
            state.update { it.copy(phase = FlashPhase.MONITORING, wifiLinked = false,
                wifiStatus = "Connecting to ${target.address}:${OtaNetwork.COMMAND_PORT}…") }
            try {
                delay(delayMs)
                withContext(Dispatchers.IO) { readWifi(target) }
            } finally {
                wifiLink = null
                state.update { it.copy(phase = if (it.phase == FlashPhase.MONITORING) FlashPhase.READY else it.phase,
                    wifiLinked = false, wifiStatus = "") }
            }
        }
    }

    private suspend fun stopWifiMonitor() {
        val job = wifiMonitor ?: return
        job.cancel()
        job.join()
    }

    private suspend fun readWifi(target: WifiBoard) {
        val running = currentCoroutineContext()
        val server = "${target.address}:${OtaNetwork.COMMAND_PORT}"
        val receive = ByteArray(4096)
        val pending = ByteBuffer.allocate(receive.size + 4)
        val chars = CharBuffer.allocate(receive.size + 4)
        val decoder = Charsets.UTF_8.newDecoder().onMalformedInput(CodingErrorAction.REPLACE)
        val chosen = { running.isActive && monitorWanted && state.value.wifiSelected?.address == target.address }
        while (chosen()) {
            val socket = try {
                OtaNetwork.connectMonitor(target.address, wifiNetwork())
            } catch (failure: IOException) {
                state.update { it.copy(wifiLinked = false, wifiStatus = "No command server at $server yet (${failure.message}). " +
                    "The sketch needs WiFiServer server(5000). Retrying every 3 s…") }
                delay(WIFI_RETRY_MS)
                continue
            }
            wifiLink = socket
            state.update { it.copy(wifiLinked = true, wifiStatus = "Connected to $server over Wi-Fi.") }
            var dropped: String? = null
            val batch = StringBuilder()
            var lastPublished = System.nanoTime()
            try {
                val input = socket.getInputStream()
                while (chosen()) {
                    val count = try {
                        input.read(receive)
                    } catch (_: SocketTimeoutException) {
                        0
                    }
                    if (count < 0) {
                        dropped = "The board closed the link."
                        break
                    }
                    if (count > 0) {
                        pending.put(receive, 0, count).flip()
                        decoder.decode(pending, chars, false)
                        pending.compact()
                        chars.flip()
                        batch.append(chars.filter { !it.isISOControl() || it in "\r\n\t\u001B" })
                        chars.clear()
                    }
                    val now = System.nanoTime()
                    if (batch.isNotEmpty() && (count == 0 || now - lastPublished >= 50_000_000L)) {
                        val text = batch.toString()
                        batch.clear()
                        lastPublished = now
                        state.update { it.copy(serial = (it.serial + text).takeLast(SERIAL_LIMIT)) }
                    }
                }
            } catch (failure: IOException) {
                dropped = "The link dropped (${failure.message})."
            } finally {
                wifiLink = null
                socket.close()
            }
            if (batch.isNotEmpty()) state.update { it.copy(serial = (it.serial + batch).takeLast(SERIAL_LIMIT)) }
            if (dropped != null && chosen()) {
                state.update { it.copy(wifiLinked = false, wifiStatus = "$dropped Reconnecting to $server every 3 s…") }
                delay(WIFI_RETRY_MS)
            }
        }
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
        val baud = if (build.source.python) CONNECT_BAUD else build.tuning.uploadBaud
        val transport = if (bridge.espUsb || bridge.micropythonUsb) bridge.label else "${bridge.label} at $baud baud"
        appendBuildLog("Uploading ${build.source.fileName} to ${board.title} over $transport.")
        state.update { it.copy(
            phase = FlashPhase.CONNECTING, message = "Connecting to ${board.title}…", failed = false, verified = false,
            writtenBytes = 0, uploadBytes = build.images.sumOf { image -> image.bytes.size } + build.program.sumOf { file -> file.second.size },
            serial = "", restart = RestartStatus.NONE,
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
        try {
            withPort(request) { port ->
                val build = request.build
                if (request.operation == Operation.UPLOAD && build != null) {
                    val startedAt = System.nanoTime()
                    val finish = {
                        request.verified = true
                        attempt.finish()
                        appendBuildLog("Upload verified in ${elapsed(startedAt)}.")
                        state.update { it.copy(verified = true, interrupted = false, writtenBytes = it.uploadBytes, message = "Upload verified.") }
                    }
                    if (build.source.python) {
                        val output = uploadProgram(request, port, build)
                        finish()
                        setMonitorBaud(CONNECT_BAUD) // MicroPython's own, whatever the last sketch used.
                        awaitOutput(request)
                        monitor(request, port, CONNECT_BAUD, output)
                    } else if (request.board.isAvr) {
                        writeImages(request, port, build.images, build.tuning, finish = finish)
                        // The bootloader starts the sketch itself after the write.
                        state.update { it.copy(restart = RestartStatus.READY) }
                        monitor(request, port, build.tuning.uploadBaud)
                    } else {
                        writeImages(request, port, build.images, build.tuning, finish = finish)
                        // Listen at the monitor's rate before the restart, so the sketch's first lines are kept.
                        val baud = state.value.monitorBaud
                        port.setParameters(baud, 8, UsbSerialPort.STOPBITS_1, UsbSerialPort.PARITY_NONE)
                        purgeInput(port)
                        if (hardReset(request, port)) {
                            appendBuildLog("Board restarted (DTR/RTS).")
                            awaitOutput(request)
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
            if (!request.closed.get()) reportUsbFailure(request, failure)
        } catch (_: LinkageError) {
            reportUsbFailure(request, IOException("The ESP32 loader is unavailable on this APK or ABI."))
        }
    }

    /** Writes [images] through the board's bootloader; [finish] runs once every byte is verified. */
    private fun writeImages(
        request: Work, port: UsbSerialPort, images: List<BoardImage>, tuning: BoardTuning,
        flashBytes: Int = tuning.flashBytes, finish: () -> Unit,
    ) {
        if (request.bridge.micropythonUsb) {
            throw IOException("Hold BOOT, press and release EN (RST), then release BOOT. " +
                "The board comes back as a new USB device: grant access to it, then upload again.")
        }
        val offsets = IntArray(images.size + 1)
        images.forEachIndexed { index, image -> offsets[index + 1] = offsets[index] + image.bytes.size }
        val total = offsets.last()
        var lastProgress = System.nanoTime() - BUILD_OUTPUT_INTERVAL_NS
        // The sketch's Flavour may set its own upload speed and application size.
        val uploadBaud = if (request.bridge.espUsb) CONNECT_BAUD else tuning.uploadBaud
        val beforeWrite = {
            checkConnection(request)
            if (!authorized(request.bridge)) throw IOException("USB access was lost before writing.")
            attempt.begin(request.id)
            request.attempted = true
            request.installed = false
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
        if (request.board.isAvr) {
            port.setParameters(tuning.uploadBaud, 8, UsbSerialPort.STOPBITS_1, UsbSerialPort.PARITY_NONE)
            AvrSerialTransport(port) { checkConnection(request) }.upload(
                images.single().bytes, tuning.applicationLimit, beforeWrite, progress, finish, tuning.uploadBaud,
            )
            return
        }
        port.setParameters(CONNECT_BAUD, 8, UsbSerialPort.STOPBITS_1, UsbSerialPort.PARITY_NONE)
        EspSerialTransport(port, request.bridge.espUsb, { checkConnection(request) }, beforeWrite) { index, bytes, imageVerified ->
            progress(offsets[index] + bytes)
            if (imageVerified) {
                appendBuildLog("Verified ${images[index].bytes.size} bytes at 0x${images[index].offset.toString(16)}.")
            }
        }.run(images, request.board, uploadBaud, flashBytes)
        finish()
    }

    /**
     * Sends a MicroPython sketch's files over the board's REPL and restarts it into them. A board that runs anything
     * else, or MicroPython for the other kind of PSRAM, gets the right firmware first. Returns what already printed.
     */
    private fun uploadProgram(request: Work, port: UsbSerialPort, build: CompiledSketch): ByteArray {
        val chip = checkNotNull(request.board.esp).chip
        val repl = MicroPythonRepl(port, { checkConnection(request) }, { hardReset(request, port) }, ::appendBuildLog)
        val total = build.program.sumOf { it.second.size }
        var octal: Boolean? = null
        while (true) {
            port.setParameters(CONNECT_BAUD, 8, UsbSerialPort.STOPBITS_1, UsbSerialPort.PARITY_NONE)
            state.update { it.copy(phase = FlashPhase.CONNECTING, message = "Connecting to MicroPython…", writtenBytes = 0, uploadBytes = total) }
            try {
                return repl.upload(build.program, chip, checkPsram = octal == null) { sent ->
                    state.update { it.copy(phase = FlashPhase.FLASHING, message = "Uploading the sketch's files…", writtenBytes = sent) }
                }
            } catch (none: NoRepl) {
                if (request.installed) throw none
                appendBuildLog("The board does not run MicroPython yet. Writing MicroPython ${MicroPythonFirmware.VERSION} to it first.")
            } catch (wrong: WrongBuild) {
                octal = wrong.octal
                appendBuildLog("${wrong.message} Writing the MicroPython build that does.")
            }
            val startedAt = System.nanoTime()
            val images = micropython.images(request.board, octal == true)
            state.update { it.copy(
                phase = FlashPhase.CONNECTING, message = "Writing MicroPython to the board…",
                writtenBytes = 0, uploadBytes = images.sumOf { image -> image.bytes.size },
            ) }
            writeImages(request, port, images, build.tuning, MicroPythonFirmware.flashBytes(request.board, images)) {
                request.installed = true
                attempt.finish()
                appendBuildLog("MicroPython is installed and verified in ${elapsed(startedAt)}.")
                state.update { it.copy(interrupted = false) }
            }
            hardReset(request, port)
        }
    }

    /** Restarts an ESP board through its reset line; false when it has none to pulse. */
    private fun hardReset(request: Work, port: UsbSerialPort): Boolean = !request.bridge.micropythonUsb &&
        EspSerialTransport(port, request.bridge.espUsb, { checkConnection(request) }, {}) { _, _, _ -> }.hardReset()

    private fun awaitOutput(request: Work) {
        request.outputDeadline.set(System.nanoTime() + OUTPUT_WAIT_NS)
        state.update { it.copy(restart = RestartStatus.WAITING_FOR_OUTPUT) }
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
        port.use {
            if (request.bridge.micropythonUsb) it.dtr = true
            use(it)
        }
    }

    private fun purgeInput(port: UsbSerialPort) {
        try {
            port.purgeHwBuffers(false, true)
        } catch (_: UnsupportedOperationException) {
            // Some USB serial bridges do not expose a receive purge.
        }
    }

    /**
     * Reads the board while the dialog shows the monitor; [portBaud] is the port's current rate (0 when unset) and
     * [first] what the board sent before.
     */
    private fun monitor(request: Work, port: UsbSerialPort, portBaud: Int, first: ByteArray = ByteArray(0)) {
        checkConnection(request)
        var baud = portBaud
        val receive = ByteArray(4096)
        val pending = ByteBuffer.allocate(receive.size + 4)
        val chars = CharBuffer.allocate(receive.size + 4)
        val decoder = Charsets.UTF_8.newDecoder().onMalformedInput(CodingErrorAction.REPLACE)
        val batch = StringBuilder()
        var lastPublished = System.nanoTime()
        var tail = ""
        val startup = StartupNoise().apply { monitor(request.board.isEsp8266, baud) }
        if (state.value.restart == RestartStatus.WAITING_FOR_OUTPUT) startup.restarted(lastPublished)
        fun show(text: String) = batch.append(text.filter { !it.isISOControl() || it in "\r\n\t\u001B" })
        fun take(bytes: ByteArray, count: Int) {
            pending.put(bytes, 0, count).flip()
            decoder.decode(pending, chars, false)
            pending.compact()
            chars.flip()
            show(startup.read(chars.toString(), System.nanoTime()))
            chars.clear()
        }
        take(first, first.size)
        state.update { it.copy(phase = FlashPhase.MONITORING) }
        while (!request.stopping.get() && monitorWanted) {
            if (request.detached.get()) throw IOException("The USB device was disconnected.")
            val wanted = state.value.monitorBaud
            if (wanted != baud) {
                port.setParameters(wanted, 8, UsbSerialPort.STOPBITS_1, UsbSerialPort.PARITY_NONE)
                baud = wanted
                startup.monitor(request.board.isEsp8266, baud)
            }
            request.outgoing.poll()?.let { port.write(it, 1_000) }
            request.signals.poll()?.let {
                pulse(request, port, it)
                if (it == ModemSignal.RESET) startup.restarted(System.nanoTime())
            }
            val count = port.read(receive, 150)
            if (count > 0) take(receive, count) else show(startup.quiet(System.nanoTime()))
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
        show(startup.end())
        if (batch.isNotEmpty()) recordSerial(request, batch.toString(), tail)
    }

    /**
     * The desktop's reset waveforms (main/web_bridge.py `_run_reset_waveform`): ESP boards hold EN low with RTS and
     * boot from flash; AVR boards reset on the DTR edge. DTR alone is the AVR pulse on any board. Both lines end idle,
     * except MicroPython's own USB, which needs DTR to talk and restarts by its REPL instead.
     */
    private fun pulse(request: Work, port: UsbSerialPort, signal: ModemSignal) {
        // A DTR pulse restarts AVR boards only; an ESP board's auto-reset circuit ignores DTR alone.
        val restarts = signal == ModemSignal.RESET || request.board.isAvr
        try {
            if (signal == ModemSignal.RESET && request.bridge.micropythonUsb) {
                port.write(byteArrayOf(3, 4), 1_000) // Ctrl+C stops the program, Ctrl+D restarts MicroPython.
            } else if (signal == ModemSignal.RESET && !request.board.isAvr) {
                port.dtr = false
                port.rts = true
                Thread.sleep(if (request.bridge.espUsb) 200 else 150)
                port.rts = false
            } else {
                port.rts = false
                port.dtr = false
                Thread.sleep(50)
                port.dtr = true
                Thread.sleep(100)
            }
            port.dtr = request.bridge.micropythonUsb
            port.rts = false
            Thread.sleep(50)
            if (restarts) {
                // A restart the user asked for is no boot loop: the banners it prints start a new count.
                request.boots.reset()
                request.outputDeadline.set(System.nanoTime() + OUTPUT_WAIT_NS)
            }
            state.update {
                it.copy(
                    serial = (it.serial + if (signal == ModemSignal.RESET) "[RST]\n" else "[DTR]\n").takeLast(SERIAL_LIMIT),
                    restart = if (restarts) RestartStatus.WAITING_FOR_OUTPUT else it.restart,
                )
            }
        } catch (_: UnsupportedOperationException) {
            state.update { it.copy(message = "This USB bridge has no RTS or DTR line.", failed = true) }
        }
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
                it.restart == RestartStatus.CRASHED || BootWatch.crashed(tail) -> RestartStatus.CRASHED
                it.restart == RestartStatus.NONE || text.isBlank() -> it.restart
                tail.contains("waiting for download", ignoreCase = true) ||
                    tail.contains("(DOWNLOAD_BOOT", ignoreCase = true) -> RestartStatus.DOWNLOAD_MODE
                else -> RestartStatus.SERIAL_RECEIVED
            }
            it.copy(serial = (it.serial + text).takeLast(SERIAL_LIMIT), restart = status)
        }
        return tail
    }

    private fun reportUsbFailure(request: Work, failure: Exception) {
        // A board that restarts into its own USB fails a transfer just before Android lists the old device as gone.
        if (request.installed) Thread.sleep(1_000)
        val gone = request.detached.get() || attached(request.bridge) == null
        val verified = request.verified
        val reason = when {
            gone && request.installed && !verified ->
                "MicroPython is installed. The board came back as a new USB device: grant access to it, then upload again."
            gone -> "The USB device was disconnected."
            else -> failure.message ?: "USB communication failed."
        }
        val duringMonitor = state.value.phase == FlashPhase.MONITORING
        if (request.operation == Operation.UPLOAD) {
            val stage = if (duringMonitor) "Serial monitor ended." else "USB session failed."
            appendBuildLog("$stage $reason")
        }
        state.update {
            it.copy(failed = true, accessGranted = it.accessGranted && !gone && (!request.attempted || request.installed),
                interrupted = it.interrupted || (request.attempted && !request.installed && !verified),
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
            is CdcAcmSerialDriver -> when {
                vendorId == 0x303a && productId == 0x1001 -> "Espressif USB"
                vendorId == 0x303a && productId == 0x4001 -> "MicroPython USB"
                else -> "USB CDC"
            }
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
        private const val SERIAL_LIMIT = 24_576
        private const val PROMPT_MS = 300_000L
        private const val WIFI_RETRY_MS = 3_000L
        private const val MONITOR_RESTART_MS = 2_000L
        private val IPV4 = Regex("""((25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(25[0-5]|2[0-4]\d|1?\d?\d)""")
        private val BY_ADDRESS = compareBy<WifiBoard> { board ->
            board.address.split('.').fold(0L) { value, part -> value * 256 + (part.toLongOrNull() ?: 0) }
        }
        // The desktop's MONITOR_BAUD_RATES: the Arduino IDE's rates plus 1500000. Never add one here alone.
        val MONITOR_BAUDS = listOf(
            300, 600, 750, 1200, 2400, 4800, 9600, 19200, 31250, 38400, 57600, 74880,
            115200, 230400, 250000, 460800, 500000, 921600, 1000000, 1500000, 2000000,
        )
    }
}
