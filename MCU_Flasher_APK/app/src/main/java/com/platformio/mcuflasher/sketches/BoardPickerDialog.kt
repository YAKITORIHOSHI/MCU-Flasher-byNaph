package com.platformio.mcuflasher.sketches

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import com.platformio.mcuflasher.compiler.SketchBoard
import com.platformio.mcuflasher.ui.GlassButton
import com.platformio.mcuflasher.ui.GlassDialog
import com.platformio.mcuflasher.ui.GlassMenuOption
import com.platformio.mcuflasher.ui.theme.FlasherMint

/** Every board in a floating card, grouped by family with a divider and a heading per family, the chosen one checked. */
@Composable
internal fun BoardPickerDialog(current: SketchBoard?, enabled: Boolean, pick: (SketchBoard) -> Unit, onDismiss: () -> Unit) {
    GlassDialog(title = "Board", onDismiss = onDismiss, actions = { GlassButton("Close", onDismiss) }) {
        SketchBoard.entries.groupBy(::boardFamily).entries.forEachIndexed { index, (family, boards) ->
            if (index > 0) {
                HorizontalDivider(
                    // The card already spaces its rows 12 dp apart; the line sits between the families.
                    Modifier.padding(horizontal = 10.dp),
                    color = MaterialTheme.colorScheme.outlineVariant,
                )
            }
            Column(Modifier.selectableGroup()) {
                BoardFamilyHeading(family, boards.size)
                for (board in boards) GlassMenuOption(board.title, board == current, { pick(board) }, enabled)
            }
        }
    }
}

/** The family's name in the accent colour, its board count on the right. */
@Composable
private fun BoardFamilyHeading(family: String, count: Int) {
    Row(
        Modifier.fillMaxWidth().padding(start = 14.dp, end = 14.dp, top = 2.dp, bottom = 4.dp).semantics { heading() },
        horizontalArrangement = Arrangement.SpaceBetween,
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(family.uppercase(), style = MaterialTheme.typography.labelLarge, fontWeight = FontWeight.SemiBold, color = FlasherMint)
        Text(
            if (count == 1) "1 board" else "$count boards",
            style = MaterialTheme.typography.labelSmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
    }
}

internal fun boardFamily(board: SketchBoard) = when {
    board.isAvr -> "Arduino AVR"
    board.isEsp8266 -> "ESP8266"
    else -> "ESP32"
}
