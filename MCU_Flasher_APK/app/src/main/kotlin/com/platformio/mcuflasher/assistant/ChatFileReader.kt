package com.platformio.mcuflasher.assistant

import android.annotation.SuppressLint
import android.content.ContentResolver
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.ImageDecoder
import android.graphics.Matrix
import android.graphics.Paint
import android.graphics.RectF
import android.net.Uri
import android.os.Build
import android.provider.OpenableColumns
import androidx.annotation.RequiresApi
import androidx.core.graphics.createBitmap
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.IOException
import java.util.UUID
import kotlin.math.max
import kotlin.math.roundToInt

/** Reads a file the user picked or pasted into what the model gets of it: a small JPEG, or its text. */
internal class ChatFileReader(private val resolver: ContentResolver, private val cache: File) {
    /**
     * [room] is how many bytes this message's files still may take, [textRoom] how many characters. The values of
     * [secrets] never leave the phone: the text names their keys instead. Throws [ChatFileRefused], which names the
     * file and the reason.
     */
    fun read(uri: Uri, room: Long, textRoom: Int, secrets: List<Pair<String, String>>): AttachedFile {
        val (name, size) = describe(uri)
        val reason = try {
            return prepare(uri, name, size, room, textRoom, secrets)
        } catch (refused: ChatFileRefused) {
            refused.message
        } catch (_: IOException) {
            "It could not be read."
        }
        throw ChatFileRefused("${name ?: "A file"} was not attached. $reason")
    }

    private fun prepare(
        uri: Uri, told: String?, size: Long?, room: Long, textRoom: Int, secrets: List<Pair<String, String>>,
    ): AttachedFile {
        if (size != null && size >= room) throw tooLarge()
        val copy = File.createTempFile("chat-", ".part", cache)
        try {
            val bytes = copy(uri, copy, room)
            if (bytes == 0L) throw ChatFileRefused("It is empty.")
            val id = "f" + UUID.randomUUID().toString().replace("-", "")
            picture(copy)?.let { jpeg ->
                return AttachedFile(ChatFile(id, told ?: "Pasted picture", picture = true, bytes = bytes), jpeg)
            }
            val name = told ?: "Pasted file"
            val limit = minOf(ChatFiles.FILE_TEXT_CHARS, textRoom)
            if (limit < 1_000) throw ChatFileRefused("The other files already hold as much text as one message can send.")
            val (text, left) = text(copy, limit)
            val (shown, hidden) = ChatFiles.hideSecrets(text, secrets)
            if (shown.isBlank()) throw ChatFileRefused("It is empty.")
            val keys = when (hidden) {
                0 -> null
                1 -> "1 Secret Key hidden"
                else -> "$hidden Secret Keys hidden"
            }
            val note = listOfNotNull(left, keys).joinToString(", ").ifEmpty { null }
            return AttachedFile(ChatFile(id, name, picture = false, bytes, shown.length, note), shown.toByteArray())
        } finally {
            copy.delete()
        }
    }

    /** The text of [file] and what of it is left out, if anything. */
    private fun text(file: File, limit: Int): Pair<String, String?> {
        val head = file.inputStream().use { input -> ByteArray(1024).let { it.copyOf(max(0, input.read(it))) } }
        if (PdfText.isPdf(head)) {
            val pdf = try {
                PdfText.read(file.readBytes(), limit)
            } catch (_: OutOfMemoryError) {
                throw ChatFileRefused("It is too large for this phone to read.")
            } catch (_: RuntimeException) {
                throw ChatFileRefused("It is damaged or written in a way the app cannot read.")
            }
            return pdf.text to if (pdf.read < pdf.pages) "first ${pdf.read} of ${pdf.pages} pages" else null
        }
        val (text, cut) = ChatFiles.text(file, limit) ?: throw ChatFileRefused(ChatFiles.UNREADABLE)
        return text to if (cut) "start and end only" else null
    }

    private fun tooLarge() = ChatFileRefused("All files of one message together have to stay under 50 MB.")

    private fun describe(uri: Uri): Pair<String?, Long?> {
        val row = runCatching {
            resolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE), null, null, null)?.use { cursor ->
                if (!cursor.moveToFirst()) return@use null
                val name = cursor.getColumnIndex(OpenableColumns.DISPLAY_NAME).takeIf { it >= 0 && !cursor.isNull(it) }?.let(cursor::getString)
                val size = cursor.getColumnIndex(OpenableColumns.SIZE).takeIf { it >= 0 && !cursor.isNull(it) }?.let(cursor::getLong)
                name to size
            }
        }.getOrNull()
        // A name is shown to the user and the model on one line.
        val name = row?.first?.filterNot(Char::isISOControl)?.trim()?.takeLast(MAX_NAME)?.ifEmpty { null }
        return name to row?.second
    }

    private fun copy(uri: Uri, target: File, room: Long): Long {
        val input = try {
            resolver.openInputStream(uri)
        } catch (_: SecurityException) {
            null
        } ?: throw ChatFileRefused("The app that holds it did not let MCU Flasher read it.")
        var total = 0L
        input.use { source ->
            target.outputStream().use { sink ->
                val buffer = ByteArray(64 * 1024)
                while (true) {
                    val count = source.read(buffer)
                    if (count < 0) break
                    total += count
                    if (total >= room) throw tooLarge()
                    sink.write(buffer, 0, count)
                }
            }
        }
        return total
    }

    /** [file] as an upright JPEG small enough to send, without the place and camera a photo names; null when it is no picture. */
    private fun picture(file: File): ByteArray? {
        val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeFile(file.path, bounds)
        if (bounds.outWidth <= 0 || bounds.outHeight <= 0) return null
        val decoded = try {
            if (Build.VERSION.SDK_INT >= 28) decode(file) else decodeOld(file, bounds)
        } catch (_: IOException) {
            null
        } catch (_: OutOfMemoryError) {
            null
        } ?: throw ChatFileRefused("This phone cannot open the picture.")
        // JPEG has no transparency: a see-through drawing stands on white.
        var shown = createBitmap(decoded.width, decoded.height)
        Canvas(shown).apply { drawColor(Color.WHITE) }.drawBitmap(decoded, 0f, 0f, null)
        decoded.recycle()
        while (true) {
            for (quality in QUALITIES) {
                val out = ByteArrayOutputStream()
                shown.compress(Bitmap.CompressFormat.JPEG, quality, out)
                if (out.size() <= PICTURE_BYTES || (quality == QUALITIES.last() && max(shown.width, shown.height) < 400)) {
                    shown.recycle()
                    return out.toByteArray()
                }
            }
            val smaller = scaled(shown, 0.8f, 0)
            shown.recycle()
            shown = smaller
        }
    }

    @RequiresApi(28)
    private fun decode(file: File): Bitmap = ImageDecoder.decodeBitmap(ImageDecoder.createSource(file)) { decoder, info, _ ->
        val scale = scale(info.size.width, info.size.height)
        decoder.setTargetSize(max(1, (info.size.width * scale).roundToInt()), max(1, (info.size.height * scale).roundToInt()))
        decoder.allocator = ImageDecoder.ALLOCATOR_SOFTWARE
    }

    /**
     * Before Android 9: shrinks and turns the picture by hand. Only a photo's turn is read, so the system's own
     * ExifInterface does, without a library for it.
     */
    @SuppressLint("ExifInterface")
    private fun decodeOld(file: File, bounds: BitmapFactory.Options): Bitmap? {
        val longest = max(bounds.outWidth, bounds.outHeight)
        val options = BitmapFactory.Options().apply {
            inSampleSize = 1
            while (longest / (inSampleSize * 2) >= PICTURE_SIDE) inSampleSize *= 2
        }
        val rough = BitmapFactory.decodeFile(file.path, options) ?: return null
        val turn = when (android.media.ExifInterface(file.path).getAttributeInt("Orientation", 1)) {
            6 -> 90
            3 -> 180
            8 -> 270
            else -> 0
        }
        return scaled(rough, scale(rough.width, rough.height), turn)
    }

    private fun scale(width: Int, height: Int): Float = minOf(1f, PICTURE_SIDE.toFloat() / max(width, height))

    private fun scaled(bitmap: Bitmap, scale: Float, turn: Int): Bitmap {
        val matrix = Matrix().apply {
            setScale(scale, scale)
            postRotate(turn.toFloat())
        }
        val frame = RectF(0f, 0f, bitmap.width.toFloat(), bitmap.height.toFloat()).also(matrix::mapRect)
        matrix.postTranslate(-frame.left, -frame.top)
        val target = createBitmap(max(1, frame.width().roundToInt()), max(1, frame.height().roundToInt()))
        Canvas(target).drawBitmap(bitmap, matrix, Paint(Paint.FILTER_BITMAP_FLAG))
        return target
    }

    private companion object {
        const val MAX_NAME = 80
        /** The longest side of a picture the model gets: enough to read a screenshot or a wiring photo. */
        const val PICTURE_SIDE = 1568
        /** NVIDIA's own examples keep a picture inside a request below 180,000 Base64 characters. */
        const val PICTURE_BYTES = 134_000
        val QUALITIES = listOf(88, 76, 64, 52)
    }
}
