package com.platformio.mcuflasher.sketches

import androidx.compose.foundation.border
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
import androidx.compose.material3.CircularProgressIndicator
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
    LaunchedEffect(architecture) { controller.loadLibraries() }
    LaunchedEffect(query, matches, showInstalled) { scroll.requestScrollToItem(0) }

    GlassDialog(
        title = "Libraries",
        onDismiss = onDismiss,
        expanded = true,
        status = {
            if (catalog.loading || working) CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp)
            Text(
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
        LazyColumn(
            state = scroll,
            modifier = Modifier.weight(1f).fillMaxWidth().smokedGlass(),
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
    }
}

private fun LazyListScope.emptyRow(message: String) = item {
    Text(message, Modifier.padding(12.dp), style = MaterialTheme.typography.bodyMedium)
}

@Composable
private fun LibraryRow(name: String, detail: String, description: String, buttons: @Composable () -> Unit) {
    Row(
        Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 5.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
            Text(name, style = MaterialTheme.typography.titleSmall)
            Text(detail, color = MaterialTheme.colorScheme.onSurfaceVariant, style = MaterialTheme.typography.bodySmall)
            if (description.isNotBlank()) {
                Text(description, style = MaterialTheme.typography.bodySmall, maxLines = 2, overflow = TextOverflow.Ellipsis)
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
