package com.dogyeom.livesubtitle.service

import android.annotation.SuppressLint
import android.content.Context
import android.graphics.Color
import android.graphics.PixelFormat
import android.graphics.Point
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.os.Build
import android.text.TextUtils
import android.util.DisplayMetrics
import android.util.TypedValue
import android.view.Gravity
import android.view.MotionEvent
import android.view.View
import android.view.ViewConfiguration
import android.view.WindowManager
import android.widget.LinearLayout
import android.widget.TextView
import com.dogyeom.livesubtitle.core.OverlayGeometry
import com.dogyeom.livesubtitle.core.SettingsStore
import com.dogyeom.livesubtitle.core.SubtitleLine
import com.dogyeom.livesubtitle.core.SubtitleSettings
import com.dogyeom.livesubtitle.core.TextMode
import kotlin.math.abs
import kotlin.math.roundToInt

/**
 * TYPE_APPLICATION_OVERLAY 풀로팅 이중 자막 창.
 *
 * - 머리글(또는 패널 빈 곳) 드래그로 이동, 탭으로 조절 바 토글
 * - 조절 바: 글자 크기 A−/A+, 투명도 순환, 표시 방식(원문/번역/둘 다) 순환, 정지
 * - 접은 화면/펼친 화면(폴드 펼침)에 따라 최대 폭과 기본 위치를 다시 잡는다.
 */
@SuppressLint("ClickableViewAccessibility", "SetTextI18n")
class SubtitleOverlay(
    private val context: Context,
    private val windowManager: WindowManager,
    initialSettings: SubtitleSettings,
    private val callbacks: Callbacks,
) {
    interface Callbacks {
        fun onStopRequested()
        fun onOverlaySettingsChanged(updated: SubtitleSettings)
    }

    var settings: SubtitleSettings = initialSettings
        private set

    private val density: Float = context.resources.displayMetrics.density

    private val root = LinearLayout(context)
    private val header = LinearLayout(context)
    private val gripView = TextView(context)
    private val statusView = TextView(context)
    private val toggleView = TextView(context)
    private val noticeView = TextView(context)
    private val linesContainer = LinearLayout(context)
    private val controlBar = LinearLayout(context)
    private val opacityButton = TextView(context)
    private val modeButton = TextView(context)

    private val params: WindowManager.LayoutParams
    private var attached = false
    private var controlVisible = false
    private var userMoved = false
    private var dragging = false
    private var downRawX = 0f
    private var downRawY = 0f
    private var downX = 0
    private var downY = 0
    private val touchSlop = ViewConfiguration.get(context).scaledTouchSlop
    private var screenWidth = 0
    private var screenHeight = 0
    private var lastLines: List<SubtitleLine> = emptyList()
    private var lastCurrentId: String? = null
    private var noticeHideRunnable: Runnable? = null

    init {
        val size = currentScreenSize()
        screenWidth = size.x
        screenHeight = size.y
        params = WindowManager.LayoutParams(
            WindowManager.LayoutParams.WRAP_CONTENT,
            WindowManager.LayoutParams.WRAP_CONTENT,
            WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or
                WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL or
                WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN,
            PixelFormat.TRANSLUCENT,
        ).apply {
            gravity = Gravity.TOP or Gravity.START
            x = 0
            y = 0
        }
        buildViews()
        updateControlLabels()
        applyOpacity()
    }

    // ------------------------------------------------------------------ helpers
    private fun dp(value: Float): Int = (value * density + 0.5f).toInt()
    private fun dpF(value: Float): Float = value * density

    private fun roundedBg(color: Int, radiusDp: Float, strokeColor: Int? = null): GradientDrawable =
        GradientDrawable().apply {
            shape = GradientDrawable.RECTANGLE
            cornerRadius = dpF(radiusDp)
            setColor(color)
            if (strokeColor != null) setStroke(dp(1f), strokeColor)
        }

    private fun panelColor(): Int =
        Color.argb((255f * settings.opacity * 0.92f).toInt().coerceIn(0, 255), 10, 12, 18)

    private fun maxTextWidthPx(): Int =
        (OverlayGeometry.maxPanelWidthPx(screenWidth, density) - dp(32f)).coerceAtLeast(dp(120f))

    private fun enTextSizeSp(mode: TextMode): Float =
        if (mode == TextMode.ORIGINAL) settings.fontSizeSp * 0.92f else settings.fontSizeSp * 0.62f

    private fun makeChip(label: String): TextView = TextView(context).apply {
        text = label
        setTextSize(TypedValue.COMPLEX_UNIT_SP, 12f)
        setTextColor(Color.parseColor("#F4F5F7"))
        setPadding(dp(10f), dp(6f), dp(10f), dp(6f))
        background = roundedBg(Color.argb(44, 255, 255, 255), 999f)
        isClickable = true
        isFocusable = false
        includeFontPadding = false
    }

    // -------------------------------------------------------------------- views
    private fun buildViews() {
        root.orientation = LinearLayout.VERTICAL
        root.setPadding(dp(16f), dp(8f), dp(16f), dp(12f))
        root.background = roundedBg(panelColor(), 18f, Color.argb(46, 255, 255, 255))
        root.elevation = dpF(6f)
        root.setOnTouchListener(dragTouchListener)

        // 머리글: 끌기 손잡이 + 상태 + 조절 바 토글
        header.orientation = LinearLayout.HORIZONTAL
        header.gravity = Gravity.CENTER_VERTICAL
        gripView.text = "⠿ 자막"
        gripView.setTextSize(TypedValue.COMPLEX_UNIT_SP, 11f)
        gripView.setTextColor(Color.parseColor("#B6BAC4"))
        gripView.includeFontPadding = false
        header.addView(gripView)

        statusView.text = "연결 준비"
        statusView.setTextSize(TypedValue.COMPLEX_UNIT_SP, 10.5f)
        statusView.setTextColor(Color.parseColor("#F0B45C"))
        statusView.maxLines = 1
        statusView.ellipsize = TextUtils.TruncateAt.END
        statusView.includeFontPadding = false
        val statusParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f).apply {
            marginStart = dp(8f)
        }
        header.addView(statusView, statusParams)

        toggleView.text = "⚙"
        toggleView.setTextSize(TypedValue.COMPLEX_UNIT_SP, 13f)
        toggleView.setTextColor(Color.parseColor("#E5E7EB"))
        toggleView.setPadding(dp(10f), dp(2f), dp(2f), dp(2f))
        toggleView.includeFontPadding = false
        toggleView.setOnClickListener { setControlVisible(!controlVisible) }
        header.addView(toggleView)

        root.addView(header, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT))

        // 알림 한 줄(대체 프로바이더 안내 등)
        noticeView.setTextSize(TypedValue.COMPLEX_UNIT_SP, 11f)
        noticeView.setTextColor(Color.parseColor("#F0B45C"))
        noticeView.visibility = View.GONE
        root.addView(noticeView, LinearLayout.LayoutParams(LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT))

        // 자막 줄들
        linesContainer.orientation = LinearLayout.VERTICAL
        root.addView(linesContainer, LinearLayout.LayoutParams(LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT).apply {
            topMargin = dp(4f)
        })

        // 조절 바
        controlBar.orientation = LinearLayout.HORIZONTAL
        controlBar.gravity = Gravity.CENTER_VERTICAL
        controlBar.visibility = View.GONE
        val chipParams = { LinearLayout.LayoutParams(LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT).apply { marginEnd = dp(6f) } }

        val fontMinus = makeChip("A−")
        fontMinus.setOnClickListener { changeFontSize(-2f) }
        controlBar.addView(fontMinus, chipParams())

        val fontPlus = makeChip("A+")
        fontPlus.setOnClickListener { changeFontSize(+2f) }
        controlBar.addView(fontPlus, chipParams())

        opacityButton.setOnClickListener {
            settings = settings.copy(opacity = SettingsStore.nextOpacity(settings.opacity))
            applyOpacity()
            updateControlLabels()
            callbacks.onOverlaySettingsChanged(settings)
        }
        controlBar.addView(opacityButton, chipParams())

        modeButton.setOnClickListener {
            settings = settings.copy(mode = settings.mode.next())
            updateControlLabels()
            renderLines(lastLines)
            callbacks.onOverlaySettingsChanged(settings)
        }
        controlBar.addView(modeButton, chipParams())

        val stopButton = makeChip("■ 정지")
        stopButton.setTextColor(Color.parseColor("#FF8A80"))
        stopButton.setOnClickListener { callbacks.onStopRequested() }
        controlBar.addView(stopButton, chipParams())

        root.addView(controlBar, LinearLayout.LayoutParams(LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT).apply {
            topMargin = dp(8f)
        })
    }

    // ------------------------------------------------------------------ content
    fun updateLines(lines: List<SubtitleLine>, currentId: String?) {
        lastLines = lines
        lastCurrentId = currentId
        renderLines(lines)
    }

    private fun renderLines(lines: List<SubtitleLine>) {
        linesContainer.removeAllViews()
        val mode = settings.mode
        val maxWidth = maxTextWidthPx()
        var addedRows = 0
        for (line in lines) {
            val isCurrent = line.id == lastCurrentId
            val row = LinearLayout(context).apply { orientation = LinearLayout.VERTICAL }

            val enText = line.en.trim()
            if (mode.showsEnglish() && enText.isNotEmpty()) {
                val enView = TextView(context).apply {
                    text = enText
                    setTextSize(TypedValue.COMPLEX_UNIT_SP, enTextSizeSp(mode))
                    setTextColor(if (isCurrent) Color.parseColor("#D1D5DB") else Color.parseColor("#8B93A1"))
                    setLineSpacing(0f, 1.08f)
                    this.maxWidth = maxWidth
                    includeFontPadding = false
                }
                row.addView(enView)
            }

            if (mode.showsKorean()) {
                val koText = when {
                    line.ko.isNotBlank() -> line.ko.trim()
                    isCurrent && line.isPartial -> "…"
                    isCurrent -> "번역 중…"
                    else -> ""
                }
                if (koText.isNotEmpty()) {
                    val placeholder = line.ko.isBlank()
                    val koView = TextView(context).apply {
                        text = koText
                        setTextSize(
                            TypedValue.COMPLEX_UNIT_SP,
                            if (isCurrent) settings.fontSizeSp else (settings.fontSizeSp - 3f).coerceAtLeast(12f),
                        )
                        setTextColor(
                            when {
                                placeholder -> Color.parseColor("#8B93A1")
                                isCurrent -> Color.WHITE
                                else -> Color.parseColor("#B6BAC4")
                            },
                        )
                        setTypeface(typeface, if (isCurrent && !placeholder) Typeface.BOLD else Typeface.NORMAL)
                        setLineSpacing(0f, 1.05f)
                        this.maxWidth = maxWidth
                        includeFontPadding = false
                    }
                    val lp = LinearLayout.LayoutParams(LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT).apply {
                        if (row.childCount > 0) topMargin = dp(2f)
                    }
                    row.addView(koView, lp)
                }
            }

            if (row.childCount == 0) continue
            if (addedRows > 0) {
                val divider = View(context).apply { setBackgroundColor(Color.argb(30, 255, 255, 255)) }
                linesContainer.addView(
                    divider,
                    LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, dp(1f)).apply {
                        topMargin = dp(6f)
                        bottomMargin = dp(6f)
                    },
                )
            }
            linesContainer.addView(row, LinearLayout.LayoutParams(LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT))
            addedRows++
        }
        root.post { if (attached) keepInBounds() }
    }

    fun updateStatus(text: String, color: Int) {
        statusView.text = text
        statusView.setTextColor(color)
    }

    fun showNotice(message: String?) {
        noticeHideRunnable?.let { root.removeCallbacks(it) }
        if (message.isNullOrBlank()) {
            noticeView.visibility = View.GONE
            return
        }
        noticeView.text = message
        noticeView.visibility = View.VISIBLE
        val runnable = Runnable { noticeView.visibility = View.GONE }
        noticeHideRunnable = runnable
        root.postDelayed(runnable, 6000)
    }

    // ---------------------------------------------------------------- geometry
    private fun currentScreenSize(): Point {
        return if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            val bounds = windowManager.currentWindowMetrics.bounds
            Point(bounds.width(), bounds.height())
        } else {
            val dm = DisplayMetrics()
            @Suppress("DEPRECATION")
            windowManager.defaultDisplay.getRealMetrics(dm)
            Point(dm.widthPixels, dm.heightPixels)
        }
    }

    private fun dockDefault() {
        val w = root.width.coerceAtLeast(1)
        val h = root.height.coerceAtLeast(1)
        val (x, y) = OverlayGeometry.defaultDockPosition(w, h, screenWidth, screenHeight, density)
        params.x = x
        params.y = y
        updateWindow()
    }

    private fun keepInBounds() {
        val (x, y) = OverlayGeometry.clampPosition(
            params.x,
            params.y,
            root.width.coerceAtLeast(1),
            root.height.coerceAtLeast(1),
            screenWidth,
            screenHeight,
            dp(4f),
        )
        params.x = x
        params.y = y
        updateWindow()
    }

    private fun updateWindow() {
        if (!attached) return
        try {
            windowManager.updateViewLayout(root, params)
        } catch (_: Exception) {
        }
    }

    /** 접기/펼치기 등 화면 크기가 바뀌면 불러 준다. */
    fun onScreenChanged() {
        val size = currentScreenSize()
        screenWidth = size.x
        screenHeight = size.y
        if (lastLines.isNotEmpty()) renderLines(lastLines)
        root.post {
            if (!attached) return@post
            if (userMoved) keepInBounds() else dockDefault()
        }
    }

    // ------------------------------------------------------------- interaction
    private fun setControlVisible(visible: Boolean) {
        controlVisible = visible
        controlBar.visibility = if (visible) View.VISIBLE else View.GONE
        toggleView.text = if (visible) "▾" else "⚙"
        root.post { if (attached) keepInBounds() }
    }

    private fun changeFontSize(delta: Float) {
        settings = settings.copy(fontSizeSp = SettingsStore.clampFontSize(settings.fontSizeSp + delta))
        renderLines(lastLines)
        callbacks.onOverlaySettingsChanged(settings)
    }

    private fun applyOpacity() {
        (root.background as? GradientDrawable)?.setColor(panelColor())
    }

    private fun updateControlLabels() {
        opacityButton.text = "투명도 ${(settings.opacity * 100).roundToInt()}%"
        modeButton.text = settings.mode.label
    }

    private val dragTouchListener = View.OnTouchListener { _, event ->
        when (event.actionMasked) {
            MotionEvent.ACTION_DOWN -> {
                dragging = false
                downRawX = event.rawX
                downRawY = event.rawY
                downX = params.x
                downY = params.y
                true
            }
            MotionEvent.ACTION_MOVE -> {
                val dx = event.rawX - downRawX
                val dy = event.rawY - downRawY
                if (!dragging && (abs(dx) > touchSlop || abs(dy) > touchSlop)) dragging = true
                if (dragging) {
                    val (cx, cy) = OverlayGeometry.clampPosition(
                        (downX + dx).roundToInt(),
                        (downY + dy).roundToInt(),
                        root.width.coerceAtLeast(1),
                        root.height.coerceAtLeast(1),
                        screenWidth,
                        screenHeight,
                        dp(4f),
                    )
                    params.x = cx
                    params.y = cy
                    userMoved = true
                    updateWindow()
                }
                true
            }
            MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> {
                if (!dragging && event.actionMasked == MotionEvent.ACTION_UP) {
                    setControlVisible(!controlVisible)
                }
                dragging = false
                true
            }
            else -> false
        }
    }

    // ------------------------------------------------------------- lifecycle
    fun show() {
        if (attached) return
        try {
            windowManager.addView(root, params)
            attached = true
            root.post {
                if (!attached) return@post
                dockDefault()
            }
        } catch (_: Exception) {
            attached = false
        }
    }

    fun destroy() {
        noticeHideRunnable?.let { root.removeCallbacks(it) }
        noticeHideRunnable = null
        if (attached) {
            try {
                windowManager.removeViewImmediate(root)
            } catch (_: Exception) {
            }
        }
        attached = false
    }
}
