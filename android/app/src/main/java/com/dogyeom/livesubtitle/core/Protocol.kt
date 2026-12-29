package com.dogyeom.livesubtitle.core

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.put

/** 서버 → 앱 메시지 (PROTOCOL.md). */
sealed interface ServerMessage {
    data class Subtitle(
        val id: String,
        val status: String, // "partial" | "final"
        val en: String,
        val ko: String,
        val latencyMs: Long,
    ) : ServerMessage

    data class Ready(
        val sessionId: String,
        val provider: String,
        val model: String,
        val sttModel: String,
        val fallbackReason: String?,
    ) : ServerMessage

    data class Stopped(val sessionId: String, val segments: Int, val transcriptPath: String?) : ServerMessage

    data class Notice(val level: String, val message: String, val id: String?) : ServerMessage

    data class ProviderChanged(val provider: String, val model: String, val fallbackReason: String?) : ServerMessage

    data class Error(val code: String, val message: String) : ServerMessage

    data class Pong(val t: Long?) : ServerMessage

    data class Unknown(val type: String) : ServerMessage
}

/** 앱 ↔ 서버 WebSocket 프로토콜 상수와 직렬화/파싱. PROTOCOL.md 와 한 쌍이다. */
object Protocol {
    const val DEFAULT_PORT = 8765
    const val WS_PATH = "/ws/stream"
    const val HEALTH_PATH = "/health"
    const val PROVIDER_OLLAMA = "ollama"
    const val PROVIDER_CLAUDE = "claude"
    const val PROVIDER_GEMINI = "gemini"
    val PROVIDERS = listOf(PROVIDER_OLLAMA, PROVIDER_CLAUDE, PROVIDER_GEMINI)

    fun providerLabel(provider: String): String = when (provider) {
        PROVIDER_OLLAMA -> "Ollama (로컬)"
        PROVIDER_CLAUDE -> "Claude"
        PROVIDER_GEMINI -> "Gemini"
        else -> provider
    }

    fun defaultModelLabel(provider: String): String = when (provider) {
        PROVIDER_OLLAMA -> "exaone3.5:7.8b"
        PROVIDER_CLAUDE -> "claude-haiku-5-5"
        PROVIDER_GEMINI -> "gemini-3.5-flash-lite"
        else -> ""
    }

    /**
     * 사용자가 친 서버 주소를 `ws(s)://host:port/ws/stream` 으로 정리한다.
     *
     * 허용 예: "100.64.1.2", "100.64.1.2:8765", "ws://100.64.1.2:8765/ws/stream",
     *          "http://100.64.1.2:8765/health", "https://my-mac.tailnet.ts.net"
     * 잘못된 입력이면 null.
     */
    fun normalizeServerUrl(raw: String): String? {
        var s = raw.trim().replace(Regex("\\s+"), "")
        if (s.isEmpty()) return null
        when {
            s.startsWith("http://", ignoreCase = true) -> s = "ws://" + s.substring(7)
            s.startsWith("https://", ignoreCase = true) -> s = "wss://" + s.substring(8)
            s.startsWith("ws://", ignoreCase = true) -> {}
            s.startsWith("wss://", ignoreCase = true) -> {}
            else -> s = "ws://$s"
        }
        val scheme = if (s.startsWith("wss://", ignoreCase = true)) "wss" else "ws"
        val afterScheme = s.substring(s.indexOf("://") + 3)
        val withoutSuffix = afterScheme.substringBefore('#').substringBefore('?')
        if (withoutSuffix.isEmpty()) return null
        val slash = withoutSuffix.indexOf('/')
        val authority = if (slash >= 0) withoutSuffix.substring(0, slash) else withoutSuffix
        if (authority.isEmpty()) return null
        val hostPort: String = when {
            authority.startsWith("[") -> {
                val close = authority.indexOf(']')
                if (close < 0) return null
                val host = authority.substring(0, close + 1)
                val rest = authority.substring(close + 1)
                if (rest.startsWith(":")) {
                    val p = rest.substring(1).toIntOrNull() ?: return null
                    "$host:$p"
                } else {
                    "$host:$DEFAULT_PORT"
                }
            }
            authority.contains(':') -> {
                val parts = authority.split(":", limit = 2)
                val host = parts[0]
                if (host.isEmpty()) return null
                val portStr = parts[1]
                if (portStr.isEmpty()) {
                    "$host:$DEFAULT_PORT"
                } else {
                    val port = portStr.toIntOrNull() ?: return null
                    if (port !in 1..65535) return null
                    "$host:$port"
                }
            }
            else -> "$authority:$DEFAULT_PORT"
        }
        return "$scheme://$hostPort$WS_PATH"
    }

    /** WebSocket 주소에서 /health 주소를 만든다. */
    fun healthUrlFrom(serverUrl: String): String? {
        val norm = normalizeServerUrl(serverUrl) ?: return null
        val http = when {
            norm.startsWith("wss://") -> "https://" + norm.substring(6)
            else -> "http://" + norm.substring(5)
        }
        return http.removeSuffix(WS_PATH) + HEALTH_PATH
    }

    fun buildStartJson(sessionId: String, provider: String?, model: String?): String =
        buildJsonObject {
            put("type", "start")
            put("session_id", sessionId)
            if (!provider.isNullOrBlank()) put("provider", provider)
            if (!model.isNullOrBlank()) put("model", model.trim())
            put("source_lang", "en")
            put("target_lang", "ko")
        }.toString()

    fun buildStopJson(): String = buildJsonObject { put("type", "stop") }.toString()

    fun buildPingJson(tMillis: Long): String =
        buildJsonObject {
            put("type", "ping")
            put("t", tMillis)
        }.toString()

    private val json = Json { ignoreUnknownKeys = true; isLenient = true }

    fun parseServerMessage(text: String): ServerMessage {
        val obj: JsonObject = try {
            json.parseToJsonElement(text).jsonObject
        } catch (_: Exception) {
            return ServerMessage.Unknown("invalid")
        }

        fun strOrNull(key: String): String? {
            val el = obj[key] ?: return null
            if (el is JsonNull) return null
            val prim = el as? JsonPrimitive ?: return null
            if (prim is JsonNull) return null
            return prim.content
        }

        fun str(key: String): String = strOrNull(key) ?: ""

        fun long(key: String): Long = strOrNull(key)?.toLongOrNull() ?: 0L
        fun int(key: String): Int = strOrNull(key)?.toIntOrNull() ?: 0

        return when (val type = str("type")) {
            "subtitle" -> ServerMessage.Subtitle(
                id = str("id"),
                status = str("status").ifEmpty { "partial" },
                en = str("en"),
                ko = str("ko"),
                latencyMs = long("latency_ms"),
            )
            "ready" -> ServerMessage.Ready(
                sessionId = str("session_id"),
                provider = str("provider"),
                model = str("model"),
                sttModel = str("stt_model"),
                fallbackReason = strOrNull("fallback_reason"),
            )
            "stopped" -> ServerMessage.Stopped(
                sessionId = str("session_id"),
                segments = int("segments"),
                transcriptPath = strOrNull("transcript_path"),
            )
            "notice" -> ServerMessage.Notice(str("level").ifEmpty { "info" }, str("message"), strOrNull("id"))
            "provider" -> ServerMessage.ProviderChanged(str("provider"), str("model"), strOrNull("fallback_reason"))
            "error" -> ServerMessage.Error(str("code"), str("message"))
            "pong" -> ServerMessage.Pong(strOrNull("t")?.toLongOrNull())
            else -> ServerMessage.Unknown(type)
        }
    }
}
