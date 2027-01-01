package com.platformio.mcuflasher.assistant

import java.security.MessageDigest
import java.security.SecureRandom

/**
 * The ID the user sees and copies for a conversation: `mc-flshr-AI-` and 16 random letters and digits. Naming one in
 * another conversation continues the conversation there.
 */
internal object ConversationId {
    const val PREFIX = "mc-flshr-AI-"
    private const val LENGTH = 16
    private const val LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
    private val random = SecureRandom()
    private val mention = Regex("(?<![A-Za-z0-9])" + Regex.escape(PREFIX) + "([A-Za-z0-9]+)", RegexOption.IGNORE_CASE)

    fun new(): String = PREFIX + String(CharArray(LENGTH) { LETTERS[random.nextInt(LETTERS.length)] })

    /**
     * The ID shown for the conversation saved as [id]. Conversations from before these IDs keep their file name, and
     * with it their AI edits; theirs is worked out from it, so it is always the same one.
     */
    fun of(id: String): String {
        if (id.startsWith(PREFIX)) return id
        val digest = MessageDigest.getInstance("SHA-256").digest(id.toByteArray())
        return PREFIX + String(CharArray(LENGTH) { LETTERS[(digest[it].toInt() and 0xFF) % LETTERS.length] })
    }

    /** The IDs [text] names, each once, written as the app writes them; a wrong or cut ID is returned too. */
    fun mentioned(text: String): List<String> =
        mention.findAll(text).map { PREFIX + it.groupValues[1].uppercase() }.distinct().toList()
}
