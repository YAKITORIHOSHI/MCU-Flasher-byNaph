package com.platformio.mcuflasher

import android.Manifest
import android.content.Intent
import android.graphics.Color
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import androidx.activity.ComponentActivity
import androidx.activity.SystemBarStyle
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.activity.viewModels
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalView
import androidx.core.content.edit
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.platformio.mcuflasher.sketches.SketchViewModel
import com.platformio.mcuflasher.sketches.SketchWorkspace
import com.platformio.mcuflasher.ui.GlassScene
import com.platformio.mcuflasher.ui.theme.MCUFlasherTheme

class MainActivity : ComponentActivity() {
    private val viewModel by viewModels<FlashViewModel>()
    private val sketchViewModel by viewModels<SketchViewModel>()
    private val bootstrap by viewModels<BootstrapViewModel>()
    private var notifications by mutableStateOf(false)

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge(
            statusBarStyle = SystemBarStyle.dark(Color.TRANSPARENT),
            navigationBarStyle = SystemBarStyle.dark(Color.TRANSPARENT),
        )
        setContent {
            val requestNotifications = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) {
                notifications = FlashService.notificationsEnabled(this)
            }
            MCUFlasherTheme {
                GlassScene(Modifier.fillMaxSize()) {
                    val setup by bootstrap.ui.collectAsStateWithLifecycle()
                    val flash by viewModel.controller.ui.collectAsStateWithLifecycle()
                    // Preparing boards, compiling, uploading and other work in progress keep the screen on.
                    val working = (!setup.done && setup.choice == SetupChoice.NONE) || flash.working ||
                        sketchViewModel.assistantBusy || sketchViewModel.session?.busy == true
                    val view = LocalView.current
                    DisposableEffect(view, working) {
                        view.keepScreenOn = working
                        onDispose { view.keepScreenOn = false }
                    }
                    if (!setup.done) {
                        BootstrapScreen(bootstrap) { bootstrap.install(this@MainActivity) }
                        return@GlassScene
                    }
                    SketchWorkspace(sketchViewModel, viewModel.controller, notifications) {
                        val prefs = getPreferences(MODE_PRIVATE)
                        if (Build.VERSION.SDK_INT >= 33 &&
                            (!prefs.getBoolean("notifications_requested", false) ||
                                shouldShowRequestPermissionRationale(Manifest.permission.POST_NOTIFICATIONS))) {
                            prefs.edit { putBoolean("notifications_requested", true) }
                            requestNotifications.launch(Manifest.permission.POST_NOTIFICATIONS)
                        } else if (Build.VERSION.SDK_INT >= 26) {
                            startActivity(Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS)
                                .putExtra(Settings.EXTRA_APP_PACKAGE, packageName))
                        } else {
                            startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                                Uri.fromParts("package", packageName, null)))
                        }
                    }
                }
            }
        }
    }

    override fun onResume() {
        super.onResume()
        viewModel.controller.refreshDevices()
        notifications = FlashService.notificationsEnabled(this)
    }
}
