package com.dogyeom.livesubtitle

import com.dogyeom.livesubtitle.core.KeyValueStore
import com.dogyeom.livesubtitle.core.OverlayGeometry
import com.dogyeom.livesubtitle.core.PcmDownsampler
import com.dogyeom.livesubtitle.core.ServerMessage
import com.dogyeom.livesubtitle.core.SettingsStore
import com.dogyeom.livesubtitle.core.SubtitleSettings
import com.dogyeom.livesubtitle.core.SubtitleState
import com.dogyeom.livesubtitle.core.TextMode
import com.dogyeom.livesubtitle.core.VadGate
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlin.math.PI
import kotlin.math.sin

class CoreLogicTest {

    // ---------------------------------------------------------------- SubtitleState
    private fun sub(id: String, status: String, en: String, ko: String = "") =
        ServerMessage.Subtitle(id = id, status = status, en = en, ko = ko, latencyMs = 10)

    @Test
    fun partialIsReplacedInPlaceBySameId() {
        val state = SubtitleState(3)
        assertTrue(state.onSubtitle(sub("s0001", "partial", "Hello"), 1))
        assertTrue(state.onSubtitle(sub("s0001", "partial", "Hello world"), 2))
        assertTrue(state.onSubtitle(sub("s0001", "partial", "Hello world", "안녕 세계"), 3))
        assertEquals(1, state.size())
        val line = state.line("s0001")!!
        assertEquals("Hello world", line.en)
        assertEquals("안녕 세계", line.ko)
        assertEquals("partial", line.status)
        // 같은 메시지가 다시 오면 변경 없음
        assertFalse(state.onSubtitle(sub("s0001", "partial", "Hello world", "안녕 세계"), 4))
    }

    @Test
    fun finalKeepsExistingKoreanWhenEnglishMatches() {
        val state = SubtitleState(3)
        state.onSubtitle(sub("s0001", "partial", "Hello world", "안녕 세계"), 1)
        state.onSubtitle(sub("s0001", "final", "Hello world"), 2)
        val line = state.line("s0001")!!
        assertEquals("final", line.status)
        assertEquals("안녕 세계", line.ko)
    }

    @Test
    fun finalWithCorrectedEnglishDropsStaleKoreanUntilNewTranslation() {
        val state = SubtitleState(3)
        state.onSubtitle(sub("s0001", "partial", "Hello word", "안녕 단어"), 1)
        state.onSubtitle(sub("s0001", "final", "Hello world"), 2)
        val line = state.line("s0001")!!
        assertEquals("Hello world", line.en)
        assertEquals("", line.ko)
        // 뒤따라온 최종 번역
        assertTrue(state.onSubtitle(sub("s0001", "final", "Hello world", "안녕 세상"), 3))
        assertEquals("안녕 세상", state.line("s0001")!!.ko)
    }

    @Test
    fun lateTranslationForOlderSegmentStaysInItsPlace() {
        val state = SubtitleState(3)
        state.onSubtitle(sub("s0001", "final", "First sentence"), 1)
        state.onSubtitle(sub("s0002", "partial", "Second"), 2)
        state.onSubtitle(sub("s0001", "final", "First sentence", "첫 문장"), 3)
        val visible = state.visibleLines()
        assertEquals(listOf("s0001", "s0002"), visible.map { it.id })
        assertEquals("첫 문장", visible[0].ko)
        assertEquals("s0002", state.current()?.id)
    }

    @Test
    fun visibleLinesLimitedAndOldestTrimmed() {
        val state = SubtitleState(3)
        for (i in 1..7) {
            state.onSubtitle(sub("s%04d".format(i), "final", "line $i", "줄 $i"), i.toLong())
        }
        val visible = state.visibleLines()
        assertEquals(3, visible.size)
        assertEquals(listOf("s0005", "s0006", "s0007"), visible.map { it.id })
        assertEquals("s0007", state.current()?.id)
        assertTrue(state.size() <= 4)
    }

    @Test
    fun clearResetsState() {
        val state = SubtitleState(3)
        state.onSubtitle(sub("s0001", "final", "x", "엑스"), 1)
        state.clear()
        assertEquals(0, state.size())
        assertEquals(null, state.current())
        assertTrue(state.visibleLines().isEmpty())
    }

    @Test
    fun textModeCyclesAndFlags() {
        assertEquals(TextMode.BOTH, TextMode.BOTH.next().let { it.next().let { _ -> TextMode.BOTH } })
        assertEquals(TextMode.ORIGINAL, TextMode.BOTH.next())
        assertEquals(TextMode.TRANSLATION, TextMode.ORIGINAL.next())
        assertEquals(TextMode.BOTH, TextMode.TRANSLATION.next())
        assertTrue(TextMode.BOTH.showsEnglish() && TextMode.BOTH.showsKorean())
        assertTrue(TextMode.ORIGINAL.showsEnglish() && !TextMode.ORIGINAL.showsKorean())
        assertFalse(TextMode.TRANSLATION.showsEnglish())
        assertEquals(TextMode.TRANSLATION, TextMode.fromName("translation"))
        assertEquals(TextMode.BOTH, TextMode.fromName("nope"))
    }

    // -------------------------------------------------------------------- VadGate
    private fun toneFrame(samples: Int = 320, amp: Int = 8000): ShortArray {
        return ShortArray(samples) { i -> (amp * sin(2 * PI * 440.0 * i / 16000.0)).toInt().toShort() }
    }

    private fun silentFrame(samples: Int = 320): ShortArray = ShortArray(samples)

    @Test
    fun vadGateSkipsSilenceAndKeepsPreRoll() {
        val gate = VadGate(thresholdRms = 500.0, preRollFrames = 5, hangoverFrames = 3)
        assertTrue(gate.feed(silentFrame()).isEmpty())
        assertTrue(gate.feed(silentFrame()).isEmpty())
        // 말소리 시작 → pre-roll 2개 + 현재 1개 = 3프레임
        val started = gate.feed(toneFrame())
        assertEquals(3, started.size)
        assertTrue(gate.isActive)
        assertEquals(1, gate.feed(toneFrame()).size)
        // 무음이 이어지면 hangover 3프레임까지 보내고 멈춘다
        assertEquals(1, gate.feed(silentFrame()).size)
        assertEquals(1, gate.feed(silentFrame()).size)
        assertEquals(1, gate.feed(silentFrame()).size)
        assertFalse(gate.isActive)
        assertTrue(gate.feed(silentFrame()).isEmpty())
    }

    @Test
    fun vadGatePrefersLatestPreRollFrames() {
        val gate = VadGate(thresholdRms = 500.0, preRollFrames = 2, hangoverFrames = 1)
        gate.feed(silentFrame())
        gate.feed(silentFrame())
        gate.feed(silentFrame())
        val out = gate.feed(toneFrame())
        assertEquals(3, out.size) // pre 2 + 현재 1
        assertArrayEquals(silentFrame(), out[0])
        assertArrayEquals(silentFrame(), out[1])
        assertArrayEquals(toneFrame(), out[2])
    }

    @Test
    fun vadGateResetStopsSending() {
        val gate = VadGate(thresholdRms = 500.0, preRollFrames = 2, hangoverFrames = 5)
        gate.feed(toneFrame())
        assertTrue(gate.isActive)
        gate.reset()
        assertFalse(gate.isActive)
        assertTrue(gate.feed(silentFrame()).isEmpty())
    }

    // ------------------------------------------------------------- PcmDownsampler
    @Test
    fun downsampleAveragesEachGroupOfThree() {
        val input = shortArrayOf(300, 600, 900, -300, -600, -900)
        assertArrayEquals(shortArrayOf(600, -600), PcmDownsampler.downsample(input))
    }

    @Test
    fun downsampleHandlesRemainderAndFactorOne() {
        val input = shortArrayOf(3, 6, 9, 12)
        assertArrayEquals(shortArrayOf(6), PcmDownsampler.downsample(input, 3))
        assertArrayEquals(input, PcmDownsampler.downsample(input, 1))
    }

    @Test
    fun toLittleEndianBytesLayout() {
        val bytes = PcmDownsampler.toLittleEndianBytes(shortArrayOf(0x0102, -1))
        assertArrayEquals(byteArrayOf(0x02, 0x01, 0xFF.toByte(), 0xFF.toByte()), bytes)
    }

    @Test
    fun frameSizesMatchProtocol() {
        assertEquals(960, PcmDownsampler.FRAME_SAMPLES_48K)
        assertEquals(320, PcmDownsampler.FRAME_SAMPLES_16K)
        assertEquals(3, PcmDownsampler.FACTOR)
    }

    // ----------------------------------------------------------- OverlayGeometry
    @Test
    fun coverScreenUsesAlmostFullWidth() {
        // 접은 화면: 384dp 폭, density 3 → 1152px
        val max = OverlayGeometry.maxPanelWidthPx(1152, 3f)
        assertEquals(1152 - 24 * 3, max)
        assertFalse(OverlayGeometry.isUnfolded(1152, 3f))
    }

    @Test
    fun unfoldedScreenCapsWidthAt680dp() {
        // 펼친 화면: 800dp, density 2.5 → 2000px
        val max = OverlayGeometry.maxPanelWidthPx(2000, 2.5f)
        assertEquals((680 * 2.5f).toInt(), max)
        assertTrue(OverlayGeometry.isUnfolded(2000, 2.5f))
        // 700dp(1750px)처럼 680dp+여백에 걸치는 폭은 화면 여백을 남긴 폭으로 제한
        assertEquals(1750 - 60, OverlayGeometry.maxPanelWidthPx(1750, 2.5f))
    }

    @Test
    fun clampPositionKeepsPanelOnScreen() {
        val (x1, y1) = OverlayGeometry.clampPosition(-100, -50, 400, 200, 1000, 2000, marginPx = 10)
        assertEquals(10, x1)
        assertEquals(10, y1)
        val (x2, y2) = OverlayGeometry.clampPosition(900, 1900, 400, 200, 1000, 2000, marginPx = 10)
        assertEquals(590, x2)
        assertEquals(1790, y2)
        val (x3, y3) = OverlayGeometry.clampPosition(300, 400, 400, 200, 1000, 2000, marginPx = 10)
        assertEquals(300, x3)
        assertEquals(400, y3)
    }

    @Test
    fun clampHandlesPanelLargerThanScreen() {
        val (x, y) = OverlayGeometry.clampPosition(50, 50, 1200, 3000, 1000, 2000, marginPx = 10)
        assertEquals(10, x)
        assertEquals(10, y)
    }

    @Test
    fun defaultDockIsBottomCenter() {
        val (x, y) = OverlayGeometry.defaultDockPosition(600, 200, 1000, 2000, 3f)
        assertEquals(200, x)
        assertEquals(2000 - 200 - 96 * 3, y)
        // 펼친 화면에서도 가운데
        val (x2, _) = OverlayGeometry.defaultDockPosition(1600, 300, 1750, 2600, 2.5f)
        assertEquals(75, x2)
    }

    // ----------------------------------------------------------------- SettingsStore
    private class MemoryStore : KeyValueStore {
        val map = HashMap<String, Any>()
        override fun getString(key: String, def: String?): String? = map[key] as? String ?: def
        override fun getFloat(key: String, def: Float): Float = map[key] as? Float ?: def
        override fun getInt(key: String, def: Int): Int = map[key] as? Int ?: def
        override fun putString(key: String, value: String) {
            map[key] = value
        }

        override fun putFloat(key: String, value: Float) {
            map[key] = value
        }

        override fun putInt(key: String, value: Int) {
            map[key] = value
        }
    }

    @Test
    fun settingsRoundTripAndDefaults() {
        val kv = MemoryStore()
        val store = SettingsStore(kv)
        val defaults = store.load()
        assertEquals("", defaults.serverUrl)
        assertEquals("ollama", defaults.provider)
        assertEquals(26f, defaults.fontSizeSp)
        assertEquals(0.85f, defaults.opacity)
        assertEquals(TextMode.BOTH, defaults.mode)

        val saved = SubtitleSettings(
            serverUrl = " 100.64.1.2:8765 ",
            token = " tok ",
            provider = "claude",
            model = " claude-haiku-5-5 ",
            fontSizeSp = 30f,
            opacity = 0.7f,
            mode = TextMode.ORIGINAL,
        )
        store.save(saved)
        val loaded = store.load()
        assertEquals("100.64.1.2:8765", loaded.serverUrl)
        assertEquals("tok", loaded.token)
        assertEquals("claude", loaded.provider)
        assertEquals("claude-haiku-5-5", loaded.model)
        assertEquals(30f, loaded.fontSizeSp)
        assertEquals(0.7f, loaded.opacity)
        assertEquals(TextMode.ORIGINAL, loaded.mode)
    }

    @Test
    fun settingsClampOutOfRangeAndUnknownValues() {
        val kv = MemoryStore()
        kv.putString(SettingsStore.KEY_PROVIDER, "gpt-9")
        kv.putFloat(SettingsStore.KEY_FONT_SIZE, 999f)
        kv.putFloat(SettingsStore.KEY_OPACITY, 0.01f)
        kv.putString(SettingsStore.KEY_MODE, "weird")
        val loaded = SettingsStore(kv).load()
        assertEquals("ollama", loaded.provider)
        assertEquals(48f, loaded.fontSizeSp)
        assertEquals(0.3f, loaded.opacity)
        assertEquals(TextMode.BOTH, loaded.mode)

        assertEquals(14f, SettingsStore.clampFontSize(-5f))
        assertEquals(26f, SettingsStore.clampFontSize(25.4f))
        assertEquals(1f, SettingsStore.clampOpacity(5f))
    }

    @Test
    fun opacityCyclesThroughSteps() {
        assertEquals(0.85f, SettingsStore.nextOpacity(1f))
        assertEquals(0.7f, SettingsStore.nextOpacity(0.85f))
        assertEquals(0.4f, SettingsStore.nextOpacity(0.55f))
        assertEquals(1f, SettingsStore.nextOpacity(0.4f))
        assertEquals(1f, SettingsStore.nextOpacity(0.3f))
    }

    @Test
    fun updatePersistsTransform() {
        val store = SettingsStore(MemoryStore())
        val next = store.update { it.copy(provider = "gemini", fontSizeSp = 32f) }
        assertEquals("gemini", next.provider)
        assertEquals(32f, store.load().fontSizeSp)
        assertEquals("gemini", store.load().provider)
    }
}
