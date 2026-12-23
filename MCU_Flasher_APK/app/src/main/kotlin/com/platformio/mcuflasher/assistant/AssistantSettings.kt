package com.platformio.mcuflasher.assistant

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import androidx.core.content.edit
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/**
 * The user's NVIDIA key and model choice. The key is typed into the app, never built into it, and kept sealed
 * by an AES key that stays inside this phone's keystore.
 */
internal class AssistantSettings(context: Context) {
    private val prefs = context.getSharedPreferences("assistant", Context.MODE_PRIVATE)

    var model: String?
        get() = prefs.getString("model", null)
        set(value) = prefs.edit { putString("model", value) }

    /** The thinking level chosen for [model]; each model keeps its own. */
    fun thinking(model: String): Thinking = prefs.getString("thinking:$model", null)
        ?.let { name -> Thinking.entries.firstOrNull { it.name == name } }
        ?.takeIf { it in NimClient.thinkingLevels(model) } ?: Thinking.DEFAULT

    fun setThinking(model: String, level: Thinking) = prefs.edit { putString("thinking:$model", level.name) }

    /** The saved key, or null when none is saved or this phone's keystore can no longer open it. */
    fun apiKey(): String? = prefs.getString("key", null)?.let { sealed ->
        runCatching {
            val bytes = Base64.decode(sealed, Base64.NO_WRAP)
            val cipher = Cipher.getInstance(TRANSFORMATION)
            cipher.init(Cipher.DECRYPT_MODE, secret(), GCMParameterSpec(128, bytes, 0, IV_BYTES))
            String(cipher.doFinal(bytes, IV_BYTES, bytes.size - IV_BYTES), Charsets.UTF_8)
        }.getOrNull()
    }

    fun saveApiKey(key: String) {
        val cipher = Cipher.getInstance(TRANSFORMATION)
        cipher.init(Cipher.ENCRYPT_MODE, secret())
        val sealed = cipher.iv + cipher.doFinal(key.trim().toByteArray(Charsets.UTF_8))
        prefs.edit { putString("key", Base64.encodeToString(sealed, Base64.NO_WRAP)) }
    }

    fun forgetApiKey() = prefs.edit { remove("key") }

    private fun secret(): SecretKey {
        val store = KeyStore.getInstance(KEYSTORE).apply { load(null) }
        (store.getKey(ALIAS, null) as? SecretKey)?.let { return it }
        val generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, KEYSTORE)
        generator.init(
            KeyGenParameterSpec.Builder(ALIAS, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setKeySize(256)
                .build(),
        )
        return generator.generateKey()
    }

    private companion object {
        const val KEYSTORE = "AndroidKeyStore"
        const val ALIAS = "nvidia-nim-api-key"
        const val TRANSFORMATION = "AES/GCM/NoPadding"
        const val IV_BYTES = 12
    }
}
