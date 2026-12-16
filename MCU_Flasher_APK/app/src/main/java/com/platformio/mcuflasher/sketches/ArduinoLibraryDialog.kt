package com.platformio.mcuflasher.sketches

import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListScope
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.platformio.mcuflasher.FlashController
import com.platformio.mcuflasher.FlashPhase
import com.platformio.mcuflasher.FlashState
import com.platformio.mcuflasher.compiler.LibraryRelease
import com.platformio.mcuflasher.compiler.libraryUpdates
import com.platformio.mcuflasher.compiler.searchArduinoLibraries
import com.platformio.mcuflasher.ui.GlassButton
import com.platformio.mcuflasher.ui.GlassSpinner
import com.platformio.mcuflasher.ui.GlassDialog
import com.platformio.mcuflasher.ui.GlassTabs
import com.platformio.mcuflasher.ui.glassFieldColors
import com.platformio.mcuflasher.ui.smokedGlass
import com.platformio.mcuflasher.ui.theme.FlasherMint
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

@Composable
internal fun ArduinoLibraryDialog(controller: FlashController, flash: FlashState, onDismiss: () -> Unit) {
    // Without a board the catalog lists every library; libraries are shared by every board.
    val architecture = flash.board?.architecture
    val catalog by controller.libraries.collectAsStateWithLifecycle()
    val working = flash.phase == FlashPhase.INSTALLING_LIBRARY
    val canChange = flash.canChangeLibraries
    var showInstalled by rememberSaveable { mutableStateOf(false) }
    var query by rememberSaveable { mutableStateOf("") }
    val focus = LocalFocusManager.current
    val matches by produceState(catalog.releases, catalog.releases, query) {
        value = withContext(Dispatchers.Default) { searchArduinoLibraries(catalog.releases, query) }
    }
    val latest = remember(catalog.releases) { catalog.releases.associateBy(LibraryRelease::key) }
    val updates = remember(catalog.releases, catalog.installed) {
        libraryUpdates(catalog.releases, catalog.installed).associateBy(LibraryRelease::key)
    }
    val installed = remember(catalog.installed) { catalog.installed.entries.sortedBy { it.value.name.lowercase() } }
    val scroll = rememberLazyListState()
    // The library whose details and examples are open, by its key.
    var opened by rememberSaveable { mutableStateOf<String?>(null) }
    // The first load has nothing to show yet: ghost rows stand in the list until the index arrives.
    val ghost = catalog.loading && catalog.releases.isEmpty()
    LaunchedEffect(architecture) { controller.loadLibraries() }
    LaunchedEffect(query, matches, showInstalled) { scroll.requestScrollToItem(0) }

    GlassDialog(
        title = "Libraries",
        onDismiss = onDismiss,
        expanded = true,
        status = {
            if (working) GlassSpinner(description = "Working")
            if (!ghost) Text(
                catalog.message,
                color = if (catalog.failed) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurfaceVariant,
                style = MaterialTheme.typography.bodySmall,
                maxLines = 2,
                overflow = TextOverflow.Ellipsis,
                modifier = Modifier.semantics { liveRegion = LiveRegionMode.Polite },
            )
        },
        actions = {
            if (catalog.failed && catalog.releases.isEmpty()) {
                TextButton(onClick = controller::loadLibraries) { Text("Retry") }
            }
            GlassButton("Close", onDismiss)
        },
    ) {
        GlassTabs(listOf("Search", "Installed (${installed.size})"), if (showInstalled) 1 else 0) {
            focus.clearFocus()
            showInstalled = it == 1
        }
        if (showInstalled) {
            if (updates.isNotEmpty()) {
                Row(
                    Modifier.fillMaxWidth(),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    Text(
                        if (updates.size == 1) "1 update available" else "${updates.size} updates available",
                        Modifier.weight(1f),
                        style = MaterialTheme.typography.bodyMedium,
                    )
                    GlassButton("Update all", controller::updateLibraries, enabled = canChange, primary = true)
                }
            }
        } else {
            OutlinedTextField(
                value = query,
                onValueChange = { query = it },
                modifier = Modifier.fillMaxWidth(),
                label = { Text(if (architecture == null) "Search libraries" else "Search libraries for $architecture") },
                singleLine = true,
                colors = glassFieldColors(),
                keyboardOptions = KeyboardOptions(imeAction = ImeAction.Search),
                keyboardActions = KeyboardActions(onSearch = { focus.clearFocus() }),
            )
        }
        Box(Modifier.weight(1f).fillMaxWidth().smokedGlass()) {
            if (ghost) {
                LibraryGhostList(catalog.message)
            } else LazyColumn(
                state = scroll,
                modifier = Modifier.fillMaxSize(),
                verticalArrangement = Arrangement.spacedBy(4.dp),
            ) {
                if (showInstalled) {
                    if (installed.isEmpty()) emptyRow("No libraries installed.")
                    items(installed, key = { it.key }) { (key, library) ->
                        val update = updates[key]
                        LibraryRow(
                            library.name,
                            if (update != null) "Version ${library.version} · ${update.version} available" else "Version ${library.version}",
                            latest[key]?.description.orEmpty(),
                            open = { opened = key },
                        ) {
                            if (update != null) GlassButton("Update", { controller.installLibrary(update) }, enabled = canChange)
                            GlassButton("Delete", { controller.removeLibrary(key) }, enabled = canChange)
                        }
                    }
                } else {
                    if (!catalog.loading && !catalog.failed && matches.isEmpty()) emptyRow("No matching libraries.")
                    items(matches, key = { it.key }) { release ->
                        val current = catalog.installed[release.key]
                        val update = updates[release.key]
                        LibraryRow(
                            release.name,
                            when {
                                current == null -> release.version
                                update != null -> "Installed ${current.version} · ${update.version} available"
                                else -> "Installed ${current.version}"
                            },
                            release.description,
                            open = if (current != null) ({ opened = release.key }) else null,
                        ) {
                            when {
                                current == null -> GlassButton("Install", {
                                    focus.clearFocus()
                                    controller.installLibrary(release)
                                }, enabled = canChange)
                                update != null -> GlassButton("Update", { controller.installLibrary(update) }, enabled = canChange)
                                else -> InstalledBadge()
                            }
                        }
                    }
                }
            }
            // A reload over a list already shown turns in the middle of the list, not in the footer.
            if (catalog.loading && !ghost) {
                GlassSpinner(Modifier.align(Alignment.Center), size = 28.dp, description = "Loading libraries")
            }
        }
        opened?.let { key -> LibraryDetailsDialog(controller, key) { opened = null } }
    }
}

private fun LazyListScope.emptyRow(message: String) = item {
    Text(message, Modifier.padding(12.dp), style = MaterialTheme.typography.bodyMedium)
}

@Composable
private fun LibraryRow(
    name: String,
    detail: String,
    description: String,
    /** Opens an installed library's details and examples; null for a library that is not installed. */
    open: (() -> Unit)? = null,
    buttons: @Composable () -> Unit,
) {
    Row(
        Modifier.fillMaxWidth()
            .then(if (open != null) Modifier.clickable(onClickLabel = "Show details and examples", onClick = open) else Modifier)
            .padding(horizontal = 12.dp, vertical = 5.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
            Text(name, style = MaterialTheme.typography.titleSmall)
            Text(detail, color = MaterialTheme.colorScheme.onSurfaceVariant, style = MaterialTheme.typography.bodySmall)
            if (description.isNotBlank()) {
                Text(description, style = MaterialTheme.typography.bodySmall, maxLines = 2, overflow = TextOverflow.Ellipsis)
            }
            if (open != null) {
                Text("Details & examples ›", color = FlasherMint, style = MaterialTheme.typography.labelMedium)
            }
        }
        buttons()
    }
    HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
}

/** Shown where Install was, so an installed library still says so in the list. */
@Composable
private fun InstalledBadge() {
    val shape = RoundedCornerShape(12.dp)
    Text(
        "✓ Installed",
        color = FlasherMint,
        style = MaterialTheme.typography.labelLarge,
        modifier = Modifier.border(1.dp, FlasherMint.copy(alpha = 0.45f), shape).padding(horizontal = 12.dp, vertical = 8.dp),
    )
}
