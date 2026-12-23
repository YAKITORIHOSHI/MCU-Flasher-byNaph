package com.platformio.mcuflasher.sketches

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.interaction.collectIsPressedAsState
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.material3.LocalContentColor
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Text
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import com.platformio.mcuflasher.R
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import androidx.compose.ui.unit.IntOffset

// The desktop Developer Access palette (main/qt/owner_ticket_style.py): neobrutalism on warm paper.
private val Paper = Color(0xFFFFFDF5)
private val Card = Color(0xFFFFFFFF)
private val Ink = Color(0xFF141414)
private val Muted = Color(0xFF49454B)
private val Yellow = Color(0xFFFFE85B)
private val Pink = Color(0xFFFF91D5)
private val Blue = Color(0xFF80C8FF)
private val CopiedGreen = Color(0xFFBBF7D0)
private val DisabledFill = Color(0xFFE7E3E5)
private val DisabledInk = Color(0xFF625D63)
private val NeoShape = RoundedCornerShape(2.dp)

/** A tone's ink and fill, as the desktop's badges and metric cards use them. */
private class Tone(val ink: Color, val fill: Color)

private val ActiveTone = Tone(Color(0xFF135F73), Color(0xFFE7F5FF))
private val FailTone = Tone(Color(0xFFAB1738), Color(0xFFFFE4F4))
private val HighTone = Tone(Color(0xFF9A3B00), Color(0xFFFFEAD9))
private val WarnTone = Tone(Color(0xFF735000), Color(0xFFFFF5B8))
private val OkTone = Tone(Color(0xFF126039), Color(0xFFE4F5E9))
private val MutedTone = Tone(Muted, DisabledFill)

private fun severityTone(severity: String) = when (severity) {
    "Critical" -> FailTone
    "High" -> HighTone
    "Medium" -> WarnTone
    else -> ActiveTone
}

private fun statusTone(status: String) = when (status) {
    "Open" -> ActiveTone
    "In Progress" -> WarnTone
    "Resolved" -> OkTone
    else -> MutedTone
}

/** A neobrutalist block: flat fill, a hard ink border and an unblurred ink shadow offset down and right. */
private fun Modifier.neo(fill: Color, shadow: Dp = 7.dp, border: Dp = 3.dp): Modifier = drawBehind {
    val offset = shadow.toPx()
    if (offset > 0f) {
        drawRoundRect(Ink, topLeft = Offset(offset, offset), size = size, cornerRadius = CornerRadius(2.dp.toPx()))
    }
}.background(fill, NeoShape).border(border, Ink, NeoShape)

/** The state the tickets screen shows. */
private class TicketsState {
    var tickets by mutableStateOf<List<DeveloperTicket>>(emptyList())
    var loading by mutableStateOf(true)
    var busy by mutableStateOf(false)
    var error by mutableStateOf<String?>(null)
    var notice by mutableStateOf<String?>(null)
}

/**
 * The desktop's Developer Access tickets, opened by tapping the sketch library's logo five times: the signed-in
 * account's private issue tickets at /owner/{uid}/tickets, in the same neobrutalist design.
 */
@Composable
internal fun DeveloperTicketsScreen(uid: String, email: String, onDismiss: () -> Unit) {
    val state = remember(uid) { TicketsState() }
    val scope = rememberCoroutineScope()
    var filter by rememberSaveable { mutableStateOf("All Status") }
    var editing by remember { mutableStateOf<DeveloperTicket?>(null) }
    var creating by rememberSaveable { mutableStateOf(false) }
    var deleting by remember { mutableStateOf<DeveloperTicket?>(null) }

    fun run(failure: String, action: (DeveloperTicketsClient) -> Unit, done: String? = null) {
        if (state.busy) return
        state.busy = true
        state.error = null
        scope.launch {
            try {
                val tickets = withContext(Dispatchers.IO) {
                    DeveloperTicketsClient.withClient(uid) { client ->
                        action(client)
                        client.list()
                    }
                }
                state.tickets = tickets
                state.notice = done
            } catch (cancelled: CancellationException) {
                throw cancelled
            } catch (problem: Exception) {
                state.error = (problem as? TicketFailure)?.message ?: failure
            } finally {
                state.busy = false
                state.loading = false
            }
        }
    }
    val reload = { run("Could not load the tickets.", {}) }
    LaunchedEffect(uid) { reload() }
    LaunchedEffect(state.notice) {
        if (state.notice != null) {
            delay(2_500)
            state.notice = null
        }
    }

    Dialog(
        onDismissRequest = onDismiss,
        properties = DialogProperties(
            usePlatformDefaultWidth = false, decorFitsSystemWindows = false, windowTitle = "Developer tickets",
        ),
    ) {
        NeoTheme {
            Box(Modifier.fillMaxSize().background(Paper).safeDrawingPadding(), contentAlignment = Alignment.TopCenter) {
                Column(Modifier.widthIn(max = 900.dp).fillMaxSize()) {
                    TicketsHeader(email, state.busy, reload, onDismiss) { creating = true }
                    val shown = if (filter == "All Status") state.tickets else state.tickets.filter { it.status == filter }
                    LazyColumn(
                        Modifier.weight(1f).fillMaxWidth(),
                        contentPadding = PaddingValues(start = 16.dp, end = 23.dp, top = 4.dp, bottom = 28.dp),
                        verticalArrangement = Arrangement.spacedBy(18.dp),
                    ) {
                        item { Metrics(state.tickets) }
                        item { StatusFilter(filter) { filter = it } }
                        state.error?.let { item { Banner(it, FailTone) } }
                        state.notice?.let { item { Banner(it, OkTone) } }
                        when {
                            state.loading -> item { Banner("Loading tickets…", ActiveTone) }
                            shown.isEmpty() -> item {
                                Banner(
                                    if (state.tickets.isEmpty()) "No tickets yet. Tap New ticket to log a defect."
                                    else "No tickets are $filter.",
                                    MutedTone,
                                )
                            }
                            else -> items(shown, key = { it.id }) { ticket ->
                                TicketCard(
                                    ticket,
                                    enabled = !state.busy,
                                    changeStatus = { status ->
                                        run("Could not change the status.", { client ->
                                            client.patch(ticket.id, mapOf("status" to status, "updated_at" to DeveloperTicket.now()))
                                        }, "Marked ${ticket.title} $status.")
                                    },
                                    edit = { editing = ticket },
                                    delete = { deleting = ticket },
                                )
                            }
                        }
                    }
                }
            }

            if (creating || editing != null) {
                TicketEditor(
                    editing,
                    busy = state.busy,
                    onDismiss = {
                        creating = false
                        editing = null
                    },
                ) { title, category, severity, status, description ->
                    val existing = editing
                    creating = false
                    editing = null
                    if (existing == null) {
                        val now = DeveloperTicket.now()
                        val ticket = DeveloperTicket(
                            DeveloperTicket.newId(), title, category, severity, status, description, email, now, now,
                        )
                        run("Could not create the ticket.", { it.save(ticket) }, "Created $title.")
                    } else {
                        run("Could not save the ticket.", { client ->
                            client.patch(existing.id, mapOf(
                                "title" to title, "category" to category, "severity" to severity, "status" to status,
                                "description" to description, "updated_at" to DeveloperTicket.now(),
                            ))
                        }, "Saved $title.")
                    }
                }
            }
            deleting?.let { ticket ->
                NeoDialog("Delete ticket?", { deleting = null }) {
                    Text("This deletes “${ticket.title}” from your developer tickets on every device. It cannot be undone.")
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(12.dp, Alignment.End)) {
                        NeoButton("Cancel", { deleting = null })
                        NeoButton("Delete", {
                            deleting = null
                            run("Could not delete the ticket.", { it.delete(ticket.id) }, "Deleted ${ticket.title}.")
                        }, fill = Pink)
                    }
                }
            }
        }
    }
}

/** Light colors with ink text, so fields and menus read on the paper background. */
@Composable
private fun NeoTheme(content: @Composable () -> Unit) {
    MaterialTheme(
        colorScheme = lightColorScheme(
            primary = Ink, onPrimary = Card, background = Paper, onBackground = Ink, surface = Card, onSurface = Ink,
            surfaceVariant = Paper, onSurfaceVariant = Muted, outline = Ink, error = FailTone.ink,
            surfaceContainer = Card, surfaceContainerHigh = Card, surfaceContainerLowest = Card,
        ),
        typography = MaterialTheme.typography,
    ) {
        CompositionLocalProvider(LocalContentColor provides Ink, content = content)
    }
}

@Composable
private fun TicketsHeader(email: String, busy: Boolean, reload: () -> Unit, close: () -> Unit, create: () -> Unit) {
    Column(
        Modifier.fillMaxWidth().padding(start = 16.dp, end = 23.dp, top = 12.dp, bottom = 14.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            Column(Modifier.weight(1f)) {
                Text(
                    "Developer tickets",
                    Modifier.semantics { heading() },
                    style = TextStyle(fontSize = 25.sp, fontWeight = FontWeight.Black, color = Ink),
                )
                Text(
                    if (email.isEmpty()) "Private issue tracker" else "Private issue tracker · $email",
                    color = Muted, style = MaterialTheme.typography.bodySmall, maxLines = 1, overflow = TextOverflow.Ellipsis,
                )
            }
            NeoButton("Close", close, fill = Card)
        }
        Row(horizontalArrangement = Arrangement.spacedBy(12.dp), verticalAlignment = Alignment.CenterVertically) {
            NeoButton("+ New ticket", create, fill = Yellow, enabled = !busy)
            NeoButton(if (busy) "Syncing…" else "Refresh", reload, fill = Blue, enabled = !busy)
        }
    }
}

@Composable
private fun Metrics(tickets: List<DeveloperTicket>) {
    val metrics = listOf(
        Triple("Total", tickets.size, ActiveTone),
        Triple("Critical", tickets.count { it.severity == "Critical" }, FailTone),
        Triple("Open", tickets.count { it.status == "Open" || it.status == "In Progress" }, WarnTone),
        Triple("Resolved", tickets.count { it.status == "Resolved" || it.status == "Closed" }, OkTone),
    )
    FlowRow(
        Modifier.fillMaxWidth(),
        horizontalArrangement = Arrangement.spacedBy(14.dp),
        verticalArrangement = Arrangement.spacedBy(14.dp),
        maxItemsInEachRow = 2,
    ) {
        metrics.forEach { (label, count, tone) ->
            Column(Modifier.weight(1f).neo(tone.fill, shadow = 5.dp).padding(horizontal = 14.dp, vertical = 10.dp)) {
                Text(label.uppercase(), color = tone.ink, style = TextStyle(fontSize = 12.sp, fontWeight = FontWeight.ExtraBold))
                Text("$count", style = TextStyle(fontSize = 28.sp, fontWeight = FontWeight.Black, color = Ink))
            }
        }
    }
}

@Composable
private fun StatusFilter(selected: String, select: (String) -> Unit) {
    Row(
        Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).selectableGroup().padding(bottom = 4.dp, end = 4.dp),
        horizontalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        (listOf("All Status") + TICKET_STATUSES).forEach { status ->
            val chosen = status == selected
            Box(
                Modifier.heightIn(min = 40.dp).neo(if (chosen) Yellow else Card, shadow = if (chosen) 0.dp else 3.dp, border = 2.dp)
                    .selectable(chosen, role = Role.Tab) { select(status) }
                    .padding(horizontal = 12.dp, vertical = 9.dp),
                contentAlignment = Alignment.Center,
            ) {
                Text(status, style = TextStyle(fontWeight = FontWeight.ExtraBold, fontSize = 14.sp, color = Ink))
            }
        }
    }
}

@Composable
private fun Banner(message: String, tone: Tone) {
    Text(
        message,
        Modifier.fillMaxWidth().neo(tone.fill, shadow = 4.dp, border = 2.dp).padding(12.dp)
            .semantics { liveRegion = LiveRegionMode.Polite },
        color = tone.ink,
        style = TextStyle(fontWeight = FontWeight.Bold, fontSize = 14.sp),
    )
}

@Composable
private fun TicketCard(
    ticket: DeveloperTicket,
    enabled: Boolean,
    changeStatus: (String) -> Unit,
    edit: () -> Unit,
    delete: () -> Unit,
) {
    Column(
        Modifier.fillMaxWidth().neo(Card).padding(14.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Row(verticalAlignment = Alignment.Top, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            SelectionContainer(Modifier.weight(1f)) {
                Text(ticket.title, style = TextStyle(fontSize = 18.sp, fontWeight = FontWeight.Black, color = Ink))
            }
            NeoCopy(ticket.title, "ticket title")
        }
        FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Badge(ticket.severity, severityTone(ticket.severity))
            StatusMenu(ticket.status, enabled, changeStatus)
        }
        if (ticket.description.isNotBlank()) {
            Row(
                Modifier.fillMaxWidth().background(Paper, NeoShape).border(2.dp, Ink, NeoShape).padding(10.dp),
                verticalAlignment = Alignment.Top,
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                SelectionContainer(Modifier.weight(1f)) {
                    Text(ticket.description, style = MaterialTheme.typography.bodyMedium, color = Ink)
                }
                NeoCopy(ticket.description, "ticket description")
            }
        }
        Text(
            "${ticket.category} · Updated ${ticket.updatedLabel}" + if (ticket.author.isNotBlank()) " · ${ticket.author}" else "",
            color = Muted, style = TextStyle(fontSize = 12.sp, fontWeight = FontWeight.SemiBold),
        )
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(12.dp, Alignment.End)) {
            NeoButton("Edit", edit, fill = Blue, enabled = enabled, small = true)
            NeoButton("Delete", delete, fill = Pink, enabled = enabled, small = true)
        }
    }
}

@Composable
private fun Badge(text: String, tone: Tone) {
    Text(
        text.uppercase(),
        Modifier.background(tone.fill, NeoShape).border(2.dp, Ink, NeoShape).padding(horizontal = 10.dp, vertical = 6.dp),
        color = tone.ink,
        style = TextStyle(fontSize = 12.sp, fontWeight = FontWeight.Black),
    )
}

@Composable
private fun StatusMenu(status: String, enabled: Boolean, change: (String) -> Unit) {
    var open by remember { mutableStateOf(false) }
    val tone = statusTone(status)
    Box {
        Row(
            Modifier.background(tone.fill, NeoShape).border(2.dp, Ink, NeoShape)
                .clickable(enabled = enabled, role = Role.DropdownList, onClickLabel = "Change status") { open = true }
                .padding(start = 10.dp, end = 6.dp, top = 6.dp, bottom = 6.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(4.dp),
        ) {
            Text(status.uppercase(), color = tone.ink, style = TextStyle(fontSize = 12.sp, fontWeight = FontWeight.Black))
            Icon(painterResource(R.drawable.ic_glass_chevron_down), contentDescription = null, tint = Ink, modifier = Modifier.size(16.dp))
        }
        DropdownMenu(open, { open = false }, Modifier.background(Card).border(2.dp, Ink, NeoShape)) {
            TICKET_STATUSES.forEach { option ->
                DropdownMenuItem(
                    text = {
                        Text(option, style = TextStyle(fontWeight = if (option == status) FontWeight.Black else FontWeight.SemiBold))
                    },
                    onClick = {
                        open = false
                        if (option != status) change(option)
                    },
                )
            }
        }
    }
}

/** The desktop's copy button: flashes green with a check once the text is on the clipboard. */
@Composable
private fun NeoCopy(text: String, what: String) {
    val context = LocalContext.current
    var copied by remember(text) { mutableStateOf(false) }
    LaunchedEffect(copied) {
        if (copied) {
            delay(1_200)
            copied = false
        }
    }
    Box(
        Modifier.size(40.dp).background(if (copied) CopiedGreen else Card, NeoShape).border(2.dp, Ink, NeoShape)
            .clickable(role = Role.Button, onClickLabel = "Copy $what") {
                copyText(context, what, text)
                copied = true
            },
        contentAlignment = Alignment.Center,
    ) {
        Icon(
            painterResource(if (copied) R.drawable.ic_glass_check else R.drawable.ic_glass_copy),
            contentDescription = if (copied) "Copied" else "Copy $what",
            tint = Ink,
            modifier = Modifier.size(20.dp),
        )
    }
}

/** A flat, ink-bordered button whose hard shadow disappears as it is pressed down into it. */
@Composable
private fun NeoButton(
    label: String,
    onClick: () -> Unit,
    fill: Color = Card,
    enabled: Boolean = true,
    small: Boolean = false,
) {
    val interaction = remember { MutableInteractionSource() }
    val pressed by interaction.collectIsPressedAsState()
    val lift = if (small) 3.dp else 4.dp
    Box(
        Modifier.offset {
            val shift = if (pressed) lift.roundToPx() else 0
            IntOffset(shift, shift)
        }
            .heightIn(min = if (small) 40.dp else 48.dp)
            .neo(
                when {
                    !enabled -> DisabledFill
                    pressed -> Pink
                    else -> fill
                },
                shadow = if (pressed || !enabled) 0.dp else lift, border = 2.dp,
            )
            .clickable(interactionSource = interaction, indication = null, enabled = enabled, role = Role.Button, onClick = onClick)
            .padding(horizontal = if (small) 14.dp else 18.dp, vertical = 8.dp),
        contentAlignment = Alignment.Center,
    ) {
        Text(
            label,
            color = if (enabled) Ink else DisabledInk,
            style = TextStyle(fontSize = if (small) 14.sp else 15.sp, fontWeight = FontWeight.Black),
        )
    }
}

@Composable
private fun NeoDialog(title: String, onDismiss: () -> Unit, content: @Composable () -> Unit) {
    Dialog(onDismissRequest = onDismiss, properties = DialogProperties(usePlatformDefaultWidth = false)) {
        NeoTheme {
            Column(
                Modifier.padding(horizontal = 20.dp, vertical = 24.dp).widthIn(max = 560.dp).fillMaxWidth()
                    .neo(Paper).imePadding().verticalScroll(rememberScrollState()).padding(18.dp),
                verticalArrangement = Arrangement.spacedBy(14.dp),
            ) {
                Text(title, Modifier.semantics { heading() }, style = TextStyle(fontSize = 22.sp, fontWeight = FontWeight.Black, color = Ink))
                content()
            }
        }
    }
}

@Composable
private fun neoFieldColors() = OutlinedTextFieldDefaults.colors(
    focusedBorderColor = Ink, unfocusedBorderColor = Ink, focusedLabelColor = Ink, unfocusedLabelColor = Muted,
    focusedContainerColor = Card, unfocusedContainerColor = Card, cursorColor = Ink,
    focusedTextColor = Ink, unfocusedTextColor = Ink,
)

/** Creates a ticket, or edits [ticket]: title, category, severity, status and description, as on the desktop. */
@Composable
private fun TicketEditor(
    ticket: DeveloperTicket?,
    busy: Boolean,
    onDismiss: () -> Unit,
    save: (title: String, category: String, severity: String, status: String, description: String) -> Unit,
) {
    var title by rememberSaveable(ticket?.id) { mutableStateOf(ticket?.title.orEmpty()) }
    var category by rememberSaveable(ticket?.id) { mutableStateOf(ticket?.category ?: "General Defect") }
    var severity by rememberSaveable(ticket?.id) { mutableStateOf(ticket?.severity ?: "Medium") }
    var status by rememberSaveable(ticket?.id) { mutableStateOf(ticket?.status ?: "Open") }
    var description by rememberSaveable(ticket?.id) { mutableStateOf(ticket?.description.orEmpty()) }
    val categories = (TICKET_CATEGORIES + listOfNotNull(ticket?.category)).distinct()
    val valid = title.isNotBlank() && title.length <= 200 && description.length <= 20_000

    NeoDialog(if (ticket == null) "New ticket" else "Edit ticket", onDismiss) {
        OutlinedTextField(
            value = title, onValueChange = { title = it }, modifier = Modifier.fillMaxWidth(),
            label = { Text("Title") }, singleLine = true, shape = NeoShape, colors = neoFieldColors(),
        )
        Choice("Category", categories, category) { category = it }
        Choice("Severity", TICKET_SEVERITIES, severity, ::severityTone) { severity = it }
        Choice("Status", TICKET_STATUSES, status, ::statusTone) { status = it }
        OutlinedTextField(
            value = description, onValueChange = { description = it }, modifier = Modifier.fillMaxWidth().heightIn(min = 140.dp),
            label = { Text("Description") }, minLines = 4, shape = NeoShape, colors = neoFieldColors(),
        )
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(12.dp, Alignment.End)) {
            NeoButton("Cancel", onDismiss)
            NeoButton(
                if (ticket == null) "Create" else "Save",
                { save(title.trim(), category, severity, status, description.trim()) },
                fill = Yellow,
                enabled = valid && !busy,
            )
        }
    }
}

@Composable
private fun Choice(label: String, options: List<String>, selected: String, tone: ((String) -> Tone)? = null, select: (String) -> Unit) {
    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Text(label.uppercase(), color = Muted, style = TextStyle(fontSize = 12.sp, fontWeight = FontWeight.ExtraBold))
        FlowRow(
            Modifier.fillMaxWidth().selectableGroup(),
            horizontalArrangement = Arrangement.spacedBy(8.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            options.forEach { option ->
                val chosen = option == selected
                val fill = when {
                    !chosen -> Card
                    tone != null -> tone(option).fill
                    else -> Yellow
                }
                Box(
                    Modifier.heightIn(min = 40.dp).background(fill, NeoShape).border(if (chosen) 3.dp else 2.dp, Ink, NeoShape)
                        .selectable(chosen, role = Role.RadioButton) { select(option) }
                        .padding(horizontal = 10.dp, vertical = 8.dp),
                    contentAlignment = Alignment.Center,
                ) {
                    Text(
                        option,
                        color = if (chosen && tone != null) tone(option).ink else Ink,
                        style = TextStyle(fontSize = 13.sp, fontWeight = if (chosen) FontWeight.Black else FontWeight.SemiBold),
                    )
                }
            }
        }
    }
}
