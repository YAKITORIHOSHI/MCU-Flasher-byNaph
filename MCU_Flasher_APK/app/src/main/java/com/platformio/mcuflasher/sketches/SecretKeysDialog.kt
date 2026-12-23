package com.platformio.mcuflasher.sketches

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.text.input.TextFieldState
import androidx.compose.foundation.text.input.TextObfuscationMode
import androidx.compose.material3.OutlinedSecureTextField
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.platformio.mcuflasher.R
import com.platformio.mcuflasher.ui.GlassButton
import com.platformio.mcuflasher.ui.GlassDialog
import com.platformio.mcuflasher.ui.GlassMenu
import com.platformio.mcuflasher.ui.GlassMenuOption
import com.platformio.mcuflasher.ui.GlassNotice
import com.platformio.mcuflasher.ui.GlassSpinner
import com.platformio.mcuflasher.ui.GlassTabs
import com.platformio.mcuflasher.ui.glassFieldColors
import com.platformio.mcuflasher.ui.theme.DeepNavy
import com.platformio.mcuflasher.ui.theme.FlasherMint
import com.platformio.mcuflasher.ui.theme.Mist
import java.io.File
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/**
 * The Secret Keys window's state: the desktop's three stores behind the account's Secret Keys password.
 * Local and Global Keys open without Cloud; Cloud Keys wait for Cloud and the password.
 */
internal class SecretKeysController(
    private val scope: CoroutineScope,
    private val store: SecretKeyStore,
    private val localFile: File?,
    /** This phone's copy of the account's password check, so the window opens offline too. */
    private val checkFile: File,
    private val vault: suspend () -> SecretVault,
    /** Checks the account's own sign-in password, so a forgotten Secret Keys password can be replaced. */
    private val reauthenticate: suspend (String) -> Unit,
    /** Local or Global Keys changed: builds read them again. */
    private val changed: () -> Unit,
) {
    enum class Gate { CHECKING, ASK, CREATE, RESET, OPEN }

    var gate by mutableStateOf(Gate.CHECKING)
        private set
    var busy by mutableStateOf(false)
        private set
    var error by mutableStateOf<String?>(null)
    var notice by mutableStateOf<String?>(null)
    var local by mutableStateOf<List<SecretEntry>>(emptyList())
        private set
    var global by mutableStateOf<List<SecretEntry>>(emptyList())
        private set
    /** The account's Cloud Keys once Cloud answered; null while Cloud can't be reached. */
    var cloud by mutableStateOf<Map<String, SecretValue>?>(null)
        private set
    var cloudError by mutableStateOf<String?>(null)
        private set
    private var check = ""

    fun start() = work {
        readStores()
        val opened = runCatching { vault().open() }
        opened.onSuccess { vaulted ->
            cloud = vaulted.keys
            check = vaulted.password
            checkFile.parentFile?.mkdirs()
            if (check.isNotEmpty()) checkFile.writeText(check) else checkFile.delete()
        }.onFailure { failure ->
            cloudError = failure.message ?: "Could not reach Cloud."
            check = runCatching { checkFile.readText().trim() }.getOrDefault("")
        }
        gate = when {
            check.isNotEmpty() -> Gate.ASK
            opened.isSuccess -> Gate.CREATE
            else -> Gate.OPEN // No password yet and no Cloud: Local and Global open, Cloud waits.
        }
    }

    fun unlock(password: String) = work {
        val matches = withContext(Dispatchers.Default) { SecretKeys.passwordMatches(password, check) }
        if (!matches) throw SecretKeyFailure("That is not your Secret Keys password.")
        gate = Gate.OPEN
    }

    fun create(password: String, again: String) = work {
        if (password != again) throw SecretKeyFailure("The two passwords differ.")
        SecretKeys.passwordProblem(password).takeIf { it.isNotEmpty() }?.let { throw SecretKeyFailure(it) }
        check = withContext(Dispatchers.Default) { vault().setPassword(password) }
        checkFile.writeText(check)
        gate = Gate.OPEN
    }

    fun forgot() {
        error = null
        gate = Gate.RESET
    }

    fun back() {
        error = null
        gate = if (check.isNotEmpty()) Gate.ASK else Gate.CREATE
    }

    /** A forgotten password: the account's sign-in password proves who this is, then a new one replaces it. */
    fun reset(account: String, password: String, again: String) = work {
        if (password != again) throw SecretKeyFailure("The two passwords differ.")
        val problem = SecretKeys.passwordProblem(password)
        if (problem.isNotEmpty()) throw SecretKeyFailure(problem)
        reauthenticate(account)
        check = withContext(Dispatchers.Default) { vault().setPassword(password) }
        checkFile.writeText(check)
        gate = Gate.OPEN
    }

    fun save(scope: SecretKeyStore.Scope?, name: String, type: String, value: String, done: () -> Unit) = work {
        if (scope == null) {
            vault().store(name, type, value)
            cloud = vault().open().keys
        } else {
            store.store(scope, localFile, name, type, value)
            readStores()
            changed()
        }
        notice = "Saved $name."
        done()
    }

    fun remove(scope: SecretKeyStore.Scope?, name: String) = work {
        if (scope == null) {
            vault().remove(name)
            cloud = vault().open().keys
        } else {
            store.remove(scope, localFile, name)
            readStores()
            changed()
        }
        notice = "Removed $name."
    }

    /** Adds a Cloud Key to Local or Global Keys, with its type: how a Cloud Key reaches a build. */
    fun copy(name: String, to: SecretKeyStore.Scope, done: () -> Unit = {}) = work {
        val value = cloud?.get(name) ?: throw SecretKeyFailure("$name is not in your Cloud Keys.")
        if (value.type !in SecretKeys.CPP_TYPES) {
            throw SecretKeyFailure("$name is a ${SecretKeys.typeLabel(value.type)} key, which Arduino sketches can't use.")
        }
        store.store(to, localFile, name, value.type, value.value)
        readStores()
        changed()
        notice = "Added $name from Cloud Keys to ${to.title}."
        done()
    }

    /** Whether [to] already holds a key named [name], so adding it from Cloud would replace that one. */
    fun holds(to: SecretKeyStore.Scope, name: String) =
        (if (to == SecretKeyStore.Scope.LOCAL) local else global).any { it.name == name }

    fun say(text: String) {
        error = null
        notice = text
    }

    private suspend fun readStores() = withContext(Dispatchers.IO) {
        global = store.entries(SecretKeyStore.Scope.GLOBAL, null)
        local = if (localFile != null) store.entries(SecretKeyStore.Scope.LOCAL, localFile) else emptyList()
    }

    private fun work(action: suspend () -> Unit) {
        if (busy) return
        busy = true
        error = null
        notice = null
        scope.launch {
            try {
                withContext(Dispatchers.IO) { action() }
            } catch (failure: CancellationException) {
                throw failure
            } catch (failure: SecretKeyFailure) {
                error = failure.message
            } catch (failure: CloudSketchFailure) {
                error = failure.message
            } catch (_: Exception) {
                // Never a raw exception text: the Android keystore and JSON errors read as noise.
                error = "Secret Keys could not finish that. Try again."
            } finally {
                busy = false
            }
        }
    }
}

@Composable
internal fun SecretKeysDialog(controller: SecretKeysController, sketch: String?, onDismiss: () -> Unit) {
    LaunchedEffect(controller) { controller.start() }
    var tab by rememberSaveable { mutableIntStateOf(if (sketch != null) 0 else 1) }
    var editing by remember { mutableStateOf<SecretEntry?>(null) }
    var adding by remember { mutableStateOf(false) }
    var picking by remember { mutableStateOf(false) }
    val scopeOf = { index: Int -> listOf(SecretKeyStore.Scope.LOCAL, SecretKeyStore.Scope.GLOBAL, null)[index] }

    GlassDialog(
        title = "Secret Keys",
        onDismiss = onDismiss,
        expanded = controller.gate == SecretKeysController.Gate.OPEN,
        status = if (controller.busy) {
            { GlassSpinner(description = "Working") }
        } else null,
        actions = {
            if (controller.gate == SecretKeysController.Gate.OPEN && !adding && !picking && editing == null) {
                GlassButton("Add key", { adding = true }, primary = true, compact = true, enabled = !controller.busy &&
                    (tab != 0 || sketch != null) && (tab != 2 || controller.cloud != null))
            }
            GlassButton("Close", onDismiss, compact = true)
        },
    ) {
        controller.error?.let { GlassNotice(it, failed = true) }
        controller.notice?.let { GlassNotice(it) }
        when (controller.gate) {
            SecretKeysController.Gate.CHECKING -> Text("Opening Secret Keys…", color = Mist)
            SecretKeysController.Gate.ASK -> PasswordGate(controller, create = false)
            SecretKeysController.Gate.CREATE -> PasswordGate(controller, create = true)
            SecretKeysController.Gate.RESET -> ResetGate(controller)
            SecretKeysController.Gate.OPEN -> {
                GlassTabs(listOf("Local", "Global", "Cloud"), tab) {
                    tab = it
                    adding = false
                    picking = false
                    editing = null
                }
                val formScope = scopeOf(tab)
                when {
                    adding || editing != null ->
                        KeyForm(editing, enabled = !controller.busy, cancel = { adding = false; editing = null }) { name, type, value ->
                            controller.save(formScope, name, type, value) { adding = false; editing = null }
                        }
                    picking && formScope != null -> CloudKeyPicker(controller, formScope, close = { picking = false })
                    else -> KeyList(controller, tab, sketch, edit = { editing = it }, pickFromCloud = { picking = true })
                }
            }
        }
    }
}

@Composable
private fun PasswordGate(controller: SecretKeysController, create: Boolean) {
    val passwordField = remember(create) { TextFieldState() }
    val againField = remember(create) { TextFieldState() }
    val password = passwordField.text.toString()
    val again = againField.text.toString()
    Text(
        if (create) "Choose a Secret Keys password for your account. You'll enter it each time Secret Keys opens, here and on the desktop."
        else "Enter your Secret Keys password.",
        color = Mist,
    )
    PasswordField("Secret Keys password", passwordField)
    if (create) PasswordField("Type it again", againField)
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        GlassButton(
            if (create) "Set password" else "Unlock",
            { if (create) controller.create(password, again) else controller.unlock(password) },
            primary = true, compact = true, enabled = !controller.busy && password.isNotEmpty(),
        )
        if (!create) GlassButton("Forgot password", controller::forgot, compact = true, enabled = !controller.busy)
    }
    controller.cloudError?.let { Text("Cloud Keys wait for Cloud: $it", color = Mist, style = MaterialTheme.typography.bodySmall) }
}

@Composable
private fun ResetGate(controller: SecretKeysController) {
    val accountField = remember { TextFieldState() }
    val passwordField = remember { TextFieldState() }
    val againField = remember { TextFieldState() }
    val account = accountField.text.toString()
    val password = passwordField.text.toString()
    val again = againField.text.toString()
    Text("Enter your account's sign-in password, then choose a new Secret Keys password. Your keys stay as they are.", color = Mist)
    PasswordField("Account password", accountField)
    PasswordField("New Secret Keys password", passwordField)
    PasswordField("Type it again", againField)
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        GlassButton(
            "Replace password", { controller.reset(account, password, again) }, primary = true, compact = true,
            enabled = !controller.busy && account.isNotEmpty() && password.isNotEmpty(),
        )
        GlassButton("Back", controller::back, compact = true, enabled = !controller.busy)
    }
}

@Composable
private fun KeyList(
    controller: SecretKeysController,
    tab: Int,
    sketch: String?,
    edit: (SecretEntry) -> Unit,
    pickFromCloud: () -> Unit,
) {
    val scope = listOf(SecretKeyStore.Scope.LOCAL, SecretKeyStore.Scope.GLOBAL, null)[tab]
    val rows: List<SecretEntry>? = when (tab) {
        0 -> if (sketch == null) null else controller.local
        1 -> controller.global
        else -> controller.cloud?.map { (name, value) -> SecretEntry(name, value.type, value.value) }?.sortedBy { it.name }
    }
    Text(
        when (tab) {
            0 -> if (sketch == null) "Open a sketch to keep Local Keys for it." else "Only $sketch's builds read these keys."
            1 -> "Every sketch on this phone can read these keys."
            else -> "Your account's keys. Add one to Local or Global Keys so a build can use it."
        },
        color = Mist, style = MaterialTheme.typography.bodySmall,
    )
    // As on the desktop: Local and Global Keys take a Cloud Key, with its type, once the account's Cloud Keys are open.
    val cloudKeys = controller.cloud
    if (scope != null && rows != null && cloudKeys != null) {
        GlassButton(
            "Add from Cloud", pickFromCloud, compact = true, enabled = !controller.busy && cloudKeys.isNotEmpty(),
        )
        if (cloudKeys.isEmpty()) {
            Text("Your Cloud Keys have no keys yet. Add them on the Cloud tab.", color = Mist, style = MaterialTheme.typography.bodySmall)
        }
    }
    when {
        rows == null && tab == 2 -> Text("Cloud Keys wait for Cloud: ${controller.cloudError ?: "sign in to Cloud first."}", color = Mist)
        rows == null -> Unit
        rows.isEmpty() -> Text("No keys yet.", color = Mist)
        else -> rows.forEach { entry -> KeyRow(controller, entry, scope, edit) }
    }
}

@Composable
private fun KeyRow(controller: SecretKeysController, entry: SecretEntry, scope: SecretKeyStore.Scope?, edit: (SecretEntry) -> Unit) {
    var shown by remember(entry.name) { mutableStateOf(false) }
    var menu by remember(entry.name) { mutableStateOf(false) }
    val value = entry.value
    Row(
        Modifier.fillMaxWidth().background(DeepNavy.copy(alpha = 0.55f), RoundedCornerShape(12.dp)).padding(start = 12.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Column(Modifier.weight(1f).padding(vertical = 8.dp)) {
            Text(entry.name, fontFamily = FontFamily.Monospace, fontWeight = FontWeight.SemiBold, color = FlasherMint)
            Text(
                SecretKeys.typeLabel(entry.type) + "  ·  " + when {
                    value == null -> "This phone can't open this value. Save it again."
                    shown -> value
                    else -> "•".repeat(value.length.coerceIn(4, 12))
                },
                color = Mist, style = MaterialTheme.typography.bodySmall, maxLines = if (shown) 6 else 1,
                overflow = TextOverflow.Ellipsis, fontFamily = if (shown) FontFamily.Monospace else null,
            )
        }
        if (value != null) {
            IconButton({ shown = !shown }) {
                Icon(painterResource(R.drawable.ic_glass_details), if (shown) "Hide ${entry.name}" else "Show ${entry.name}", tint = Mist)
            }
        }
        Box {
            IconButton({ menu = true }, enabled = !controller.busy) {
                Icon(painterResource(R.drawable.ic_sketch_rename), "Change ${entry.name}", tint = Mist)
            }
            GlassMenu(menu, { menu = false }) {
                if (scope == null) {
                    GlassMenuOption("Add to Local Keys", false, { menu = false; controller.copy(entry.name, SecretKeyStore.Scope.LOCAL) })
                    GlassMenuOption("Add to Global Keys", false, { menu = false; controller.copy(entry.name, SecretKeyStore.Scope.GLOBAL) })
                }
                if (value != null) GlassMenuOption("Edit", false, { menu = false; edit(entry) })
                GlassMenuOption("Delete", false, { menu = false; controller.remove(scope, entry.name) })
            }
        }
    }
}

/**
 * Add from Cloud: the account's Cloud Keys by name and type, never their values. The key picked is copied to [to]
 * with its type; a key [to] already holds is replaced only once the user says so.
 */
@Composable
private fun CloudKeyPicker(controller: SecretKeysController, to: SecretKeyStore.Scope, close: () -> Unit) {
    val keys = controller.cloud.orEmpty().entries.sortedBy { it.key }
    var find by remember { mutableStateOf("") }
    var picked by remember { mutableStateOf<String?>(null) }
    var replacing by remember { mutableStateOf<String?>(null) }
    val shown = keys.filter { find.isBlank() || it.key.contains(find.trim(), ignoreCase = true) }
    val usable = { type: String -> type in SecretKeys.CPP_TYPES }
    Text("Add from Cloud", color = FlasherMint, fontWeight = FontWeight.SemiBold)
    Text(
        "Pick a Cloud Key to add to ${to.title}. It is copied with its type, and builds use it from ${to.title}.",
        color = Mist, style = MaterialTheme.typography.bodySmall,
    )
    val pending = replacing
    if (pending != null) {
        Text("${to.title} already has $pending. Replace it with the Cloud Key?", color = Mist)
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            GlassButton("Replace", { controller.copy(pending, to, close) }, primary = true, compact = true, enabled = !controller.busy)
            GlassButton("Keep", {
                replacing = null
                controller.say("$pending was kept as it was.")
                close()
            }, compact = true, enabled = !controller.busy)
        }
        return
    }
    if (keys.size > 6) SecretField("Find a key", find, { find = it }, monospace = true)
    when {
        keys.isEmpty() -> Text("Your Cloud Keys have no keys yet. Add them on the Cloud tab.", color = Mist)
        shown.isEmpty() -> Text("No Cloud Key matches.", color = Mist)
        else -> shown.forEach { (name, value) ->
            val selected = picked == name
            val enabled = usable(value.type) && !controller.busy
            Row(
                Modifier.fillMaxWidth()
                    .background(if (selected) FlasherMint.copy(alpha = 0.22f) else DeepNavy.copy(alpha = 0.55f), RoundedCornerShape(12.dp))
                    .clickable(enabled = enabled) { picked = name }
                    .padding(horizontal = 12.dp, vertical = 10.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(
                    name, Modifier.weight(1f), fontFamily = FontFamily.Monospace, fontWeight = FontWeight.SemiBold,
                    color = if (usable(value.type)) FlasherMint else Mist, maxLines = 1, overflow = TextOverflow.Ellipsis,
                )
                Text(
                    if (usable(value.type)) SecretKeys.typeLabel(value.type) else "${SecretKeys.typeLabel(value.type)} · not for Arduino",
                    color = Mist, style = MaterialTheme.typography.bodySmall,
                )
            }
        }
    }
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        val name = picked?.takeIf { pick -> shown.any { it.key == pick } }
        GlassButton("Add key", {
            if (name != null) {
                if (controller.holds(to, name)) replacing = name else controller.copy(name, to, close)
            }
        }, primary = true, compact = true, enabled = name != null && !controller.busy)
        GlassButton("Cancel", close, compact = true, enabled = !controller.busy)
    }
}

@Composable
private fun KeyForm(
    editing: SecretEntry?,
    enabled: Boolean,
    cancel: () -> Unit,
    save: (name: String, type: String, value: String) -> Unit,
) {
    var name by remember(editing) { mutableStateOf(editing?.name.orEmpty()) }
    var type by remember(editing) { mutableStateOf(editing?.type?.takeIf { it in SecretKeys.CPP_TYPES } ?: SecretKeys.DEFAULT_TYPE) }
    var value by remember(editing) { mutableStateOf(editing?.value.orEmpty()) }
    var types by remember { mutableStateOf(false) }
    val nameProblem = if (name.isEmpty()) "" else SecretKeys.nameProblem(name)
    val valueProblem = if (value.isEmpty()) "" else SecretKeys.valueProblem(type, value)
    SecretField("Name", name, { name = it.uppercase() }, readOnly = editing != null, monospace = true, problem = nameProblem)
    Box {
        GlassButton("Type: $type", { types = true }, compact = true, enabled = enabled)
        GlassMenu(types, { types = false }) {
            SecretKeys.CPP_TYPES.forEach { option -> GlassMenuOption(option, option == type, { type = option; types = false }) }
        }
    }
    SecretField("Value", value, { value = it }, monospace = true, problem = valueProblem, lines = 4)
    Text("Builds see it as #define $name ${if (value.isEmpty() || valueProblem.isNotEmpty()) "…" else runCatching { SecretKeys.literal(type, value) }.getOrDefault("…")}",
        color = Mist, style = MaterialTheme.typography.bodySmall, fontFamily = FontFamily.Monospace, maxLines = 2, overflow = TextOverflow.Ellipsis)
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        GlassButton(
            "Save", { save(name, type, value) }, primary = true, compact = true,
            enabled = enabled && name.isNotEmpty() && value.isNotEmpty() && nameProblem.isEmpty() && valueProblem.isEmpty(),
        )
        GlassButton("Cancel", cancel, compact = true, enabled = enabled)
    }
}

@Composable
private fun PasswordField(label: String, state: TextFieldState) {
    OutlinedSecureTextField(
        state = state,
        label = { Text(label) },
        colors = glassFieldColors(),
        textObfuscationMode = TextObfuscationMode.Hidden,
        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password),
        modifier = Modifier.fillMaxWidth(),
    )
}

@Composable
private fun SecretField(
    label: String,
    value: String,
    change: (String) -> Unit,
    readOnly: Boolean = false,
    monospace: Boolean = false,
    problem: String = "",
    lines: Int = 1,
) {
    OutlinedTextField(
        value = value,
        onValueChange = change,
        label = { Text(label) },
        readOnly = readOnly,
        singleLine = lines == 1,
        maxLines = lines,
        isError = problem.isNotEmpty(),
        supportingText = if (problem.isNotEmpty()) {
            { Text(problem) }
        } else null,
        keyboardOptions = when {
            monospace -> KeyboardOptions(capitalization = KeyboardCapitalization.None, autoCorrectEnabled = false, keyboardType = KeyboardType.Ascii)
            else -> KeyboardOptions.Default
        },
        textStyle = if (monospace) MaterialTheme.typography.bodyMedium.copy(fontFamily = FontFamily.Monospace) else MaterialTheme.typography.bodyMedium,
        colors = glassFieldColors(),
        modifier = Modifier.fillMaxWidth(),
    )
}
