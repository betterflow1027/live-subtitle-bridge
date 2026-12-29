package com.dogyeom.livesubtitle

import com.dogyeom.livesubtitle.core.HealthParser
import com.dogyeom.livesubtitle.core.Protocol
import com.dogyeom.livesubtitle.core.ServerMessage
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class ProtocolTest {

    @Test
    fun normalizesBareHostWithDefaultPort() {
        assertEquals("ws://100.64.1.2:8765/ws/stream", Protocol.normalizeServerUrl("100.64.1.2"))
    }

    @Test
    fun normalizesHostAndPort() {
        assertEquals("ws://100.64.1.2:8765/ws/stream", Protocol.normalizeServerUrl("100.64.1.2:8765"))
        assertEquals("ws://100.64.1.2:9000/ws/stream", Protocol.normalizeServerUrl(" 100.64.1.2:9000 "))
    }

    @Test
    fun keepsWsSchemeAndPath() {
        assertEquals("ws://100.64.1.2:8765/ws/stream", Protocol.normalizeServerUrl("ws://100.64.1.2:8765/ws/stream"))
        assertEquals("wss://my-mac.tailnet.ts.net:8765/ws/stream", Protocol.normalizeServerUrl("wss://my-mac.tailnet.ts.net"))
    }

    @Test
    fun convertsHttpUrlToWebSocketStreamUrl() {
        assertEquals("ws://100.64.1.2:8765/ws/stream", Protocol.normalizeServerUrl("http://100.64.1.2:8765/health"))
        assertEquals("wss://mac.example.com:8765/ws/stream", Protocol.normalizeServerUrl("https://mac.example.com"))
    }

    @Test
    fun stripsQueryAndFragment() {
        assertEquals("ws://100.64.1.2:8765/ws/stream", Protocol.normalizeServerUrl("ws://100.64.1.2:8765/ws/stream?token=abc#x"))
    }

    @Test
    fun rejectsEmptyAndMalformedInput() {
        assertNull(Protocol.normalizeServerUrl(""))
        assertNull(Protocol.normalizeServerUrl("   "))
        assertNull(Protocol.normalizeServerUrl("ws://"))
        assertNull(Protocol.normalizeServerUrl("100.64.1.2:notaport"))
        assertNull(Protocol.normalizeServerUrl("100.64.1.2:99999"))
    }

    @Test
    fun handlesIpv6Host() {
        assertEquals("ws://[fd7a:115c:a1e0::1]:8765/ws/stream", Protocol.normalizeServerUrl("[fd7a:115c:a1e0::1]"))
    }

    @Test
    fun buildsHealthUrlFromServerUrl() {
        assertEquals("http://100.64.1.2:8765/health", Protocol.healthUrlFrom("100.64.1.2:8765"))
        assertEquals("https://mac.example.com:8765/health", Protocol.healthUrlFrom("wss://mac.example.com:8765/ws/stream"))
        assertNull(Protocol.healthUrlFrom(""))
    }

    @Test
    fun buildsStartJsonWithoutBlankOptionalFields() {
        val withModel = Protocol.buildStartJson("sess-1", "claude", "claude-haiku-5-5")
        assertTrue(withModel.contains("\"type\":\"start\""))
        assertTrue(withModel.contains("\"session_id\":\"sess-1\""))
        assertTrue(withModel.contains("\"provider\":\"claude\""))
        assertTrue(withModel.contains("\"model\":\"claude-haiku-5-5\""))

        val withoutModel = Protocol.buildStartJson("sess-2", "ollama", null)
        assertFalse(withoutModel.contains("\"model\""))
        assertTrue(withoutModel.contains("\"provider\":\"ollama\""))
    }

    @Test
    fun parsesSubtitleMessageWithAllSchemaFields() {
        val msg = Protocol.parseServerMessage(
            """{"type":"subtitle","id":"s0001","status":"partial","en":"Hello world","ko":"안녕하세요","latency_ms":412,"stt_ms":380}"""
        )
        assertTrue(msg is ServerMessage.Subtitle)
        msg as ServerMessage.Subtitle
        assertEquals("s0001", msg.id)
        assertEquals("partial", msg.status)
        assertEquals("Hello world", msg.en)
        assertEquals("안녕하세요", msg.ko)
        assertEquals(412L, msg.latencyMs)
    }

    @Test
    fun parsesSubtitleWithMissingKoAsEmptyString() {
        val msg = Protocol.parseServerMessage("""{"type":"subtitle","id":"s0002","status":"final","en":"Hi","ko":null,"latency_ms":3}""")
        msg as ServerMessage.Subtitle
        assertEquals("", msg.ko)
        assertEquals("final", msg.status)
    }

    @Test
    fun parsesReadyMessageWithFallbackReason() {
        val msg = Protocol.parseServerMessage(
            """{"type":"ready","session_id":"fold-1","provider":"ollama","model":"exaone3.5:7.8b","stt_model":"whisper-large-v3-turbo","fallback_reason":"claude 사용 불가"}"""
        )
        msg as ServerMessage.Ready
        assertEquals("ollama", msg.provider)
        assertEquals("exaone3.5:7.8b", msg.model)
        assertEquals("claude 사용 불가", msg.fallbackReason)
    }

    @Test
    fun parsesStoppedNoticeErrorAndUnknown() {
        val stopped = Protocol.parseServerMessage("""{"type":"stopped","session_id":"s","segments":3,"transcript_path":"/tmp/a.md"}""")
        stopped as ServerMessage.Stopped
        assertEquals(3, stopped.segments)
        assertEquals("/tmp/a.md", stopped.transcriptPath)

        val notice = Protocol.parseServerMessage("""{"type":"notice","level":"warn","message":"번역 실패","id":"s0001"}""")
        assertTrue(notice is ServerMessage.Notice)
        assertEquals("warn", (notice as ServerMessage.Notice).level)

        val error = Protocol.parseServerMessage("""{"type":"error","code":"unauthorized","message":"토큰 오류"}""")
        error as ServerMessage.Error
        assertEquals("unauthorized", error.code)

        val pong = Protocol.parseServerMessage("""{"type":"pong","t":7}""")
        assertEquals(7L, (pong as ServerMessage.Pong).t)

        val unknown = Protocol.parseServerMessage("""{"type":"something-new"}""")
        assertTrue(unknown is ServerMessage.Unknown)

        val invalid = Protocol.parseServerMessage("not json at all")
        assertTrue(invalid is ServerMessage.Unknown)
    }

    @Test
    fun parsesHealthJsonWithProviders() {
        val json = """
            {"status":"ok","version":"1.0.0","time":"2026-12-29T20:00:00+09:00",
             "stt":{"backend":"mlx-whisper","model":"mlx-community/whisper-large-v3-turbo","language":"en"},
             "vad":"silero","default_provider":"ollama",
             "providers":{
               "ollama":{"available":true,"model":"exaone3.5:7.8b","mode":"local","reason":null},
               "claude":{"available":false,"model":"claude-haiku-5-5","mode":"none","reason":"키 없음"},
               "gemini":{"available":true,"model":"gemini-3.5-flash-lite","mode":"cli","reason":null}
             }}
        """.trimIndent()
        val info = HealthParser.parse(json)
        assertNotNull(info)
        info!!
        assertTrue(info.ok)
        assertEquals("mlx-whisper", info.sttBackend)
        assertEquals("silero", info.vad)
        assertTrue(info.provider("ollama")!!.available)
        assertFalse(info.provider("claude")!!.available)
        assertEquals("키 없음", info.provider("claude")!!.reason)
        assertEquals("cli", info.provider("gemini")!!.mode)
        assertTrue(info.summaryLine().contains("Ollama"))
        assertNull(HealthParser.parse("not json"))
    }
}
