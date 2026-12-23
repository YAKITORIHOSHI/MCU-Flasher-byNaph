package com.platformio.mcuflasher.ui.theme

import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color

private val GlassColorScheme = darkColorScheme(
    primary = FlasherMint,
    onPrimary = DeepNavy,
    primaryContainer = NightBlue,
    onPrimaryContainer = Frost,
    secondary = Mist,
    onSecondary = DeepNavy,
    secondaryContainer = BlueInk,
    onSecondaryContainer = Frost,
    tertiary = IceBlue,
    onTertiary = DeepNavy,
    background = Midnight,
    onBackground = Frost,
    surface = Midnight,
    onSurface = Frost,
    surfaceVariant = BlueInk,
    onSurfaceVariant = Mist,
    surfaceContainerLowest = DeepNavy,
    surfaceContainerLow = Midnight,
    surfaceContainer = BlueInk,
    surfaceContainerHigh = NightBlue,
    surfaceContainerHighest = OceanBlue,
    outline = SlateBlue,
    outlineVariant = Color(0xFF425E79),
    error = Color(0xFFFFB4AB),
)

@Composable
fun MCUFlasherTheme(content: @Composable () -> Unit) {
    MaterialTheme(colorScheme = GlassColorScheme, typography = FlasherTypography, content = content)
}
