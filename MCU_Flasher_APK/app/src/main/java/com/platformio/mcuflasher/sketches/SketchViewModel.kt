package com.platformio.mcuflasher.sketches

import android.app.Application
import android.util.Patterns
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.runtime.toMutableStateList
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
import com.platformio.mcuflasher.assistant.AssistantSettings
import com.platformio.mcuflasher.assistant.ChatMessage
import com.platformio.mcuflasher.assistant.NimClient
import com.platformio.mcuflasher.assistant.SketchAssistant
import com.platformio.mcuflasher.assistant.Thinking
import com.platformio.mcuflasher.compiler.SketchSource
import io.github.rosemoe.sora.text.Content
import io.github.rosemoe.sora.text.ContentListener
import java.io.File
import java.io.IOException
import java.util.Locale
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/** One file of an open sketch: its tab in the editor. */
internal class SketchFileDocument(name: String, initial: String) {
    /** Changes when the file is renamed; the tab keeps its text and undo history. */
    var name by mutableStateOf(name)
    /** The editor's text as Compose state: dirty checks, builds and saves read it. */
    var source by mutableStateOf(initial)
        private set
    var savedSource by mutableStateOf(initial)
        private set
    /** Sora's text with its cursor and undo history; it outlives each editor view. */
    val content = Content(initial).apply {
        if (initial == NEW_SKETCH_SOURCE) cursor.set(1, CODE_INDENT.length)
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

    /** Replaces the whole text in one undo step, so this tab's Undo brings the old text back. */
    fun replaceAll(text: String) {
        if (text == source) return
        val last = content.lineCount - 1
        content.replace(0, 0, last, content.getColumnCount(last), text)
    }

    /** Notes (.txt, .py) are not built, so editing one keeps the compiled firmware current. */
    val compiled: Boolean get() = name.substringAfterLast('.').lowercase(Locale.ROOT) in setOf("ino", "cpp", "c", "h", "hpp")
}

internal class SketchDocument(stored: StoredSketch, val buildFolder: File) {
    val identity = Any()
    val name = stored.entry.name
    /** The primary .ino first, then the other files by name: one tab each. */
    val files = stored.files.map { SketchFileDocument(it.name, it.source) }.toMutableStateList()
    var selected by mutableIntStateOf(0)
    val file: SketchFileDocument get() = files[selected]
    val dirty: Boolean get() = files.any { it.dirty }

    /** What a build reads: each compiled file's name and current text, the primary .ino first. */
    fun buildFiles(): List<Pair<String, String>> = files.filter { it.compiled }.map { it.name to it.source }

    fun buildSource() = SketchSource(identity, buildFiles(), buildFolder)

    fun currentFiles(): List<SketchFile> = files.map { SketchFile(it.name, it.source) }

    /** Puts [file] where the store lists it: after the primary .ino, by name. */
    fun place(file: SketchFileDocument) {
        files.remove(file)
        val index = (1 until files.size).firstOrNull { String.CASE_INSENSITIVE_ORDER.compare(files[it].name, file.name) > 0 }
        files.add(index ?: files.size, file)
        selected = files.indexOf(file)
    }

    /** This sketch's conversation with the AI assistant, kept while the sketch is open. */
    val assistant = mutableStateListOf<ChatMessage>()

    /** The Cloud sketch this one is linked to; [cloudLinkRead] once the Files & Cloud card has read it. */
    var cloudLink by mutableStateOf<CloudLinkState?>(null)
    var cloudLinkRead by mutableStateOf(false)

    /** This sketch reopened as [stored], after a rename or a pull: the AI chat stays. */
    fun reopened(stored: StoredSketch, buildFolder: File, link: CloudLinkState?) = SketchDocument(stored, buildFolder).also {
        it.assistant.addAll(assistant)
        it.cloudLink = link
        it.cloudLinkRead = true
    }
}

internal class SketchSession(val uid: String, val email: String, val store: SketchStore) {
    var entries by mutableStateOf(emptyList<SketchEntry>())
    var cloudEntries by mutableStateOf<List<CloudSketchEntry>?>(null)
    var cloudError by mutableStateOf<String?>(null)
    /** The Files & Cloud card's last result. */
    var filesStatus by mutableStateOf<CardStatus?>(null)
    var document by mutableStateOf<SketchDocument?>(null)
    var busy by mutableStateOf(false)
    var error by mutableStateOf<String?>(null)
    /** Information about the open sketch that is not a failure. */
    var notice by mutableStateOf<String?>(null)

    fun updateEntry(entry: SketchEntry) {
        entries = entries.filterNot { it.name == entry.name } + entry
    }
}

internal data class CardStatus(val message: String, val failed: Boolean)

/** What a Pull found: the copy already matches, the Cloud sketch is gone, or a revision was brought in. */
private sealed interface Pulled {
    data object Current : Pulled
    data object Deleted : Pulled
    data class Revision(val latest: CloudSketchEntry, val opened: StoredSketch, val list: List<SketchEntry>) : Pulled
}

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
        document = SketchDocument(opened, store.buildFolder(opened.entry.name))
        notice = null
    }

    fun open(name: SketchName) = work("Could not open the sketch.", { it.open(name) }) { opened ->
        updateEntry(opened.entry)
        document = SketchDocument(opened, store.buildFolder(opened.entry.name))
        notice = null
    }

    fun refreshCloud() {
        val active = session ?: return
        if (active.busy) return
        active.cloudError = null
        cloudWork({ cloud, _ -> cloud.list() }, { cloudError = it }) { rows -> cloudEntries = rows }
    }

    /** Opens a Cloud sketch's one local copy, bringing it to the listed revision unless it was edited here. */
    fun openCloud(entry: CloudSketchEntry) {
        val active = session ?: return
        if (active.busy) return
        active.cloudError = null
        cloudWork({ cloud, local ->
            val copy = local.cloudCopy(entry.id)
            val opened = if (copy != null && (copy.edited || copy.revision >= entry.revision)) local.open(copy.name)
            else local.importCloud(entry.id, entry.revision, cloud.download(entry), copy?.name)
            val kept = copy?.takeIf { it.edited && it.revision < entry.revision }?.let {
                "This copy has changes made on this device, so the Cloud copy updated ${entry.updated} was not applied."
            }
            Triple(opened, local.list(), kept)
        }, { cloudError = it }) { (opened, list, kept) ->
            entries = list
            document = SketchDocument(opened, store.buildFolder(opened.entry.name))
            notice = kept
        }
    }

    /** Opens the Files & Cloud card: reads whether the sketch is linked to a Cloud sketch. */
    fun readCloudLink(document: SketchDocument) {
        val active = session ?: return
        active.filesStatus = null
        val files = document.currentFiles()
        work("Could not read the sketch's Cloud link.", { it.cloudLink(document.name, files) }, ::failCard) { link ->
            document.cloudLink = link
            document.cloudLinkRead = true
        }
    }

    fun clearFilesStatus() {
        session?.let { if (!it.busy) it.filesStatus = null }
    }

    /** Adds an empty file to the open sketch and shows its tab. */
    fun addFile(document: SketchDocument, input: String) = fileWork(document, "Could not add the file.", { store ->
        sketchFileName(input).also { store.addFile(document.name, it) }
    }) { name ->
        val file = SketchFileDocument(name, "")
        document.files.add(file)
        document.place(file)
        filesStatus = CardStatus("Added $name.", failed = false)
    }

    /**
     * Renames one of the open sketch's files. Renaming the primary .ino renames the sketch, as on the desktop: its
     * files are saved first and it opens again under the new name.
     */
    fun renameFile(document: SketchDocument, file: SketchFileDocument, input: String) {
        val from = file.name
        if (from == document.name.fileName) {
            val saves = pendingSaves(document)
            fileWork(document, "Could not rename the sketch.", { store ->
                val to = SketchName.parse(input)
                if (saves.isNotEmpty()) store.save(document.name, saves.map { it.second })
                val renamed = store.renameFile(document.name, from, to.fileName)
                store.open(renamed) to store.list()
            }) { (opened, list) ->
                saves.forEach { (tab, save) -> tab.saved(save.source) }
                entries = list
                // The Cloud keeps the former file name until the next push.
                this.document = document.reopened(
                    opened, store.buildFolder(opened.entry.name), document.cloudLink?.copy(edited = true),
                )
                filesStatus = CardStatus("Renamed the sketch to ${opened.entry.name.stem}.", failed = false)
            }
            return
        }
        fileWork(document, "Could not rename the file.", { store ->
            sketchFileName(input, from.substringAfterLast('.', "h")).also { store.renameFile(document.name, from, it) }
        }) { name ->
            file.name = name
            document.place(file)
            filesStatus = CardStatus("Renamed $from to $name.", failed = false)
        }
    }

    /** Deletes one of the open sketch's files, unsaved changes included; the primary .ino stays. */
    fun deleteFile(document: SketchDocument, file: SketchFileDocument) =
        fileWork(document, "Could not delete the file.", { store -> store.deleteFile(document.name, file.name) }) {
            val index = document.files.indexOf(file)
            if (index > 0) {
                if (document.selected >= index) document.selected -= 1
                document.files.removeAt(index)
            }
            filesStatus = CardStatus("Deleted ${file.name}.", failed = false)
        }

    /**
     * Saves the open sketch, then pushes it as the desktop's Push does: a new Cloud sketch named [name] when it has no
     * link, otherwise the linked sketch's next revision, refused when the Cloud changed since the last pull.
     */
    fun pushToCloud(document: SketchDocument, name: String) {
        val active = session ?: return
        if (active.busy || active.document !== document) return
        val saves = pendingSaves(document)
        val files = document.currentFiles()
        active.filesStatus = null
        cloudWork({ cloud, local ->
            if (saves.isNotEmpty()) local.save(document.name, saves.map { it.second })
            val link = local.cloudLink(document.name, files)
            val saved = try {
                if (link == null) cloud.upload(name, files) else cloud.push(link.id, link.revision, files)
            } catch (_: CloudSketchDeleted) {
                local.unlinkCloud(document.name)
                null
            }
            saved?.let { local.linkCloud(document.name, it.id, it.revision, files) }
            Triple(saved, saved != null && link?.revision == saved.revision, local.list())
        }, ::failCard) { (saved, unchanged, list) ->
            saves.forEach { (tab, save) -> tab.saved(save.source) }
            entries = list
            if (saved == null) {
                cloudDeleted(document)
                return@cloudWork
            }
            cloudEntries = cloudEntries?.let { rows -> listOf(saved) + rows.filterNot { it.id == saved.id } }
            document.cloudLink = CloudLinkState(saved.id, saved.revision, edited = false)
            document.cloudLinkRead = true
            filesStatus = CardStatus(
                if (unchanged) "${saved.name} is already up to date in Cloud."
                else "Pushed ${saved.name} to Cloud as revision ${saved.revision}.",
                failed = false,
            )
        }
    }

    /** Replaces the open sketch's files with its Cloud sketch's newest revision; changes made here are lost. */
    fun pullFromCloud(document: SketchDocument) {
        val active = session ?: return
        if (active.busy || active.document !== document) return
        val files = document.currentFiles()
        val dirty = document.dirty
        active.filesStatus = null
        cloudWork({ cloud, local ->
            val link = local.cloudLink(document.name, files)
                ?: throw CloudSketchFailure("This sketch is not in Cloud yet. Push it first.")
            val latest = try {
                cloud.latest(link.id)
            } catch (_: CloudSketchDeleted) {
                local.unlinkCloud(document.name)
                return@cloudWork Pulled.Deleted
            }
            if (latest.revision == link.revision && !link.edited && !dirty) Pulled.Current
            else Pulled.Revision(latest, local.importCloud(link.id, latest.revision, cloud.download(latest), document.name), local.list())
        }, ::failCard) { pulled ->
            when (pulled) {
                Pulled.Current -> filesStatus = CardStatus("This sketch already matches its Cloud copy.", failed = false)
                Pulled.Deleted -> cloudDeleted(document)
                is Pulled.Revision -> showPulled(document, pulled)
            }
        }
    }

    /** The pulled revision replaces the open sketch, which keeps its AI chat. */
    private fun SketchSession.showPulled(document: SketchDocument, pulled: Pulled.Revision) {
        val (latest, opened, list) = pulled
        entries = list
        this.document = document.reopened(
            opened, store.buildFolder(opened.entry.name), CloudLinkState(latest.id, latest.revision, edited = false),
        )
        cloudEntries = cloudEntries?.map { if (it.id == latest.id) latest else it }
        filesStatus = CardStatus("Pulled revision ${latest.revision} of ${latest.name}.", failed = false)
    }

    private fun SketchSession.cloudDeleted(document: SketchDocument) {
        document.cloudLink = null
        document.cloudLinkRead = true
        filesStatus = CardStatus(
            "Its Cloud sketch was deleted, so this sketch is no longer linked. Push to save it as a new Cloud sketch.",
            failed = true,
        )
    }

    private fun pendingSaves(document: SketchDocument) =
        document.files.filter { it.dirty }.map { it to SketchFileSave(it.name, it.savedSource, it.source) }

    private fun failCard(session: SketchSession, message: String) {
        session.filesStatus = CardStatus(message, failed = true)
    }

    /** A file change on the open sketch; its result and failures show in the Files & Cloud card. */
    private fun <T> fileWork(document: SketchDocument, failure: String, action: (SketchStore) -> T, done: SketchSession.(T) -> Unit) {
        val active = session ?: return
        if (active.busy || active.document !== document) return
        active.filesStatus = null
        work(failure, { action(it) }, ::failCard) { result ->
            if (this.document === document) done(result)
        }
    }

    /** Saves every changed file of the open sketch together. */
    fun save(close: Boolean = false) {
        val open = session?.document ?: return
        val saves = pendingSaves(open)
        work("Could not save the sketch.", { store -> store.save(open.name, saves.map { it.second }) }) { entry ->
            updateEntry(entry)
            saves.forEach { (file, save) -> file.saved(save.source) }
            if (close && !open.dirty) document = null
        }
    }

    fun closeSketch() {
        val active = session ?: return
        if (active.busy) return
        assistantJob?.cancel()
        active.document = null
        active.error = null
        active.notice = null
        active.filesStatus = null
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

    private val assistantSettings = AssistantSettings(application)
    private val skills: List<String> by lazy {
        val assets = getApplication<Application>().assets
        assets.list(SKILLS).orEmpty().sorted().map { name -> assets.open("$SKILLS/$name").bufferedReader().use { it.readText() } }
    }
    private var assistantJob: Job? = null
    private var modelsJob: Job? = null

    var assistantKeySaved by mutableStateOf(assistantSettings.apiKey() != null)
        private set
    var assistantModels by mutableStateOf(emptyList<String>())
        private set
    var assistantModel by mutableStateOf(assistantSettings.model)
        private set
    var assistantThinking by mutableStateOf(assistantSettings.model?.let(assistantSettings::thinking) ?: Thinking.DEFAULT)
        private set
    var assistantBusy by mutableStateOf(false)
        private set
    var assistantLoadingModels by mutableStateOf(false)
        private set
    var assistantStatus by mutableStateOf<String?>(null)
        private set
    var assistantFailed by mutableStateOf(false)
        private set

    fun saveAssistantKey(key: String) {
        if (key.isBlank()) return
        if (runCatching { assistantSettings.saveApiKey(key) }.isFailure) {
            assistantFailed = true
            assistantStatus = "This phone could not store the key securely."
            return
        }
        assistantKeySaved = true
        assistantModels = emptyList()
        loadAssistantModels()
    }

    fun forgetAssistantKey() {
        assistantJob?.cancel()
        modelsJob?.cancel()
        assistantSettings.forgetApiKey()
        assistantKeySaved = false
        assistantModels = emptyList()
        assistantFailed = false
        assistantStatus = null
    }

    /** Reads NVIDIA's current model list for the saved key and keeps the chosen model when it is still offered. */
    fun loadAssistantModels() {
        val key = assistantSettings.apiKey() ?: return
        if (modelsJob?.isActive == true) return
        assistantFailed = false
        assistantStatus = "Loading NVIDIA's models…"
        assistantLoadingModels = true
        modelsJob = viewModelScope.launch {
            try {
                val models = NimClient(key).models()
                assistantModels = models
                chooseAssistantModel(assistantModel?.takeIf(models::contains) ?: NimClient.defaultModel(models))
                assistantFailed = models.isEmpty()
                assistantStatus = if (models.isEmpty()) "NVIDIA lists no chat models for this key." else null
            } catch (cancelled: CancellationException) {
                throw cancelled
            } catch (failure: Exception) {
                assistantFailed = true
                assistantStatus = failure.message ?: "Could not load NVIDIA's models."
            } finally {
                assistantLoadingModels = false
            }
        }
    }

    fun chooseAssistantModel(model: String?) {
        assistantModel = model
        assistantSettings.model = model
        assistantThinking = model?.let(assistantSettings::thinking) ?: Thinking.DEFAULT
    }

    fun chooseAssistantThinking(level: Thinking) {
        val model = assistantModel ?: return
        assistantThinking = level
        assistantSettings.setThinking(model, level)
    }

    /** Sends [question] with every tab's current text and the board; the reply streams into the chat. */
    fun askAssistant(document: SketchDocument, board: String?, question: String): Boolean {
        val key = assistantSettings.apiKey()
        val model = assistantModel
        val thinking = assistantThinking
        if (assistantBusy || question.isBlank() || key == null || model == null) return false
        val system = SketchAssistant.systemPrompt(
            document.name.fileName, board, document.file.name, document.files.map { it.name to it.source }, skills,
        )
        document.assistant += ChatMessage("user", question.trim())
        val messages = SketchAssistant.conversation(system, document.assistant.toList())
        document.assistant += ChatMessage("assistant", "")
        val reply = document.assistant.lastIndex
        assistantBusy = true
        assistantFailed = false
        assistantStatus = "Waiting for $model…"
        assistantJob = viewModelScope.launch {
            val text = StringBuilder()
            try {
                NimClient(key).chat(model, messages, thinking) { piece ->
                    text.append(piece)
                    val shown = text.toString()
                    withContext(Dispatchers.Main) {
                        document.assistant[reply] = ChatMessage("assistant", shown)
                        // Reasoning models think inside <think> first, which the chat does not show.
                        assistantStatus = if (SketchAssistant.visible(shown).isBlank()) "$model is thinking…" else null
                    }
                }
                if (SketchAssistant.visible(text.toString()).isBlank()) {
                    assistantFailed = true
                    assistantStatus = "$model sent no answer. Send again or choose another model."
                }
            } catch (cancelled: CancellationException) {
                assistantStatus = "Stopped."
                throw cancelled
            } catch (failure: Exception) {
                // Stop closes the connection, so a stopped read ends in an IOException: not a failure.
                assistantFailed = isActive
                assistantStatus = if (isActive) failure.message ?: "Could not reach NVIDIA." else "Stopped."
            } finally {
                document.assistant.getOrNull(reply)?.let { if (SketchAssistant.visible(it.content).isBlank()) document.assistant.removeAt(reply) }
                assistantBusy = false
            }
        }
        return true
    }

    fun stopAssistant() {
        assistantJob?.cancel()
    }

    fun clearAssistant(document: SketchDocument) {
        if (!assistantBusy) document.assistant.clear()
    }

    /** Puts a reply's whole files into their tabs as ordinary edits, which each tab's Undo reverts. */
    fun applyAssistantEdits(document: SketchDocument, index: Int) {
        val message = document.assistant.getOrNull(index) ?: return
        if (message.applied || assistantBusy) return
        for (edit in SketchAssistant.fileEdits(message.content)) {
            document.files.firstOrNull { it.name.equals(edit.name, ignoreCase = true) }?.replaceAll(edit.text + "\n")
        }
        document.assistant[index] = message.copy(applied = true)
    }

    override fun onCleared() {
        cleared = true
        auth.removeAuthStateListener(authListener)
    }
}

/** The phone versions of MCU Flasher's sketch skills, sent to the assistant with every question. */
private const val SKILLS = "assistant/skills"
