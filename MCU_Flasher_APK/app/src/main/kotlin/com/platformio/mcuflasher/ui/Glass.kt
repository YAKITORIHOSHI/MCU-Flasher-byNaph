package com.platformio.mcuflasher.ui

import androidx.annotation.DrawableRes
import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.Image
import androidx.compose.foundation.progressSemantics
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxScope
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.RowScope
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LocalContentColor
import androidx.compose.material3.LocalMinimumInteractiveComponentSize
import androidx.compose.material3.LocalTextStyle
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.shadow
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Shape
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import com.platformio.mcuflasher.R
import com.platformio.mcuflasher.ui.theme.BlueInk
import com.platformio.mcuflasher.ui.theme.DeepNavy
import com.platformio.mcuflasher.ui.theme.FlasherMint
import com.platformio.mcuflasher.ui.theme.Frost
import com.platformio.mcuflasher.ui.theme.GlassEdge
import com.platformio.mcuflasher.ui.theme.GlassShadow
import com.platformio.mcuflasher.ui.theme.IceBlue
import com.platformio.mcuflasher.ui.theme.Midnight
import com.platformio.mcuflasher.ui.theme.Mist
import com.platformio.mcuflasher.ui.theme.NightBlue

private val sheetShape = RoundedCornerShape(22.dp)
private val buttonShape = RoundedCornerShape(14.dp)
private val readingShape = RoundedCornerShape(18.dp)
private val sceneShade = Brush.verticalGradient(
    0f to Midnight.copy(alpha = 0.44f),
    0.46f to Midnight.copy(alpha = 0.40f),
    1f to Midnight.copy(alpha = 0.62f),
)
private val sheetLight = Brush.linearGradient(
    0f to IceBlue.copy(alpha = 0.18f),
    0.52f to IceBlue.copy(alpha = 0.055f),
    1f to FlasherMint.copy(alpha = 0.095f),
)
private val sheetRim = Brush.linearGradient(
    0f to GlassEdge.copy(alpha = 0.52f),
    0.46f to GlassEdge.copy(alpha = 0.19f),
    1f to FlasherMint.copy(alpha = 0.36f),
)
private val accentLight = Brush.verticalGradient(
    0f to Color(0xFFBAF1E8),
    0.42f to FlasherMint,
    1f to Color(0xFF65BCB8),
)
private val accentRim = Brush.verticalGradient(
    0f to Frost.copy(alpha = 0.86f),
    1f to Color(0xFF386B73),
)
private val dimRim = GlassEdge.copy(alpha = 0.15f)

/** The desktop application's pre-rendered circuit board, shared across workspace surfaces. */
@Composable
internal fun GlassScene(modifier: Modifier = Modifier, content: @Composable BoxScope.() -> Unit) {
    Box(modifier.background(Midnight)) {
        Image(
            painterResource(R.drawable.flasher_glass_scene),
            contentDescription = null,
            modifier = Modifier.matchParentSize(),
            contentScale = ContentScale.Crop,
        )
        Spacer(Modifier.matchParentSize().background(sceneShade))
        CompositionLocalProvider(LocalContentColor provides Frost) { content() }
    }
}

internal fun Modifier.glassSheet(shape: Shape = sheetShape, raised: Boolean = false): Modifier {
    val shadow = if (raised) {
        Modifier.shadow(9.dp, shape, clip = false, ambientColor = GlassShadow, spotColor = GlassShadow)
    } else Modifier
    return then(shadow)
        .clip(shape)
        .background(BlueInk.copy(alpha = 0.72f))
        .background(sheetLight)
        .border(1.dp, sheetRim, shape)
}

internal fun Modifier.smokedGlass(shape: Shape = readingShape): Modifier =
    clip(shape).background(DeepNavy).border(1.dp, dimRim, shape)

@Composable
internal fun GlassButton(
    label: String,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    enabled: Boolean = true,
    primary: Boolean = false,
    @DrawableRes icon: Int? = null,
    raised: Boolean = false,
    /** 40 dp instead of 48, for screens that need the room, such as the sketch editor. */
    compact: Boolean = false,
) {
    val painted = when {
        !enabled -> Modifier.background(DeepNavy.copy(alpha = 0.66f), buttonShape).border(1.dp, dimRim, buttonShape)
        primary -> Modifier.background(accentLight, buttonShape).border(1.dp, accentRim, buttonShape)
        else -> Modifier.glassSheet(buttonShape)
    }
    // Material pads every tappable control to 48 dp; a compact button is 40 dp all round.
    CompositionLocalProvider(LocalMinimumInteractiveComponentSize provides if (compact) 40.dp else 48.dp) {
        Button(
            onClick = onClick,
            enabled = enabled,
            modifier = modifier
                .heightIn(min = if (compact) 40.dp else 48.dp)
                .then(if (raised) Modifier.shadow(8.dp, buttonShape, clip = false) else Modifier)
                .then(painted),
            shape = buttonShape,
            colors = ButtonDefaults.buttonColors(
                containerColor = Color.Transparent,
                contentColor = if (primary) DeepNavy else Frost,
                disabledContainerColor = Color.Transparent,
                disabledContentColor = Mist.copy(alpha = 0.65f),
            ),
            contentPadding = if (compact) PaddingValues(horizontal = 10.dp, vertical = 4.dp)
            else PaddingValues(horizontal = 12.dp, vertical = 8.dp),
        ) {
            if (icon != null) {
                Icon(painterResource(icon), contentDescription = null, modifier = Modifier.size(if (compact) 16.dp else 18.dp))
                Spacer(Modifier.width(if (compact) 5.dp else 7.dp))
            }
            Text(label, style = if (compact) MaterialTheme.typography.labelLarge else LocalTextStyle.current)
        }
    }
}

@Composable
internal fun GlassIconButton(
    @DrawableRes icon: Int,
    description: String,
    onClick: () -> Unit,
    enabled: Boolean = true,
    size: Dp = 48.dp,
) {
    CompositionLocalProvider(LocalMinimumInteractiveComponentSize provides minOf(size, 48.dp)) {
        IconButton(onClick = onClick, enabled = enabled, modifier = Modifier.size(size).glassSheet(CircleShape)) {
            Icon(painterResource(icon), contentDescription = description, modifier = Modifier.size(size * 0.46f))
        }
    }
}

/**
 * The desktop's CircularSpinner (main/qt/circular_spinner.py) at its smallest: a 100° arc that turns over a faint
 * track. With [progress] the arc grows from the top instead, so a known total still reads at a glance.
 */
@Composable
internal fun GlassSpinner(
    modifier: Modifier = Modifier,
    progress: Float? = null,
    size: Dp = 16.dp,
    color: Color = FlasherMint,
    description: String = "Working",
) {
    // The desktop turns 8° every 20 ms: one turn in 0.9 s.
    val turn = if (progress == null) {
        rememberInfiniteTransition(label = "spinner")
            .animateFloat(0f, 360f, infiniteRepeatable(tween(900, easing = LinearEasing)), label = "turn")
    } else null
    val shown = progress?.coerceIn(0f, 1f)
    Canvas(
        modifier.size(size).then(
            if (shown != null) Modifier.progressSemantics(shown)
            else Modifier.progressSemantics().semantics { contentDescription = description },
        ),
    ) {
        val stroke = Stroke(width = (size * 0.125f).toPx().coerceAtLeast(1.5f), cap = StrokeCap.Round)
        val inset = stroke.width / 2
        val box = Size(this.size.width - stroke.width, this.size.height - stroke.width)
        val corner = Offset(inset, inset)
        drawArc(color.copy(alpha = 0.16f), 0f, 360f, false, corner, box, style = stroke)
        if (shown != null) drawArc(color, -90f, 360f * shown, false, corner, box, style = stroke)
        else drawArc(color, (turn?.value ?: 0f) - 90f, 100f, false, corner, box, style = stroke)
    }
}

@Composable
internal fun FlasherMark(size: Dp) {
    Box(Modifier.size(size).glassSheet(RoundedCornerShape(size / 3), raised = true)) {
        Image(
            painterResource(R.drawable.ic_flasher_mark),
            contentDescription = null,
            modifier = Modifier.matchParentSize(),
        )
    }
}

@Composable
internal fun GlassMenu(
    expanded: Boolean,
    onDismiss: () -> Unit,
    modifier: Modifier = Modifier,
    content: @Composable ColumnScope.() -> Unit,
) {
    DropdownMenu(
        expanded = expanded,
        onDismissRequest = onDismiss,
        modifier = modifier,
        shape = readingShape,
        containerColor = NightBlue,
        tonalElevation = 0.dp,
        border = BorderStroke(1.dp, sheetRim),
        content = content,
    )
}

@Composable
internal fun GlassMenuOption(
    label: String,
    chosen: Boolean,
    onClick: () -> Unit,
    enabled: Boolean = true,
    /** A small second line under the label. */
    detail: String? = null,
) {
    val rowShape = RoundedCornerShape(10.dp)
    val ink = if (chosen) FlasherMint else Frost
    DropdownMenuItem(
        text = {
            Column {
                Text(label, color = ink.copy(alpha = if (enabled) 1f else 0.55f))
                if (detail != null) Text(detail, color = Mist, style = MaterialTheme.typography.labelSmall)
            }
        },
        onClick = onClick,
        enabled = enabled,
        modifier = Modifier.padding(horizontal = 5.dp)
            .clip(rowShape)
            .background(if (chosen) FlasherMint.copy(alpha = 0.12f) else Color.Transparent)
            .semantics { selected = chosen },
        trailingIcon = if (chosen) {
            { Icon(painterResource(R.drawable.ic_glass_check), contentDescription = null, tint = FlasherMint) }
        } else null,
    )
}

@Composable
internal fun glassFieldColors() = OutlinedTextFieldDefaults.colors(
    focusedContainerColor = DeepNavy,
    unfocusedContainerColor = DeepNavy.copy(alpha = 0.74f),
    disabledContainerColor = DeepNavy.copy(alpha = 0.60f),
    errorContainerColor = DeepNavy,
    focusedBorderColor = FlasherMint,
    unfocusedBorderColor = GlassEdge.copy(alpha = 0.38f),
    unfocusedLabelColor = Mist,
)

@Composable
internal fun GlassDialog(
    title: String,
    onDismiss: () -> Unit,
    actions: @Composable () -> Unit,
    expanded: Boolean = false,
    dismissible: Boolean = true,
    /** Progress and messages at the footer's left, so they never move the content. */
    status: (@Composable RowScope.() -> Unit)? = null,
    /** A control at the title's right, such as an info button. */
    titleAction: (@Composable () -> Unit)? = null,
    content: @Composable ColumnScope.() -> Unit,
) {
    Dialog(
        onDismissRequest = { if (dismissible) onDismiss() },
        properties = DialogProperties(
            usePlatformDefaultWidth = false, windowTitle = title,
            dismissOnBackPress = dismissible, dismissOnClickOutside = dismissible,
            // A full-height dialog that fits the system windows shakes while the keyboard is up; it pads for it instead.
            decorFitsSystemWindows = !expanded,
        ),
    ) {
        GlassDialogPanel(title, actions, status, titleAction, expanded, content)
    }
}

@Composable
private fun GlassDialogPanel(
    title: String,
    actions: @Composable () -> Unit,
    status: (@Composable RowScope.() -> Unit)?,
    titleAction: (@Composable () -> Unit)?,
    expanded: Boolean,
    content: @Composable ColumnScope.() -> Unit,
) {
    val panel = (if (expanded) Modifier.safeDrawingPadding() else Modifier).padding(horizontal = 16.dp, vertical = 12.dp)
        .widthIn(max = if (expanded) 1000.dp else 540.dp).fillMaxWidth()
    GlassScene(
        (if (expanded) panel.fillMaxHeight() else panel).clip(sheetShape),
    ) {
        Column(Modifier.fillMaxWidth().glassSheet().padding(if (expanded) 12.dp else 16.dp)) {
            val body = if (expanded) Modifier.weight(1f)
            else Modifier.weight(1f, fill = false).verticalScroll(rememberScrollState())
            Column(
                body.fillMaxWidth(),
                verticalArrangement = Arrangement.spacedBy(if (expanded) 8.dp else 12.dp),
            ) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(
                        title, style = MaterialTheme.typography.headlineSmall,
                        modifier = Modifier.weight(1f).semantics { heading() },
                    )
                    titleAction?.invoke()
                }
                content()
            }
            Spacer(Modifier.height(12.dp))
            HorizontalDivider(color = dimRim)
            Row(
                Modifier.fillMaxWidth().padding(top = 10.dp),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                if (status != null) {
                    Row(
                        Modifier.weight(1f), horizontalArrangement = Arrangement.spacedBy(8.dp),
                        verticalAlignment = Alignment.CenterVertically, content = status,
                    )
                }
                FlowRow(
                    modifier = if (status == null) Modifier.weight(1f) else Modifier,
                    horizontalArrangement = Arrangement.spacedBy(8.dp, Alignment.End),
                    verticalArrangement = Arrangement.spacedBy(6.dp),
                ) { actions() }
            }
        }
    }
}

/** A row of glass tabs; the chosen one is a raised pane of clear glass, not a solid color. */
@Composable
internal fun GlassTabs(labels: List<String>, selected: Int, select: (Int) -> Unit) {
    val chip = RoundedCornerShape(12.dp)
    Row(
        Modifier.fillMaxWidth().glassSheet(RoundedCornerShape(16.dp)).selectableGroup().padding(4.dp),
        horizontalArrangement = Arrangement.spacedBy(4.dp),
    ) {
        labels.forEachIndexed { index, label ->
            val chosen = index == selected
            Box(
                Modifier.weight(1f).heightIn(min = 48.dp)
                    .then(if (chosen) Modifier.liquidGlass(chip) else Modifier.clip(chip))
                    .selectable(selected = chosen, role = Role.Tab, onClick = { select(index) })
                    .padding(horizontal = 8.dp, vertical = 6.dp),
                contentAlignment = Alignment.Center,
            ) {
                Text(
                    label, style = MaterialTheme.typography.labelLarge,
                    color = if (chosen) Frost else Mist.copy(alpha = 0.82f), maxLines = 1,
                )
            }
        }
    }
}

private val liquidFill = Brush.verticalGradient(
    0f to Frost.copy(alpha = 0.30f),
    0.45f to IceBlue.copy(alpha = 0.12f),
    1f to FlasherMint.copy(alpha = 0.16f),
)
private val liquidRim = Brush.verticalGradient(
    0f to Frost.copy(alpha = 0.78f),
    0.55f to GlassEdge.copy(alpha = 0.24f),
    1f to FlasherMint.copy(alpha = 0.62f),
)

/**
 * A raised pane of clear glass: a bright top edge, a light inner fill and a mint foot, the look of the chosen tab.
 * Used for chosen tabs in the sketch library and the editor's file tabs.
 */
internal fun Modifier.liquidGlass(shape: Shape = RoundedCornerShape(12.dp)): Modifier =
    shadow(4.dp, shape, clip = false, ambientColor = GlassShadow, spotColor = GlassShadow)
        .clip(shape)
        .background(NightBlue.copy(alpha = 0.55f))
        .background(liquidFill)
        .border(1.dp, liquidRim, shape)

@Composable
internal fun GlassNotice(message: String, failed: Boolean = false) {
    if (message.isEmpty()) return
    val ink = if (failed) MaterialTheme.colorScheme.error else Mist
    val shape = RoundedCornerShape(12.dp)
    Text(
        message,
        color = ink,
        style = MaterialTheme.typography.bodyMedium,
        modifier = Modifier.fillMaxWidth()
            .background(if (failed) Color(0xFF392A3A) else DeepNavy.copy(alpha = 0.74f), shape)
            .border(1.dp, ink.copy(alpha = 0.28f), shape)
            .padding(horizontal = 11.dp, vertical = 9.dp)
            .semantics { liveRegion = LiveRegionMode.Polite },
    )
}
