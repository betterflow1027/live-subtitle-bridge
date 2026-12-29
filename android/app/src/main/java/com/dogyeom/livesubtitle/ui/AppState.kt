package com.dogyeom.livesubtitle.ui

import android.Manifest
import android.app.Activity
import android.content.Context
import android.content.pm.PackageManager
import android.os.Build
import android.provider.Settings
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import com.dogyeom.livesubtitle.core.HealthInfo
import com.dogyeom.livesubtitle.core.Protocol
import com.dogyeom.livesubtitle.core.SettingsStore
import com.dogyeom.livesubtitle.core.SubtitleSettings
import com.dogyeom.livesubtitle.service.HealthClient

/** 메인 화면 상태 — 설정은 바뀔 때마다 SharedPreferences 에 바로 저장한다. */
class MainUiState(context: Context) {
    private val appContext = context.applicationContext
    private val store = SettingsStore.create(appContext)

    var settings by mutableStateOf(store.load())
        private set

    var health by mutableStateOf<HealthInfo?>(null)
        private set
    var healthLoading by mutableStateOf(false)
        private set
    var healthMessage by mutableStateOf<String?>(null)
        private set
    var healthIsError by mutableStateOf(false)
        private set

    var hasOverlayPermission by mutableStateOf(false)
        private set
    var hasNotificationPermission by mutableStateOf(true)
        private set
    var hasRecordAudioPermission by mutableStateOf(false)
        private set

    fun update(transform: (SubtitleSettings) -> SubtitleSettings): SubtitleSettings {
        val next = SettingsStore.sanitize(transform(settings))
        settings = next
        store.save(next)
        return next
    }

    fun refreshPermissions(activity: Activity) {
        hasOverlayPermission = Settings.canDrawOverlays(activity)
        hasRecordAudioPermission = activity.checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED
        hasNotificationPermission = Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU ||
            activity.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED
    }

    fun runHealthCheck() {
        val current = settings
        if (Protocol.normalizeServerUrl(current.serverUrl) == null) {
            health = null
            healthLoading = false
            healthIsError = true
            healthMessage = "서버 주소를 입력하세요 (예: 100.64.1.2:8765)"
            return
        }
        if (current.token.isBlank()) {
            health = null
            healthLoading = false
            healthIsError = true
            healthMessage = "토큰을 입력하세요"
            return
        }
        healthLoading = true
        healthMessage = null
        HealthClient.check(current.serverUrl, current.token) { result ->
            healthLoading = false
            result.onSuccess { info ->
                health = info
                healthIsError = !info.ok
                healthMessage = if (info.ok) info.summaryLine() else "서버가 비정상 응답을 보냈습니다"
            }.onFailure { error ->
                health = null
                healthIsError = true
                healthMessage = error.message ?: "연결 테스트에 실패했습니다"
            }
        }
    }
}
