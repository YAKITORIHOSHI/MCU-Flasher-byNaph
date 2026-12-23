package com.platformio.mcuflasher.sketches

import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import com.google.gson.JsonElement
import com.google.gson.JsonNull
import com.google.gson.JsonObject
import com.google.gson.JsonParseException
import com.google.gson.JsonParser
import com.google.gson.JsonPrimitive
import com.platformio.mcuflasher.compiler.SECRET_KEYS_NOTE
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLEncoder
import java.security.KeyStore
import java.security.SecureRandom
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec
import kotlin.io.encoding.Base64

/** Seals a value for this phone only, bound to [label] so sealed values cannot be swapped between entries. */
internal interface SecretSealer {
    fun seal(value: String, label: ByteArray): String

    /** The value, or null for another phone's key or damaged bytes. */
    fun unseal(token: String, label: ByteArray): String?
}

/** AES-GCM under a key the Android Keystore keeps and never hands out. */
internal class KeystoreSealer : SecretSealer {
    override fun seal(value: String, label: ByteArray): String {
        val cipher = Cipher.getInstance(TRANSFORMATION)
        cipher.init(Cipher.ENCRYPT_MODE, key())
        cipher.updateAAD(label)
        return Base64.encode(cipher.iv + cipher.doFinal(value.encodeToByteArray()))
    }

    override fun unseal(token: String, label: ByteArray): String? = try {
        val raw = Base64.decode(token)
        val cipher = Cipher.getInstance(TRANSFORMATION)
        cipher.init(Cipher.DECRYPT_MODE, key(), GCMParameterSpec(128, raw, 0, IV_BYTES))
        cipher.updateAAD(label)
        cipher.doFinal(raw, IV_BYTES, raw.size - IV_BYTES).decodeToString(throwOnInvalidSequence = true)
    } catch (_: Exception) {
        null
    }

    private fun key(): SecretKey = synchronized(KeystoreSealer::class.java) {
        val store = KeyStore.getInstance(KEYSTORE).apply { load(null) }
        (store.getKey(ALIAS, null) as? SecretKey) ?: KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, KEYSTORE).run {
            init(
                KeyGenParameterSpec.Builder(ALIAS, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                    .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                    .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                    .setKeySize(256)
                    .build(),
            )
            generateKey()
        }
    }

    private companion object {
        const val KEYSTORE = "AndroidKeyStore"
        const val ALIAS = "mcu_flasher_secret_keys"
        const val TRANSFORMATION = "AES/GCM/NoPadding"
        const val IV_BYTES = 12
    }
}

/** One key of a store: [value] is null when it can't be read here (saved on another phone, or damaged). */
internal data class SecretEntry(val name: String, val type: String, val value: String?)

/**
 * Local Keys (one sketch, in its folder's hidden `.secret-keys`, which never syncs) and Global Keys (every sketch on
 * this phone). Each file is the desktop's JSON: `{"schema": 1, "keys": {NAME: sealed}, "types": {NAME: type}}`.
 */
internal class SecretKeyStore(private val globalFile: File, private val sealer: SecretSealer) {
    enum class Scope(val id: String, val title: String) { LOCAL("local", "Local Keys"), GLOBAL("global", "Global Keys") }

    fun fileOf(scope: Scope, localFile: File?): File = when (scope) {
        Scope.GLOBAL -> globalFile
        Scope.LOCAL -> localFile ?: throw SecretKeyFailure("Open a sketch to keep keys for it.")
    }

    fun entries(scope: Scope, localFile: File?): List<SecretEntry> = synchronized(lock) {
        val data = read(fileOf(scope, localFile))
        val types = types(data)
        keys(data).toSortedMap().map { (name, token) ->
            SecretEntry(name, types[name] ?: SecretKeys.DEFAULT_TYPE, sealer.unseal(token, SecretKeys.label(scope.id, name)))
        }
    }

    /** The readable keys of a store, for builds. */
    fun values(scope: Scope, localFile: File?): Map<String, SecretValue> =
        entries(scope, localFile).mapNotNull { entry -> entry.value?.let { entry.name to SecretValue(entry.type, it) } }.toMap()

    fun store(scope: Scope, localFile: File?, name: String, type: String, value: String) = synchronized(lock) {
        val problem = SecretKeys.nameProblem(name).ifEmpty { SecretKeys.valueProblem(type, value) }
        if (problem.isNotEmpty()) throw SecretKeyFailure(problem)
        val file = fileOf(scope, localFile)
        val data = read(file)
        val keys = data.objectAt("keys")
        val types = data.objectAt("types")
        keys.addProperty(name, sealer.seal(value, SecretKeys.label(scope.id, name)))
        types.addProperty(name, type)
        data.addProperty("schema", 1)
        data.add("keys", keys)
        data.add("types", types)
        write(file, data)
    }

    fun remove(scope: Scope, localFile: File?, name: String) = synchronized(lock) {
        val file = fileOf(scope, localFile)
        val data = read(file)
        data.objectAt("keys").remove(name)
        data.objectAt("types").remove(name)
        write(file, data)
    }

    private fun JsonObject.objectAt(name: String): JsonObject =
        get(name)?.takeIf { it.isJsonObject }?.asJsonObject ?: JsonObject().also { add(name, it) }

    private fun read(file: File): JsonObject = try {
        if (!file.isFile) JsonObject()
        else JsonParser.parseString(file.readText()).takeIf { it.isJsonObject }?.asJsonObject ?: JsonObject()
    } catch (_: JsonParseException) {
        throw SecretKeyFailure("Secret Keys could not read ${file.name}.")
    } catch (_: IOException) {
        throw SecretKeyFailure("Secret Keys could not read ${file.name}.")
    }

    private fun write(file: File, data: JsonObject) {
        file.parentFile?.mkdirs()
        val stage = File(file.parentFile, ".${file.name}.tmp")
        stage.writeText(data.toString() + "\n")
        if (!stage.renameTo(file)) {
            stage.delete()
            throw SecretKeyFailure("Secret Keys could not save ${file.name}.")
        }
    }

    companion object {
        private val lock = Any()

        fun keys(data: JsonObject): Map<String, String> = data.get("keys")?.takeIf { it.isJsonObject }?.asJsonObject
            ?.entrySet()?.filter { (name, token) -> SecretKeys.NAME.matches(name) && token.isString() }
            ?.associate { (name, token) -> name to token.asString }.orEmpty()

        fun types(data: JsonObject): Map<String, String> = data.get("types")?.takeIf { it.isJsonObject }?.asJsonObject
            ?.entrySet()?.filter { (name, type) -> SecretKeys.NAME.matches(name) && type.isString() }
            ?.associate { (name, type) -> name to type.asString }.orEmpty()

        private fun JsonElement.isString() = isJsonPrimitive && asJsonPrimitive.isString
    }
}

/** What a build adds for the keys its sources name, or an `#error` that says why a key can't be built. */
internal object SketchSecrets {
    /** The `secret_keys` module of a MicroPython sketch. */
    fun module(stores: List<Map<String, SecretValue>>, sources: List<Pair<String, String>>): String? {
        val values = SecretKeys.buildValues(stores, sources.map { it.second }, python = true)
        if (values.isEmpty()) return null
        return try {
            SecretKeys.pythonModule(values)
        } catch (failure: SecretKeyFailure) {
            "$SECRET_KEYS_NOTE\n#error ${failure.message}\n"
        }
    }

    /** The header an Arduino build forces in. */
    fun header(stores: List<Map<String, SecretValue>>, sources: List<Pair<String, String>>): String? {
        val values = SecretKeys.buildValues(stores, sources.map { it.second })
        if (values.isEmpty()) return null
        return try {
            SecretKeys.cHeader(values)
        } catch (failure: SecretKeyFailure) {
            "#pragma once\n#error ${SecretKeys.cText(failure.message.orEmpty())}\n"
        }
    }
}

/** The account's vault in the app's Database: `users/<uid>/secret_vault`, shared with the desktop. */
internal interface SecretVaultTransport {
    fun get(): JsonObject

    fun put(path: String, value: JsonElement)

    fun delete(path: String)
}

/**
 * Cloud Keys: the account's vault, kept like a wallet. Values are sealed with the vault's own random key, kept beside
 * them, so they are as private as the account. No build reads them until one is added to Local or Global Keys.
 */
internal class SecretVault(private val transport: SecretVaultTransport, private val random: SecureRandom = SecureRandom()) {
    class Opened(val keys: Map<String, SecretValue>, val password: String)

    fun open(): Opened {
        val vault = transport.get()
        val key = vaultKey(vault)
        val types = SecretKeyStore.types(vault)
        val values = if (key == null) emptyMap() else SecretKeyStore.keys(vault).mapNotNull { (name, token) ->
            SecretKeys.unseal(key, token, SecretKeys.label("cloud", name))
                ?.let { name to SecretValue(types[name] ?: SecretKeys.DEFAULT_TYPE, it) }
        }.toMap()
        val password = vault.get("password")?.takeIf { it.isJsonPrimitive && it.asJsonPrimitive.isString }?.asString.orEmpty()
        return Opened(values.toSortedMap(), password)
    }

    fun store(name: String, type: String, value: String) {
        val problem = SecretKeys.nameProblem(name).ifEmpty { SecretKeys.valueProblem(type, value) }
        if (problem.isNotEmpty()) throw SecretKeyFailure(problem)
        val key = vaultKey(transport.get()) ?: ByteArray(32).also { fresh ->
            // The account's first Cloud Key gives its vault a key.
            random.nextBytes(fresh)
            transport.put("key", JsonPrimitive(Base64.encode(fresh)))
        }
        transport.put("types/$name", JsonPrimitive(type))
        transport.put("keys/$name", JsonPrimitive(SecretKeys.seal(key, value, SecretKeys.label("cloud", name), random)))
    }

    fun remove(name: String) {
        transport.delete("keys/$name")
        transport.delete("types/$name")
    }

    fun setPassword(password: String): String {
        val problem = SecretKeys.passwordProblem(password)
        if (problem.isNotEmpty()) throw SecretKeyFailure(problem)
        val check = SecretKeys.passwordCheck(password, ByteArray(16).also(random::nextBytes))
        transport.put("password", JsonPrimitive(check))
        return check
    }

    private fun vaultKey(vault: JsonObject): ByteArray? = try {
        vault.get("key")?.takeIf { it.isJsonPrimitive }?.asString?.let { Base64.decode(it.trim()) }?.takeIf { it.size == 32 }
    } catch (_: IllegalArgumentException) {
        null
    }
}

/** Sends Firebase ID tokens only to the app's own Database endpoint. */
internal class FirebaseVaultTransport(private val uid: String, token: String) : SecretVaultTransport {
    private val auth = URLEncoder.encode(token, "UTF-8")

    init {
        if (!Regex("[A-Za-z0-9_-]{1,128}").matches(uid) || token.isBlank()) throw CloudSketchFailure("Sign in to use Cloud Keys.")
    }

    override fun get(): JsonObject =
        request("GET", "", null).takeIf { it.isJsonObject }?.asJsonObject ?: JsonObject()

    override fun put(path: String, value: JsonElement) {
        request("PUT", path, value)
    }

    override fun delete(path: String) {
        request("DELETE", path, null)
    }

    private fun request(method: String, path: String, body: JsonElement?): JsonElement {
        require(path.isEmpty() || Regex("(?:key|password|(?:keys|types)/[A-Z_][A-Z0-9_]{0,63})").matches(path))
        val tail = if (path.isEmpty()) "" else "/$path"
        val connection = URL("$CLOUD_DATABASE/users/$uid/secret_vault$tail.json?auth=$auth").openConnection() as HttpURLConnection
        connection.instanceFollowRedirects = false
        connection.connectTimeout = 8_000
        connection.readTimeout = 12_000
        connection.requestMethod = method
        connection.setRequestProperty("Accept", "application/json")
        try {
            if (body != null) {
                val bytes = body.toString().encodeToByteArray()
                connection.doOutput = true
                connection.setRequestProperty("Content-Type", "application/json; charset=utf-8")
                connection.setFixedLengthStreamingMode(bytes.size)
                connection.outputStream.use { it.write(bytes) }
            }
            when (val status = connection.responseCode) {
                200 -> Unit
                401, 403 -> throw CloudSketchFailure("Cloud access was denied. Sign in again and retry.")
                else -> throw CloudSketchFailure("Cloud request failed (HTTP $status).")
            }
            val output = ByteArrayOutputStream()
            connection.inputStream.use { input ->
                val buffer = ByteArray(16 * 1024)
                while (true) {
                    val count = input.read(buffer)
                    if (count < 0) break
                    if (output.size() + count > 4 * 1024 * 1024) throw CloudSketchFailure("The Cloud response is too large.")
                    output.write(buffer, 0, count)
                }
            }
            return JsonParser.parseString(output.toString("UTF-8")) ?: JsonNull.INSTANCE
        } catch (failure: CloudSketchFailure) {
            throw failure
        } catch (_: JsonParseException) {
            throw CloudSketchFailure("The Cloud response is invalid.")
        } catch (_: IOException) {
            throw CloudSketchFailure("Could not reach Cloud. Check your internet connection and try again.")
        } finally {
            connection.disconnect()
        }
    }
}
