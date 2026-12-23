package com.platformio.mcuflasher

import android.content.Context
import android.util.AtomicFile
import java.io.File
import java.io.IOException

/** The USB worker preserves a record across process death after the first flash write. */
internal class FlashAttempt(context: Context) {
    private val directory = File(context.noBackupFilesDir, "firmware")
    private val marker = AtomicFile(File(directory, "flash-attempt"))

    fun wasInterrupted(): Boolean =
        marker.baseFile.exists() || File(directory, "flash-attempt.bak").exists()

    fun begin(operationId: String) {
        if (!directory.isDirectory && !directory.mkdirs()) {
            throw IOException("Android could not prepare private upload storage.")
        }
        val bytes = operationId.encodeToByteArray()
        val output = marker.startWrite()
        try {
            output.write(bytes)
            output.fd.sync()
        } catch (failure: IOException) {
            marker.failWrite(output)
            throw failure
        }
        marker.finishWrite(output)
        if (!marker.openRead().use { it.readBytes() }.contentEquals(bytes)) {
            throw IOException("Android could not record the upload attempt.")
        }
    }

    fun finish() = marker.delete()
}
