package com.dogyeom.livesubtitle.core

/**
 * 48kHz 16-bit mono 캡처를 16kHz 로 줄인다(3:1 상자 필터).
 * 서버 프로토콜은 16kHz mono s16le PCM 을 요구한다.
 */
object PcmDownsampler {
    const val CAPTURE_RATE = 48000
    const val TARGET_RATE = 16000
    const val FACTOR = CAPTURE_RATE / TARGET_RATE // 3
    const val FRAME_SAMPLES_16K = 320 // 20ms @16kHz
    const val FRAME_SAMPLES_48K = FRAME_SAMPLES_16K * FACTOR // 960

    fun downsample(input: ShortArray, factor: Int = FACTOR): ShortArray {
        require(factor >= 1) { "factor must be >= 1" }
        val outLen = input.size / factor
        val out = ShortArray(outLen)
        for (i in 0 until outLen) {
            var sum = 0
            val base = i * factor
            for (j in 0 until factor) sum += input[base + j].toInt()
            out[i] = (sum / factor).toShort()
        }
        return out
    }

    /** 16-bit little-endian 바이트로 — WebSocket binary 프레임에 그대로 싣는다. */
    fun toLittleEndianBytes(samples: ShortArray): ByteArray {
        val out = ByteArray(samples.size * 2)
        for (i in samples.indices) {
            val v = samples[i].toInt()
            out[i * 2] = (v and 0xFF).toByte()
            out[i * 2 + 1] = ((v shr 8) and 0xFF).toByte()
        }
        return out
    }
}
