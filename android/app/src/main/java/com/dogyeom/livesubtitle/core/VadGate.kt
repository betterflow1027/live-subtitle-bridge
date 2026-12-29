package com.dogyeom.livesubtitle.core

import kotlin.math.sqrt

/**
 * 폰에서 보내는 오디오를 줄이기 위한 간이 VAD(에너지 RMS 기반).
 *
 * - 20ms(16kHz 320샘플) 프레임 단위로 판정한다.
 * - 말소리가 시작되면 직전 preRollFrames(300ms)를 함께 흘려보내고, 말이 끝나면
 *   hangoverFrames(500ms)만큼 무음 프레임을 더 보낸 뒤 전송을 멈춘다.
 * - 서버의 Silero VAD 가 이 스트림을 다시 문장 단위로 자른다.
 */
class VadGate(
    private val thresholdRms: Double = DEFAULT_THRESHOLD_RMS,
    private val preRollFrames: Int = DEFAULT_PRE_ROLL_FRAMES,
    private val hangoverFrames: Int = DEFAULT_HANGOVER_FRAMES,
) {
    private val preRoll = ArrayDeque<ShortArray>()
    private var active = false
    private var hangoverLeft = 0

    val isActive: Boolean get() = active

    fun reset() {
        preRoll.clear()
        active = false
        hangoverLeft = 0
    }

    /** 프레임 하나를 넣고, 이번에 전송해야 할 프레임 목록을 돌려준다(대부분 0~1개). */
    fun feed(frame: ShortArray): List<ShortArray> {
        val speech = rmsOf(frame) >= thresholdRms
        if (!active) {
            if (speech) {
                active = true
                hangoverLeft = hangoverFrames
                if (preRoll.isEmpty()) return listOf(frame.copyOf())
                val out = ArrayList<ShortArray>(preRoll.size + 1)
                out.addAll(preRoll)
                preRoll.clear()
                out.add(frame.copyOf())
                return out
            }
            preRoll.addLast(frame.copyOf())
            while (preRoll.size > preRollFrames) preRoll.removeFirst()
            return emptyList()
        }
        // active
        if (speech) {
            hangoverLeft = hangoverFrames
        } else {
            hangoverLeft -= 1
        }
        val out = listOf(frame.copyOf())
        if (hangoverLeft <= 0) {
            active = false
            preRoll.clear()
        }
        return out
    }

    companion object {
        const val DEFAULT_THRESHOLD_RMS = 500.0
        const val DEFAULT_PRE_ROLL_FRAMES = 15
        const val DEFAULT_HANGOVER_FRAMES = 25
        const val FRAME_MS = 20

        fun rmsOf(frame: ShortArray): Double {
            if (frame.isEmpty()) return 0.0
            var sum = 0.0
            for (s in frame) {
                val v = s.toDouble()
                sum += v * v
            }
            return sqrt(sum / frame.size)
        }
    }
}
