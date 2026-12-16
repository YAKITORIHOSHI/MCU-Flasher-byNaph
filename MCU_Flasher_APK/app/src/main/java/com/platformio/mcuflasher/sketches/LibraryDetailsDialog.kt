package com.platformio.mcuflasher.sketches

import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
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
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import com.platformio.mcuflasher.FlashController
import com.platformio.mcuflasher.R
import com.platformio.mcuflasher.compiler.LibraryDetails
import com.platformio.mcuflasher.compiler.LibraryExample
import com.platformio.mcuflasher.ui.GlassButton
import com.platformio.mcuflasher.ui.GlassDialog
import com.platformio.mcuflasher.ui.GlassIconButton
import com.platformio.mcuflasher.ui.GlassNotice
import com.platformio.mcuflasher.ui.GlassTabs
import com.platformio.mcuflasher.ui.smokedGlass
import com.platformio.mcuflasher.ui.theme.FlasherMint
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.delay

/** Placeholder rows shaped like the library list, shimmering while the index loads. */
@Composable
internal fun LibraryGhostList(message: String, rows: Int = 8) {
    val shimmer = rememberInfiniteTransition(label = "ghost")
    val sweep by shimmer.animateFloat(0f, 1f, infiniteRepeatable(tween(1_300, easing = LinearEasing)), label = "sweep")
    val dim = Color.White.copy(alpha = 0.06f)
    val lit = Color.White.copy(alpha = 0.16f)
    val edge = -600f + sweep * 2_400f
    val brush = Brush.linearGradient(listOf(dim, lit, dim), start = Offset(edge, 0f), end = Offset(edge + 600f, 0f))
    Column(
        Modifier.fillMaxSize().clearAndSetSemantics {
            contentDescription = message
            liveRegion = LiveRegionMode.Polite
        },
    ) {
        Text(
            message,
            Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 10.dp),
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            style = MaterialTheme.typography.bodySmall,
            textAlign = TextAlign.Center,
        )
        repeat(rows) { index ->
            Row(
                Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 8.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    GhostBar(brush, if (index % 2 == 0) 0.55f else 0.4f, 14.dp)
                    GhostBar(brush, 0.28f, 10.dp)
                    GhostBar(brush, 0.92f, 10.dp)
                    GhostBar(brush, if (index % 3 == 0) 0.5f else 0.7f, 10.dp)
                }
                Box(Modifier.width(76.dp).height(36.dp).background(brush, RoundedCornerShape(12.dp)))
            }
            HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant.copy(alpha = 0.5f))
        }
    }
}

@Composable
private fun GhostBar(brush: Brush, fraction: Float, height: Dp) {
    Box(Modifier.fillMaxWidth(fraction).height(height).background(brush, RoundedCornerShape(5.dp)))
}

/** An installed library's library.properties, the headers to include and its example sketches, each copyable. */
@Composable
internal fun LibraryDetailsDialog(controller: FlashController, key: String, onDismiss: () -> Unit) {
    val loaded by produceState<Result<LibraryDetails>?>(null, key) {
        value = try {
            Result.success(controller.libraryDetails(key))
        } catch (cancelled: CancellationException) {
            throw cancelled
        } catch (failure: Exception) {
            Result.failure(failure)
        }
    }
    val details = loaded?.getOrNull()
    var showExamples by rememberSaveable(key) { mutableStateOf(false) }
    var example by rememberSaveable(key) { mutableStateOf<String?>(null) }
    val shown = details?.examples?.firstOrNull { it.path == example }

    GlassDialog(
        title = details?.let { "${it.name} ${it.version}" } ?: "Library",
        onDismiss = onDismiss,
        expanded = true,
        actions = { GlassButton("Close", onDismiss) },
    ) {
        val failure = loaded?.exceptionOrNull()
        when {
            loaded == null -> Box(Modifier.weight(1f).fillMaxWidth().smokedGlass()) {
                LibraryGhostList("Reading the library…", rows = 4)
            }
            failure != null || details == null ->
                GlassNotice(failure?.message ?: "Could not read this library.", failed = true)
            else -> {
                GlassTabs(listOf("About", "Examples (${details.examples.size})"), if (showExamples) 1 else 0) {
                    showExamples = it == 1
                    if (!showExamples) example = null
                }
                Box(Modifier.weight(1f).fillMaxWidth().smokedGlass()) {
                    when {
                        !showExamples -> LibraryAbout(details)
                        shown != null -> ExampleCode(shown) { example = null }
                        details.examples.isEmpty() -> Text(
                            "This library has no example sketches.",
                            Modifier.padding(12.dp),
                            style = MaterialTheme.typography.bodyMedium,
                        )
                        else -> LazyColumn(Modifier.fillMaxSize()) {
                            items(details.examples, key = { it.path }) { item ->
                                Row(
                                    Modifier.fillMaxWidth()
                                        .clickable(role = Role.Button, onClickLabel = "Open example") { example = item.path }
                                        .padding(horizontal = 12.dp, vertical = 12.dp),
                                    verticalAlignment = Alignment.CenterVertically,
                                    horizontalArrangement = Arrangement.spacedBy(10.dp),
                                ) {
                                    Icon(
                                        painterResource(R.drawable.ic_sketch_code), contentDescription = null,
                                        tint = FlasherMint, modifier = Modifier.size(18.dp),
                                    )
                                    Text(
                                        item.path,
                                        Modifier.weight(1f),
                                        style = MaterialTheme.typography.bodyMedium,
                                        fontFamily = FontFamily.Monospace,
                                        maxLines = 2,
                                        overflow = TextOverflow.Ellipsis,
                                    )
                                    Icon(
                                        painterResource(R.drawable.ic_sketch_open), contentDescription = null,
                                        tint = FlasherMint, modifier = Modifier.size(16.dp),
                                    )
                                }
                                HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
                            }
                        }
                    }
                }
            }
        }
    }
}

private val propertyLabels = listOf(
    "sentence" to "Summary",
    "paragraph" to "Description",
    "author" to "Author",
    "maintainer" to "Maintainer",
    "category" to "Category",
    "architectures" to "Architectures",
    "depends" to "Depends on",
    "license" to "License",
    "url" to "Website",
)

@Composable
private fun LibraryAbout(details: LibraryDetails) {
    Column(
        Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(12.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Property("Version", details.version)
        propertyLabels.forEach { (name, label) -> details.properties[name]?.let { Property(label, it) } }
        if (details.includes.isNotEmpty()) {
            val lines = details.includes.joinToString("\n") { "#include <$it>" }
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(
                    "Include in your sketch", Modifier.weight(1f),
                    color = MaterialTheme.colorScheme.onSurfaceVariant, style = MaterialTheme.typography.labelMedium,
                )
                CopyButton(lines, "include lines")
            }
            SelectionContainer {
                Text(lines, fontFamily = FontFamily.Monospace, style = MaterialTheme.typography.bodyMedium)
            }
        }
    }
}

@Composable
private fun Property(label: String, value: String) {
    Column(verticalArrangement = Arrangement.spacedBy(2.dp)) {
        Text(label, color = MaterialTheme.colorScheme.onSurfaceVariant, style = MaterialTheme.typography.labelMedium)
        SelectionContainer { Text(value, style = MaterialTheme.typography.bodyMedium) }
    }
}

@Composable
private fun ExampleCode(example: LibraryExample, back: () -> Unit) {
    Column(Modifier.fillMaxSize()) {
        Row(
            Modifier.fillMaxWidth().padding(horizontal = 6.dp, vertical = 6.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            GlassIconButton(R.drawable.ic_sketch_back, "Back to examples", back, size = 40.dp)
            Text(
                example.path,
                Modifier.weight(1f),
                style = MaterialTheme.typography.titleSmall,
                fontFamily = FontFamily.Monospace,
                maxLines = 2,
                overflow = TextOverflow.Ellipsis,
            )
            CopyButton(example.code, "the example")
        }
        if (example.truncated) GlassNotice("This example is long; the first 128 KiB is shown.")
        HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
        SelectionContainer(
            Modifier.weight(1f).fillMaxWidth().verticalScroll(rememberScrollState())
                .horizontalScroll(rememberScrollState()).padding(12.dp),
        ) {
            Text(example.code, fontFamily = FontFamily.Monospace, style = MaterialTheme.typography.bodySmall, softWrap = false)
        }
    }
}

/** Copies [text] and says so for a moment on the button itself. */
@Composable
internal fun CopyButton(text: String, what: String) {
    val context = LocalContext.current
    var copied by remember(text) { mutableStateOf(false) }
    LaunchedEffect(copied) {
        if (copied) {
            delay(1_500)
            copied = false
        }
    }
    GlassButton(
        if (copied) "Copied" else "Copy",
        {
            copyText(context, what, text)
            copied = true
        },
        icon = if (copied) R.drawable.ic_glass_check else R.drawable.ic_glass_copy,
        compact = true,
    )
}

internal fun copyText(context: Context, label: String, text: String) {
    context.getSystemService(ClipboardManager::class.java)?.setPrimaryClip(ClipData.newPlainText(label, text))
}
