package com.dogyeom.livesubtitle.service

import com.dogyeom.livesubtitle.core.Protocol
import com.dogyeom.livesubtitle.core.ServerMessage
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import okio.ByteString
import okio.ByteString.Companion.toByteString
import java.util.concurrent.TimeUnit

/**
 * 서버 `/ws/stream` WebSocket 클라이언트.
 * - Authorization: Bearer <토큰> 헤더로 인증한다.
 * - 텍스트 프레임 = JSON 제어 메시지, 바이너리 프레임 = 16kHz s16le PCM.
 */
class SubtitleSocket(
    private val url: String,
    private val token: String,
    private val listener: Listener,
) {
    interface Listener {
        fun onSocketOpen()
        fun onServerMessage(message: ServerMessage)
        fun onSocketClosed(code: Int, reason: String)
        fun onSocketFailure(t: Throwable)
    }

    private val client = OkHttpClient.Builder()
        .connectTimeout(8, TimeUnit.SECONDS)
        .readTimeout(0, TimeUnit.MILLISECONDS) // WebSocket 은 ping 으로 연결을 유지한다
        .pingInterval(20, TimeUnit.SECONDS)
        .retryOnConnectionFailure(true)
        .build()

    private var webSocket: WebSocket? = null

    @Volatile
    var closedByUser: Boolean = false
        private set

    fun connect() {
        val request = Request.Builder()
            .url(url)
            .header("Authorization", "Bearer $token")
            .build()
        webSocket = client.newWebSocket(request, object : WebSocketListener() {
            override fun onOpen(webSocket: WebSocket, response: Response) {
                listener.onSocketOpen()
            }

            override fun onMessage(webSocket: WebSocket, text: String) {
                listener.onServerMessage(Protocol.parseServerMessage(text))
            }

            override fun onMessage(webSocket: WebSocket, bytes: ByteString) {
                // 서버는 바이너리로 자막을 보내지 않는다 — 무시
            }

            override fun onClosing(webSocket: WebSocket, code: Int, reason: String) {
                webSocket.close(1000, null)
            }

            override fun onClosed(webSocket: WebSocket, code: Int, reason: String) {
                listener.onSocketClosed(code, reason)
            }

            override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                listener.onSocketFailure(t)
            }
        })
    }

    fun sendStart(sessionId: String, provider: String?, model: String?): Boolean =
        webSocket?.send(Protocol.buildStartJson(sessionId, provider, model)) == true

    fun sendStop(): Boolean = webSocket?.send(Protocol.buildStopJson()) == true

    fun sendPing(tMillis: Long): Boolean = webSocket?.send(Protocol.buildPingJson(tMillis)) == true

    fun sendPcm(pcm: ByteArray): Boolean = webSocket?.send(pcm.toByteString()) == true

    fun close() {
        closedByUser = true
        try {
            webSocket?.close(1000, "bye")
        } catch (_: Exception) {
        }
        try {
            client.connectionPool.evictAll()
        } catch (_: Exception) {
        }
    }
}
