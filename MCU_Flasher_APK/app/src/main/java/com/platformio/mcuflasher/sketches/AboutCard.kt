package com.platformio.mcuflasher.sketches

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import com.platformio.mcuflasher.ui.FlasherMark
import com.platformio.mcuflasher.ui.GlassButton
import com.platformio.mcuflasher.ui.GlassDialog
import com.platformio.mcuflasher.ui.glassSheet
import com.platformio.mcuflasher.ui.theme.FlasherMint

/**
 * About MCU Flasher, from one tap on the logo, as one click on the desktop app's title opens it: what the app does,
 * its developer, credits and the disclaimer for the whole app. Five taps still open the developer tickets.
 */
@Composable
internal fun AboutCard(onDismiss: () -> Unit) {
    val context = LocalContext.current
    val version = remember {
        runCatching {
            @Suppress("DEPRECATION")
            context.packageManager.getPackageInfo(context.packageName, 0).versionName
        }.getOrNull()
    }
    GlassDialog(
        title = "About MCU Flasher",
        onDismiss = onDismiss,
        actions = { GlassButton("Close", onDismiss, primary = true, compact = true) },
    ) {
        Column(
            Modifier.fillMaxWidth().heightIn(max = 520.dp).verticalScroll(rememberScrollState()),
            verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                FlasherMark(48.dp)
                Column {
                    Text("MCU Flasher", style = MaterialTheme.typography.titleLarge, fontWeight = FontWeight.Bold)
                    Text(
                        if (version != null) "Android app, version $version" else "Android app",
                        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
            }
            Text(
                "Write, compile, upload and monitor microcontroller sketches from this phone, over USB or Wi-Fi, with " +
                    "your sketches kept on the phone and in the Cloud.",
                style = MaterialTheme.typography.bodyMedium,
            )
            AboutSection("Developer", "Naphtali Williams F. Go")
            AboutSection(
                "Credits",
                "Built with Jetpack Compose, the Sora code editor, usb-serial-for-android and Firebase. Board " +
                    "packages, libraries and the AI models you choose come from, and belong to, their own makers.",
            )
            AboutSection(
                "Disclaimer",
                "MCU Flasher is free software under the MIT License and comes with no warranty. Uploading firmware " +
                    "replaces what a board runs: you are responsible for the code you upload, for your hardware, and " +
                    "for using each tool under its owner's terms.",
            )
            AboutSection(
                "AI assistant",
                "The AI models were not created by, and do not belong to, the developer of MCU Flasher. They run on " +
                    "NVIDIA NIM with your own API key and under their owners' and NVIDIA's terms. Check what an AI " +
                    "edit changes before you upload it; AI edits in the assistant keep each one so it can be taken back.",
            )
            Text(
                "© 2026 Naphtali Williams F. Go",
                style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
    }
}

@Composable
private fun AboutSection(title: String, body: String) {
    Column(
        Modifier.fillMaxWidth().glassSheet(RoundedCornerShape(14.dp)).padding(12.dp),
        verticalArrangement = Arrangement.spacedBy(4.dp),
    ) {
        Text(
            title, color = FlasherMint, style = MaterialTheme.typography.labelLarge, fontWeight = FontWeight.SemiBold,
            modifier = Modifier.semantics { heading() },
        )
        Text(body, style = MaterialTheme.typography.bodySmall)
    }
}
