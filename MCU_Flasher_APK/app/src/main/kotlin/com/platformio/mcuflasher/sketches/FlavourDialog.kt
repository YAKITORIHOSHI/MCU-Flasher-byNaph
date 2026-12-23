package com.platformio.mcuflasher.sketches

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.platformio.mcuflasher.FlashController
import com.platformio.mcuflasher.R
import com.platformio.mcuflasher.compiler.FlavourMenu
import com.platformio.mcuflasher.compiler.FlavourMenus
import com.platformio.mcuflasher.compiler.SketchSource
import com.platformio.mcuflasher.ui.GlassButton
import com.platformio.mcuflasher.ui.GlassDialog
import com.platformio.mcuflasher.ui.GlassMenu
import com.platformio.mcuflasher.ui.GlassMenuOption
import com.platformio.mcuflasher.ui.GlassNotice
import com.platformio.mcuflasher.ui.GlassSpinner
import com.platformio.mcuflasher.ui.glassSheet
import com.platformio.mcuflasher.ui.theme.FlasherMint
import com.platformio.mcuflasher.ui.theme.Mist
import java.io.IOException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/**
 * Flavour: the selected board's Arduino IDE options for this sketch, as on the desktop's Flavour menu. A sketch starts
 * at the board's defaults; each choice is kept with the sketch, and Restore to default forgets them all.
 */
@Composable
internal fun FlavourDialog(controller: FlashController, source: SketchSource, locked: Boolean, onDismiss: () -> Unit) {
    val scope = rememberCoroutineScope()
    var menus by remember { mutableStateOf<FlavourMenus?>(null) }
    var busy by remember { mutableStateOf(true) }
    var error by remember { mutableStateOf<String?>(null) }
    var notice by remember { mutableStateOf<String?>(null) }
    fun work(action: () -> FlavourMenus?) {
        if (busy && menus != null) return
        busy = true
        error = null
        notice = null
        scope.launch {
            try {
                menus = withContext(Dispatchers.IO) { action() }
            } catch (failure: IOException) {
                error = failure.message ?: "Could not change the Flavour."
            } finally {
                busy = false
            }
        }
    }
    LaunchedEffect(source.folder) { work { controller.flavour(source) } }

    val state = menus
    GlassDialog(
        title = "Flavour",
        onDismiss = onDismiss,
        status = if (busy) {
            { GlassSpinner(description = "Working") }
        } else null,
        actions = {
            GlassButton(
                "Restore to default", { work { controller.restoreFlavour(source).also { notice = "Every option is back at its default." } } },
                compact = true, enabled = !busy && !locked && (state?.changed ?: 0) > 0,
            )
            GlassButton("Close", onDismiss, primary = true, compact = true)
        },
    ) {
        error?.let { GlassNotice(it, failed = true) }
        notice?.let { GlassNotice(it) }
        if (state == null) {
            if (!busy) Text("Select a board in Controls first.", color = Mist)
            return@GlassDialog
        }
        Text(state.board.title, style = MaterialTheme.typography.titleMedium, color = FlasherMint)
        if (state.reason.isNotEmpty()) {
            Text(state.reason, color = Mist)
            return@GlassDialog
        }
        Text(
            if (state.changed == 0) "This sketch uses the board's defaults." else
                "This sketch changes ${state.changed} of ${state.menus.size} options. Compile uses them for this sketch only.",
            color = Mist, style = MaterialTheme.typography.bodySmall,
        )
        if (locked) Text("Options can change once the compile or upload finishes.", color = Mist, style = MaterialTheme.typography.bodySmall)
        state.menus.forEach { menu ->
            FlavourRow(menu, enabled = !busy && !locked) { option ->
                work { controller.setFlavour(source, menu.id, option) }
            }
        }
    }
}

@Composable
private fun FlavourRow(menu: FlavourMenu, enabled: Boolean, choose: (String) -> Unit) {
    var expanded by remember { mutableStateOf(false) }
    Box {
        Row(
            Modifier.fillMaxWidth().glassSheet(RoundedCornerShape(14.dp))
                .clickable(enabled = enabled, role = Role.Button, onClickLabel = "Choose ${menu.title}") { expanded = true }
                .padding(horizontal = 12.dp, vertical = 10.dp),
            horizontalArrangement = Arrangement.spacedBy(10.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Column(Modifier.weight(1f)) {
                Text(
                    menu.title, style = MaterialTheme.typography.labelLarge,
                    fontWeight = if (menu.changed) FontWeight.Bold else FontWeight.Normal,
                    color = if (menu.changed) FlasherMint else MaterialTheme.colorScheme.onSurface,
                )
                Text(
                    menu.label(menu.selected) + if (menu.changed) "" else "  (default)",
                    style = MaterialTheme.typography.bodySmall, color = Mist, maxLines = 2, overflow = TextOverflow.Ellipsis,
                )
            }
            Icon(painterResource(R.drawable.ic_glass_details), contentDescription = null, tint = Mist)
        }
        GlassMenu(expanded, { expanded = false }) {
            menu.options.forEach { option ->
                val label = option.label + when {
                    option.id == menu.default -> "  (default)"
                    !option.supported -> "  (not on Android yet)"
                    else -> ""
                }
                GlassMenuOption(label, chosen = option.id == menu.selected, enabled = option.supported, onClick = {
                    expanded = false
                    if (option.id != menu.selected) choose(option.id)
                })
            }
        }
    }
}
