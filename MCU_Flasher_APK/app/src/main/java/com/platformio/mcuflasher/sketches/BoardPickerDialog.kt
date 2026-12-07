package com.platformio.mcuflasher.sketches

import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import com.platformio.mcuflasher.compiler.SketchBoard
import com.platformio.mcuflasher.ui.GlassButton
import com.platformio.mcuflasher.ui.GlassDialog
import com.platformio.mcuflasher.ui.GlassMenuOption

/** Every board in a floating card, grouped by family, with the chosen one checked. */
@Composable
internal fun BoardPickerDialog(current: SketchBoard?, enabled: Boolean, pick: (SketchBoard) -> Unit, onDismiss: () -> Unit) {
    GlassDialog(title = "Board", onDismiss = onDismiss, actions = { GlassButton("Close", onDismiss) }) {
        for ((family, boards) in SketchBoard.entries.groupBy(::boardFamily)) {
            Column(Modifier.selectableGroup()) {
                Text(
                    family, Modifier.padding(start = 14.dp, bottom = 2.dp).semantics { heading() },
                    style = MaterialTheme.typography.labelLarge, color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                for (board in boards) GlassMenuOption(board.title, board == current, { pick(board) }, enabled)
            }
        }
    }
}

private fun boardFamily(board: SketchBoard) = when {
    board.isAvr -> "Arduino AVR"
    board.isEsp8266 -> "ESP8266"
    else -> "ESP32"
}
