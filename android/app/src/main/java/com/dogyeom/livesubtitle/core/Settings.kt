package com.dogyeom.livesubtitle.core

import android.content.Context
import android.content.SharedPreferences
import kotlin.math.roundToInt

/** 단위 테스트에서 SharedPreferences 대신 쓰는 작은 키-값 저장소. */
interface KeyValueStore {
    fun getString(key: String, def: String?): String?
    fun getFloat(key: String, def: Float): Float
    fun getInt(key: String, def: Int): Int
    fun putString(key: String, value: String)
    fun putFloat(key: String, value: Float)
    fun putInt(key: String, value: Int)
}

class SharedPreferencesStore(private val prefs: SharedPreferences) : KeyValueStore {
    override fun getString(key: String, def: String?): String? = prefs.getString(key, def)
    override fun getFloat(key: String, def: Float): Float = prefs.getFloat(key, def)
    override fun getInt(key: String, def: Int): Int = prefs.getInt(key, def)
    override fun putString(key: String, value: String) {
        prefs.edit().putString(key, value).apply()
    }

    override fun putFloat(key: String, value: Float) {
        prefs.edit().putFloat(key, value).apply()
    }

    override fun putInt(key: String, value: Int) {
        prefs.edit().putInt(key, value).apply()
    }
}

data class SubtitleSettings(
    val serverUrl: String = "",
    val token: String = "",
    val provider: String = Protocol.PROVIDER_OLLAMA,
    val model: String = "",
    val fontSizeSp: Float = DEFAULT_FONT_SIZE,
    val opacity: Float = DEFAULT_OPACITY,
    val mode: TextMode = TextMode.BOTH,
) {
    companion object {
        const val DEFAULT_FONT_SIZE = 26f
        const val DEFAULT_OPACITY = 0.85f
        const val MIN_FONT_SIZE = 14f
        const val MAX_FONT_SIZE = 48f
        const val MIN_OPACITY = 0.3f
        const val MAX_OPACITY = 1f
    }
}

class SettingsStore(private val kv: KeyValueStore) {

    fun load(): SubtitleSettings {
        val rawProvider = kv.getString(KEY_PROVIDER, Protocol.PROVIDER_OLLAMA) ?: Protocol.PROVIDER_OLLAMA
        return SubtitleSettings(
            serverUrl = kv.getString(KEY_SERVER_URL, "") ?: "",
            token = kv.getString(KEY_TOKEN, "") ?: "",
            provider = if (rawProvider in Protocol.PROVIDERS) rawProvider else Protocol.PROVIDER_OLLAMA,
            model = kv.getString(KEY_MODEL, "") ?: "",
            fontSizeSp = clampFontSize(kv.getFloat(KEY_FONT_SIZE, SubtitleSettings.DEFAULT_FONT_SIZE)),
            opacity = clampOpacity(kv.getFloat(KEY_OPACITY, SubtitleSettings.DEFAULT_OPACITY)),
            mode = TextMode.fromName(kv.getString(KEY_MODE, TextMode.BOTH.name)),
        )
    }

    fun save(settings: SubtitleSettings) {
        kv.putString(KEY_SERVER_URL, settings.serverUrl.trim())
        kv.putString(KEY_TOKEN, settings.token.trim())
        kv.putString(KEY_PROVIDER, settings.provider)
        kv.putString(KEY_MODEL, settings.model.trim())
        kv.putFloat(KEY_FONT_SIZE, clampFontSize(settings.fontSizeSp))
        kv.putFloat(KEY_OPACITY, clampOpacity(settings.opacity))
        kv.putString(KEY_MODE, settings.mode.name)
    }

    fun update(transform: (SubtitleSettings) -> SubtitleSettings): SubtitleSettings {
        val updated = sanitize(transform(load()))
        save(updated)
        return updated
    }

    companion object {
        const val PREFS_NAME = "subtitle_settings"
        const val KEY_SERVER_URL = "server_url"
        const val KEY_TOKEN = "token"
        const val KEY_PROVIDER = "provider"
        const val KEY_MODEL = "model"
        const val KEY_FONT_SIZE = "font_size_sp"
        const val KEY_OPACITY = "opacity"
        const val KEY_MODE = "mode"

        fun create(context: Context): SettingsStore =
            SettingsStore(SharedPreferencesStore(context.applicationContext.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)))

        fun clampFontSize(value: Float): Float {
            // 2sp 단위로 맞춘다
            val stepped = (value / 2f).roundToInt() * 2f
            return stepped.coerceIn(SubtitleSettings.MIN_FONT_SIZE, SubtitleSettings.MAX_FONT_SIZE)
        }

        fun clampOpacity(value: Float): Float = value.coerceIn(SubtitleSettings.MIN_OPACITY, SubtitleSettings.MAX_OPACITY)

        fun sanitize(settings: SubtitleSettings): SubtitleSettings = settings.copy(
            provider = if (settings.provider in Protocol.PROVIDERS) settings.provider else Protocol.PROVIDER_OLLAMA,
            fontSizeSp = clampFontSize(settings.fontSizeSp),
            opacity = clampOpacity(settings.opacity),
            serverUrl = settings.serverUrl.trim(),
            token = settings.token.trim(),
            model = settings.model.trim(),
        )

        /** 투명도 버튼이 순환하는 값들. */
        val OPACITY_STEPS = floatArrayOf(1f, 0.85f, 0.7f, 0.55f, 0.4f)

        fun nextOpacity(current: Float): Float {
            for (step in OPACITY_STEPS) {
                if (step < current - 0.001f) return step
            }
            return OPACITY_STEPS[0]
        }
    }
}
