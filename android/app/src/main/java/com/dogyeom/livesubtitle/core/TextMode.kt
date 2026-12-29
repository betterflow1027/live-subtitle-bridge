package com.dogyeom.livesubtitle.core

/** 자막 표시 방식 — 원문(영어)만 / 번역(한국어)만 / 둘 다. */
enum class TextMode(val label: String) {
    BOTH("둘 다"),
    ORIGINAL("원문"),
    TRANSLATION("번역");

    fun next(): TextMode = entries[(ordinal + 1) % entries.size]

    fun showsEnglish(): Boolean = this != TRANSLATION

    fun showsKorean(): Boolean = this != ORIGINAL

    companion object {
        fun fromName(name: String?): TextMode =
            entries.firstOrNull { it.name.equals(name, ignoreCase = true) } ?: BOTH
    }
}
