package com.platformio.mcuflasher

import android.app.Activity
import android.app.Application
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.Bundle
import android.os.IBinder
import androidx.annotation.DrawableRes
import androidx.core.app.NotificationCompat
import androidx.core.app.ServiceCompat
import androidx.core.content.ContextCompat
import kotlinx.coroutines.MainScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.launch

/**
 * Work that goes on while the user is in another app. Compiles, library installs, Wi-Fi uploads and AI replies
 * keep [WorkService] in the foreground so Android keeps the app running; USB sessions keep their own [FlashService].
 * Each piece of work that ends while no screen of the app is showing posts a notification saying how it went.
 */
internal class BackgroundWork(private val app: FlasherApplication) : Application.ActivityLifecycleCallbacks {
    private val scope = MainScope()
    private var visible = 0
    private var watching = false
    private var serviceRunning = false
    /** The sketch the AI is replying on, or null. */
    private val ai = MutableStateFlow<String?>(null)

    /** What the running notification says, or null once nothing needs keeping alive. */
    var current: String? = null
        private set

    val inForeground get() = visible > 0

    fun aiStarted(sketch: String) {
        ai.value = sketch
    }

    /** A stopped reply was the user's own doing, so only a finished or failed one is announced. */
    fun aiFinished(sketch: String, failed: Boolean, status: String?, edited: Boolean) {
        ai.value = null
        if (!failed && status == "Stopped.") return
        if (failed) {
            post(AI_RESULT, "The AI reply on $sketch failed", status ?: "Open MCU Flasher to try again.", true, R.drawable.ic_glass_ai)
        } else {
            post(
                AI_RESULT, "The AI finished replying on $sketch",
                if (edited) "It edited the sketch. Open MCU Flasher to look over the changes." else "Open MCU Flasher to read the reply.",
                false, R.drawable.ic_glass_ai,
            )
        }
    }

    private fun watch() {
        if (watching) return
        watching = true
        ensureChannels(app)
        val controller = app.controller
        scope.launch {
            var before: FlashState? = null
            controller.ui.collect { now ->
                before?.let { finished(it, now) }
                before = now
            }
        }
        scope.launch {
            combine(controller.ui, ai) { state, reply -> label(state, reply) }.distinctUntilChanged().collect(::keepAlive)
        }
    }

    private fun label(state: FlashState, reply: String?): String? = when {
        state.phase == FlashPhase.COMPILING -> state.buildMessage.ifBlank { "Compiling the sketch…" }
        state.phase == FlashPhase.INSTALLING_LIBRARY -> state.message.ifBlank { "Installing a library…" }
        state.uploadRunning && state.wifiSelected != null -> state.message.ifBlank { "Uploading over Wi-Fi…" }
        reply != null -> "The AI is replying on $reply…"
        else -> null
    }

    private fun keepAlive(label: String?) {
        current = label
        val manager = app.getSystemService(NotificationManager::class.java)
        when {
            label == null -> if (serviceRunning) {
                serviceRunning = false
                app.stopService(Intent(app, WorkService::class.java))
            }
            serviceRunning -> manager.notify(RUNNING, runningNotification(label))
            // Android lets an app start a foreground service only while one of its screens shows; work starts from a tap.
            inForeground -> try {
                ContextCompat.startForegroundService(app, Intent(app, WorkService::class.java))
                serviceRunning = true
            } catch (_: RuntimeException) {
                serviceRunning = false
            }
        }
    }

    internal fun serviceStopped() {
        serviceRunning = false
    }

    private fun finished(before: FlashState, now: FlashState) {
        val compileEnded = before.phase == FlashPhase.COMPILING && now.phase != FlashPhase.COMPILING
        if (compileEnded && !before.buildCancelling) {
            if (now.buildFailed) {
                post(BUILD_RESULT, "Compile failed", now.buildMessage.ifBlank { "Open the Build Console for the errors." }, true, R.drawable.ic_glass_compile)
                return
            }
            if (!now.uploadQueued && !now.uploadRunning) {
                post(BUILD_RESULT, "Compile finished", now.buildMessage.ifBlank { "The sketch compiled." }, false, R.drawable.ic_glass_compile)
            }
        }
        if (before.uploadRunning && !now.uploadRunning && now.phase != FlashPhase.COMPILING) {
            when {
                now.failed || now.interrupted ->
                    post(BUILD_RESULT, "Upload failed", now.message.ifBlank { "The board was not written." }, true, R.drawable.ic_glass_upload)
                else -> post(BUILD_RESULT, "Upload finished", now.message.ifBlank { "The board is running the sketch." }, false, R.drawable.ic_glass_upload)
            }
        }
    }

    private fun post(id: Int, title: String, text: String, failed: Boolean, @DrawableRes icon: Int) {
        if (inForeground) return
        val manager = app.getSystemService(NotificationManager::class.java)
        if (!manager.areNotificationsEnabled()) return
        val notification = NotificationCompat.Builder(app, RESULTS)
            .setSmallIcon(icon)
            .setContentTitle(title)
            .setContentText(text)
            .setStyle(NotificationCompat.BigTextStyle().bigText(text))
            .setCategory(if (failed) NotificationCompat.CATEGORY_ERROR else NotificationCompat.CATEGORY_STATUS)
            .setAutoCancel(true)
            .setContentIntent(openApp(app))
            .build()
        manager.notify(id, notification)
    }

    internal fun runningNotification(label: String): Notification =
        NotificationCompat.Builder(app, RUNNING_CHANNEL)
            .setSmallIcon(R.drawable.ic_glass_compile)
            .setContentTitle(app.getString(R.string.app_name))
            .setContentText(label)
            .setOnlyAlertOnce(true)
            .setOngoing(true)
            .setForegroundServiceBehavior(NotificationCompat.FOREGROUND_SERVICE_IMMEDIATE)
            .setContentIntent(openApp(app))
            .build()

    override fun onActivityCreated(activity: Activity, savedInstanceState: Bundle?) = watch()
    override fun onActivityStarted(activity: Activity) {
        visible++
    }
    override fun onActivityStopped(activity: Activity) {
        visible = (visible - 1).coerceAtLeast(0)
    }
    override fun onActivityResumed(activity: Activity) = Unit
    override fun onActivityPaused(activity: Activity) = Unit
    override fun onActivitySaveInstanceState(activity: Activity, outState: Bundle) = Unit
    override fun onActivityDestroyed(activity: Activity) = Unit

    internal companion object {
        const val RUNNING = 2
        private const val BUILD_RESULT = 3
        private const val AI_RESULT = 4
        private const val RUNNING_CHANNEL = "background_work"
        private const val RESULTS = "work_results"

        fun openApp(context: Context): PendingIntent = PendingIntent.getActivity(
            context, 0,
            Intent(context, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )

        fun ensureChannels(context: Context) {
            if (Build.VERSION.SDK_INT >= 26) {
                val manager = context.getSystemService(NotificationManager::class.java)
                manager.createNotificationChannel(
                    NotificationChannel(RUNNING_CHANNEL, "Work in the background", NotificationManager.IMPORTANCE_LOW),
                )
                manager.createNotificationChannel(
                    NotificationChannel(RESULTS, "Finished compiles, uploads and AI replies", NotificationManager.IMPORTANCE_DEFAULT),
                )
            }
        }
    }
}

/** Keeps the app running while [BackgroundWork] has a compile, a Wi-Fi upload or an AI reply under way. */
class WorkService : Service() {
    private val work get() = (application as FlasherApplication).work

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val label = work.current
        // A service started in the foreground must show its notification, even when the work has already ended.
        try {
            val type = if (Build.VERSION.SDK_INT >= 29) ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC else 0
            ServiceCompat.startForeground(this, BackgroundWork.RUNNING, work.runningNotification(label ?: "Finishing…"), type)
        } catch (_: RuntimeException) {
            work.serviceStopped()
            stopSelf(startId)
            return START_NOT_STICKY
        }
        if (label == null) {
            work.serviceStopped()
            ServiceCompat.stopForeground(this, ServiceCompat.STOP_FOREGROUND_REMOVE)
            stopSelf(startId)
        }
        return START_NOT_STICKY
    }

    /** Android 15 and later limit how long a data-sync service runs; the work itself carries on while the app lives. */
    override fun onTimeout(startId: Int, fgsType: Int) {
        work.serviceStopped()
        ServiceCompat.stopForeground(this, ServiceCompat.STOP_FOREGROUND_REMOVE)
        stopSelf(startId)
    }
}
