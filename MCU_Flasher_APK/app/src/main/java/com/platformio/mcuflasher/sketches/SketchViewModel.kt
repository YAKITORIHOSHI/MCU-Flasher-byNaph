package com.platformio.mcuflasher.sketches

import android.app.Application
import android.util.Patterns
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import com.google.android.gms.tasks.Tasks
import com.google.firebase.FirebaseApp
import com.google.firebase.FirebaseNetworkException
import com.google.firebase.FirebaseTooManyRequestsException
import com.google.firebase.auth.FirebaseAuth
import com.google.firebase.auth.FirebaseAuthException
import com.google.firebase.auth.FirebaseAuthInvalidCredentialsException
import com.google.firebase.auth.FirebaseAuthInvalidUserException
import com.google.firebase.auth.FirebaseAuthUserCollisionException
import com.google.firebase.auth.FirebaseAuthWeakPasswordException
import com.google.firebase.auth.FirebaseUser
import io.github.rosemoe.sora.text.Content
import io.github.rosemoe.sora.text.ContentListener
import java.io.IOException
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

internal class SketchDocument(stored: StoredSketch) {
    val identity = Any()
    val name = stored.entry.name
    /** The editor's text as Compose state: dirty checks, builds and saves read it. */
    var source by mutableStateOf(stored.source)
        private set
    var savedSource by mutableStateOf(stored.source)
        private set
    /** Sora's text with its cursor and undo history; it outlives each editor view. */
    val content = Content(stored.source).apply {
        if (stored.source == NEW_SKETCH_SOURCE) cursor.set(1, CODE_INDENT.length)
        addContentListener(object : ContentListener {
            override fun beforeReplace(content: Content) = Unit

            override fun afterInsert(content: Content, startLine: Int, startColumn: Int, endLine: Int, endColumn: Int,
                                     insertedContent: CharSequence) {
                source = content.toString()
            }

            override fun afterDelete(content: Content, startLine: Int, startColumn: Int, endLine: Int, endColumn: Int,
                                     deletedContent: CharSequence) {
                source = content.toString()
            }
        })
    }
    val dirty: Boolean get() = source != savedSource
    // Sora's undo history is not Compose state; reading source recomposes callers after every edit.
    val canUndo: Boolean get() = source.let { content.canUndo() }
    val canRedo: Boolean get() = source.let { content.canRedo() }

    fun saved(source: String) {
        savedSource = source
    }
}

internal class SketchSession(val uid: String, val email: String, val store: SketchStore) {
    var entries by mutableStateOf(emptyList<SketchEntry>())
    var cloudEntries by mutableStateOf<List<CloudSketchEntry>?>(null)
    var cloudError by mutableStateOf<String?>(null)
    var cloudSave by mutableStateOf<CloudSaveResult?>(null)
    var document by mutableStateOf<SketchDocument?>(null)
    var busy by mutableStateOf(false)
    var error by mutableStateOf<String?>(null)

    fun updateEntry(entry: SketchEntry) {
        entries = entries.filterNot { it.name == entry.name } + entry
    }
}

internal data class CloudSaveResult(val message: String, val failed: Boolean)

internal class SketchViewModel(application: Application) : AndroidViewModel(application) {
    private val auth = FirebaseAuth.getInstance()
    private val privateStorage = application.noBackupFilesDir
    private val authListener = FirebaseAuth.AuthStateListener { updateAccount(it.currentUser) }
    private var cleared = false

    var session by mutableStateOf<SketchSession?>(null)
        private set
    var signingIn by mutableStateOf(false)
        private set
    var authError by mutableStateOf<String?>(null)
        private set

    init {
        updateAccount(auth.currentUser)
        auth.addAuthStateListener(authListener)
    }

    fun authenticate(email: String, password: String, create: Boolean) {
        if (signingIn || session != null) return
        val address = email.trim()
        authError = when {
            !Patterns.EMAIL_ADDRESS.matcher(address).matches() -> "Enter a valid email address."
            password.isEmpty() -> "Enter your password."
            create && password.length < 6 -> "Use at least six characters for your password."
            else -> null
        }
        if (authError != null) return

        signingIn = true
        val attempt = if (create) auth.createUserWithEmailAndPassword(address, password)
        else auth.signInWithEmailAndPassword(address, password)
        attempt.addOnCompleteListener { result ->
            if (cleared) return@addOnCompleteListener
            signingIn = false
            if (result.isSuccessful) {
                updateAccount(auth.currentUser)
            } else {
                authError = when (val failure = result.exception) {
                    is FirebaseNetworkException -> "Could not reach Firebase. Check your internet connection."
                    is FirebaseTooManyRequestsException -> "Too many attempts. Try again later."
                    is FirebaseAuthWeakPasswordException -> "Choose a stronger password."
                    is FirebaseAuthUserCollisionException -> "That email already has an account."
                    is FirebaseAuthInvalidCredentialsException, is FirebaseAuthInvalidUserException ->
                        "Check your email and password."
                    is FirebaseAuthException -> when (failure.errorCode) {
                        "ERROR_OPERATION_NOT_ALLOWED" -> "Email/password sign-in is disabled for this Firebase project."
                        else -> "Could not access your account. Try again."
                    }
                    else -> "Could not access your account. Try again."
                }
            }
        }
    }

    fun clearAuthError() {
        authError = null
    }

    fun signOut() {
        if (session?.busy == true || session?.document != null) return
        auth.signOut()
        updateAccount(null)
    }

    fun refresh() = work("Could not read saved sketches.", { it.list() }) { entries = it }

    fun create(name: SketchName) = work("Could not create the sketch.", { it.create(name) }) { opened ->
        updateEntry(opened.entry)
        document = SketchDocument(opened)
    }

    fun open(name: SketchName) = work("Could not open the sketch.", { it.open(name) }) { opened ->
        updateEntry(opened.entry)
        document = SketchDocument(opened)
    }

    fun refreshCloud() {
        val active = session ?: return
        if (active.busy) return
        active.cloudError = null
        cloudWork({ cloud, _ -> cloud.list() }, { cloudError = it }) { rows -> cloudEntries = rows }
    }

    fun openCloud(entry: CloudSketchEntry) {
        val active = session ?: return
        if (active.busy) return
        active.cloudError = null
        cloudWork({ cloud, local -> local.importCloud(cloud.download(entry)) }, { cloudError = it }) { opened ->
            updateEntry(opened.entry)
            document = SketchDocument(opened)
        }
    }

    fun saveToCloud(document: SketchDocument, name: String) {
        val active = session ?: return
        if (active.busy || active.document !== document) return
        val source = document.source
        active.cloudSave = null
        cloudWork(
            { cloud, _ -> cloud.upload(name, document.name.fileName, source) },
            { cloudSave = CloudSaveResult(it, failed = true) },
        ) { saved ->
            cloudEntries = cloudEntries?.let { listOf(saved) + it }
            cloudSave = CloudSaveResult("Saved ${saved.name} to Cloud.", failed = false)
        }
    }

    fun clearCloudSave() {
        session?.let { if (!it.busy) it.cloudSave = null }
    }

    fun save(close: Boolean = false) {
        val open = session?.document ?: return
        val expectedSource = open.savedSource
        val source = open.source
        work("Could not save the sketch.", { it.save(open.name, expectedSource, source) }) { entry ->
            updateEntry(entry)
            open.saved(source)
            if (close && !open.dirty) document = null
        }
    }

    fun closeSketch() {
        val active = session ?: return
        if (active.busy) return
        active.document = null
        active.error = null
    }

    fun clearSketchError() {
        session?.error = null
    }

    private fun updateAccount(user: FirebaseUser?) {
        if (cleared || user?.uid == session?.uid) return
        authError = null
        session = user?.let {
            SketchSession(it.uid, it.email.orEmpty(), SketchStore(privateStorage, it.uid))
        }
        if (session != null) refresh()
    }

    private fun <T> cloudWork(
        action: suspend (CloudSketchClient, SketchStore) -> T,
        onError: SketchSession.(String) -> Unit,
        done: SketchSession.(T) -> Unit,
    ) {
        val active = session ?: return
        val user = auth.currentUser?.takeIf { it.uid == active.uid }
        if (user == null) {
            active.onError("Sign in to access Cloud sketches.")
            return
        }
        work("Could not complete the Cloud sketch operation.", { local ->
            if (FirebaseApp.getInstance().options.databaseUrl?.trimEnd('/') != CLOUD_DATABASE) {
                throw CloudSketchFailure("Cloud sketches are unavailable for this Firebase project.")
            }
            val token = try {
                Tasks.await(user.getIdToken(false), 15, TimeUnit.SECONDS)?.token
            } catch (_: Exception) {
                null
            }
            if (token == null || auth.currentUser?.uid != user.uid) {
                throw CloudSketchFailure("Could not verify the Cloud account. Sign in again and retry.")
            }
            action(CloudSketchClient(user.uid, FirebaseSketchTransport(user.uid, token)), local)
        }, onError, done)
    }

    private fun <T> work(
        errorMessage: String,
        action: suspend (SketchStore) -> T,
        onError: SketchSession.(String) -> Unit = { error = it },
        done: SketchSession.(T) -> Unit,
    ) {
        val active = session ?: return
        if (active.busy) return
        active.busy = true
        active.error = null
        viewModelScope.launch {
            try {
                val result = withContext(Dispatchers.IO) { action(active.store) }
                if (session === active) active.done(result)
            } catch (failure: IllegalArgumentException) {
                active.onError(failure.message ?: errorMessage)
            } catch (failure: SketchSaveConflict) {
                active.onError(failure.message ?: errorMessage)
            } catch (failure: CloudSketchFailure) {
                active.onError(failure.message ?: errorMessage)
            } catch (_: IOException) {
                active.onError(errorMessage)
            } catch (_: SecurityException) {
                active.onError(errorMessage)
            } finally {
                active.busy = false
            }
        }
    }

    override fun onCleared() {
        cleared = true
        auth.removeAuthStateListener(authListener)
    }
}
