package com.platformio.mcuflasher

import android.annotation.SuppressLint
import android.app.Activity
import android.app.Application
import android.content.ActivityNotFoundException
import android.net.ConnectivityManager
import android.os.SystemClock
import android.text.format.Formatter
import androidx.annotation.DrawableRes
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewModelScope
import com.platformio.mcuflasher.compiler.BoardPackage
import com.platformio.mcuflasher.compiler.IntegrityReport
import com.platformio.mcuflasher.sketches.BuildTranscript
import com.platformio.mcuflasher.ui.FlasherMark
import com.platformio.mcuflasher.ui.GlassButton
import com.platformio.mcuflasher.ui.GlassSpinner
import com.platformio.mcuflasher.ui.glassSheet
import com.platformio.mcuflasher.ui.theme.FlasherMint
import com.platformio.mcuflasher.ui.theme.IceBlue
import com.platformio.mcuflasher.ui.theme.Mist
import java.io.IOException
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Semaphore
import kotlinx.coroutines.sync.withPermit
import kotlinx.coroutines.withContext

internal enum class SetupTone { ACTIVE, OK, WARN, FAIL }

/** What Bootstrap waits for the user to choose. */
internal enum class SetupChoice { NONE, RETRY, METERED_UPDATE, METERED_BOARDS, UPDATE }

internal data class SetupRow(val text: String, val progress: Float)

internal data class BootstrapState(
    val status: String = "Starting MCU Flasher…",
    val tone: SetupTone = SetupTone.ACTIVE,
    /** The whole setup's progress from 0 to 1, or null while it is unknown. */
    val progress: Float? = null,
    /** The board packages being prepared side by side. */
    val active: List<SetupRow> = emptyList(),
    val note: String = "",
    val summary: String = "",
    val details: String = "",
    val choice: SetupChoice = SetupChoice.NONE,
    /** Board packages are installing: the user may go ahead and let a compile install the rest. */
    val skippable: Boolean = false,
    val installNow: Boolean = false,
    val startedAt: Long = SystemClock.elapsedRealtime(),
    val done: Boolean = false,
)

/** Like the desktop Bootstrap at every start: update the app, then prepare every board before the workspace opens. */
internal class BootstrapViewModel(application: Application) : AndroidViewModel(application) {
    private val controller = (application as FlasherApplication).controller
    private val updater = AppUpdater(application)
    private val state = MutableStateFlow(BootstrapState())
    val ui = state.asStateFlow()
    private var job: Job? = null
    private var allowMetered = false
    private var skipUpdate = false

    init {
        start()
    }

    fun retry() = start()

    fun downloadAnyway() {
        allowMetered = true
        start()
    }

    /** Keeps this version: the board packages are prepared next. */
    fun skipUpdate() {
        skipUpdate = true
        start()
    }

    /** Opens the workspace now; a compile installs any board package still missing. */
    fun finish() {
        job?.cancel()
        state.update { it.copy(done = true) }
    }

    fun install(activity: Activity) {
        state.update { it.copy(installNow = false) }
        try {
            updater.install(activity)
        } catch (_: ActivityNotFoundException) {
            state.update { it.copy(status = "No installer on this phone opens the update.", tone = SetupTone.FAIL) }
        }
    }

    private fun start() {
        job?.cancel()
        state.update { it.copy(choice = SetupChoice.NONE, tone = SetupTone.ACTIVE, active = emptyList(), skippable = false) }
        job = viewModelScope.launch {
            // An update ends the process, so it never interrupts an upload.
            if (!skipUpdate && updater.enabled && !controller.ui.value.uploadRunning && !update()) return@launch
            prepareBoards()
        }
    }

    /** False while the update waits for the user. */
    private suspend fun update(): Boolean {
        progress("Checking for an MCU Flasher update…", null)
        log("Checking the GitHub release for a newer MCU Flasher.")
        val release = try {
            updater.check()
        } catch (failure: IOException) {
            log("Update check skipped: ${failure.message}")
            return true
        }
        if (release == null) {
            log("MCU Flasher is up to date.")
            return true
        }
        val size = bytes(release.size)
        if (metered() && !allowMetered) {
            ask(SetupChoice.METERED_UPDATE, "An update is available ($size). This network is metered: download it anyway?")
            return false
        }
        log("Downloading the update ($size).", release.url)
        try {
            updater.download(release) { done, total -> progress("Downloading the update ($size)…", done.toFloat() / total) }
        } catch (failure: IOException) {
            log("The update download failed: ${failure.message} This version keeps running.")
            return true
        }
        log("The update is downloaded and verified.", "SHA-256 ${release.sha256}")
        state.update {
            it.copy(status = "Update ready. Install it, then tap Open to restart MCU Flasher.", tone = SetupTone.OK,
                progress = 1f, choice = SetupChoice.UPDATE, installNow = true)
        }
        return false
    }

    private suspend fun prepareBoards() {
        progress("Checking the integrity of the board packages…", 0f)
        val (packages, pending) = checkIntegrity(withContext(Dispatchers.IO) { controller.boardPackages() })
        fun note(ready: Int) = state.update {
            it.copy(note = "${packages.size - pending.size + ready} of ${packages.size} board packages ready")
        }
        note(0)
        if (pending.isEmpty()) return done("Integrity check passed. Every board is ready.")
        val download = pending.sumOf { it.downloadBytes }
        if (download > 0 && metered() && !allowMetered) {
            return ask(SetupChoice.METERED_BOARDS,
                "The board packages download ${bytes(download)}. This network is metered: download them anyway?")
        }
        // Each archive is deleted once unpacked; up to PARALLEL_PACKAGES archives sit on disk at once.
        val needed = pending.sumOf { it.diskBytes } +
            pending.map { it.downloadBytes }.sortedDescending().take(PARALLEL_PACKAGES).sum()
        // Packages are written normally, without allocateBytes, so only space that is free now counts.
        @SuppressLint("UsableSpace") val free = getApplication<Application>().filesDir.usableSpace
        log("Preparing ${pending.size} board packages: ${bytes(download)} to download, ${bytes(needed)} of storage.",
            *pending.map { "${it.title}: ${bytes(it.downloadBytes)} download, ${bytes(it.diskBytes)} unpacked" }.toTypedArray(),
            "Free storage: ${bytes(free)}")
        if (free < needed) {
            return ask(SetupChoice.RETRY, "The board packages need ${bytes(needed)} free and ${bytes(free)} is free. " +
                "Free some storage, then retry.", SetupTone.FAIL)
        }
        val total = pending.sumOf { it.downloadBytes + it.diskBytes }.toFloat().coerceAtLeast(1f)
        // Up to PARALLEL_PACKAGES packages download and unpack side by side. One failure never stops the others:
        // every package gets its chance, then the failures are offered for a retry together.
        val lock = Any()
        val shares = HashMap<String, Float>()
        val rows = LinkedHashMap<String, SetupRow>()
        var ready = 0
        fun publish() = synchronized(lock) {
            val doneBytes = pending.sumOf { (it.downloadBytes + it.diskBytes) * (shares[it.title] ?: 0f).toDouble() }
            val status = "Preparing board packages ($ready of ${pending.size} done, ${rows.size} in progress)…"
            val active = rows.values.toList()
            state.update { it.copy(status = status, progress = (doneBytes / total).toFloat(), active = active) }
        }
        state.update { it.copy(skippable = true) }
        publish()
        val gate = Semaphore(PARALLEL_PACKAGES)
        val failures = coroutineScope {
            pending.map { item ->
                async(Dispatchers.IO) {
                    gate.withPermit {
                        val started = SystemClock.elapsedRealtime()
                        synchronized(lock) { rows[item.title] = SetupRow("Preparing ${item.title}…", 0f) }
                        publish()
                        val failure = try {
                            item.install { text, share ->
                                synchronized(lock) {
                                    shares[item.title] = share.coerceIn(0f, 1f)
                                    rows[item.title] = SetupRow(text, share)
                                }
                                publish()
                            }
                            null
                        } catch (cancelled: CancellationException) {
                            throw cancelled
                        } catch (failure: Exception) {
                            failure
                        }
                        synchronized(lock) {
                            rows.remove(item.title)
                            if (failure == null) {
                                shares[item.title] = 1f
                                ready++
                            } else {
                                shares[item.title] = 0f
                            }
                        }
                        if (failure == null) {
                            log("${item.title} ready (${(SystemClock.elapsedRealtime() - started) / 1000} s).")
                            note(synchronized(lock) { ready })
                        } else {
                            log("${item.title} failed: ${failure.message}", failure.toString())
                        }
                        publish()
                        failure?.let { item to it }
                    }
                }
            }.awaitAll().filterNotNull()
        }
        if (failures.isNotEmpty()) {
            val (first, reason) = failures.first()
            val names = failures.joinToString(", ") { it.first.title }
            val message = if (failures.size == 1) "Could not prepare ${first.title}. ${reason.message.orEmpty()}"
            else "Could not prepare ${failures.size} board packages: $names. The others are ready. ${reason.message.orEmpty()}"
            return ask(SetupChoice.RETRY, message.trim(), SetupTone.FAIL)
        }
        done("Every board is ready.")
    }

    /**
     * Verifies every installed board package's files against the list kept when it was installed: each file must
     * be there with its size, and the key files with their contents. A damaged package is removed and prepared
     * again with the missing ones. Up to [PARALLEL_CHECKS] packages are verified side by side, each with its own
     * row, and the check stays on screen at least [INTEGRITY_CHECK_MS] so the rows can be read. Returns the
     * packages, read again when one was removed, and those that need preparing.
     */
    private suspend fun checkIntegrity(packages: List<BoardPackage>): Pair<List<BoardPackage>, List<BoardPackage>> {
        log("Checking the integrity of ${packages.size} board packages, up to $PARALLEL_CHECKS at once.")
        val started = SystemClock.elapsedRealtime()
        val lock = Any()
        val shares = HashMap<String, Float>()
        val rows = LinkedHashMap<String, SetupRow>()
        var finished = 0
        var removed = false
        fun publish() = synchronized(lock) {
            val total = packages.size.coerceAtLeast(1)
            val share = packages.sumOf { (shares[it.title] ?: 0f).toDouble() } / total
            val status = "Checking integrity ($finished of ${packages.size} verified, ${rows.size} in progress)…"
            val active = rows.values.toList()
            state.update { it.copy(status = status, progress = share.toFloat(), active = active) }
        }
        publish()
        val gate = Semaphore(PARALLEL_CHECKS)
        coroutineScope {
            packages.map { item ->
                async(Dispatchers.IO) {
                    gate.withPermit {
                        fun show(share: Float) {
                            synchronized(lock) {
                                shares[item.title] = share
                                rows[item.title] = SetupRow("Verifying ${item.title}… ${(share * 100).toInt()}%", share)
                            }
                            publish()
                        }
                        show(0f)
                        val report = try {
                            item.check { share -> show(share.coerceIn(0f, 1f)) }
                        } catch (cancelled: CancellationException) {
                            throw cancelled
                        } catch (failure: IOException) {
                            IntegrityReport.Damaged(failure.message ?: "it could not be read", 1)
                        }
                        when (report) {
                            is IntegrityReport.Intact -> log("${item.title}: intact (${report.files} files verified).")
                            is IntegrityReport.Baseline -> log(
                                "${item.title}: present. Its file list was recorded now (${report.files} files); " +
                                    "later starts verify against it.",
                            )
                            IntegrityReport.Missing -> log("${item.title}: not installed yet.")
                            is IntegrityReport.Damaged -> {
                                synchronized(lock) { removed = true }
                                val others = if (report.damaged > 1) " and ${report.damaged - 1} more files" else ""
                                log("${item.title}: damaged, ${report.problem}$others. It was removed and will be prepared again.")
                            }
                        }
                        synchronized(lock) {
                            shares[item.title] = 1f
                            rows.remove(item.title)
                            finished++
                        }
                        publish()
                    }
                }
            }.awaitAll()
        }
        log("Integrity check took ${SystemClock.elapsedRealtime() - started} ms.")
        delay((INTEGRITY_CHECK_MS - (SystemClock.elapsedRealtime() - started)).coerceAtLeast(0))
        state.update { it.copy(progress = 1f, active = emptyList()) }
        // A removed package needs its full download and storage again, which the fresh list reports.
        val current = if (removed) withContext(Dispatchers.IO) { controller.boardPackages() } else packages
        return current to withContext(Dispatchers.IO) { current.filterNot { it.installed() } }
    }

    private fun progress(status: String, progress: Float?) = state.update { it.copy(status = status, progress = progress) }

    private fun ask(choice: SetupChoice, status: String, tone: SetupTone = SetupTone.WARN) {
        log(status)
        state.update { it.copy(choice = choice, status = status, tone = tone, active = emptyList(), skippable = false) }
    }

    /** Shows [line] as a finished check for a moment, then opens the workspace. */
    private suspend fun done(line: String) {
        log(line)
        state.update { it.copy(status = line, tone = SetupTone.OK, progress = 1f, active = emptyList(), skippable = false) }
        delay(READY_HOLD_MS)
        state.update { it.copy(done = true) }
    }

    /** A summary line; technical details add [extra] lines under it. */
    private fun log(line: String, vararg extra: String) = state.update { current ->
        current.copy(summary = current.summary + line + "\n",
            details = current.details + line + "\n" + extra.joinToString("") { "    $it\n" })
    }

    private fun metered() =
        getApplication<Application>().getSystemService(ConnectivityManager::class.java)?.isActiveNetworkMetered == true

    private fun bytes(count: Long) = Formatter.formatShortFileSize(getApplication(), count)
}

/** Board packages Bootstrap downloads and unpacks at the same time. */
private const val PARALLEL_PACKAGES = 3

/** Board packages whose integrity is verified at the same time; each reads its own folder. */
private const val PARALLEL_CHECKS = 4

/** The shortest time the integrity check of every board package stays on screen. */
private const val INTEGRITY_CHECK_MS = 600L

/** How long the passed check stays on screen before the workspace opens. */
private const val READY_HOLD_MS = 900L

private val cardShape = RoundedCornerShape(18.dp)

@Composable
internal fun BootstrapScreen(model: BootstrapViewModel, installUpdate: () -> Unit) {
    val state by model.ui.collectAsStateWithLifecycle()
    var details by rememberSaveable { mutableStateOf(false) }
    LaunchedEffect(state.installNow) { if (state.installNow) installUpdate() }
    Column(
        Modifier.fillMaxSize().windowInsetsPadding(WindowInsets.safeDrawing).padding(14.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Row(
            Modifier.fillMaxWidth().glassSheet(cardShape, raised = true).padding(horizontal = 16.dp, vertical = 14.dp),
            horizontalArrangement = Arrangement.spacedBy(12.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            FlasherMark(40.dp)
            Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                Text("MCU Flasher by Naph", Modifier.semantics { heading() }, style = MaterialTheme.typography.titleLarge)
                Text("Runtime setup · Prepare your workspace", style = MaterialTheme.typography.bodySmall, color = Mist)
            }
            Elapsed(state.startedAt)
        }
        Column(
            Modifier.weight(1f).fillMaxWidth().glassSheet(cardShape).padding(horizontal = 16.dp, vertical = 12.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text("Setup activity", Modifier.weight(1f).semantics { heading() }, style = MaterialTheme.typography.titleSmall)
                GlassButton(if (details) "Activity summary" else "Technical details", { details = !details },
                    icon = R.drawable.ic_glass_details)
            }
            state.active.forEach { SetupProgress(it.text, it.progress, SetupTone.ACTIVE, R.drawable.ic_glass_package) }
            if (state.note.isNotEmpty()) Text(state.note, style = MaterialTheme.typography.bodySmall, color = Mist)
            BuildTranscript(if (details) state.details else state.summary, Modifier.weight(1f).fillMaxWidth())
        }
        Column(
            Modifier.fillMaxWidth().glassSheet(cardShape, raised = true).padding(horizontal = 16.dp, vertical = 12.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            val icon = when (state.tone) {
                SetupTone.ACTIVE -> R.drawable.ic_glass_setup
                SetupTone.OK -> R.drawable.ic_glass_check
                SetupTone.WARN, SetupTone.FAIL -> R.drawable.ic_glass_warning
            }
            SetupProgress(state.status, state.progress, state.tone, icon, live = true)
            val choices: List<Pair<String, () -> Unit>> = when (state.choice) {
                SetupChoice.NONE -> if (state.skippable) listOf("Not now" to model::finish) else emptyList()
                SetupChoice.RETRY -> listOf("Continue" to model::finish, "Retry" to model::retry)
                SetupChoice.METERED_UPDATE -> listOf("Not now" to model::skipUpdate, "Download" to model::downloadAnyway)
                SetupChoice.METERED_BOARDS -> listOf("Not now" to model::finish, "Download" to model::downloadAnyway)
                SetupChoice.UPDATE -> listOf("Not now" to model::skipUpdate, "Install update" to installUpdate)
            }
            if (choices.isNotEmpty()) {
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(10.dp, Alignment.End)) {
                    choices.forEachIndexed { index, (label, action) ->
                        GlassButton(label, action, primary = choices.size > 1 && index == choices.lastIndex)
                    }
                }
            }
        }
    }
}

/** The desktop's timer chip: time since Bootstrap started. */
@Composable
private fun Elapsed(startedAt: Long) {
    var now by remember { mutableLongStateOf(SystemClock.elapsedRealtime()) }
    LaunchedEffect(Unit) {
        while (true) {
            delay(1_000)
            now = SystemClock.elapsedRealtime()
        }
    }
    val seconds = (now - startedAt) / 1_000
    val shape = RoundedCornerShape(7.dp)
    Row(
        Modifier.background(FlasherMint.copy(alpha = 0.07f), shape).border(1.dp, FlasherMint.copy(alpha = 0.39f), shape)
            .padding(horizontal = 9.dp, vertical = 5.dp),
        horizontalArrangement = Arrangement.spacedBy(6.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Icon(painterResource(R.drawable.ic_glass_time), contentDescription = null, tint = Mist, modifier = Modifier.size(15.dp))
        Text("${(seconds / 60).toString().padStart(2, '0')}:${(seconds % 60).toString().padStart(2, '0')}",
            style = MaterialTheme.typography.labelLarge)
    }
}

/** The desktop's setup progress row: status, percent and a thin continuous bar. */
@Composable
private fun SetupProgress(text: String, progress: Float?, tone: SetupTone, @DrawableRes icon: Int, live: Boolean = false) {
    val ink = when (tone) {
        SetupTone.ACTIVE, SetupTone.OK -> FlasherMint
        SetupTone.WARN -> IceBlue
        SetupTone.FAIL -> MaterialTheme.colorScheme.error
    }
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
        // The app's own small spinner: it turns while working and fills by the percentage when one is known.
        if (tone == SetupTone.ACTIVE) GlassSpinner(progress = progress, size = 18.dp, color = ink, description = text)
        else Icon(painterResource(icon), contentDescription = null, tint = ink, modifier = Modifier.size(18.dp))
        Text(
            text,
            Modifier.weight(1f).then(if (live) Modifier.semantics { liveRegion = LiveRegionMode.Polite } else Modifier),
            style = MaterialTheme.typography.bodyMedium,
            fontWeight = FontWeight.SemiBold,
        )
        // A dash stands for an unknown percentage, as on the desktop.
        Text(progress?.let { "${(it * 100).toInt()}%" } ?: "—", style = MaterialTheme.typography.bodySmall, color = Mist)
    }
}
