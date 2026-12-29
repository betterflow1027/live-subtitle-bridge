package com.dogyeom.livesubtitle.ui

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.Immutable
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.graphics.Color

/** 이중 자막 앱 팔레트 — 다른 도겸 님 앱(OpenAPI 테스터)과 같은 톤. */
@Immutable
data class AppColors(
    val dark: Boolean,
    val ground: Color,
    val card: Color,
    val fill: Color,
    val text: Color,
    val quiet: Color,
    val faint: Color,
    val key: Color,
    val onKey: Color,
    val red: Color,
    val redSoft: Color,
    val green: Color,
    val greenSoft: Color,
    val amber: Color,
    val amberSoft: Color,
    val blue: Color,
    val blueSoft: Color,
) {
    companion object
}

private val LightColors = AppColors(
    dark = false,
    ground = Color(0xFFF6F7F9), card = Color(0xFFFFFFFF), fill = Color(0xFFF0F1F4),
    text = Color(0xFF111214), quiet = Color(0xFF6B7078), faint = Color(0xFF9AA0A8),
    key = Color(0xFF111214), onKey = Color(0xFFFFFFFF),
    red = Color(0xFFC62828), redSoft = Color(0xFFFBE9E7),
    green = Color(0xFF0F7B4B), greenSoft = Color(0xFFE4F3EA),
    amber = Color(0xFF9A5B00), amberSoft = Color(0xFFFDF1DC),
    blue = Color(0xFF1F5FBF), blueSoft = Color(0xFFE8F0FC),
)

private val DarkColors = AppColors(
    dark = true,
    ground = Color(0xFF101114), card = Color(0xFF1B1D22), fill = Color(0xFF26282E),
    text = Color(0xFFF4F5F7), quiet = Color(0xFFB6BAC4), faint = Color(0xFF7E8490),
    key = Color(0xFFF4F5F7), onKey = Color(0xFF111214),
    red = Color(0xFFFF8A80), redSoft = Color(0xFF3B2C2F),
    green = Color(0xFF6FD3A0), greenSoft = Color(0xFF273634),
    amber = Color(0xFFF0B45C), amberSoft = Color(0xFF39322A),
    blue = Color(0xFF8FB8FF), blueSoft = Color(0xFF2B3341),
)

val LocalAppColors = staticCompositionLocalOf { LightColors }
val AppColors.Companion.current: AppColors @Composable get() = LocalAppColors.current

@Composable
fun LiveSubtitleTheme(darkTheme: Boolean = isSystemInDarkTheme(), content: @Composable () -> Unit) {
    val c = if (darkTheme) DarkColors else LightColors
    val scheme = if (darkTheme) {
        darkColorScheme(
            primary = c.key, onPrimary = c.onKey, background = c.ground, onBackground = c.text,
            surface = c.card, onSurface = c.text, surfaceVariant = c.fill, onSurfaceVariant = c.quiet,
            outline = c.faint, error = c.red,
        )
    } else {
        lightColorScheme(
            primary = c.key, onPrimary = c.onKey, background = c.ground, onBackground = c.text,
            surface = c.card, onSurface = c.text, surfaceVariant = c.fill, onSurfaceVariant = c.quiet,
            outline = c.faint, error = c.red,
        )
    }
    CompositionLocalProvider(LocalAppColors provides c) {
        MaterialTheme(colorScheme = scheme, content = content)
    }
}
