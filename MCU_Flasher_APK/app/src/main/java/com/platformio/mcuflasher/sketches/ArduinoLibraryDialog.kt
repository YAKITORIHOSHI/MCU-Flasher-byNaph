package com.platformio.mcuflasher.sketches

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.platformio.mcuflasher.FlashController
import com.platformio.mcuflasher.FlashPhase
import com.platformio.mcuflasher.FlashState
import com.platformio.mcuflasher.ui.GlassButton
import com.platformio.mcuflasher.ui.GlassDialog
import com.platformio.mcuflasher.ui.GlassNotice
import com.platformio.mcuflasher.ui.glassFieldColors
import com.platformio.mcuflasher.ui.smokedGlass

@Composable
internal fun ArduinoLibraryDialog(controller: FlashController, flash: FlashState, onDismiss: () -> Unit) {
    val board = flash.board ?: return
    val catalog by controller.libraries.collectAsStateWithLifecycle()
    val installing = flash.phase == FlashPhase.INSTALLING_LIBRARY
    var query by rememberSaveable { mutableStateOf("") }
    val focus = LocalFocusManager.current
    val matches = remember(catalog.releases, query) {
        val term = query.trim()
        if (term.isEmpty()) catalog.releases else catalog.releases.filter { it.name.contains(term, ignoreCase = true) }
    }
    LaunchedEffect(board.architecture) { controller.loadLibraries() }

    GlassDialog(
        title = "Add library",
        onDismiss = onDismiss,
        expanded = true,
        actions = {
            if (catalog.failed && catalog.releases.isEmpty()) {
                TextButton(onClick = controller::loadLibraries) { Text("Retry") }
            }
            GlassButton("Close", onDismiss)
        },
    ) {
        OutlinedTextField(
            value = query,
            onValueChange = { query = it },
            modifier = Modifier.fillMaxWidth(),
            label = { Text("Search libraries for ${board.architecture}") },
            singleLine = true,
            colors = glassFieldColors(),
            keyboardOptions = KeyboardOptions(imeAction = ImeAction.Search),
            keyboardActions = KeyboardActions(onSearch = { focus.clearFocus() }),
        )
        GlassNotice(catalog.message, catalog.failed)
        if (catalog.loading || installing) LinearProgressIndicator(Modifier.fillMaxWidth())
        LazyColumn(
            modifier = Modifier.weight(1f).fillMaxWidth().smokedGlass(),
            verticalArrangement = Arrangement.spacedBy(4.dp),
        ) {
            if (!catalog.loading && !catalog.failed && matches.isEmpty()) {
                item {
                    Text("No matching libraries.", Modifier.padding(12.dp), style = MaterialTheme.typography.bodyMedium)
                }
            }
            items(matches, key = { it.key }) { release ->
                val installed = catalog.installed[release.key]
                Row(
                    Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 5.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                        Text(release.name, style = MaterialTheme.typography.titleSmall)
                        Text(
                            if (installed != null) "Installed $installed" else release.version,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                            style = MaterialTheme.typography.bodySmall,
                        )
                        if (release.description.isNotBlank()) {
                            Text(release.description, style = MaterialTheme.typography.bodySmall,
                                maxLines = 2, overflow = TextOverflow.Ellipsis)
                        }
                    }
                    if (installed == null) {
                        GlassButton("Install", {
                            focus.clearFocus()
                            controller.installLibrary(release)
                        }, enabled = flash.canStartOperation)
                    }
                }
                HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
            }
        }
    }
}
