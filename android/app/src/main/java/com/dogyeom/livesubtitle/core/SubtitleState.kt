package com.dogyeom.livesubtitle.core

data class SubtitleLine(
    val id: String,
    val en: String,
    val ko: String,
    val status: String, // "partial" | "final"
    val updatedAtMs: Long,
) {
    val isPartial: Boolean get() = status == "partial"
}

/**
 * 같은 id 의 partial/final 갱신을 제자리에서 합쳐 보여 줄 줄 목록을 만든다.
 * - id 순서(s0001 < s0002 < …)로 정렬해, 늦게 도착한 앞 줄의 번역도 제자리에 들어간다.
 * - final 이 번역 없이(en만) 먼저 오고 같은 문장의 번역이 뒤따라와도 기존 줄을 유지한다.
 */
class SubtitleState(private val maxLines: Int = 3) {

    private val lines = LinkedHashMap<String, SubtitleLine>()
    private var newestId: String? = null

    fun onSubtitle(msg: ServerMessage.Subtitle, nowMs: Long): Boolean {
        val id = msg.id.ifBlank { "?" }
        val existing = lines[id]
        var en = msg.en
        var ko = msg.ko
        if (existing != null) {
            // 같은 id 제자리 교체 — 새 메시지가 비어 있는 쪽은 기존 값을 유지
            if (en.isBlank()) en = existing.en
            if (ko.isBlank() && existing.ko.isNotBlank() && existing.en == en) {
                ko = existing.ko
            }
        }
        val updated = SubtitleLine(id = id, en = en, ko = ko, status = msg.status, updatedAtMs = nowMs)
        lines.remove(id)
        lines[id] = updated
        if (existing == null) newestId = id
        trim()
        val changed = existing == null || existing.en != updated.en || existing.ko != updated.ko || existing.status != updated.status
        return changed
    }

    /** id 오름차순(문장 순서). */
    fun sortedLines(): List<SubtitleLine> = lines.values.sortedBy { it.id }

    /** 화면에 보여 줄 마지막 maxLines 개(문장 순). */
    fun visibleLines(limit: Int = maxLines): List<SubtitleLine> = sortedLines().takeLast(limit)

    fun current(): SubtitleLine? = newestId?.let { lines[it] } ?: lines.values.lastOrNull()

    fun line(id: String): SubtitleLine? = lines[id]

    fun clear() {
        lines.clear()
        newestId = null
    }

    fun size(): Int = lines.size

    private fun trim() {
        val keep = maxOf(maxLines + 1, 2)
        while (lines.size > keep) {
            val oldest = lines.keys.firstOrNull() ?: break
            if (oldest == newestId) break
            lines.remove(oldest)
        }
    }
}
