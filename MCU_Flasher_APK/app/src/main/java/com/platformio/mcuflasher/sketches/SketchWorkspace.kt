package com.platformio.mcuflasher.sketches

import android.text.format.DateUtils
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListState
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.text.input.TextFieldState
import androidx.compose.foundation.text.input.TextObfuscationMode
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedSecureTextField
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.runtime.snapshotFlow
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.platformio.mcuflasher.FlashController
import com.platformio.mcuflasher.R
import com.platformio.mcuflasher.ui.GlassTabs
import com.platformio.mcuflasher.ui.FlasherMark
import com.platformio.mcuflasher.ui.GlassButton
import com.platformio.mcuflasher.ui.GlassDialog
import com.platformio.mcuflasher.ui.GlassIconButton
import com.platformio.mcuflasher.ui.GlassMenu
import com.platformio.mcuflasher.ui.GlassNotice
import com.platformio.mcuflasher.ui.GlassSpinner
import com.platformio.mcuflasher.ui.glassFieldColors
import com.platformio.mcuflasher.ui.glassSheet
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.drop

private enum class SketchSection(val title: String) {
    RECENT("Recent"), LOCAL("Sketches"), CLOUD("Cloud"),
}

@Composable
internal fun SketchWorkspace(
    model: SketchViewModel,
    controller: FlashController,
    notifications: Boolean,
    enableNotifications: () -> Unit,
) {
    val session = model.session
    if (session == null) {
        LoginScreen(model.signingIn, model.authError, model::authenticate, model::clearAuthError)
        return
    }
    key(session.uid) {
        var section by rememberSaveable { mutableStateOf(SketchSection.RECENT) }
        val recentScroll = rememberLazyListState()
        val sketchesScroll = rememberLazyListState()
        val cloudScroll = rememberLazyListState()
        val document = session.document
        if (document == null) {
            val scroll = when (section) {
                SketchSection.RECENT -> recentScroll
                SketchSection.LOCAL -> sketchesScroll
                SketchSection.CLOUD -> cloudScroll
            }
            SketchLibraryScreen(model, session, section, scroll) { section = it }
        } else {
            key(document.name.stem) {
                SketchEditorScreen(model, session, document, controller, notifications, enableNotifications)
            }
        }
    }
}

@Composable
private fun LoginScreen(
    signingIn: Boolean,
    error: String?,
    authenticate: (String, String, Boolean) -> Unit,
    clearAuthError: () -> Unit,
) {
    var email by rememberSaveable { mutableStateOf("") }
    val password = remember { TextFieldState() }
    var create by rememberSaveable { mutableStateOf(false) }
    val focus = LocalFocusManager.current
    val passwordFocus = remember { FocusRequester() }
    val submit = {
        focus.clearFocus()
        authenticate(email, password.text.toString(), create)
    }
    val fieldShape = RoundedCornerShape(14.dp)
    val fieldColors = glassFieldColors()
    val title = if (create) "Create account" else "Sign in"
    LaunchedEffect(password) { snapshotFlow { password.text }.drop(1).collect { clearAuthError() } }

    BoxWithConstraints(
        Modifier.fillMaxSize().windowInsetsPadding(WindowInsets.safeDrawing),
        contentAlignment = Alignment.Center,
    ) {
        val compact = maxHeight < 500.dp
        Column(
            Modifier.widthIn(max = 460.dp).fillMaxWidth().fillMaxHeight()
                .verticalScroll(rememberScrollState()).padding(horizontal = 22.dp, vertical = if (compact) 12.dp else 20.dp),
            verticalArrangement = Arrangement.spacedBy(if (compact) 12.dp else 22.dp, Alignment.CenterVertically),
        ) {
            if (compact) {
                Row(
                    horizontalArrangement = Arrangement.spacedBy(10.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    FlasherMark(44.dp)
                    Text("MCU Flasher", style = MaterialTheme.typography.titleLarge)
                }
            } else {
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    FlasherMark(72.dp)
                    Text("MCU Flasher", style = MaterialTheme.typography.displaySmall)
                    Text(
                        "Edit, compile, and upload Arduino sketches.",
                        style = MaterialTheme.typography.bodyLarge,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
            }
            Column(
                Modifier.fillMaxWidth().glassSheet(raised = true).padding(if (compact) 14.dp else 18.dp),
                verticalArrangement = Arrangement.spacedBy(if (compact) 8.dp else 12.dp),
            ) {
                Text(title, style = MaterialTheme.typography.headlineSmall, modifier = Modifier.semantics { heading() })
                OutlinedTextField(
                    value = email,
                    onValueChange = {
                        email = it
                        clearAuthError()
                    },
                    label = { Text("Email") },
                    singleLine = true,
                    enabled = !signingIn,
                    shape = fieldShape,
                    colors = fieldColors,
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Email, imeAction = ImeAction.Next),
                    keyboardActions = KeyboardActions(onNext = { passwordFocus.requestFocus() }),
                    modifier = Modifier.fillMaxWidth(),
                )
                OutlinedSecureTextField(
                    state = password,
                    label = { Text("Password") },
                    enabled = !signingIn,
                    shape = fieldShape,
                    colors = fieldColors,
                    textObfuscationMode = TextObfuscationMode.Hidden,
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password, imeAction = ImeAction.Done),
                    onKeyboardAction = { submit() },
                    modifier = Modifier.fillMaxWidth().focusRequester(passwordFocus),
                )
                error?.let { GlassNotice(it, failed = true) }
                GlassButton(
                    label = when {
                        signingIn && create -> "Creating account…"
                        signingIn -> "Signing in…"
                        else -> title
                    },
                    onClick = submit,
                    enabled = !signingIn,
                    modifier = Modifier.fillMaxWidth(),
                    primary = true,
                )
                TextButton(
                    onClick = {
                        create = !create
                        clearAuthError()
                    },
                    enabled = !signingIn,
                    modifier = Modifier.align(Alignment.CenterHorizontally),
                ) { Text(if (create) "Back to sign in" else "Create an account") }
            }
        }
    }
}

@Composable
private fun SketchLibraryScreen(
    model: SketchViewModel,
    session: SketchSession,
    section: SketchSection,
    scroll: LazyListState,
    selectSection: (SketchSection) -> Unit,
) {
    var adding by rememberSaveable { mutableStateOf(false) }
    var tickets by rememberSaveable { mutableStateOf(false) }
    var searching by rememberSaveable { mutableStateOf(false) }
    val entries = remember(session.entries, section) {
        when (section) {
            SketchSection.RECENT -> session.entries.filter { it.openedAt > 0 }.sortedByDescending { it.openedAt }
            SketchSection.LOCAL -> session.entries.sortedWith(compareBy(String.CASE_INSENSITIVE_ORDER) { it.name.stem })
            SketchSection.CLOUD -> emptyList()
        }
    }
    LaunchedEffect(section, session.busy) {
        if (section == SketchSection.CLOUD && !session.busy && session.cloudEntries == null && session.cloudError == null) {
            model.refreshCloud()
        }
    }

    SketchLibrary(
        session = session,
        section = section,
        scroll = scroll,
        entries = entries,
        hideError = adding,
        selectSection = selectSection,
        open = model::open,
        openCloud = model::openCloud,
        add = {
            model.clearSketchError()
            adding = true
        },
        refresh = model::refresh,
        refreshCloud = model::refreshCloud,
        signOut = model::signOut,
        openTickets = { tickets = true },
        openSearch = { searching = true },
    )
    if (tickets) DeveloperTicketsScreen(session.uid, session.email) { tickets = false }
    if (searching) SketchSearchCard(session.store, model::openAt) { searching = false }
    if (adding) {
        NewSketchDialog(model, session) {
            model.clearSketchError()
            adding = false
        }
    }
}

@Composable
private fun SketchLibrary(
    session: SketchSession,
    section: SketchSection,
    scroll: LazyListState,
    entries: List<SketchEntry>,
    hideError: Boolean,
    selectSection: (SketchSection) -> Unit,
    open: (SketchName) -> Unit,
    openCloud: (CloudSketchEntry) -> Unit,
    add: () -> Unit,
    refresh: () -> Unit,
    refreshCloud: () -> Unit,
    signOut: () -> Unit,
    openTickets: () -> Unit,
    openSearch: () -> Unit,
) {
    val busy = session.busy
    val isCloud = section == SketchSection.CLOUD
    val listed = if (isCloud) !session.cloudEntries.isNullOrEmpty() else entries.isNotEmpty()
    val error = if (hideError) null else if (isCloud) session.cloudError else session.error
    Box(
        Modifier.fillMaxSize().windowInsetsPadding(WindowInsets.safeDrawing),
        contentAlignment = Alignment.TopCenter,
    ) {
        // The header, title and tabs stay put; only the list below them scrolls, inside its own container.
        Column(Modifier.widthIn(max = 700.dp).fillMaxSize().padding(horizontal = 16.dp)) {
            Column(Modifier.padding(top = 8.dp, bottom = 10.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                LibraryHeader(session.email, busy, signOut, openTickets)
                // A fixed height: the Cloud tab's refresh button never pushes the tabs and the list down.
                Row(Modifier.fillMaxWidth().height(48.dp), verticalAlignment = Alignment.CenterVertically) {
                    Text(
                        "Sketch library", style = MaterialTheme.typography.headlineSmall,
                        modifier = Modifier.weight(1f).semantics { heading() },
                    )
                    // A list on screen keeps its place: refreshing it shows this spinner, not one over the rows.
                    if (busy && listed) GlassSpinner(Modifier.padding(horizontal = 8.dp), description = "Refreshing")
                    if (isCloud) {
                        GlassIconButton(R.drawable.ic_glass_refresh, "Refresh Cloud sketches", refreshCloud,
                            enabled = !busy, size = 40.dp)
                    }
                }
                LibraryTabs(section, selectSection)
                SearchEntryCard(enabled = !busy, onClick = openSearch)
            }
            Box(Modifier.weight(1f).fillMaxWidth()) {
                LazyColumn(
                    // The list's own container: rows scroll under its rounded edge, never over the header.
                    modifier = Modifier.fillMaxSize().clip(RoundedCornerShape(18.dp)),
                    state = scroll,
                    contentPadding = PaddingValues(top = 2.dp, bottom = 86.dp),
                    verticalArrangement = Arrangement.spacedBy(10.dp),
                ) {
                    if (error != null) item {
                        GlassNotice(error, failed = true)
                        if (!isCloud) TextButton(onClick = refresh, enabled = !busy) { Text("Refresh sketches") }
                    }
                    if (isCloud) {
                        val cloud = session.cloudEntries
                        if (cloud?.isEmpty() == true && error == null) item { EmptySketchList(section) }
                        items(cloud.orEmpty(), key = { it.id }) { entry ->
                            val detail = if (entry.fileCount == 1) "Updated ${entry.updated}"
                            else "Updated ${entry.updated} · ${entry.fileCount} files"
                            SketchRow(entry.name, detail, !busy) { openCloud(entry) }
                        }
                    } else {
                        if (entries.isEmpty() && !busy && error == null) item { EmptySketchList(section) }
                        items(entries, key = { it.name.stem }) { entry ->
                            val recent = section == SketchSection.RECENT
                            val time = if (recent) entry.openedAt else entry.savedAt
                            val relativeTime = DateUtils.getRelativeTimeSpanString(
                                time, System.currentTimeMillis(), DateUtils.MINUTE_IN_MILLIS,
                            )
                            SketchRow(entry.name.fileName, "${if (recent) "Opened" else "Saved"} $relativeTime", !busy) {
                                open(entry.name)
                            }
                        }
                    }
                }
                if (busy && !listed) GlassSpinner(Modifier.align(Alignment.Center), size = 28.dp, description = "Loading sketches")
                GlassButton(
                    "New sketch", add, Modifier.align(Alignment.BottomEnd).padding(vertical = 16.dp),
                    enabled = !busy, primary = true, icon = R.drawable.ic_sketch_add, raised = true,
                )
            }
        }
    }
}

/** The search card's entry: it looks like a search field and opens the search over every sketch file. */
@Composable
private fun SearchEntryCard(enabled: Boolean, onClick: () -> Unit) {
    Row(
        Modifier.fillMaxWidth().height(44.dp).glassSheet(RoundedCornerShape(14.dp))
            .clip(RoundedCornerShape(14.dp))
            .clickable(enabled = enabled, role = Role.Button, onClickLabel = "Search sketches", onClick = onClick)
            .padding(horizontal = 14.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Icon(
            painterResource(R.drawable.ic_glass_search), contentDescription = null,
            modifier = Modifier.size(18.dp), tint = MaterialTheme.colorScheme.onSurfaceVariant,
        )
        Text(
            "Search every sketch file",
            style = MaterialTheme.typography.bodyMedium,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
        )
    }
}

@Composable
private fun LibraryHeader(email: String, busy: Boolean, signOut: () -> Unit, openTickets: () -> Unit) {
    var showAccount by remember { mutableStateOf(false) }
    // The desktop's gestures: five taps on the logo, each within 800 ms of the last, open the developer tickets; a
    // single tap opens About MCU Flasher once the 800 ms pass with no second tap, so five taps never open it too.
    var taps by remember { mutableIntStateOf(0) }
    var showAbout by rememberSaveable { mutableStateOf(false) }
    LaunchedEffect(taps) {
        if (taps > 0) {
            delay(LOGO_TAP_WINDOW_MS)
            if (taps == 1) showAbout = true
            taps = 0
        }
    }
    if (showAbout) AboutCard { showAbout = false }
    Row(
        Modifier.fillMaxWidth().glassSheet().padding(horizontal = 8.dp, vertical = 5.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Box(
            Modifier.clip(RoundedCornerShape(12.dp)).clickable(
                interactionSource = null, indication = null, role = Role.Button, onClickLabel = "About MCU Flasher",
            ) {
                if (taps + 1 >= LOGO_TAPS) {
                    taps = 0
                    openTickets()
                } else {
                    taps += 1
                }
            },
        ) { FlasherMark(44.dp) }
        Text(
            "MCU Flasher",
            style = MaterialTheme.typography.titleLarge,
            modifier = Modifier.weight(1f),
        )
        Box {
            GlassIconButton(R.drawable.ic_sketch_account, "Account", { showAccount = true })
            GlassMenu(showAccount, { showAccount = false }) {
                if (email.isNotEmpty()) {
                    Text(
                        email,
                        modifier = Modifier.widthIn(max = 248.dp).padding(horizontal = 16.dp, vertical = 12.dp),
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                        maxLines = 2,
                        overflow = TextOverflow.Ellipsis,
                    )
                    HorizontalDivider()
                }
                DropdownMenuItem(
                    text = { Text("Sign out") },
                    enabled = !busy,
                    onClick = {
                        showAccount = false
                        signOut()
                    },
                )
            }
        }
    }
}

@Composable
private fun LibraryTabs(section: SketchSection, select: (SketchSection) -> Unit) =
    GlassTabs(SketchSection.entries.map { it.title }, section.ordinal) { select(SketchSection.entries[it]) }

@Composable
private fun EmptySketchList(section: SketchSection) {
    val (title, message) = when (section) {
        SketchSection.RECENT -> "No recent sketches" to "Open a sketch and it will appear here."
        SketchSection.LOCAL -> "No saved sketches" to "Create a sketch to start writing Arduino code."
        SketchSection.CLOUD -> "No Cloud sketches" to "Open a local sketch and push it from Files & Cloud."
    }
    Column(
        Modifier.fillMaxWidth().glassSheet().padding(18.dp),
        verticalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        Text(title, style = MaterialTheme.typography.titleMedium)
        Text(message, color = MaterialTheme.colorScheme.onSurfaceVariant)
    }
}

@Composable
private fun SketchRow(title: String, detail: String, enabled: Boolean, open: () -> Unit) {
    Row(
        Modifier.fillMaxWidth().glassSheet(RoundedCornerShape(16.dp))
            .clickable(enabled = enabled, role = Role.Button, onClick = open)
            .padding(horizontal = 12.dp, vertical = 11.dp),
        horizontalArrangement = Arrangement.spacedBy(12.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Box(Modifier.size(42.dp).glassSheet(RoundedCornerShape(12.dp)), contentAlignment = Alignment.Center) {
            Icon(
                painterResource(R.drawable.ic_sketch_code), contentDescription = null,
                tint = MaterialTheme.colorScheme.primary, modifier = Modifier.size(22.dp),
            )
        }
        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
            Text(
                title,
                style = MaterialTheme.typography.titleMedium,
                fontFamily = FontFamily.Monospace,
                maxLines = 2,
                overflow = TextOverflow.Ellipsis,
            )
            Text(
                detail,
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
        Icon(
            painterResource(R.drawable.ic_sketch_open), contentDescription = null,
            tint = MaterialTheme.colorScheme.primary, modifier = Modifier.size(19.dp),
        )
    }
}

@Composable
private fun NewSketchDialog(model: SketchViewModel, session: SketchSession, dismiss: () -> Unit) {
    var input by rememberSaveable { mutableStateOf("") }
    var inputError by rememberSaveable { mutableStateOf<String?>(null) }
    val focus = remember { FocusRequester() }
    val candidate = remember(input) { runCatching { SketchName.parse(input) } }
    val error = inputError ?: session.error
    val create = {
        if (!session.busy) {
            candidate.fold(
                onSuccess = model::create,
                onFailure = { inputError = it.message },
            )
        }
    }
    GlassDialog(
        title = "New sketch",
        onDismiss = { if (!session.busy) dismiss() },
        actions = {
            TextButton(onClick = dismiss, enabled = !session.busy) { Text("Cancel") }
            GlassButton(if (session.busy) "Creating…" else "Create", create, enabled = !session.busy, primary = true)
        },
    ) {
        OutlinedTextField(
            value = input,
            onValueChange = {
                input = it
                inputError = null
                model.clearSketchError()
            },
            label = { Text("Sketch name") },
            supportingText = { Text(error ?: candidate.getOrNull()?.fileName ?: "Saved with the .ino extension") },
            isError = error != null,
            singleLine = true,
            enabled = !session.busy,
            shape = RoundedCornerShape(14.dp),
            colors = glassFieldColors(),
            keyboardOptions = KeyboardOptions(imeAction = ImeAction.Done),
            keyboardActions = KeyboardActions(onDone = { create() }),
            modifier = Modifier.fillMaxWidth().focusRequester(focus),
        )
        LaunchedEffect(Unit) { focus.requestFocus() }
    }
}

private const val LOGO_TAPS = 5
private const val LOGO_TAP_WINDOW_MS = 800L
