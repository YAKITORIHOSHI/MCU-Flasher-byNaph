package com.platformio.mcuflasher.sketches

import android.app.Application
import android.net.Uri
import android.util.Base64
import android.util.Patterns
import androidx.compose.foundation.text.input.TextFieldState
import androidx.compose.foundation.text.input.clearText
import androidx.compose.foundation.text.input.setTextAndPlaceCursorAtEnd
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
import com.google.firebase.auth.EmailAuthProvider
import com.google.firebase.auth.FirebaseAuth
import com.google.firebase.auth.FirebaseAuthException
import com.google.firebase.auth.FirebaseAuthInvalidCredentialsException
import com.google.firebase.auth.FirebaseAuthInvalidUserException
import com.google.firebase.auth.FirebaseAuthUserCollisionException
import com.google.firebase.auth.FirebaseAuthWeakPasswordException
import com.google.firebase.auth.FirebaseUser
import com.platformio.mcuflasher.assistant.AiEdit
import com.platformio.mcuflasher.assistant.AiEditHistory
import com.platformio.mcuflasher.assistant.AiFileChange
import com.platformio.mcuflasher.assistant.AiRevert
import com.platformio.mcuflasher.assistant.AssistantHistory
import com.platformio.mcuflasher.assistant.AttachedFile
import com.platformio.mcuflasher.assistant.ChatFile
import com.platformio.mcuflasher.assistant.ChatFileReader
import com.platformio.mcuflasher.assistant.ChatFiles
import com.platformio.mcuflasher.assistant.RevertMode
import com.platformio.mcuflasher.assistant.RevertPlan
import com.platformio.mcuflasher.assistant.AssistantSettings
import com.platformio.mcuflasher.assistant.ConversationId
import com.platformio.mcuflasher.assistant.ConversationInfo
import com.platformio.mcuflasher.assistant.ChatMessage
import com.platformio.mcuflasher.assistant.NimClient
import com.platformio.mcuflasher.assistant.PicturesRefused
import com.platformio.mcuflasher.assistant.SketchAssistant
import com.platformio.mcuflasher.assistant.Thinking
import com.platformio.mcuflasher.compiler.SECRET_KEYS_HEADER
import com.platformio.mcuflasher.compiler.SECRET_KEYS_MODULE
import com.platformio.mcuflasher.compiler.SketchSource
import io.github.rosemoe.sora.text.Content
import io.github.rosemoe.sora.text.ContentListener
import java.io.File
import java.io.IOException
import java.util.Locale
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.ExecutionException
import java.util.concurrent.TimeUnit
import java.util.concurrent.TimeoutException
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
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
        // A new main file opens with the cursor where its code goes.
        if (initial == NEW_SKETCH_SOURCE) cursor.set(1, 0)
        if (initial == NEW_C_SKETCH_SOURCE) cursor.set(3, CODE_INDENT.length)
        if (initial == NEW_PLC_SKETCH_SOURCE) cursor.set(4, 0)
        if (initial == NEW_PYTHON_SKETCH_SOURCE) cursor.set(3, 0)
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
    /** A 0-based line the editor moves the cursor to once it shows this tab, as a search result asks. */
    var jumpTo by mutableStateOf<Int?>(null)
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

    /** Notes (.txt, .md, .py) and the Web Bundle are not built, so editing one keeps the compiled firmware current. */
    val compiled: Boolean get() = SketchLayout.isCompiled(name)
}

internal class SketchDocument(stored: StoredSketch, val buildFolder: File) {
    val identity = Any()
    val name = stored.entry.name
    /** The main sketch is MicroPython: main.py, sent to the board as a file with its modules and data/. */
    val pythonSketch = SketchLayout.isPythonMain(stored.entry.main)
    /** The main file first, then the other files by path: one tab each for every type the editor shows. */
    val files = stored.files.filter { !it.binary && SketchLayout.isTab(it.name, pythonSketch) }
        .map { SketchFileDocument(it.name, it.source) }.toMutableStateList()
    /**
     * Files kept with the sketch and in Cloud but never a tab: binary Web Bundle files (images, fonts), other types
     * such as .json, and the notes MCU Flasher writes for AI agents itself, such as AGENTS.md.
     */
    var assets = stored.files.filter { it.binary || !SketchLayout.isTab(it.name, pythonSketch) }
    /** The main file's name, such as `Blink.ino` or `Blink.c`. */
    val mainName: String get() = files.first().name
    /** What the screens call this sketch: its main file, or its own name when that is every sketch's `main.py`. */
    val title: String get() = if (pythonSketch) name.stem else mainName
    /**
     * The root files that hold a main sketch, read from the editor's text. Two or more is a duplicate main: Compile
     * and Upload refuse until the user deletes one, and their tabs show in bold red.
     */
    val mains: List<String> get() =
        if (pythonSketch) listOf(mainName) else SketchLayout.mainFiles(files.map { SketchFile(it.name, it.source) })
    val duplicateMain: Boolean get() = mains.size > 1
    /** The main sketch is Arduino C: plain C with its own main(), and the AI keeps to C. */
    val cSketch: Boolean get() = SketchLayout.isCMain(mainName)
    /** The main sketch is PLC: AVR assembly in a root .S with its own global main. */
    val plcSketch: Boolean get() = SketchLayout.isAsmMain(mainName)
    /**
     * This sketch's Local Keys, then this phone's Global Keys: the sketch's own key wins. A build gets the keys its
     * sources name, never the values themselves in the sketch's files.
     */
    var secrets by mutableStateOf<List<Map<String, SecretValue>>>(emptyList())
    var selected by mutableIntStateOf(0)
    val file: SketchFileDocument get() = files[selected]
    val dirty: Boolean get() = files.any { it.dirty }

    /** What a build reads: each compiled file's name and current text, the main file first. */
    fun buildFiles(): List<Pair<String, String>> {
        if (pythonSketch) {
            // A MicroPython board gets the files themselves: the root modules and all of data/, binary ones as Base64.
            val sent = currentFiles().filter { it.name.startsWith("data/") || SketchLayout.isRoot(it.name) && it.name.endsWith(".py") }
                .map { (if (it.binary) SketchLayout.cloudName(it.name, true) else it.name) to it.source }
            val keys = SketchSecrets.module(secrets, sent.filter { it.first.endsWith(".py") })
            // A sketch's own secret_keys.py is never replaced.
            return if (keys == null || sent.any { it.first == SECRET_KEYS_MODULE }) sent else sent + (SECRET_KEYS_MODULE to keys)
        }
        // Compiled files that are not tabs (.cc, .cxx, .hh, .hxx) still build.
        val sources = files.filter { it.compiled }.map { it.name to it.source } +
            assets.filter { !it.binary && SketchLayout.isCompiled(it.name) }.map { it.name to it.source }
        val used = SketchSecrets.header(secrets, sources) ?: return sources
        return sources + (SECRET_KEYS_HEADER to used)
    }

    fun buildSource() = SketchSource(identity, buildFiles(), buildFolder)

    fun currentFiles(): List<SketchFile> = files.map { SketchFile(it.name, it.source) } + assets

    /** Puts [file] where the store lists it: after the main file, root files, then `src`, then `data`, by path. */
    fun place(file: SketchFileDocument) {
        files.remove(file)
        val key = SketchFile(file.name, "")
        val index = (1 until files.size).firstOrNull { SketchStore.pathOrder.compare(SketchFile(files[it].name, ""), key) > 0 }
        files.add(index ?: files.size, file)
        selected = files.indexOf(file)
    }

    /** This sketch's open conversation with the AI assistant; each one is also kept in the sketch's history. */
    val assistant = mutableStateListOf<ChatMessage>()
    /** The history ID of [assistant], given when its first question is sent. */
    var conversationId by mutableStateOf<String?>(null)
    /**
     * The reply as it streams in. It is kept apart from [assistant] until it is finished: every change to that list
     * redrew every message on screen, which made long conversations lag while a reply came in.
     */
    var streamingReply by mutableStateOf<String?>(null)
    /** The message box: its text and its attached files stay while the assistant's window is closed. */
    val question = TextFieldState()
    val attached = mutableStateListOf<AttachedFile>()
    /** How many picked or pasted files are still being read. */
    var attaching by mutableIntStateOf(0)

    /** The Cloud sketch this one is linked to; [cloudLinkRead] once the Files & Cloud card has read it. */
    var cloudLink by mutableStateOf<CloudLinkState?>(null)
    var cloudLinkRead by mutableStateOf(false)

    /** This sketch reopened as [stored], after a rename or a pull: the AI chat stays. */
    fun reopened(stored: StoredSketch, buildFolder: File, link: CloudLinkState?) = SketchDocument(stored, buildFolder).also {
        it.assistant.addAll(assistant)
        it.conversationId = conversationId
        it.question.setTextAndPlaceCursorAtEnd(question.text.toString())
        it.attached.addAll(attached)
        it.cloudLink = link
        it.cloudLinkRead = true
    }
}

internal class SketchSession(val uid: String, val email: String, val store: SketchStore) {
    /** Local and Global Secret Keys, sealed with this phone's keystore key. */
    val secretKeys by lazy { SecretKeyStore(store.globalSecretsFile(), KeystoreSealer()) }
    var entries by mutableStateOf(emptyList<SketchEntry>())
    var cloudEntries by mutableStateOf<List<CloudSketchEntry>?>(null)
    var cloudError by mutableStateOf<String?>(null)
    /** Shared Sketch: what the entered ID opens, and the last result of its card. */
    var sharedFound by mutableStateOf<SharedSketch?>(null)
    var sharedStatus by mutableStateOf<CardStatus?>(null)
    /** The ID that [sharedStatus] is about: another one can be typed meanwhile. */
    var sharedAsked by mutableStateOf<String?>(null)
    /** The IDs of the open sketch, once its Share card has read them. */
    var shares by mutableStateOf<List<SharedSketch>?>(null)
    var sharesStatus by mutableStateOf<CardStatus?>(null)
    val sharedClaims = ConcurrentHashMap<String, Long>()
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
    var resettingPassword by mutableStateOf(false)
        private set
    var authNotice by mutableStateOf<String?>(null)
        private set

    init {
        updateAccount(auth.currentUser)
        auth.addAuthStateListener(authListener)
    }

    fun authenticate(email: String, password: String, create: Boolean) {
        if (signingIn || resettingPassword || session != null) return
        val address = email.trim()
        authNotice = null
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

    /** Emails a link that sets a new password; the answer never tells whether an account uses the address. */
    fun resetPassword(email: String) {
        if (signingIn || resettingPassword || session != null) return
        val address = email.trim()
        clearAuthError()
        if (!Patterns.EMAIL_ADDRESS.matcher(address).matches()) {
            authError = "Enter your email address, then choose Forgot password."
            return
        }
        resettingPassword = true
        auth.sendPasswordResetEmail(address).addOnCompleteListener { result ->
            if (cleared) return@addOnCompleteListener
            resettingPassword = false
            when (result.exception) {
                null, is FirebaseAuthInvalidUserException -> authNotice =
                    "If an account uses this address, a password reset email is on its way. " +
                        "Follow its link, then sign in with the new password."
                is FirebaseNetworkException -> authError = "Could not reach Firebase. Check your internet connection."
                is FirebaseTooManyRequestsException -> authError = "Too many attempts. Try again later."
                else -> authError = "Could not send the password reset email. Try again."
            }
        }
    }

    fun clearAuthError() {
        authError = null
        authNotice = null
    }

    fun signOut() {
        if (session?.busy == true || session?.document != null) return
        auth.signOut()
        updateAccount(null)
    }

    fun refresh() = work("Could not read saved sketches.", { it.list() }) { entries = it }

    /** Empties the Recent list; every sketch stays in Sketches. */
    fun clearRecent() = work("Could not clear Recent.", { it.clearRecent(); it.list() }) {
        entries = it
        notice = "Recent is clear. Your sketches are still in Sketches."
    }

    /** Clean: removes [name]'s saved builds, so its next Upload compiles it again. */
    fun cleanSketch(name: SketchName) = work("Could not clean the sketch.", { it.cleanBuilds(name) }) {
        notice = "Cleaned ${name.stem}: its saved builds are gone, and its files stay."
    }

    /** Deletes [name] from this phone; a Cloud copy stays in Cloud. */
    fun deleteSketch(name: SketchName) = work("Could not delete the sketch.", { it.deleteSketch(name); it.list() }) {
        entries = it
        notice = "Deleted ${name.stem} from this phone."
    }

    /** A new sketch with a main file of [kind] and any [extras] (paths with their text). */
    fun create(name: SketchName, kind: SketchKind = SketchKind.INO, extras: List<Pair<String, String>> = emptyList()) =
        work("Could not create the sketch.", { it.create(name, kind, extras) }) { opened ->
        updateEntry(opened.entry)
        document = SketchDocument(opened, store.buildFolder(opened.entry.name))
        notice = null
    }

    fun open(name: SketchName) = work("Could not open the sketch.", { it.open(name) }) { opened ->
        updateEntry(opened.entry)
        document = SketchDocument(opened, store.buildFolder(opened.entry.name))
        notice = null
    }

    /** Opens [name] at a search result: its tab [fileName] selected, the cursor on [line] when one is given. */
    fun openAt(name: SketchName, fileName: String?, line: Int?) =
        work("Could not open the sketch.", { it.open(name) }) { opened ->
            updateEntry(opened.entry)
            val opening = SketchDocument(opened, store.buildFolder(opened.entry.name))
            val index = fileName?.let { file -> opening.files.indexOfFirst { it.name == file } } ?: -1
            if (index >= 0) {
                opening.selected = index
                opening.files[index].jumpTo = line
            }
            document = opening
            notice = if (fileName != null && index < 0) "$fileName is not a tab in the editor, so the sketch opened at its main file."
            else null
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
            else local.importCloud(entry.id, entry.revision, cloud.download(entry), copy?.name, entry.name)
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

    /** Forgets what the Shared Sketch card showed, as another ID is typed or the card closes. */
    fun clearShared() {
        session?.sharedFound = null
        session?.sharedStatus = null
        session?.sharedAsked = null
    }

    /** What the shared sketch [id] is. Takes no use. */
    fun lookUpShared(id: String) {
        val active = session ?: return
        if (active.busy) return
        clearShared()
        active.sharedAsked = id
        cloudWork({ cloud, _ -> cloud.shares(active.sharedClaims).lookUp(id) }, { sharedStatus = CardStatus(it, failed = true) }) {
            sharedFound = it
        }
    }

    /** Takes one use of [shared] and opens it as a new sketch of this phone's own. */
    fun openShared(shared: SharedSketch) {
        val active = session ?: return
        if (active.busy) return
        active.sharedStatus = null
        cloudWork({ cloud, local ->
            local.importShared(cloud.shares(active.sharedClaims).download(shared), shared.name) to local.list()
        }, { sharedStatus = CardStatus(it, failed = true) }) { (opened, list) ->
            entries = list
            sharedFound = null
            document = SketchDocument(opened, store.buildFolder(opened.entry.name))
            notice = "Saved ${opened.entry.name.stem} in Sketches. It is your own copy of the shared sketch."
        }
    }

    fun loadShares(sketchId: String) = changeShares(sketchId, null) {}

    /** Shares what Cloud holds of sketch [sketchId] now; [made] gets the new ID. */
    fun share(sketchId: String, limit: Int, made: (String) -> Unit) {
        var id = ""
        changeShares(sketchId, { "$id is ready, and it is copied.".also { _ -> made(id) } }) { id = it.create(sketchId, limit).id }
    }

    fun stopSharing(sketchId: String, id: String) = changeShares(sketchId, { "$id no longer works." }) { it.stop(id) }

    private fun changeShares(sketchId: String, result: (() -> String)?, change: (SharedSketchClient) -> Unit) {
        val active = session ?: return
        if (active.busy) return
        active.sharesStatus = null
        cloudWork({ cloud, _ ->
            val client = cloud.shares(active.sharedClaims)
            change(client)
            client.list(sketchId)
        }, { sharesStatus = CardStatus(it, failed = true) }) { rows ->
            shares = rows
            sharesStatus = result?.let { CardStatus(it(), failed = false) }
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
    fun addFile(document: SketchDocument, input: String) = addFiles(document, listOf(input to ""))

    /**
     * Adds files with their text to the open sketch, all or none, and shows the first one's tab: a new file from
     * a template, a header with its source, or files imported from the phone.
     */
    fun addFiles(document: SketchDocument, added: List<Pair<String, String>>) {
        if (added.isEmpty()) return
        fileWork(document, if (added.size == 1) "Could not add the file." else "Could not add the files.", { store ->
            val checked = added.map { (name, content) ->
                sketchFilePath(sketchFileName(name, python = document.pythonSketch)) to content
            }
            store.addFiles(document.name, checked)
            checked
        }) { checked ->
            val files = checked.map { (name, content) -> SketchFileDocument(name, content) }
            files.forEach { document.files.add(it) }
            files.forEach { document.place(it) }
            document.place(files.first())
            filesStatus = CardStatus(
                if (files.size == 1) "Added ${files.first().name}." else "Added ${files.joinToString(", ") { it.name }}.",
                failed = false,
            )
        }
    }

    /**
     * Renames one of the open sketch's files. Renaming the main file renames the sketch, as on the desktop: its
     * files are saved first and it opens again under the new name.
     */
    fun renameFile(document: SketchDocument, file: SketchFileDocument, input: String) {
        val from = file.name
        if (from == document.mainName) {
            val saves = pendingSaves(document)
            val uid = session?.uid ?: return
            fileWork(document, "Could not rename the sketch.", { store ->
                val to = SketchName.parse(input)
                if (saves.isNotEmpty()) store.save(document.name, saves.map { it.second })
                val renamed = store.renameSketch(document.name, to)
                // The sketch's AI conversations follow it to its new name.
                try { assistantHistory.rename(uid, document.name.stem, renamed.stem) } catch (_: IOException) {}
                // So do its AI edits.
                try { aiEditHistory.rename(uid, document.name.stem, renamed.stem) } catch (_: IOException) {}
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
            renamedPath(from, sketchFileName(input, from.substringAfterLast('.', "h"), document.pythonSketch))
                .also { store.renameFile(document.name, from, it) }
        }) { name ->
            file.name = name
            document.place(file)
            filesStatus = CardStatus("Renamed $from to $name.", failed = false)
        }
    }

    /**
     * A renamed file's new path: a name typed with its folder keeps it; a helper in its own src folder moves to the
     * folder of its new type; any other file stays in its folder.
     */
    private fun renamedPath(from: String, name: String): String {
        if ('/' in name) return name
        val folder = from.substringBeforeLast('/', "")
        return when {
            folder.isEmpty() -> name
            folder == SketchLayout.folderFor(from) -> sketchFilePath(name)
            else -> "$folder/$name"
        }
    }

    /**
     * Deletes one of the open sketch's files, unsaved changes included. The main file stays, except while the sketch
     * has a duplicate main: then deleting either main leaves the other as the sketch's main file.
     */
    fun deleteFile(document: SketchDocument, file: SketchFileDocument) =
        fileWork(document, "Could not delete the file.", { store -> store.deleteFile(document.name, file.name) }) { main ->
            val index = document.files.indexOf(file)
            if (index >= 0 && (index > 0 || document.files.size > 1)) {
                if (document.selected >= index && document.selected > 0) document.selected -= 1
                document.files.removeAt(index)
            }
            val kept = document.files.firstOrNull { it.name == main }
                ?: document.mains.firstOrNull()?.let { name -> document.files.firstOrNull { it.name == name } }
            if (kept != null && document.files.first() !== kept) {
                val selected = document.file
                document.files.remove(kept)
                kept.name = main
                document.files.add(0, kept)
                document.selected = document.files.indexOf(selected).coerceAtLeast(0)
            } else if (kept != null) {
                kept.name = main
            }
            filesStatus = CardStatus(
                if (index == 0) "Deleted ${file.name}. $main is the main sketch file now." else "Deleted ${file.name}.",
                failed = false,
            )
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
        clearAuthError()
        session = user?.let {
            SketchSession(it.uid, it.email.orEmpty(), SketchStore(privateStorage, it.uid))
        }
        if (session != null) refresh()
    }

    /** Reads [document]'s Local Keys and this phone's Global Keys again, for its next build. */
    fun loadSecrets(document: SketchDocument) {
        val active = session ?: return
        viewModelScope.launch {
            val stores = withContext(Dispatchers.IO) {
                try {
                    active.keysOf(document)
                } catch (failure: CancellationException) {
                    throw failure
                } catch (_: Exception) {
                    emptyList()
                }
            }
            document.secrets = stores
        }
    }

    private fun SketchSession.keysOf(document: SketchDocument): List<Map<String, SecretValue>> = listOf(
        secretKeys.values(SecretKeyStore.Scope.LOCAL, store.localSecretsFile(document.name)),
        secretKeys.values(SecretKeyStore.Scope.GLOBAL, null),
    )

    /** The Secret Keys window for [document], or for Global and Cloud Keys alone when no sketch is open. */
    fun secretKeys(document: SketchDocument?, scope: CoroutineScope): SecretKeysController? {
        val active = session ?: return null
        return SecretKeysController(
            scope = scope,
            store = active.secretKeys,
            localFile = document?.let { active.store.localSecretsFile(it.name) },
            checkFile = active.store.secretsCheckFile(),
            vault = { SecretVault(FirebaseVaultTransport(active.uid, cloudToken(active))) },
            reauthenticate = { password -> reauthenticate(active, password) },
            changed = { document?.let(::loadSecrets) },
        )
    }

    /** A fresh sign-in token for [active]'s Cloud: Cloud sketches and the Secret Keys vault both use it. */
    private fun cloudToken(active: SketchSession): String {
        val user = auth.currentUser?.takeIf { it.uid == active.uid }
            ?: throw CloudSketchFailure("Sign in to access Cloud sketches.")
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
        return token
    }

    /** Checks the account's own sign-in password before a forgotten Secret Keys password is replaced. */
    private fun reauthenticate(active: SketchSession, password: String) {
        val user = auth.currentUser?.takeIf { it.uid == active.uid }
            ?: throw SecretKeyFailure("Sign in again to replace your Secret Keys password.")
        val email = user.email ?: throw SecretKeyFailure("This account has no email sign-in to check.")
        try {
            Tasks.await(user.reauthenticate(EmailAuthProvider.getCredential(email, password)), 30, TimeUnit.SECONDS)
        } catch (failure: ExecutionException) {
            throw SecretKeyFailure(
                when (failure.cause) {
                    is FirebaseAuthInvalidCredentialsException -> "That is not your account password."
                    is FirebaseNetworkException -> "Could not reach Firebase. Check your internet connection."
                    is FirebaseTooManyRequestsException -> "Too many attempts. Try again later."
                    else -> "Could not check your account password. Try again."
                },
            )
        } catch (_: TimeoutException) {
            throw SecretKeyFailure("Could not reach Firebase. Check your internet connection.")
        }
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
    private val assistantHistory = AssistantHistory(File(application.filesDir, "assistant-history"))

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

    private val fileReader = ChatFileReader(application.contentResolver, application.cacheDir)
    /** Reads one batch of files at a time, so the limits count every file before it. */
    private val attachOrder = Mutex()
    /** What gives the right to read a pasted picture, which ends when nothing holds it any more. */
    private val pasted = mutableSetOf<Any>()

    /**
     * Adds the files at [uris], picked or pasted, to the message box: at most [ChatFiles.MAX_FILES], together below
     * 50 MB. [source] is what a paste brought them in, held until they are read.
     */
    fun attachFiles(document: SketchDocument, uris: List<Uri>, source: Any? = null) {
        val active = session ?: return
        if (uris.isEmpty()) return
        document.attaching += uris.size
        source?.let { pasted += it }
        viewModelScope.launch {
            var waiting = uris.size
            val problems = mutableListOf<String>()
            try {
                attachOrder.withLock {
                    val secrets = withContext(Dispatchers.IO) { active.textSecrets(document) }
                    for (uri in uris) {
                        if (document.attached.size >= ChatFiles.MAX_FILES) {
                            problems += "A message takes ${ChatFiles.MAX_FILES} files at most, so $waiting of them stayed out."
                            break
                        }
                        val room = ChatFiles.MAX_TOTAL_BYTES - document.attached.sumOf { it.file.bytes }
                        val textRoom = ChatFiles.MESSAGE_TEXT_CHARS - document.attached.sumOf { it.file.chars }
                        try {
                            document.attached += withContext(Dispatchers.IO) { fileReader.read(uri, room, textRoom, secrets) }
                        } catch (failure: IOException) {
                            problems += failure.message ?: "A file could not be read."
                        }
                        waiting--
                        document.attaching--
                    }
                }
            } finally {
                document.attaching -= waiting
                source?.let { pasted -= it }
            }
            // A reply that is coming in meanwhile keeps its own status.
            if (problems.isNotEmpty() || !assistantBusy) {
                assistantFailed = problems.isNotEmpty()
                assistantStatus = problems.distinct().joinToString(" ").ifEmpty { null }
            }
        }
    }

    /** The Secret Keys whose values a file must not carry to an AI provider: names with their values, texts and long values only. */
    private fun SketchSession.textSecrets(document: SketchDocument): List<Pair<String, String>> =
        (runCatching { keysOf(document) }.getOrNull() ?: document.secrets).flatMap { it.entries }
            .filter { (_, secret) -> secret.type in TEXT_SECRETS || secret.value.length >= 8 }
            .map { (name, secret) -> name to secret.value }

    fun detachFile(document: SketchDocument, file: AttachedFile) {
        document.attached.remove(file)
    }

    /** The kept contents of a file attached in the open conversation, for its picture in the chat. */
    suspend fun chatFile(document: SketchDocument, file: ChatFile): ByteArray? {
        val uid = session?.uid ?: return null
        val id = document.conversationId ?: return null
        return withContext(Dispatchers.IO) { assistantHistory.file(uid, document.name.stem, id, file.id) }
    }

    /**
     * The message [text] and [attached] make, and after it one message for each other conversation whose ID it names,
     * which carries that conversation on here. Throws an IOException that says why when one is not on this phone.
     */
    private fun newMessages(uid: String, sketch: String, id: String, text: String, attached: List<AttachedFile>): List<ChatMessage> {
        val continued = ConversationId.mentioned(text).filter { it != ConversationId.of(id) }.map { shown ->
            val found = assistantHistory.find(uid, shown)
                ?: throw IOException("No conversation with the ID $shown is on this phone for this account. Check the ID, or take it out to send.")
            SketchAssistant.continuing(shown, found.conversation) { file -> found.file(file.id)?.decodeToString() }
        }
        attached.forEach { assistantHistory.putFile(uid, sketch, id, it) }
        val words = text.ifEmpty { if (attached.size == 1) "Look at the attached file." else "Look at the attached files." }
        return listOf(ChatMessage("user", words, files = attached.map { it.file })) + continued
    }

    /**
     * Sends the message box, its text and files, with every tab's current text and the board; the reply streams into
     * the chat. A message that cannot go stays in the box, and the status says why.
     */
    fun askAssistant(document: SketchDocument, board: String?) {
        val key = assistantSettings.apiKey()
        val model = assistantModel
        val thinking = assistantThinking
        val uid = session?.uid
        val question = document.question.text.toString().trim()
        val attached = document.attached.toList()
        if (assistantBusy || document.attaching > 0 || key == null || model == null || uid == null) return
        if (question.isEmpty() && attached.isEmpty()) return
        val sketch = document.name.stem
        val conversation = document.conversationId ?: assistantHistory.newId()
        assistantBusy = true
        assistantFailed = false
        assistantStatus = null
        assistantJob = viewModelScope.launch {
            var sent = false
            try {
                val added = withContext(Dispatchers.IO) { newMessages(uid, sketch, conversation, question, attached) }
                document.conversationId = conversation
                // A conversation named again takes its newest messages along, in place of the earlier copy.
                val again = added.filter { it.role == SketchAssistant.CONTINUED_ROLE }.map { it.note?.substringBefore(' ') }
                document.assistant.removeAll { it.role == SketchAssistant.CONTINUED_ROLE && it.note?.substringBefore(' ') in again }
                document.assistant += added
                document.question.clearText()
                document.attached.removeAll(attached)
                sent = true
            } catch (failure: IOException) {
                assistantFailed = true
                assistantStatus = failure.message ?: "The message could not be sent."
            } finally {
                if (!sent) assistantBusy = false
            }
            if (sent) reply(document, board, question, NimClient(key), model, thinking, uid)
        }
    }

    /** Streams [model]'s reply to the conversation's newest message, and does what the reply asks for. */
    private suspend fun reply(
        document: SketchDocument, board: String?, question: String, client: NimClient, model: String, thinking: Thinking, uid: String,
    ) = coroutineScope {
        val work = getApplication<com.platformio.mcuflasher.FlasherApplication>().work
        work.aiStarted(document.name.stem)
        val controller = getApplication<com.platformio.mcuflasher.FlasherApplication>().controller
        val sketch = document.name.stem
        val conversation = document.conversationId.orEmpty()
        fun read(file: ChatFile) = assistantHistory.file(uid, sketch, conversation, file.id)
        var reply = -1
        val text = StringBuilder()
        try {
            // The board's Flavour menus for this sketch, so the assistant can change them when asked.
            val source = document.buildSource()
            val flavour = withContext(Dispatchers.IO) { controller.flavourForAssistant(source) }
            fun system() = SketchAssistant.systemPrompt(
                document.mainName, board, document.file.name, document.files.map { it.name to it.source }, skills,
                SketchAssistant.summary(document.assistant), document.cSketch, document.plcSketch, flavour, document.pythonSketch,
                SketchAssistant.continued(document.assistant), document.assistant.any { it.files.isNotEmpty() },
            )
            if (SketchAssistant.needsCompaction(system(), document.assistant)) compact(client, model, document, ::read)
            val turns = SketchAssistant.conversation(system(), document.assistant.toList())
            // A model that is not known to see pictures gets those of this question only, in case it does.
            var pictures = SketchAssistant.pictures(turns, NimClient.readsPictures(model))
            suspend fun withFiles() = withContext(Dispatchers.IO) {
                turns.map { turn -> SketchAssistant.withFiles(turn, pictures, { Base64.encodeToString(it, Base64.NO_WRAP) }, ::read) }
            }
            var messages = withFiles()
            var picturesNote: String? = null
            assistantStatus = "Waiting for $model…"
            document.assistant += ChatMessage("assistant", "")
            reply = document.assistant.lastIndex
            // The model streams a few characters at a time; redrawing the chat for each piece kept the bubble
            // resizing dozens of times a second. The chat now takes the text at most every STREAM_FRAME_MS.
            var shownAt = 0L
            suspend fun show(piece: String) {
                text.append(piece)
                val now = System.nanoTime() / 1_000_000
                if (now - shownAt < STREAM_FRAME_MS) return
                shownAt = now
                val shown = text.toString()
                withContext(Dispatchers.Main) {
                    document.streamingReply = shown
                    assistantStatus = if (SketchAssistant.stillThinking(shown)) "$model is thinking…" else null
                }
            }
            var finish: String?
            while (true) {
                try {
                    finish = client.chat(model, messages, thinking) { show(it) }
                    break
                } catch (refused: PicturesRefused) {
                    // The question still gets its answer, and the note says what the model did not see.
                    val missed = if (pictures.size == 1) "the picture, so it answered without it" else "the pictures, so it answered without them"
                    pictures = pictures.take(refused.most)
                    picturesNote = if (pictures.isEmpty()) {
                        "$model did not take $missed. Choose a model marked Reads pictures, then ask again."
                    } else "$model took only ${pictures.size} of the pictures, the newest."
                    messages = withFiles()
                }
            }
            // A reply that runs out of output tokens goes on by itself, so a long thought or a half-written edit
            // never waits for the user to send "Continue".
            var continued = 0
            while (finish == "length" && continued < SketchAssistant.MAX_CONTINUATIONS) {
                continued++
                val partial = SketchAssistant.visible(text.toString())
                val request = if (partial.isBlank()) {
                    messages.dropLast(1) + messages.last().let {
                        it.copy(content = it.content + "\n\n" + SketchAssistant.ANSWER_NOW_NOTE)
                    }
                } else {
                    messages + ChatMessage("assistant", partial) + ChatMessage("user", SketchAssistant.CONTINUE_PROMPT)
                }
                assistantStatus = "$model is continuing its reply…"
                finish = client.chat(model, request, thinking) { show(it) }
            }
            val answer = text.toString()
            document.assistant[reply] = ChatMessage("assistant", answer, note = picturesNote)
            document.streamingReply = null
            assistantStatus = null
            if (SketchAssistant.visible(answer).isBlank()) {
                assistantFailed = true
                assistantStatus = "$model sent no answer. Send again or choose another model."
            } else if (SketchAssistant.changesFiles(answer)) {
                // The user asked for edits in the editor, so a finished reply applies them; each tab's Undo reverts.
                applyAssistantEdits(document, reply)
            }
            // Libraries install only when the user's own question asked for one.
            val libraries = SketchAssistant.libraryRequests(answer, question)
            if (libraries.isNotEmpty()) {
                assistantStatus = "Installing ${libraries.joinToString()}…"
                val result = getApplication<com.platformio.mcuflasher.FlasherApplication>().controller
                    .installLibrariesFor(libraries)
                document.assistant.getOrNull(reply)?.let { message ->
                    document.assistant[reply] = message.copy(note = listOfNotNull(message.note, result).joinToString(" "))
                }
                assistantStatus = result
            }
            // The Flavour changes only when the user's own question was about the board's options.
            SketchAssistant.flavourRequest(answer, question)?.let { request ->
                assistantStatus = "Changing the Flavour…"
                val result = withContext(Dispatchers.IO) { controller.applyFlavourRequest(document.buildSource(), request) }
                document.assistant.getOrNull(reply)?.let { message ->
                    document.assistant[reply] = message.copy(note = listOfNotNull(message.note, result).joinToString(" "))
                }
                assistantStatus = result
            }
            SketchAssistant.unfinishedFile(answer)?.let { file ->
                assistantFailed = true
                assistantStatus = "The reply stopped before its change to $file was complete. Send Continue to finish it."
            }
        } catch (cancelled: CancellationException) {
            assistantStatus = "Stopped."
            throw cancelled
        } catch (failure: Exception) {
            // Stop closes the connection, so a stopped read ends in an IOException: not a failure.
            assistantFailed = isActive
            assistantStatus = if (isActive) failure.message ?: "Could not reach NVIDIA." else "Stopped."
        } finally {
            // A stopped or failed reply keeps every piece that arrived, including the last unshown ones.
            if (reply >= 0) document.assistant.getOrNull(reply)?.let {
                if (it.role == "assistant" && !it.applied && it.content.length < text.length) {
                    document.assistant[reply] = ChatMessage("assistant", text.toString())
                }
            }
            document.streamingReply = null
            document.assistant.getOrNull(reply)?.let {
                if (it.role == "assistant" && SketchAssistant.visible(it.content).isBlank() && SketchAssistant.thoughts(it.content) == null) {
                    document.assistant.removeAt(reply)
                }
            }
            assistantBusy = false
            // In another app, the user hears how the reply ended.
            work.aiFinished(document.name.stem, assistantFailed, assistantStatus, SketchAssistant.changesFiles(text.toString()))
            saveConversation(document)
        }
    }

    /**
     * Folds everything but the newest messages into a summary written by [model], once the conversation reaches
     * [SketchAssistant.COMPACT_AT_TOKENS]. The summary stays in the chat as a marker and rides in the system prompt.
     */
    private suspend fun compact(client: NimClient, model: String, document: SketchDocument, read: (ChatFile) -> ByteArray?) {
        assistantStatus = "Compacting the conversation…"
        val history = document.assistant.toList()
        val request = withContext(Dispatchers.IO) {
            SketchAssistant.compactionRequest(history) { file -> read(file)?.decodeToString() }
        }
        val cut = SketchAssistant.compactionCut(document.assistant)
        val summary = StringBuilder()
        client.chat(model, request, Thinking.DEFAULT) { summary.append(it) }
        val text = SketchAssistant.visible(summary.toString()).trim()
        if (text.isEmpty()) throw IOException("$model could not summarise the conversation. Start a new conversation.")
        document.assistant.add(cut, ChatMessage(SketchAssistant.SUMMARY_ROLE, text))
    }

    fun stopAssistant() {
        assistantJob?.cancel()
    }

    /** Starts an empty conversation; the current one stays in the sketch's history. */
    fun newConversation(document: SketchDocument) {
        if (assistantBusy) return
        saveConversation(document)
        document.assistant.clear()
        document.conversationId = null
        assistantStatus = null
        assistantFailed = false
    }

    /** The open sketch's past conversations, newest first, for the history list. */
    var conversations by mutableStateOf(emptyList<ConversationInfo>())
        private set

    fun loadConversations(document: SketchDocument) {
        val uid = session?.uid ?: return
        val sketch = document.name.stem
        viewModelScope.launch {
            conversations = withContext(Dispatchers.IO) { assistantHistory.list(uid, sketch) }
        }
    }

    fun openConversation(document: SketchDocument, id: String) {
        val uid = session?.uid ?: return
        if (assistantBusy) return
        saveConversation(document)
        val sketch = document.name.stem
        viewModelScope.launch {
            val conversation = withContext(Dispatchers.IO) { assistantHistory.load(uid, sketch, id) }
            if (conversation == null) {
                assistantFailed = true
                assistantStatus = "That conversation could not be opened."
                return@launch
            }
            document.assistant.clear()
            document.assistant.addAll(conversation.messages)
            document.conversationId = conversation.id
            assistantFailed = false
            assistantStatus = null
        }
    }

    fun deleteConversation(document: SketchDocument, id: String) {
        val uid = session?.uid ?: return
        if (assistantBusy) return
        val sketch = document.name.stem
        if (document.conversationId == id) {
            document.assistant.clear()
            document.conversationId = null
        }
        viewModelScope.launch {
            val failure = withContext(Dispatchers.IO) { runCatching { assistantHistory.delete(uid, sketch, id) }.exceptionOrNull() }
            assistantFailed = failure != null
            assistantStatus = failure?.message ?: "Deleted the conversation."
            conversations = withContext(Dispatchers.IO) { assistantHistory.list(uid, sketch) }
        }
    }

    fun deleteAllConversations(document: SketchDocument) {
        val uid = session?.uid ?: return
        if (assistantBusy) return
        val sketch = document.name.stem
        document.assistant.clear()
        document.conversationId = null
        viewModelScope.launch {
            val failure = withContext(Dispatchers.IO) { runCatching { assistantHistory.deleteAll(uid, sketch) }.exceptionOrNull() }
            assistantFailed = failure != null
            assistantStatus = failure?.message ?: "Deleted every conversation of ${document.name.stem}."
            conversations = emptyList()
        }
    }

    /** Keeps the open conversation in the sketch's history; one without a question is not kept. */
    private fun saveConversation(document: SketchDocument) {
        val uid = session?.uid ?: return
        val id = document.conversationId ?: return
        val messages = document.assistant.toList()
        val sketch = document.name.stem
        viewModelScope.launch(Dispatchers.IO) {
            try { assistantHistory.save(uid, sketch, id, messages) } catch (_: IOException) {}
        }
    }

    /**
     * Applies a reply's edits to the editor as ordinary edits, which each tab's Undo reverts: edit blocks change the
     * lines they name, whole files replace their tab, and new files become new tabs.
     */
    fun applyAssistantEdits(document: SketchDocument, index: Int) {
        val message = document.assistant.getOrNull(index) ?: return
        if (message.applied) return
        val plan = SketchAssistant.plan(message.content, document.files.map { it.name to it.source })
        val before = document.files.associate { it.name to it.source }
        for ((name, text) in plan.updated) {
            document.files.firstOrNull { it.name == name }?.replaceAll(text)
        }
        val created = plan.created.filter { edit -> document.files.none { it.name.equals(edit.name, ignoreCase = true) } }
        if (created.isNotEmpty()) addFiles(document, created.map { it.name to it.text })
        recordAiEdit(
            document, message.content,
            plan.updated.mapNotNull { (name, text) -> before[name]?.takeIf { it != text }?.let { AiFileChange(name, it, text) } } +
                created.map { AiFileChange(it.name, null, it.text) },
        )
        plan.updated.keys.firstOrNull()?.let { name -> document.files.indexOfFirst { it.name == name }.takeIf { it >= 0 }?.let { document.selected = it } }
        val changed = plan.updated.keys.toList() + created.map { it.name }
        val note = buildString {
            if (changed.isNotEmpty()) {
                append("Applied to ${changed.joinToString()}. Undo in a tab or AI edits above takes it back; Save keeps it.")
            }
            if (plan.problems.isNotEmpty()) {
                if (isNotEmpty()) append(' ')
                append(plan.problems.joinToString(" "))
            }
        }.ifEmpty { "Nothing to apply." }
        document.assistant[index] = message.copy(applied = true, note = listOfNotNull(message.note, note).joinToString(" "))
        if (plan.problems.isNotEmpty()) {
            assistantFailed = true
            assistantStatus = "Some changes did not apply. Ask the assistant to try again."
        }
        saveConversation(document)
    }

    private val aiEditHistory = AiEditHistory(File(getApplication<Application>().filesDir, "ai-edits"))

    /** The open sketch's AI edits, newest first, for the AI edits list. */
    var aiEdits by mutableStateOf(emptyList<AiEdit>())
        private set
    /** The sketch [aiEdits] belongs to, so another sketch's list never shows for a moment. */
    private var aiEditsSketch: String? = null

    /** Keeps an applied reply's changes in the sketch's AI edits, with the question that asked for them. */
    private fun recordAiEdit(document: SketchDocument, reply: String, changes: List<AiFileChange>) {
        val uid = session?.uid ?: return
        if (changes.isEmpty()) return
        val sketch = document.name.stem
        val replyAt = document.assistant.indexOfLast { it.role == "assistant" && it.content == reply }
        val request = document.assistant.subList(0, replyAt.coerceAtLeast(0)).lastOrNull { it.role == "user" }?.content.orEmpty()
        val edit = AiEdit(
            aiEditHistory.newId(), System.currentTimeMillis(), request.trim(), changes,
            document.conversationId, AiEditHistory.replyKey(reply),
        )
        viewModelScope.launch {
            val failure = withContext(Dispatchers.IO) { runCatching { aiEditHistory.record(uid, sketch, edit) }.exceptionOrNull() }
            if (failure != null) {
                assistantFailed = true
                assistantStatus = failure.message ?: "Could not keep this edit in AI edits."
            }
            if (aiEditsSketch == sketch) aiEdits = withContext(Dispatchers.IO) { aiEditHistory.list(uid, sketch) }
        }
    }

    fun loadAiEdits(document: SketchDocument) {
        val uid = session?.uid ?: return
        val sketch = document.name.stem
        if (aiEditsSketch != sketch) aiEdits = emptyList()
        aiEditsSketch = sketch
        viewModelScope.launch {
            aiEdits = withContext(Dispatchers.IO) { aiEditHistory.list(uid, sketch) }
        }
    }

    /** What reverting edit [id] would do to the tabs as they are now; nothing is written. */
    suspend fun planAiRevert(document: SketchDocument, id: String, mode: RevertMode): RevertPlan? {
        val edits = aiEdits
        val current = document.files.associate { it.name to it.source }
        return withContext(Dispatchers.Default) {
            runCatching { AiRevert.plan(edits, id, mode, current) }.getOrNull()
        }
    }

    /**
     * Writes [plan] into the tabs as ordinary edits, one undo step each, so each tab's Undo brings the AI's text back;
     * Save keeps the revert. The reverted edits stay in the list, marked.
     */
    fun applyAiRevert(document: SketchDocument, plan: RevertPlan) {
        val uid = session?.uid ?: return
        if (assistantBusy) return
        val sketch = document.name.stem
        val written = plan.writes.mapNotNull { file ->
            document.files.firstOrNull { it.name == file.name }?.also { it.replaceAll(file.text!!) }?.name
        }
        written.firstOrNull()?.let { name -> document.files.indexOfFirst { it.name == name }.takeIf { it >= 0 }?.let { document.selected = it } }
        assistantFailed = false
        assistantStatus = if (written.isEmpty()) "Nothing needed changing." else
            "Reverted ${written.joinToString()}. Undo in a tab brings the AI's text back; Save keeps the revert."
        viewModelScope.launch {
            withContext(Dispatchers.IO) {
                runCatching { aiEditHistory.markReverted(uid, sketch, plan.editIds, System.currentTimeMillis()) }
            }
            if (aiEditsSketch == sketch) aiEdits = withContext(Dispatchers.IO) { aiEditHistory.list(uid, sketch) }
        }
    }

    /** Deletes the open sketch's AI edits from this phone; the sketch's files do not change. */
    fun clearAiEdits(document: SketchDocument) {
        val uid = session?.uid ?: return
        val sketch = document.name.stem
        viewModelScope.launch {
            val failure = withContext(Dispatchers.IO) { runCatching { aiEditHistory.clear(uid, sketch) }.exceptionOrNull() }
            assistantFailed = failure != null
            assistantStatus = failure?.message ?: "Cleared the AI edits of $sketch."
            aiEdits = withContext(Dispatchers.IO) { aiEditHistory.list(uid, sketch) }
        }
    }

    /** How many of the AI's applied edits came at or after message [index] of the open conversation. */
    fun editsAfter(document: SketchDocument, index: Int): Int =
        document.assistant.drop(index).count { it.role == "assistant" && it.applied }

    /**
     * Goes back to message [index] of the open conversation: it and every message after it leave the chat, and its
     * text and files go back into the message box. With [takeBackEdits], the AI edits those replies made are reverted
     * too, as "Go back to before it" in AI edits does.
     */
    fun restoreConversation(document: SketchDocument, index: Int, takeBackEdits: Boolean) {
        if (assistantBusy) return
        val message = document.assistant.getOrNull(index)?.takeIf { it.role == "user" } ?: return
        document.question.setTextAndPlaceCursorAtEnd(message.content)
        document.attached.clear()
        viewModelScope.launch {
            message.files.forEach { file -> chatFile(document, file)?.let { document.attached += AttachedFile(file, it) } }
        }
        val removed = document.assistant.drop(index)
        val replies = removed.filter { it.role == "assistant" && it.applied }.map { AiEditHistory.replyKey(it.content) }.toSet()
        val conversation = document.conversationId
        while (document.assistant.size > index) document.assistant.removeAt(document.assistant.lastIndex)
        assistantFailed = false
        assistantStatus = "Went back to your message. Change it and send it again."
        saveConversation(document)
        val uid = session?.uid
        if (takeBackEdits && replies.isNotEmpty() && uid != null) {
            val sketch = document.name.stem
            viewModelScope.launch {
                val edits = withContext(Dispatchers.IO) { aiEditHistory.list(uid, sketch) }
                aiEditsSketch = sketch
                aiEdits = edits
                val oldest = edits.lastOrNull { it.reverted == null && it.conversation == conversation && it.reply in replies }
                if (oldest == null) {
                    assistantStatus = "Went back to your message. The AI's edits from after it were not found in AI edits."
                    return@launch
                }
                val plan = planAiRevert(document, oldest.id, RevertMode.GO_BACK) ?: return@launch
                applyAiRevert(document, plan)
            }
        }
    }

    override fun onCleared() {
        cleared = true
        auth.removeAuthStateListener(authListener)
    }
}

/** The Secret Key types that hold text, such as a password; a short number of another type could be any value in a log. */
private val TEXT_SECRETS = setOf("const char*", "char[]", "String", "std::string", "py:str", "py:bytes", "py:bytearray")

/** The phone versions of MCU Flasher's sketch skills, sent to the assistant with every question. */
private const val SKILLS = "assistant/guides"

/** The shortest time between two redraws of a streaming reply: about 12 a second, smooth to read and steady. */
private const val STREAM_FRAME_MS = 80L
