package com.dogyeom.livesubtitle.service

import android.Manifest
import android.app.Activity
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.content.pm.ServiceInfo
import android.content.res.Configuration
import android.graphics.Color
import android.hardware.display.DisplayManager
import android.media.AudioAttributes
import android.media.AudioFormat
import android.media.AudioPlaybackCaptureConfiguration
import android.media.AudioRecord
import android.media.projection.MediaProjection
import android.media.projection.MediaProjectionManager
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.SystemClock
import android.provider.Settings
import android.util.Log
import android.view.WindowManager
import androidx.core.app.NotificationCompat
import com.dogyeom.livesubtitle.MainActivity
import com.dogyeom.livesubtitle.R
import com.dogyeom.livesubtitle.core.PcmDownsampler
import com.dogyeom.livesubtitle.core.Protocol
import com.dogyeom.livesubtitle.core.ServerMessage
import com.dogyeom.livesubtitle.core.SettingsStore
import com.dogyeom.livesubtitle.core.SubtitleSettings
import com.dogyeom.livesubtitle.core.SubtitleState
import com.dogyeom.livesubtitle.core.VadGate
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import java.io.ByteArrayOutputStream
import java.util.UUID
import kotlin.math.max

/**
 * 재생 소리 캡처 + WebSocket 스트리밍 + 풀로팅 자막 서비스.
 *
 * - MediaProjection + AudioPlaybackCapture 로 '재생 소리'만 48kHz mono 로 받아
 *   16kHz 로 줄여 100ms(3200바이트) 조각으로 서버에 보낸다.
 * - 접근성 서비스(AccessibilityService)는 쓰지 않는다.
 * - 마이크(RECORD_AUDIO) 권한도 쓰지 않는다.
 */
class CaptureService : Service() {

    companion object {
        private const val TAG = "CaptureService"
        const val ACTION_START = "com.dogyeom.livesubtitle.action.START"
        const val ACTION_STOP = "com.dogyeom.livesubtitle.action.STOP"
        const val EXTRA_RESULT_CODE = "result_code"
        const val EXTRA_RESULT_DATA = "result_data"

        private const val CHANNEL_ID = "subtitle_capture"
        private const val NOTIFICATION_ID = 4101
        private const val CHUNK_BYTES = 3200 // 100ms @16kHz s16le
        private val RECONNECT_DELAYS_MS = longArrayOf(1000, 2000, 4000, 8000)

        private val STATUS_GREEN = Color.parseColor("#34D399")
        private val STATUS_AMBER = Color.parseColor("#F0B45C")
        private val STATUS_RED = Color.parseColor("#FF8A80")

        fun startIntent(context: Context, resultCode: Int, data: Intent): Intent =
            Intent(context, CaptureService::class.java).apply {
                action = ACTION_START
                putExtra(EXTRA_RESULT_CODE, resultCode)
                putExtra(EXTRA_RESULT_DATA, data)
            }

        fun stopIntent(context: Context): Intent =
            Intent(context, CaptureService::class.java).setAction(ACTION_STOP)
    }

    private val mainHandler = Handler(Looper.getMainLooper())
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)

    private var settingsStore: SettingsStore? = null
    private var overlay: SubtitleOverlay? = null
    private val subtitleState = SubtitleState(3)
    private var currentSettings: SubtitleSettings? = null

    private var mediaProjection: MediaProjection? = null
    @Volatile
    private var audioRecord: AudioRecord? = null
    @Volatile
    private var capturing = false
    private var captureThread: Thread? = null

    @Volatile
    private var socket: SubtitleSocket? = null
    @Volatile
    private var sessionReady = false
    private var reconnectJob: Job? = null
    private var reconnectAttempt = 0
    private var stopping = false
    private var hadReady = false
    private var displayManager: DisplayManager? = null
    private var displayListener: DisplayManager.DisplayListener? = null

    private val projectionCallback = object : MediaProjection.Callback() {
        override fun onStop() {
            mainHandler.post { if (!stopping) stopEverything() }
        }
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        settingsStore = SettingsStore.create(this)
        createNotificationChannel()
        displayManager = getSystemService(DisplayManager::class.java)
        displayListener = object : DisplayManager.DisplayListener {
            override fun onDisplayAdded(displayId: Int) {}
            override fun onDisplayRemoved(displayId: Int) {}
            override fun onDisplayChanged(displayId: Int) {
                overlay?.onScreenChanged()
            }
        }
        displayManager?.registerDisplayListener(displayListener, mainHandler)
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP) {
            stopEverything()
            return START_NOT_STICKY
        }
        // Android 14+: getMediaProjection() 전에 mediaProjection 타입 포그라운드 서비스가 떠 있어야 한다.
        if (!startForegroundWithType()) {
            stopSelf()
            return START_NOT_STICKY
        }
        val resultCode = intent?.getIntExtra(EXTRA_RESULT_CODE, Activity.RESULT_CANCELED) ?: Activity.RESULT_CANCELED
        val data: Intent? = intent?.let { i ->
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                i.getParcelableExtra(EXTRA_RESULT_DATA, Intent::class.java)
            } else {
                @Suppress("DEPRECATION")
                i.getParcelableExtra(EXTRA_RESULT_DATA)
            }
        }
        if (resultCode != Activity.RESULT_OK || data == null) {
            CaptureStatus.update(CaptureUiState.Error("화면 캡처 동의가 필요합니다"))
            stopSelf()
            return START_NOT_STICKY
        }
        if (stopping) return START_NOT_STICKY
        beginCapture(resultCode, data)
        return START_NOT_STICKY
    }

    override fun onConfigurationChanged(newConfig: Configuration) {
        super.onConfigurationChanged(newConfig)
        overlay?.onScreenChanged()
    }

    override fun onDestroy() {
        displayListener?.let { displayManager?.unregisterDisplayListener(it) }
        displayListener = null
        if (!stopping) {
            stopping = true
            capturing = false
            reconnectJob?.cancel()
            try {
                audioRecord?.release()
            } catch (_: Exception) {
            }
            try {
                mediaProjection?.stop()
            } catch (_: Exception) {
            }
            overlay?.destroy()
            overlay = null
            scope.cancel()
            CaptureStatus.update(CaptureUiState.Idle)
        }
        super.onDestroy()
    }

    // -------------------------------------------------------------- foreground
    private fun startForegroundWithType(): Boolean {
        val notification = buildNotification("영상 소리를 듣고 자막을 표시합니다")
        return try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
                startForeground(NOTIFICATION_ID, notification, ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PROJECTION)
            } else {
                startForeground(NOTIFICATION_ID, notification)
            }
            true
        } catch (e: Exception) {
            Log.w(TAG, "startForeground 실패", e)
            CaptureStatus.update(CaptureUiState.Error("포그라운드 서비스를 시작할 수 없습니다: ${e.message}"))
            false
        }
    }

    private fun createNotificationChannel() {
        val nm = getSystemService(NotificationManager::class.java)
        val channel = NotificationChannel(CHANNEL_ID, "이중 자막", NotificationManager.IMPORTANCE_LOW).apply {
            description = "재생 소리 캡처 상태"
            setShowBadge(false)
        }
        nm.createNotificationChannel(channel)
    }

    private fun buildNotification(text: String): Notification {
        val stopPi = PendingIntent.getService(
            this,
            1,
            stopIntent(this),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )
        val openPi = PendingIntent.getActivity(
            this,
            2,
            Intent(this, MainActivity::class.java),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )
        return NotificationCompat.Builder(this, CHANNEL_ID)
            .setSmallIcon(R.drawable.ic_stat_subtitle)
            .setContentTitle("이중 자막 실행 중")
            .setContentText(text)
            .setContentIntent(openPi)
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .setCategory(NotificationCompat.CATEGORY_SERVICE)
            .setPriority(NotificationCompat.PRIORITY_LOW)
            .addAction(0, "자막 중지", stopPi)
            .build()
    }

    private fun updateNotification(text: String) {
        try {
            getSystemService(NotificationManager::class.java).notify(NOTIFICATION_ID, buildNotification(text))
        } catch (_: Exception) {
        }
    }

    // ----------------------------------------------------------------- capture
    private fun beginCapture(resultCode: Int, data: Intent) {
        val settings = settingsStore?.load() ?: SubtitleSettings()
        currentSettings = settings
        if (Protocol.normalizeServerUrl(settings.serverUrl) == null) {
            failAndStop("서버 주소를 먼저 설정해 주세요")
            return
        }
        if (settings.token.isBlank()) {
            failAndStop("토큰을 먼저 입력해 주세요")
            return
        }
        if (!Settings.canDrawOverlays(this)) {
            failAndStop("'다른 앱 위에 표시' 권한이 필요합니다")
            return
        }

        val wm = getSystemService(WindowManager::class.java)
        val callbacks = object : SubtitleOverlay.Callbacks {
            override fun onStopRequested() {
                stopEverything()
            }

            override fun onOverlaySettingsChanged(updated: SubtitleSettings) {
                currentSettings = updated
                settingsStore?.save(updated)
            }
        }
        val ov = SubtitleOverlay(this, wm, settings, callbacks)
        overlay = ov
        subtitleState.clear()
        hadReady = false
        ov.show()
        ov.updateStatus("연결 중…", STATUS_AMBER)

        val manager = getSystemService(MediaProjectionManager::class.java)
        val projection: MediaProjection? = try {
            manager.getMediaProjection(resultCode, data)
        } catch (e: Exception) {
            failAndStop("화면 캡처를 시작할 수 없습니다: ${e.message}")
            return
        }
        if (projection == null) {
            failAndStop("화면 캡처 권한을 받지 못했습니다")
            return
        }
        mediaProjection = projection
        projection.registerCallback(projectionCallback, mainHandler)

        if (!startAudioCapture(projection)) {
            failAndStop("재생 소리 캡처를 초기화하지 못했습니다 (AudioPlaybackCapture 지원 여부를 확인하세요)")
            return
        }
        CaptureStatus.update(CaptureUiState.Connecting(settings.provider))
        openSocket()
    }

    private fun startAudioCapture(projection: MediaProjection): Boolean {
        // AudioPlaybackCapture 는 마이크를 열지 않지만, Android 정책상 RECORD_AUDIO 권한을 요구한다.
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            Log.w(TAG, "RECORD_AUDIO 권한이 없습니다")
            return false
        }
        val config = try {
            AudioPlaybackCaptureConfiguration.Builder(projection)
                .addMatchingUsage(AudioAttributes.USAGE_MEDIA)
                .addMatchingUsage(AudioAttributes.USAGE_GAME)
                .addMatchingUsage(AudioAttributes.USAGE_UNKNOWN)
                .build()
        } catch (e: Exception) {
            Log.w(TAG, "AudioPlaybackCaptureConfiguration 실패", e)
            return false
        }
        val format = AudioFormat.Builder()
            .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
            .setSampleRate(PcmDownsampler.CAPTURE_RATE)
            .setChannelMask(AudioFormat.CHANNEL_IN_MONO)
            .build()
        val minBuf = AudioRecord.getMinBufferSize(
            PcmDownsampler.CAPTURE_RATE,
            AudioFormat.CHANNEL_IN_MONO,
            AudioFormat.ENCODING_PCM_16BIT,
        )
        if (minBuf <= 0) return false
        val bufferBytes = max(minBuf, PcmDownsampler.FRAME_SAMPLES_48K * 2 * 8)
        val record = try {
            AudioRecord.Builder()
                .setAudioFormat(format)
                .setBufferSizeInBytes(bufferBytes)
                .setAudioPlaybackCaptureConfig(config)
                .build()
        } catch (e: Exception) {
            Log.w(TAG, "AudioRecord 생성 실패", e)
            return false
        }
        if (record.state != AudioRecord.STATE_INITIALIZED) {
            record.release()
            return false
        }
        return try {
            record.startRecording()
            audioRecord = record
            capturing = true
            val thread = Thread({ captureLoop(record) }, "audio-capture")
            captureThread = thread
            thread.start()
            true
        } catch (e: Exception) {
            Log.w(TAG, "startRecording 실패", e)
            try {
                record.release()
            } catch (_: Exception) {
            }
            false
        }
    }

    private fun captureLoop(record: AudioRecord) {
        val readBuf = ShortArray(PcmDownsampler.FRAME_SAMPLES_48K) // 960샘플 = 20ms @48kHz
        val gate = VadGate()
        val out = ByteArrayOutputStream(CHUNK_BYTES)
        try {
            while (capturing) {
                val n = record.read(readBuf, 0, readBuf.size)
                if (n < 0) {
                    Log.w(TAG, "AudioRecord.read 오류: $n")
                    break
                }
                if (n == 0) continue
                val chunk48 = if (n == readBuf.size) readBuf else readBuf.copyOf(n)
                val frame16 = PcmDownsampler.downsample(chunk48, PcmDownsampler.FACTOR)
                if (frame16.size < PcmDownsampler.FRAME_SAMPLES_16K) continue
                val wasActive = gate.isActive
                val frames = gate.feed(frame16)
                for (f in frames) {
                    out.write(PcmDownsampler.toLittleEndianBytes(f))
                    if (out.size() >= CHUNK_BYTES) flushChunk(out)
                }
                if (wasActive && !gate.isActive && out.size() > 0) {
                    flushChunk(out)
                }
            }
        } catch (e: Exception) {
            Log.w(TAG, "captureLoop 종료", e)
        } finally {
            try {
                out.reset()
            } catch (_: Exception) {
            }
        }
    }

    private fun flushChunk(out: ByteArrayOutputStream) {
        val bytes = out.toByteArray()
        out.reset()
        if (bytes.size < 2 || !sessionReady) return
        socket?.sendPcm(bytes)
    }

    // ------------------------------------------------------------------ socket
    private fun newSessionId(): String = "fold-" + UUID.randomUUID().toString().substring(0, 8)

    private fun openSocket() {
        if (stopping) return
        val settings = currentSettings ?: return
        val url = Protocol.normalizeServerUrl(settings.serverUrl) ?: return
        reconnectJob?.cancel()
        sessionReady = false
        var sockRef: SubtitleSocket? = null
        val listener = object : SubtitleSocket.Listener {
            private fun current(): Boolean = socket === sockRef

            override fun onSocketOpen() {
                if (!current()) return
                mainHandler.post {
                    if (!current()) return@post
                    val s = currentSettings ?: return@post
                    socket?.sendStart(newSessionId(), s.provider, s.model.ifBlank { null })
                }
            }

            override fun onServerMessage(message: ServerMessage) {
                if (!current()) return
                mainHandler.post {
                    if (current()) handleServerMessage(message)
                }
            }

            override fun onSocketClosed(code: Int, reason: String) {
                if (!current()) return
                mainHandler.post {
                    if (current() && !stopping && sockRef?.closedByUser != true) {
                        scheduleReconnect("연결이 닫혔습니다 ($code)")
                    }
                }
            }

            override fun onSocketFailure(t: Throwable) {
                if (!current()) return
                mainHandler.post {
                    if (current() && !stopping && sockRef?.closedByUser != true) {
                        scheduleReconnect(t.message ?: t.javaClass.simpleName)
                    }
                }
            }
        }
        val sock = SubtitleSocket(url, settings.token, listener)
        sockRef = sock
        socket = sock
        sock.connect()
    }

    private fun scheduleReconnect(reason: String) {
        if (stopping) return
        sessionReady = false
        val attempt = reconnectAttempt
        val waitMs = RECONNECT_DELAYS_MS[attempt.coerceAtMost(RECONNECT_DELAYS_MS.size - 1)]
        reconnectAttempt = attempt + 1
        CaptureStatus.update(CaptureUiState.Reconnecting(attempt + 1, reason))
        overlay?.updateStatus("재연결 중… (${attempt + 1})", STATUS_AMBER)
        updateNotification("재연결 중… ($reason)")
        reconnectJob?.cancel()
        reconnectJob = scope.launch {
            delay(waitMs)
            if (!stopping) openSocket()
        }
    }

    private fun handleServerMessage(message: ServerMessage) {
        when (message) {
            is ServerMessage.Ready -> {
                if (hadReady) {
                    // 재연결 = 서버의 새 세션(id가 s0001부터 다시 시작) → 옛 줄을 비운다
                    subtitleState.clear()
                    overlay?.updateLines(emptyList(), null)
                }
                hadReady = true
                sessionReady = true
                reconnectAttempt = 0
                val label = Protocol.providerLabel(message.provider) + " · " + message.model
                if (message.fallbackReason.isNullOrBlank()) {
                    overlay?.updateStatus("● $label", STATUS_GREEN)
                } else {
                    overlay?.updateStatus("● $label", STATUS_AMBER)
                    overlay?.showNotice(message.fallbackReason)
                }
                CaptureStatus.update(CaptureUiState.Streaming(message.provider, message.model))
                updateNotification("자막 수신 중 — $label")
            }

            is ServerMessage.Subtitle -> {
                val changed = subtitleState.onSubtitle(message, SystemClock.elapsedRealtime())
                if (changed) {
                    overlay?.updateLines(subtitleState.visibleLines(), subtitleState.current()?.id)
                }
            }

            is ServerMessage.Notice -> overlay?.showNotice(message.message)

            is ServerMessage.ProviderChanged -> {
                val label = Protocol.providerLabel(message.provider) + " · " + message.model
                overlay?.updateStatus("● $label", if (message.fallbackReason.isNullOrBlank()) STATUS_GREEN else STATUS_AMBER)
                if (!message.fallbackReason.isNullOrBlank()) overlay?.showNotice(message.fallbackReason)
                CaptureStatus.update(CaptureUiState.Streaming(message.provider, message.model))
                updateNotification("자막 수신 중 — $label")
            }

            is ServerMessage.Error -> {
                if (message.code == "unauthorized") {
                    failAndStop("토큰이 올바르지 않습니다 — 설정의 토큰을 확인하세요")
                } else {
                    overlay?.showNotice("서버 오류: ${message.message}")
                }
            }

            is ServerMessage.Stopped -> {}
            is ServerMessage.Pong -> {}
            is ServerMessage.Unknown -> {}
        }
    }

    // -------------------------------------------------------------------- stop
    private fun failAndStop(message: String) {
        CaptureStatus.update(CaptureUiState.Error(message))
        overlay?.updateStatus("오류: $message", STATUS_RED)
        overlay?.showNotice(message)
        updateNotification(message)
        mainHandler.postDelayed({ stopEverything(CaptureUiState.Error(message)) }, 1800)
    }

    private fun stopEverything(finalState: CaptureUiState = CaptureUiState.Idle) {
        if (stopping) return
        stopping = true
        capturing = false
        reconnectJob?.cancel()
        reconnectJob = null
        val sock = socket
        socket = null
        sessionReady = false
        try {
            sock?.sendStop()
            sock?.close()
        } catch (_: Exception) {
        }
        try {
            audioRecord?.stop()
        } catch (_: Exception) {
        }
        val thread = captureThread
        captureThread = null
        try {
            thread?.join(400)
        } catch (_: InterruptedException) {
        }
        try {
            audioRecord?.release()
        } catch (_: Exception) {
        }
        audioRecord = null
        try {
            mediaProjection?.unregisterCallback(projectionCallback)
        } catch (_: Exception) {
        }
        try {
            mediaProjection?.stop()
        } catch (_: Exception) {
        }
        mediaProjection = null
        overlay?.destroy()
        overlay = null
        subtitleState.clear()
        mainHandler.removeCallbacksAndMessages(null)
        scope.cancel()
        CaptureStatus.update(finalState)
        try {
            stopForeground(STOP_FOREGROUND_REMOVE)
        } catch (_: Exception) {
        }
        stopSelf()
    }
}
