package com.platformio.mcuflasher

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder
import androidx.core.app.NotificationCompat
import androidx.core.app.ServiceCompat
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.launch

class FlashService : Service() {
    private val scope = CoroutineScope(Dispatchers.Main.immediate)
    private var notificationJob: Job? = null
    private var active: String? = null
    private val controller get() = (application as FlasherApplication).controller

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val token = intent?.getStringExtra(TOKEN)
        if (token == null || !controller.isServiceRequest(token)) {
            if (active == null) stopSelf(startId)
            return START_NOT_STICKY
        }
        try {
            val serviceType = if (Build.VERSION.SDK_INT >= 29) ServiceInfo.FOREGROUND_SERVICE_TYPE_CONNECTED_DEVICE else 0
            ServiceCompat.startForeground(this, NOTIFICATION, notification("Starting USB session…"), serviceType)
        } catch (_: RuntimeException) {
            controller.serviceStartFailed(token)
            stopSelf(startId)
            return START_NOT_STICKY
        }
        active = token
        val started = controller.startServiceWork(token) {
            if (active == token) {
                active = null
                notificationJob?.cancel()
                stopForeground(STOP_FOREGROUND_REMOVE)
                stopSelf(startId)
            }
        }
        if (!started) {
            active = null
            stopForeground(STOP_FOREGROUND_REMOVE)
            stopSelf(startId)
            return START_NOT_STICKY
        }
        notificationJob?.cancel()
        notificationJob = scope.launch {
            controller.ui.map { state ->
                when (state.phase) {
                    FlashPhase.MONITORING -> "Serial monitor · ${state.monitorBaud} baud"
                    FlashPhase.FLASHING -> if (state.writtenBytes == 0) state.message
                        else "${state.writtenBytes} bytes written"
                    else -> state.message
                }
            }.distinctUntilChanged().collect {
                getSystemService(NotificationManager::class.java).notify(NOTIFICATION, notification(it))
            }
        }
        return START_NOT_STICKY
    }

    override fun onDestroy() {
        active?.let(controller::serviceStopped)
        scope.cancel()
        super.onDestroy()
    }

    private fun notification(message: String): Notification {
        val open = PendingIntent.getActivity(this, 0,
            Intent(this, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        return NotificationCompat.Builder(this, CHANNEL)
            .setSmallIcon(R.drawable.ic_usb_notification)
            .setContentTitle(getString(R.string.app_name))
            .setContentText(message)
            .setOnlyAlertOnce(true)
            .setOngoing(true)
            .setForegroundServiceBehavior(NotificationCompat.FOREGROUND_SERVICE_IMMEDIATE)
            .setContentIntent(open)
            .build()
    }

    internal companion object {
        const val TOKEN = "flash_session"
        private const val CHANNEL = "usb_session"
        private const val NOTIFICATION = 1

        fun ensureChannel(context: Context) {
            if (Build.VERSION.SDK_INT >= 26) {
                val channel = NotificationChannel(CHANNEL, "USB flash activity", NotificationManager.IMPORTANCE_LOW)
                context.getSystemService(NotificationManager::class.java).createNotificationChannel(channel)
            }
        }

        fun notificationsEnabled(context: Context): Boolean {
            val manager = context.getSystemService(NotificationManager::class.java)
            return manager.areNotificationsEnabled() &&
                (Build.VERSION.SDK_INT < 26 ||
                    (manager.getNotificationChannel(CHANNEL)?.importance ?: NotificationManager.IMPORTANCE_NONE) > NotificationManager.IMPORTANCE_NONE)
        }
    }
}
