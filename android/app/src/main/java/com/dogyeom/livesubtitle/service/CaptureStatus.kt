package com.dogyeom.livesubtitle.service

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow

/** 화면(Compose)이 구독하는 캡처 서비스 상태. */
sealed interface CaptureUiState {
    data object Idle : CaptureUiState
    data class Connecting(val provider: String = "") : CaptureUiState
    data class Streaming(val provider: String = "", val model: String = "") : CaptureUiState
    data class Reconnecting(val attempt: Int, val reason: String = "") : CaptureUiState
    data class Error(val message: String) : CaptureUiState

    val isRunning: Boolean
        get() = this is Connecting || this is Streaming || this is Reconnecting
}

object CaptureStatus {
    private val _state = MutableStateFlow<CaptureUiState>(CaptureUiState.Idle)
    val state: StateFlow<CaptureUiState> = _state

    fun update(next: CaptureUiState) {
        _state.value = next
    }
}
