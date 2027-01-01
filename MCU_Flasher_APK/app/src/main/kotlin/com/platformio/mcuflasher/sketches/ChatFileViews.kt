package com.platformio.mcuflasher.sketches

import android.content.ActivityNotFoundException
import android.content.ClipData
import android.content.ClipboardManager
import android.content.ContentResolver
import android.content.Context
import android.graphics.BitmapFactory
import android.net.Uri
import android.widget.Toast
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.platformio.mcuflasher.R
import com.platformio.mcuflasher.assistant.AttachedFile
import com.platformio.mcuflasher.assistant.ChatFile
import com.platformio.mcuflasher.assistant.ChatFiles
import com.platformio.mcuflasher.assistant.ConversationId
import com.platformio.mcuflasher.assistant.NimClient
import com.platformio.mcuflasher.ui.GlassMenu
import com.platformio.mcuflasher.ui.GlassMenuOption
import com.platformio.mcuflasher.ui.GlassSpinner
import com.platformio.mcuflasher.ui.smokedGlass
import com.platformio.mcuflasher.ui.theme.FlasherMint
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.withContext

/** The paper clip in the message box: files, photos, or the picture on the clipboard. */
@Composable
internal fun AttachButton(enabled: Boolean, attach: (List<Uri>) -> Unit) {
    val context = LocalContext.current
    var open by remember { mutableStateOf(false) }
    val files = rememberLauncherForActivityResult(ActivityResultContracts.OpenMultipleDocuments()) { attach(it) }
    val photos = rememberLauncherForActivityResult(ActivityResultContracts.PickMultipleVisualMedia(ChatFiles.MAX_FILES)) { attach(it) }
    fun pick(launch: () -> Unit) {
        open = false
        try {
            launch()
        } catch (_: ActivityNotFoundException) {
            Toast.makeText(context, "This phone has no app to choose files with.", Toast.LENGTH_LONG).show()
        }
    }
    Box {
        IconButton(onClick = { open = true }, enabled = enabled, modifier = Modifier.size(40.dp)) {
            Icon(
                painterResource(R.drawable.ic_glass_attach), contentDescription = "Attach files",
                modifier = Modifier.size(20.dp), tint = if (enabled) FlasherMint else MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
        GlassMenu(open, { open = false }) {
            GlassMenuOption("Files", false, { pick { files.launch(arrayOf("*/*")) } }, detail = "Code, logs, CSV, PDF, pictures")
            GlassMenuOption("Photos", false, {
                pick { photos.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageOnly)) }
            })
            GlassMenuOption("Paste image", false, {
                open = false
                val copied = context.getSystemService(ClipboardManager::class.java)?.primaryClip.fileUris()
                if (copied.isEmpty()) Toast.makeText(context, "No image is copied.", Toast.LENGTH_SHORT).show() else attach(copied)
            })
        }
    }
}

/** The pictures and files a clip holds, as other apps offer them; links and text are left out. */
internal fun ClipData?.fileUris(): List<Uri> = this?.let { clip ->
    (0 until clip.itemCount).mapNotNull { clip.getItemAt(it).uri }.filter { it.scheme == ContentResolver.SCHEME_CONTENT }
}.orEmpty()

/** The files waiting in the message box, each with a cross that takes it off, and what the chosen model makes of pictures. */
@Composable
internal fun AttachedRow(document: SketchDocument, modelId: String?, remove: (AttachedFile) -> Unit, choosePictureModel: () -> Unit) {
    if (document.attached.isEmpty() && document.attaching == 0) return
    Column(Modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Row(
            Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
            horizontalArrangement = Arrangement.spacedBy(6.dp), verticalAlignment = Alignment.CenterVertically,
        ) {
            for (attached in document.attached) {
                FileChip(attached.file, attached, { attached.data }) { remove(attached) }
            }
            if (document.attaching > 0) {
                GlassSpinner(description = "Reading the files")
                Text(
                    if (document.attaching == 1) "Reading the file…" else "Reading ${document.attaching} files…",
                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
        }
        if (document.attached.isNotEmpty()) {
            val bytes = document.attached.sumOf { it.file.bytes }
            Text(
                "${document.attached.size} of ${ChatFiles.MAX_FILES} files, ${ChatFiles.size(bytes)} of 50 MB",
                style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
        if (modelId != null && document.attached.any { it.file.picture } && !NimClient.readsPictures(modelId)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(
                    "$modelId is not known to read pictures.",
                    Modifier.weight(1f), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error,
                )
                TextButton(onClick = choosePictureModel) { Text("Choose one that does") }
            }
        }
    }
}

/** The files of a message in the chat. */
@Composable
internal fun SentFiles(files: List<ChatFile>, read: suspend (ChatFile) -> ByteArray?) {
    FlowRow(
        horizontalArrangement = Arrangement.spacedBy(6.dp, Alignment.End), verticalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        for (file in files) FileChip(file, file.id, { read(file) })
    }
}

@Composable
private fun FileChip(file: ChatFile, key: Any, read: suspend () -> ByteArray?, remove: (() -> Unit)? = null) {
    val shape = RoundedCornerShape(10.dp)
    Row(
        Modifier.smokedGlass(shape).heightIn(min = 44.dp).padding(start = 6.dp, end = if (remove == null) 10.dp else 0.dp),
        horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically,
    ) {
        val picture by produceState<ImageBitmap?>(null, key) {
            if (file.picture) value = read()?.let { withContext(Dispatchers.Default) { thumbnail(it) } }
        }
        val shown = picture
        if (shown != null) {
            Image(
                shown, contentDescription = null, contentScale = ContentScale.Crop,
                modifier = Modifier.padding(vertical = 4.dp).size(40.dp).clip(RoundedCornerShape(7.dp)),
            )
        } else {
            Icon(
                painterResource(R.drawable.ic_glass_details), contentDescription = null, tint = FlasherMint,
                modifier = Modifier.size(18.dp),
            )
        }
        Column(Modifier.widthIn(max = 150.dp).padding(vertical = 4.dp)) {
            Text(file.name, maxLines = 1, overflow = TextOverflow.MiddleEllipsis, style = MaterialTheme.typography.labelMedium)
            Text(
                listOfNotNull(ChatFiles.size(file.bytes), file.note).joinToString(" · "), maxLines = 2, overflow = TextOverflow.Ellipsis,
                style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
        if (remove != null) {
            IconButton(onClick = remove, modifier = Modifier.size(36.dp)) {
                Icon(
                    painterResource(R.drawable.ic_glass_close), contentDescription = "Take ${file.name} off",
                    modifier = Modifier.size(15.dp), tint = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
        }
    }
}

private fun thumbnail(jpeg: ByteArray): ImageBitmap? =
    BitmapFactory.decodeByteArray(jpeg, 0, jpeg.size, BitmapFactory.Options().apply { inSampleSize = 4 })?.asImageBitmap()

/** A conversation's ID with a button that copies it; [id] is the one it is saved under. */
@Composable
internal fun ConversationIdLine(id: String, modifier: Modifier = Modifier) {
    val context = LocalContext.current
    val shown = remember(id) { ConversationId.of(id) }
    var copied by remember(id) { mutableStateOf(false) }
    LaunchedEffect(copied) {
        if (copied) {
            delay(1_200)
            copied = false
        }
    }
    Row(modifier, verticalAlignment = Alignment.CenterVertically) {
        Text(
            shown, Modifier.weight(1f, fill = false), maxLines = 1, overflow = TextOverflow.Ellipsis,
            style = MaterialTheme.typography.labelSmall, fontFamily = FontFamily.Monospace,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
        IconButton(
            onClick = {
                copyText(context, "Conversation ID", shown)
                copied = true
            },
            modifier = Modifier.size(32.dp),
        ) {
            Icon(
                painterResource(if (copied) R.drawable.ic_glass_check else R.drawable.ic_glass_copy),
                contentDescription = if (copied) "Copied" else "Copy the conversation ID",
                modifier = Modifier.size(15.dp), tint = FlasherMint,
            )
        }
    }
}

/** Where an earlier conversation was continued by its ID: what the assistant was given of it opens on a tap. */
@Composable
internal fun ContinuedMarker(label: String, text: String) {
    FoldedNote("Continued here: $label. The assistant knows it up to this point. ", "what it was given") {
        Text(
            text.take(CONTINUED_SHOWN_CHARS) + if (text.length > CONTINUED_SHOWN_CHARS) "\n[…]" else "",
            style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
    }
}

/** The card shows the start of a long conversation; its own sketch's history has all of it. */
private const val CONTINUED_SHOWN_CHARS = 6_000
