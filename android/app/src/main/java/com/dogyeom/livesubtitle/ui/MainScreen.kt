@file:OptIn(androidx.compose.material3.ExperimentalMaterial3Api::class)

package com.dogyeom.livesubtitle.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Slider
import androidx.compose.material3.SliderDefaults
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.dogyeom.livesubtitle.core.HealthInfo
import com.dogyeom.livesubtitle.core.Protocol
import com.dogyeom.livesubtitle.core.SettingsStore
import com.dogyeom.livesubtitle.core.TextMode
import com.dogyeom.livesubtitle.service.CaptureUiState
import kotlin.math.roundToInt

@Composable
fun MainScreen(
    state: MainUiState,
    captureState: CaptureUiState,
    onStart: () -> Unit,
    onStop: () -> Unit,
    onRequestOverlayPermission: () -> Unit,
    onRequestPermissions: () -> Unit,
    showNotificationPermission: Boolean,
) {
    val c = AppColors.current
    val settings = state.settings
    val health = state.health

    Column(
        modifier = Modifier
            .fillMaxSize()
            .background(c.ground)
            .windowInsetsPadding(WindowInsets.safeDrawing)
            .verticalScroll(rememberScrollState())
            .padding(horizontal = 16.dp),
    ) {
        Spacer(Modifier.height(10.dp))

        // ── 머리글
        Row(verticalAlignment = Alignment.Bottom) {
            Column(Modifier.weight(1f)) {
                Text("이중 자막", color = c.text, fontSize = 24.sp, fontWeight = FontWeight.ExtraBold)
                Text(
                    "영상 소리 → 영어 원문 · 한국어 번역 (실시간)",
                    color = c.quiet,
                    fontSize = 12.5.sp,
                )
            }
            Text("v1.0.0", color = c.faint, fontSize = 11.5.sp, modifier = Modifier.padding(bottom = 3.dp))
        }

        // ── 상태 · 권한 · 시작/중지
        AppCard {
            Row(verticalAlignment = Alignment.CenterVertically) {
                val (dotColor, statusText) = statusDisplay(captureState)
                StatusDot(dotColor, sizeDp = 9)
                HSpace(8)
                Column(Modifier.weight(1f)) {
                    Text(statusText, color = c.text, fontSize = 14.sp, fontWeight = FontWeight.SemiBold)
                    if (captureState is CaptureUiState.Reconnecting && captureState.reason.isNotBlank()) {
                        Text(captureState.reason, color = c.quiet, fontSize = 11.sp, maxLines = 1)
                    }
                    if (captureState is CaptureUiState.Error) {
                        HelperText("설정을 확인한 뒤 다시 시작하세요.", color = c.quiet)
                    }
                }
            }

            Spacer(Modifier.height(10.dp))
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                PermissionChip(
                    label = "다른 앱 위에 표시",
                    granted = state.hasOverlayPermission,
                    onClick = onRequestOverlayPermission,
                )
                PermissionChip(
                    label = "소리 캡처 권한",
                    granted = state.hasRecordAudioPermission,
                    onClick = onRequestPermissions,
                )
                if (showNotificationPermission) {
                    PermissionChip(
                        label = "알림",
                        granted = state.hasNotificationPermission,
                        onClick = onRequestPermissions,
                    )
                }
            }

            Spacer(Modifier.height(12.dp))
            if (captureState.isRunning) {
                PrimaryButton(text = "자막 중지", onClick = onStop, danger = true)
            } else {
                PrimaryButton(text = "자막 시작", onClick = onStart)
            }
            Spacer(Modifier.height(8.dp))
            HelperText(
                "시작을 누르면 화면 캡처 동의 창이 뜹니다(소리만 캡처). 자막 창은 다른 앱 위에 뜨며, " +
                    "드래그로 옮기고 탭하면 A−/A+/투명도/표시 방식/정지 조절 바가 열립니다."
            )
        }

        // ── 서버 연결
        AppCard {
            SectionLabel("서버 연결 (맥 미니 · Tailscale)")
            Spacer(Modifier.height(8.dp))
            Text("서버 주소", color = c.quiet, fontSize = 12.sp)
            Spacer(Modifier.height(4.dp))
            AppTextField(
                value = settings.serverUrl,
                onValueChange = { value -> state.update { it.copy(serverUrl = value) } },
                placeholder = "100.x.x.x:8765 또는 ws://100.x.x.x:8765/ws/stream",
                mono = true,
                keyboardType = KeyboardType.Uri,
                fontSize = 13.5f,
            )
            Spacer(Modifier.height(10.dp))
            Text("토큰", color = c.quiet, fontSize = 12.sp)
            Spacer(Modifier.height(4.dp))
            AppTextField(
                value = settings.token,
                onValueChange = { value -> state.update { it.copy(token = value) } },
                placeholder = "install.sh 마지막에 출력된 토큰",
                password = true,
                mono = true,
                fontSize = 13.5f,
            )
            Spacer(Modifier.height(10.dp))
            Row(verticalAlignment = Alignment.CenterVertically) {
                SoftButton(
                    text = if (state.healthLoading) "확인 중…" else "연결 테스트",
                    onClick = { state.runHealthCheck() },
                    enabled = !state.healthLoading,
                )
                Spacer(Modifier.width(10.dp))
                val msg = state.healthMessage
                if (msg != null) {
                    Text(
                        text = msg,
                        color = if (state.healthIsError) c.red else c.green,
                        fontSize = 12.sp,
                        lineHeight = 17.sp,
                        modifier = Modifier.weight(1f),
                    )
                } else {
                    HelperText("서버 상태와 사용 가능한 번역기를 확인합니다.", modifier = Modifier.weight(1f))
                }
            }

            if (health != null && !state.healthLoading) {
                Spacer(Modifier.height(10.dp))
                Box(
                    modifier = Modifier
                        .fillMaxWidth()
                        .clip(RoundedCornerShape(12.dp))
                        .background(c.fill)
                        .padding(12.dp),
                ) {
                    Column {
                        ProviderRows(health)
                        Spacer(Modifier.height(6.dp))
                        HelperText(
                            "STT ${health.sttModel} (${health.sttBackend}) · VAD ${health.vad}",
                            color = c.quiet,
                        )
                    }
                }
            }
        }

        // ── 번역 프로바이더
        AppCard {
            SectionLabel("번역 프로바이더")
            Spacer(Modifier.height(8.dp))
            SegmentedControl(
                options = listOf(
                    Protocol.PROVIDER_OLLAMA to "Ollama",
                    Protocol.PROVIDER_CLAUDE to "Claude",
                    Protocol.PROVIDER_GEMINI to "Gemini",
                ),
                selected = settings.provider,
                onSelect = { value -> state.update { it.copy(provider = value) } },
            )
            Spacer(Modifier.height(8.dp))
            val providerInfo = health?.provider(settings.provider)
            val desc = when (settings.provider) {
                Protocol.PROVIDER_OLLAMA -> "기본값 · 맥 미니 안에서 무료로 번역합니다 (인터넷·과금 없음)."
                Protocol.PROVIDER_CLAUDE -> "Claude Code 구독 로그인 또는 ANTHROPIC_API_KEY 가 있으면 켜집니다."
                Protocol.PROVIDER_GEMINI -> "Gemini CLI Google 로그인 또는 GEMINI_API_KEY 가 있으면 켜집니다."
                else -> ""
            }
            Row(verticalAlignment = Alignment.CenterVertically) {
                if (providerInfo != null) {
                    StatusDot(if (providerInfo.available) c.green else c.red, sizeDp = 7)
                    HSpace(6)
                }
                HelperText(desc, modifier = Modifier.weight(1f))
            }
            if (providerInfo != null && providerInfo.reason != null) {
                Spacer(Modifier.height(4.dp))
                HelperText("· ${providerInfo.reason}", color = if (providerInfo.available) c.amber else c.red)
            }
            Spacer(Modifier.height(10.dp))
            Text("모델 (비우면 서버 기본값)", color = c.quiet, fontSize = 12.sp)
            Spacer(Modifier.height(4.dp))
            AppTextField(
                value = settings.model,
                onValueChange = { value -> state.update { it.copy(model = value) } },
                placeholder = Protocol.defaultModelLabel(settings.provider),
                mono = true,
                fontSize = 13.5f,
            )
            Spacer(Modifier.height(6.dp))
            HelperText("새 세션을 시작할 때 적용됩니다. 비어 있으면 서버 설정(config.json)의 모델을 씁니다.")
        }

        // ── 자막 모양
        AppCard {
            SectionLabel("자막 모양")
            Spacer(Modifier.height(8.dp))
            Text("표시 방식", color = c.quiet, fontSize = 12.sp)
            Spacer(Modifier.height(4.dp))
            SegmentedControl(
                options = listOf(
                    TextMode.BOTH.name to "둘 다",
                    TextMode.ORIGINAL.name to "원문",
                    TextMode.TRANSLATION.name to "번역",
                ),
                selected = settings.mode.name,
                onSelect = { value -> state.update { it.copy(mode = TextMode.fromName(value)) } },
            )
            Spacer(Modifier.height(12.dp))

            Row(verticalAlignment = Alignment.CenterVertically) {
                Text("글자 크기", color = c.quiet, fontSize = 12.sp, modifier = Modifier.weight(1f))
                Text("${settings.fontSizeSp.roundToInt()}sp", color = c.text, fontSize = 12.5.sp, fontWeight = FontWeight.SemiBold)
            }
            Slider(
                value = settings.fontSizeSp,
                onValueChange = { value -> state.update { it.copy(fontSizeSp = SettingsStore.clampFontSize(value)) } },
                valueRange = 14f..48f,
                steps = 16,
                colors = SliderDefaults.colors(thumbColor = c.key, activeTrackColor = c.key, inactiveTrackColor = c.fill),
            )

            Row(verticalAlignment = Alignment.CenterVertically) {
                Text("배경 투명도", color = c.quiet, fontSize = 12.sp, modifier = Modifier.weight(1f))
                Text("${(settings.opacity * 100).roundToInt()}%", color = c.text, fontSize = 12.5.sp, fontWeight = FontWeight.SemiBold)
            }
            Slider(
                value = settings.opacity,
                onValueChange = { value -> state.update { it.copy(opacity = SettingsStore.clampOpacity(value)) } },
                valueRange = 0.3f..1f,
                colors = SliderDefaults.colors(thumbColor = c.key, activeTrackColor = c.key, inactiveTrackColor = c.fill),
            )
        }

        // ── 안내
        AppCard {
            SectionLabel("알아 둘 것")
            Spacer(Modifier.height(6.dp))
            NoteLine("넷플릭스·디즈니+ 등 DRM 보호 앱은 OS가 소리를 막아 자막이 나오지 않습니다. 유튜브·Udemy·브라우저·로컬 영상·화상 강연은 됩니다.")
            NoteLine("재생 소리만 캡처합니다. Android 정책상 '오디오 녹음'(RECORD_AUDIO) 권한을 함께 허용해야 하며, 마이크 입력은 사용하지 않습니다. 접근성 서비스도 쓰지 않습니다.")
            NoteLine("폰과 맥 미니가 같은 Tailscale 네트워크에 있어야 하고, 맥 미니에서 서버(install.sh)가 떠 있어야 합니다.")
            NoteLine("세션을 끝내면 서버의 ~/.live-subtitle-bridge/transcripts/ 에 영/한 스크립트가 Markdown 으로 저장됩니다.")
            NoteLine("접은 화면과 펼친 화면(폴드 펼침)에 맞춰 자막 폭과 위치가 자동으로 조정됩니다.")
        }

        Spacer(Modifier.height(28.dp))
    }
}

@Composable
private fun statusDisplay(captureState: CaptureUiState): Pair<Color, String> {
    val c = AppColors.current
    return when (captureState) {
        is CaptureUiState.Idle -> c.faint to "중지됨"
        is CaptureUiState.Connecting -> c.amber to "서버 연결 중…"
        is CaptureUiState.Streaming -> {
            val label = Protocol.providerLabel(captureState.provider) + " · " + captureState.model
            c.green to "자막 수신 중 — $label"
        }
        is CaptureUiState.Reconnecting -> c.amber to "재연결 중… (시도 ${captureState.attempt})"
        is CaptureUiState.Error -> c.red to "오류: ${captureState.message}"
    }
}

@Composable
private fun PermissionChip(label: String, granted: Boolean, onClick: () -> Unit) {
    val c = AppColors.current
    Row(
        modifier = Modifier
            .clip(RoundedCornerShape(999.dp))
            .background(if (granted) c.greenSoft else c.amberSoft)
            .clickable(enabled = !granted, onClick = onClick)
            .padding(horizontal = 10.dp, vertical = 6.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        StatusDot(if (granted) c.green else c.amber, sizeDp = 6)
        HSpace(5)
        Text(
            text = "$label ${if (granted) "허용됨" else "필요 · 탭"}",
            color = if (granted) c.green else c.amber,
            fontSize = 11.5.sp,
            fontWeight = FontWeight.SemiBold,
            maxLines = 1,
        )
    }
}

@Composable
private fun ProviderRows(health: HealthInfo) {
    val c = AppColors.current
    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        for (name in Protocol.PROVIDERS) {
            val info = health.provider(name) ?: continue
            Row(verticalAlignment = Alignment.Top) {
                StatusDot(if (info.available) c.green else c.red, sizeDp = 7, modifier = Modifier.padding(top = 4.dp))
                HSpace(7)
                Column(Modifier.weight(1f)) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(
                            Protocol.providerLabel(name),
                            color = c.text,
                            fontSize = 12.5.sp,
                            fontWeight = FontWeight.SemiBold,
                        )
                        HSpace(6)
                        Text(
                            if (info.available) "${info.model} · ${info.mode}" else "사용 불가",
                            color = if (info.available) c.quiet else c.red,
                            fontSize = 11.5.sp,
                            fontFamily = FontFamily.Monospace,
                            maxLines = 1,
                        )
                    }
                    if (info.reason != null) {
                        HelperText(info.reason, color = if (info.available) c.amber else c.red)
                    }
                }
            }
        }
    }
}

@Composable
private fun NoteLine(text: String) {
    val c = AppColors.current
    Row(modifier = Modifier.padding(bottom = 5.dp)) {
        Text("· ", color = c.faint, fontSize = 12.sp, lineHeight = 18.sp)
        Text(text, color = c.quiet, fontSize = 12.sp, lineHeight = 18.sp)
    }
}
