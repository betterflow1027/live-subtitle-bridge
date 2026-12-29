package com.dogyeom.livesubtitle.core

import kotlin.math.min

/**
 * 풀로팅 자막 창의 크기·위치 계산(순수 함수).
 * 접은 화면(폭 < 600dp)과 펼친 화면(≥ 600dp, 폴드 펼침)에 따라 최대 폭을 다르게 잡는다.
 */
object OverlayGeometry {
    const val TABLET_BREAKPOINT_DP = 600f
    const val UNFOLDED_MAX_WIDTH_DP = 680f
    const val SCREEN_MARGIN_DP = 12f
    const val BOTTOM_MARGIN_DP = 96f
    const val MIN_PANEL_WIDTH_DP = 200f

    fun isUnfolded(screenWidthPx: Int, density: Float): Boolean =
        density > 0f && screenWidthPx / density >= TABLET_BREAKPOINT_DP

    /** 화면 폭과 접힘 상태에 맞는 자막 패널 최대 폭(px). */
    fun maxPanelWidthPx(screenWidthPx: Int, density: Float): Int {
        val margin = (SCREEN_MARGIN_DP * density).toInt() * 2
        val minWidth = (MIN_PANEL_WIDTH_DP * density).toInt()
        val cap = if (isUnfolded(screenWidthPx, density)) {
            (UNFOLDED_MAX_WIDTH_DP * density).toInt()
        } else {
            screenWidthPx
        }
        val usable = (screenWidthPx - margin).coerceAtLeast(minWidth)
        return min(cap, usable)
    }

    /** 패널이 화면 밖으로 나가지 않게 x, y 를 가둔다. */
    fun clampPosition(
        x: Int,
        y: Int,
        panelWidth: Int,
        panelHeight: Int,
        screenWidth: Int,
        screenHeight: Int,
        marginPx: Int = 0,
    ): Pair<Int, Int> {
        val minX = min(marginPx, screenWidth.coerceAtLeast(0))
        val maxX = (screenWidth - panelWidth - marginPx).coerceAtLeast(minX)
        val minY = min(marginPx, screenHeight.coerceAtLeast(0))
        val maxY = (screenHeight - panelHeight - marginPx).coerceAtLeast(minY)
        return x.coerceIn(minX, maxX) to y.coerceIn(minY, maxY)
    }

    /** 기본 자리: 화면 아래쪽 중앙(아래에서 96dp 띄움). 펼친 화면에서도 가운데. */
    fun defaultDockPosition(
        panelWidth: Int,
        panelHeight: Int,
        screenWidth: Int,
        screenHeight: Int,
        density: Float,
    ): Pair<Int, Int> {
        val x = ((screenWidth - panelWidth) / 2).coerceAtLeast(0)
        val bottom = (BOTTOM_MARGIN_DP * density).toInt()
        val y = (screenHeight - panelHeight - bottom).coerceAtLeast(0)
        return x to y
    }
}
