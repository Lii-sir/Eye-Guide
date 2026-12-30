package com.eyeguide.android.ui.theme

import android.app.Activity
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Shapes
import androidx.compose.material3.Typography
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.Immutable
import androidx.compose.runtime.SideEffect
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.core.view.WindowCompat

/**
 * 面向出行辅助与低视力无障碍场景的高对比度语义色板。
 * 所有文本/容器组合均追求 >= 4.5:1 对比度，同时配合文字、图标与形状共同表达状态。
 */
@Immutable
data class EyeGuideSemanticColors(
    val safe: Color,
    val safeContainer: Color,
    val onSafeContainer: Color,
    val caution: Color,
    val cautionContainer: Color,
    val onCautionContainer: Color,
    val danger: Color,
    val dangerContainer: Color,
    val onDangerContainer: Color,
    val neutral: Color,
    val neutralContainer: Color,
    val onNeutralContainer: Color,
    val cardBorder: Color,
    val subtleDivider: Color,
    val brandAccent: Color,
    val heroStart: Color,
    val heroEnd: Color,
    val onHero: Color,
)

private val LightSemanticColors = EyeGuideSemanticColors(
    safe = Color(0xFF047857),
    safeContainer = Color(0xFFDFF7EE),
    onSafeContainer = Color(0xFF064E3B),
    caution = Color(0xFFB45309),
    cautionContainer = Color(0xFFFFF1D6),
    onCautionContainer = Color(0xFF78350F),
    danger = Color(0xFFDC2626),
    dangerContainer = Color(0xFFFEE2E2),
    onDangerContainer = Color(0xFF7F1D1D),
    neutral = Color(0xFF475569),
    neutralContainer = Color(0xFFECF1F6),
    onNeutralContainer = Color(0xFF1E293B),
    cardBorder = Color(0xFFDDE5EE),
    subtleDivider = Color(0xFFE7EDF4),
    brandAccent = Color(0xFF38BDF8),
    heroStart = Color(0xFF074E63),
    heroEnd = Color(0xFF0C778C),
    onHero = Color(0xFFFFFFFF),
)

private val DarkSemanticColors = EyeGuideSemanticColors(
    safe = Color(0xFF34D399),
    safeContainer = Color(0xFF0A3227),
    onSafeContainer = Color(0xFFA7F3D0),
    caution = Color(0xFFFBBF24),
    cautionContainer = Color(0xFF3A2506),
    onCautionContainer = Color(0xFFFDE68A),
    danger = Color(0xFFF87171),
    dangerContainer = Color(0xFF471117),
    onDangerContainer = Color(0xFFFECACA),
    neutral = Color(0xFF94A3B8),
    neutralContainer = Color(0xFF1A2533),
    onNeutralContainer = Color(0xFFE2E8F0),
    cardBorder = Color(0xFF243244),
    subtleDivider = Color(0xFF1C2736),
    brandAccent = Color(0xFF7DD3FC),
    heroStart = Color(0xFF083948),
    heroEnd = Color(0xFF0D5B6E),
    onHero = Color(0xFFF8FAFC),
)

private val LightColorScheme = lightColorScheme(
    primary = Color(0xFF085C72),
    onPrimary = Color(0xFFFFFFFF),
    primaryContainer = Color(0xFFD3F0F7),
    onPrimaryContainer = Color(0xFF05303C),
    secondary = Color(0xFF0F766E),
    onSecondary = Color(0xFFFFFFFF),
    secondaryContainer = Color(0xFFD4F4EE),
    onSecondaryContainer = Color(0xFF08423C),
    tertiary = Color(0xFF1D4ED8),
    onTertiary = Color(0xFFFFFFFF),
    background = Color(0xFFF2F6FA),
    onBackground = Color(0xFF0B1420),
    surface = Color(0xFFFFFFFF),
    onSurface = Color(0xFF0B1420),
    surfaceVariant = Color(0xFFEBF0F6),
    onSurfaceVariant = Color(0xFF3D4B5E),
    outline = Color(0xFF8A9AB0),
    outlineVariant = Color(0xFFDDE5EE),
    error = Color(0xFFC81E1E),
    onError = Color(0xFFFFFFFF),
    errorContainer = Color(0xFFFEE2E2),
    onErrorContainer = Color(0xFF7F1D1D),
)

private val DarkColorScheme = darkColorScheme(
    primary = Color(0xFF56CFE1),
    onPrimary = Color(0xFF002A33),
    primaryContainer = Color(0xFF0B4657),
    onPrimaryContainer = Color(0xFFD1F4FA),
    secondary = Color(0xFF34D399),
    onSecondary = Color(0xFF032D22),
    secondaryContainer = Color(0xFF0C4134),
    onSecondaryContainer = Color(0xFFA7F3D0),
    tertiary = Color(0xFF93C5FD),
    onTertiary = Color(0xFF0E2454),
    background = Color(0xFF070D14),
    onBackground = Color(0xFFF1F5F9),
    surface = Color(0xFF101822),
    onSurface = Color(0xFFF1F5F9),
    surfaceVariant = Color(0xFF182331),
    onSurfaceVariant = Color(0xFFC1CEE0),
    outline = Color(0xFF5A6B82),
    outlineVariant = Color(0xFF243244),
    error = Color(0xFFF87171),
    onError = Color(0xFF450A0A),
    errorContainer = Color(0xFF471117),
    onErrorContainer = Color(0xFFFECACA),
)

private val EyeGuideTypography = Typography(
    headlineLarge = TextStyle(
        fontSize = 30.sp,
        lineHeight = 38.sp,
        fontWeight = FontWeight.Bold,
        letterSpacing = (-0.5).sp,
    ),
    headlineMedium = TextStyle(
        fontSize = 25.sp,
        lineHeight = 33.sp,
        fontWeight = FontWeight.Bold,
        letterSpacing = (-0.3).sp,
    ),
    headlineSmall = TextStyle(
        fontSize = 21.sp,
        lineHeight = 29.sp,
        fontWeight = FontWeight.Bold,
        letterSpacing = (-0.2).sp,
    ),
    titleLarge = TextStyle(
        fontSize = 18.sp,
        lineHeight = 25.sp,
        fontWeight = FontWeight.SemiBold,
    ),
    titleMedium = TextStyle(
        fontSize = 16.sp,
        lineHeight = 23.sp,
        fontWeight = FontWeight.SemiBold,
    ),
    bodyLarge = TextStyle(
        fontSize = 16.sp,
        lineHeight = 24.sp,
        fontWeight = FontWeight.Normal,
    ),
    bodyMedium = TextStyle(
        fontSize = 14.sp,
        lineHeight = 21.sp,
        fontWeight = FontWeight.Normal,
    ),
    bodySmall = TextStyle(
        fontSize = 13.sp,
        lineHeight = 18.sp,
        fontWeight = FontWeight.Normal,
    ),
    labelLarge = TextStyle(
        fontSize = 15.sp,
        lineHeight = 20.sp,
        fontWeight = FontWeight.SemiBold,
    ),
    labelMedium = TextStyle(
        fontSize = 12.sp,
        lineHeight = 16.sp,
        fontWeight = FontWeight.SemiBold,
    ),
)

private val EyeGuideShapes = Shapes(
    small = RoundedCornerShape(12.dp),
    medium = RoundedCornerShape(16.dp),
    large = RoundedCornerShape(20.dp),
    extraLarge = RoundedCornerShape(24.dp),
)

val LocalEyeGuideColors = staticCompositionLocalOf { LightSemanticColors }

object EyeGuideTheme {
    val colors: EyeGuideSemanticColors
        @Composable get() = LocalEyeGuideColors.current
}

@Composable
fun EyeGuideTheme(
    darkTheme: Boolean = isSystemInDarkTheme(),
    content: @Composable () -> Unit,
) {
    val colorScheme = if (darkTheme) DarkColorScheme else LightColorScheme
    val semanticColors = if (darkTheme) DarkSemanticColors else LightSemanticColors

    // Edge-to-edge 下自动同步状态栏与导航栏图标明暗，防止浅色模式白字看不清。
    val view = LocalView.current
    if (!view.isInEditMode) {
        SideEffect {
            val window = (view.context as? Activity)?.window ?: return@SideEffect
            val controller = WindowCompat.getInsetsController(window, view)
            controller.isAppearanceLightStatusBars = !darkTheme
            controller.isAppearanceLightNavigationBars = !darkTheme
        }
    }

    CompositionLocalProvider(LocalEyeGuideColors provides semanticColors) {
        MaterialTheme(
            colorScheme = colorScheme,
            typography = EyeGuideTypography,
            shapes = EyeGuideShapes,
            content = content,
        )
    }
}
