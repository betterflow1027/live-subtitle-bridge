package com.dogyeom.livesubtitle

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.media.projection.MediaProjectionManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.core.content.ContextCompat
import com.dogyeom.livesubtitle.core.Protocol
import com.dogyeom.livesubtitle.service.CaptureService
import com.dogyeom.livesubtitle.service.CaptureStatus
import com.dogyeom.livesubtitle.ui.LiveSubtitleTheme
import com.dogyeom.livesubtitle.ui.MainScreen
import com.dogyeom.livesubtitle.ui.MainUiState

class MainActivity : ComponentActivity() {

    private lateinit var state: MainUiState

    private val projectionLauncher = registerForActivityResult(ActivityResultContracts.StartActivityForResult()) { result ->
        val data = result.data
        if (result.resultCode == RESULT_OK && data != null) {
            ContextCompat.startForegroundService(this, CaptureService.startIntent(this, result.resultCode, data))
        } else {
            toast("화면 캡처 동의가 취소되었습니다")
        }
    }

    /** RECORD_AUDIO(AudioPlaybackCapture 에 필요) + POST_NOTIFICATIONS 를 한 번에 요청한다. */
    private val permissionsLauncher = registerForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) { result ->
        state.refreshPermissions(this)
        val audioGranted = result[Manifest.permission.RECORD_AUDIO]
            ?: (ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED)
        if (audioGranted) {
            launchProjectionConsent()
        } else {
            toast("'오디오 녹음' 권한을 허용해야 재생 소리를 캡처할 수 있습니다")
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        state = MainUiState(this)
        setContent {
            LiveSubtitleTheme {
                val captureState by CaptureStatus.state.collectAsState()
                MainScreen(
                    state = state,
                    captureState = captureState,
                    onStart = ::startSubtitle,
                    onStop = ::stopSubtitle,
                    onRequestOverlayPermission = ::openOverlaySettings,
                    onRequestPermissions = ::requestCapturePermissions,
                    showNotificationPermission = Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU,
                )
            }
        }
    }

    override fun onResume() {
        super.onResume()
        state.refreshPermissions(this)
    }

    private fun startSubtitle() {
        val settings = state.settings
        if (Protocol.normalizeServerUrl(settings.serverUrl) == null) {
            toast("서버 주소를 입력하세요 (예: 100.64.1.2:8765)")
            return
        }
        if (settings.token.isBlank()) {
            toast("토큰을 입력하세요")
            return
        }
        if (!Settings.canDrawOverlays(this)) {
            openOverlaySettings()
            toast("'다른 앱 위에 표시'를 허용한 뒤 다시 눌러 주세요")
            return
        }
        val missing = ArrayList<String>()
        if (ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            missing.add(Manifest.permission.RECORD_AUDIO)
        }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU &&
            ContextCompat.checkSelfPermission(this, Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
        ) {
            missing.add(Manifest.permission.POST_NOTIFICATIONS)
        }
        if (missing.isNotEmpty()) {
            permissionsLauncher.launch(missing.toTypedArray())
            return
        }
        launchProjectionConsent()
    }

    private fun requestCapturePermissions() {
        val missing = ArrayList<String>()
        if (ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            missing.add(Manifest.permission.RECORD_AUDIO)
        }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU &&
            ContextCompat.checkSelfPermission(this, Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
        ) {
            missing.add(Manifest.permission.POST_NOTIFICATIONS)
        }
        if (missing.isEmpty()) {
            state.refreshPermissions(this)
            toast("필요한 권한이 이미 허용되어 있습니다")
            return
        }
        permissionsLauncher.launch(missing.toTypedArray())
    }

    private fun launchProjectionConsent() {
        val manager = getSystemService(MediaProjectionManager::class.java)
        try {
            projectionLauncher.launch(manager.createScreenCaptureIntent())
        } catch (e: Exception) {
            toast("화면 캡처 동의 창을 열 수 없습니다: ${e.message}")
        }
    }

    private fun stopSubtitle() {
        if (CaptureStatus.state.value.isRunning) {
            startService(CaptureService.stopIntent(this))
        }
    }

    private fun openOverlaySettings() {
        try {
            val intent = Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION, Uri.parse("package:$packageName"))
            startActivity(intent)
        } catch (e: Exception) {
            toast("설정 화면을 열 수 없습니다: ${e.message}")
        }
    }

    private fun toast(message: String) {
        Toast.makeText(this, message, Toast.LENGTH_SHORT).show()
    }
}
