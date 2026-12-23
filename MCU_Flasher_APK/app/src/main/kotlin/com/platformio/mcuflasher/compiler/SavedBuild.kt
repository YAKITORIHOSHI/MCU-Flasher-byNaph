package com.platformio.mcuflasher.compiler

import java.io.DataInputStream
import java.io.DataOutputStream
import java.io.File
import java.io.IOException
import java.nio.ByteBuffer
import java.security.MessageDigest

/** A sketch's firmware for one board, kept in the sketch folder until its sources, board, libraries or tools change. */
internal object SavedBuild {
    private const val MAGIC = 0x4d434657 // "MCFW"
    private const val MAX_IMAGES = 8
    private const val MAX_IMAGE_BYTES = 16 * 1024 * 1024

    /** Everything a build reads: the board, the tool versions, the installed libraries and each compiled file. */
    fun fingerprint(
        board: SketchBoard, tools: String, libraries: Collection<InstalledLibrary>, files: List<Pair<String, String>>,
        /** The sketch's Flavour choices; none keeps the fingerprints saved before Flavour existed. */
        flavour: Map<String, String> = emptyMap(),
    ): String {
        val digest = MessageDigest.getInstance("SHA-256")
        fun add(text: String) {
            val bytes = text.toByteArray()
            digest.update(ByteBuffer.allocate(4).putInt(bytes.size).array())
            digest.update(bytes)
        }
        add("saved-build-1")
        add(board.name)
        add(tools)
        libraries.sortedBy { it.checksum }.forEach { add(it.name); add(it.version); add(it.checksum) }
        files.forEach { (name, text) -> add(name); add(text) }
        if (flavour.isNotEmpty()) {
            add("flavour")
            flavour.toSortedMap().forEach { (menu, option) -> add(menu); add(option) }
        }
        return digest.digest().joinToString("") { "%02x".format(it) }
    }

    fun write(folder: File, board: SketchBoard, fingerprint: String, images: List<BoardImage>) {
        if (!folder.isDirectory && !folder.mkdirs()) throw IOException("Could not create the build folder.")
        val staged = File.createTempFile(".firmware-", ".tmp", folder)
        try {
            staged.outputStream().use { stream ->
                DataOutputStream(stream.buffered()).run {
                    writeInt(MAGIC)
                    writeUTF(fingerprint)
                    writeInt(images.size)
                    images.forEach { image ->
                        writeInt(image.offset)
                        writeInt(image.bytes.size)
                        write(image.bytes)
                    }
                    flush()
                }
                stream.fd.sync()
            }
            if (!staged.renameTo(file(folder, board))) throw IOException("Could not save the build.")
        } finally {
            staged.delete()
        }
    }

    /** The images saved for [board] when they were built from this [fingerprint], or null. */
    fun read(folder: File, board: SketchBoard, fingerprint: String): List<BoardImage>? {
        val file = file(folder, board)
        if (!file.isFile) return null
        return try {
            DataInputStream(file.inputStream().buffered()).use { input ->
                if (input.readInt() != MAGIC || input.readUTF() != fingerprint) return null
                val count = input.readInt()
                if (count !in 1..MAX_IMAGES) return null
                val images = List(count) {
                    val offset = input.readInt()
                    val size = input.readInt()
                    if (offset < 0 || size !in 1..MAX_IMAGE_BYTES) return null
                    BoardImage(offset, ByteArray(size).also(input::readFully))
                }
                if (input.read() != -1) null else images
            }
        } catch (_: IOException) {
            null
        }
    }

    private fun file(folder: File, board: SketchBoard) = File(folder, "${board.name}.firmware")
}
