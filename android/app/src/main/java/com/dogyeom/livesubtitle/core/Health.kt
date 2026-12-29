package com.dogyeom.livesubtitle.core

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.jsonObject

data class ProviderHealth(
    val name: String,
    val available: Boolean,
    val model: String,
    val mode: String,
    val reason: String?,
)

data class HealthInfo(
    val ok: Boolean,
    val version: String,
    val sttBackend: String,
    val sttModel: String,
    val vad: String,
    val defaultProvider: String,
    val providers: Map<String, ProviderHealth>,
) {
    fun provider(name: String): ProviderHealth? = providers[name]

    fun summaryLine(): String {
        val usable = providers.values.filter { it.available }.map { Protocol.providerLabel(it.name) }
        return "서버 v$version · STT ${sttModel.ifBlank { "?" }} · 사용 가능: ${if (usable.isEmpty()) "없음" else usable.joinToString(", ")}"
    }
}

object HealthParser {
    private val json = Json { ignoreUnknownKeys = true; isLenient = true }

    fun parse(text: String): HealthInfo? {
        val root: JsonObject = try {
            json.parseToJsonElement(text).jsonObject
        } catch (_: Exception) {
            return null
        }
        fun str(obj: JsonObject, key: String): String {
            val el = obj[key] ?: return ""
            if (el is JsonNull) return ""
            return (el as? JsonPrimitive)?.takeIf { it !is JsonNull }?.content ?: ""
        }
        fun bool(obj: JsonObject, key: String): Boolean = str(obj, key).equals("true", ignoreCase = true)

        val stt = root["stt"] as? JsonObject
        val providersObj = root["providers"] as? JsonObject ?: JsonObject(emptyMap())
        val providers = LinkedHashMap<String, ProviderHealth>()
        for (name in Protocol.PROVIDERS) {
            val p = providersObj[name] as? JsonObject ?: continue
            val reasonEl = p["reason"]
            val reason = if (reasonEl == null || reasonEl is JsonNull) null else (reasonEl as? JsonPrimitive)?.content
            providers[name] = ProviderHealth(
                name = name,
                available = bool(p, "available"),
                model = str(p, "model"),
                mode = str(p, "mode"),
                reason = reason?.takeIf { it.isNotBlank() },
            )
        }
        return HealthInfo(
            ok = str(root, "status") == "ok",
            version = str(root, "version"),
            sttBackend = stt?.let { str(it, "backend") } ?: "",
            sttModel = stt?.let { str(it, "model") } ?: "",
            vad = str(root, "vad"),
            defaultProvider = str(root, "default_provider").ifEmpty { Protocol.PROVIDER_OLLAMA },
            providers = providers,
        )
    }
}
