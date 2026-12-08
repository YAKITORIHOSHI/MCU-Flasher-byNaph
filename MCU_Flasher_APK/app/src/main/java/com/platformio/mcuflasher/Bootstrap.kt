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
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Icon
import androidx.compose.material3.LinearProgressIndicator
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
import com.platformio.mcuflasher.sketches.BuildTranscript
import com.platformio.mcuflasher.ui.FlasherMark
import com.platformio.mcuflasher.ui.GlassButton
import com.platformio.mcuflasher.ui.glassSheet
import com.platformio.mcuflasher.ui.theme.FlasherMint
import com.platformio.mcuflasher.ui.theme.IceBlue
import com.platformio.mcuflasher.ui.theme.Midnight
import com.platformio.mcuflasher.ui.theme.Mist
import java.io.IOException
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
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
    /** The board package being prepared. */
    val active: SetupRow? = null,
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
        state.update { it.copy(choice = SetupChoice.NONE, tone = SetupTone.ACTIVE, active = null, skippable = false) }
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
        progress("Checking the board packages…", null)
        val packages = controller.boardPackages()
        val pending = withContext(Dispatchers.IO) { packages.filterNot { it.installed() } }
        fun note(ready: Int) = state.update {
            it.copy(note = "${packages.size - pending.size + ready} of ${packages.size} board packages ready")
        }
        note(0)
        if (pending.isEmpty()) return done("Every board is ready.")
        val download = pending.sumOf { it.downloadBytes }
        if (download > 0 && metered() && !allowMetered) {
            return ask(SetupChoice.METERED_BOARDS,
                "The board packages download ${bytes(download)}. This network is metered: download them anyway?")
        }
        // Each archive is deleted once unpacked, so only the largest one adds to the unpacked packages.
        val needed = pending.sumOf { it.diskBytes } + pending.maxOf { it.downloadBytes }
        // Packages are written normally, without allocateBytes, so only space that is free now counts.
        @SuppressLint("UsableSpace") val free = getApplication<Application>().filesDir.usableSpace
        log("Preparing ${pending.size} board packages: ${bytes(download)} to download, ${bytes(needed)} of storage.",
            *pending.map { "${it.title}: ${bytes(it.downloadBytes)} download, ${bytes(it.diskBytes)} unpacked" }.toTypedArray(),
            "Free storage: ${bytes(free)}")
        if (free < needed) {
            return ask(SetupChoice.RETRY, "The board packages need ${bytes(needed)} free and ${bytes(free)} is free. " +
                "Free some storage, then retry.", SetupTone.FAIL)
        }
        val total = pending.sumOf { it.downloadBytes + it.diskBytes }.toFloat()
        var finished = 0L
        state.update { it.copy(skippable = true) }
        for ((index, item) in pending.withIndex()) {
            val started = SystemClock.elapsedRealtime()
            val weight = item.downloadBytes + item.diskBytes
            val status = "Preparing board packages (${index + 1} of ${pending.size})…"
            progress(status, finished / total)
            state.update { it.copy(active = SetupRow("Preparing ${item.title}…", 0f)) }
            try {
                withContext(Dispatchers.IO) {
                    item.install { text, share ->
                        state.update {
                            it.copy(progress = (finished + weight * share) / total, active = SetupRow(text, share))
                        }
                    }
                }
            } catch (cancelled: CancellationException) {
                throw cancelled
            } catch (failure: Exception) {
                log("${item.title} failed: ${failure.message}", failure.toString())
                return ask(SetupChoice.RETRY, "Could not prepare ${item.title}. ${failure.message.orEmpty()}", SetupTone.FAIL)
            }
            finished += weight
            log("${item.title} ready (${(SystemClock.elapsedRealtime() - started) / 1000} s).")
            note(index + 1)
        }
        done("Every board is ready.")
    }

    private fun progress(status: String, progress: Float?) = state.update { it.copy(status = status, progress = progress) }

    private fun ask(choice: SetupChoice, status: String, tone: SetupTone = SetupTone.WARN) {
        log(status)
        state.update { it.copy(choice = choice, status = status, tone = tone, active = null, skippable = false) }
    }

    private fun done(line: String) {
        log(line)
        state.update { it.copy(status = line, tone = SetupTone.OK, progress = 1f, done = true) }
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
            state.active?.let { SetupProgress(it.text, it.progress, SetupTone.ACTIVE, R.drawable.ic_glass_package) }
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
    Column(verticalArrangement = Arrangement.spacedBy(5.dp)) {
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
            Icon(painterResource(icon), contentDescription = null, tint = ink, modifier = Modifier.size(18.dp))
            Text(
                text,
                Modifier.weight(1f).then(if (live) Modifier.semantics { liveRegion = LiveRegionMode.Polite } else Modifier),
                style = MaterialTheme.typography.bodyMedium,
                fontWeight = FontWeight.SemiBold,
            )
            // A dash stands for an unknown percentage, as on the desktop.
            Text(progress?.let { "${(it * 100).toInt()}%" } ?: "—", style = MaterialTheme.typography.bodySmall, color = Mist)
        }
        LinearProgressIndicator(
            progress = { progress ?: 0f },
            modifier = Modifier.fillMaxWidth().height(5.dp),
            color = ink,
            trackColor = Midnight,
            gapSize = 0.dp,
            drawStopIndicator = {},
        )
    }
}
