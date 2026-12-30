package com.eyeguide.android.ui.theme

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
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

/**
 * 面向出行辅助与低视力无障碍场景的高对比度语义色板。
 * 所有文本/容器组合均追求高对比度，同时配合文字与形状共同表达状态，不单独依赖颜色。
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
)

private val LightSemanticColors = EyeGuideSemanticColors(
    safe = Color(0xFF0F766E),
    safeContainer = Color(0xFFE6F6F4),
    onSafeContainer = Color(0xFF094944),
    caution = Color(0xFFB45309),
    cautionContainer = Color(0xFFFEF3C7),
    onCautionContainer = Color(0xFF78350F),
    danger = Color(0xFFB91C1C),
    dangerContainer = Color(0xFFFEE2E2),
    onDangerContainer = Color(0xFF7F1D1D),
    neutral = Color(0xFF475569),
    neutralContainer = Color(0xFFEDF1F5),
    onNeutralContainer = Color(0xFF1E293B),
    cardBorder = Color(0xFFD7E0EA),
    subtleDivider = Color(0xFFE2E8F0),
    brandAccent = Color(0xFF0E7490),
)

private val DarkSemanticColors = EyeGuideSemanticColors(
    safe = Color(0xFF34D399),
    safeContainer = Color(0xFF0D332B),
    onSafeContainer = Color(0xFFA7F3D0),
    caution = Color(0xFFFBBF24),
    cautionContainer = Color(0xFF3B2808),
    onCautionContainer = Color(0xFFFDE68A),
    danger = Color(0xFFF87171),
    dangerContainer = Color(0xFF451217),
    onDangerContainer = Color(0xFFFECACA),
    neutral = Color(0xFF94A3B8),
    neutralContainer = Color(0xFF1E293B),
    onNeutralContainer = Color(0xFFE2E8F0),
    cardBorder = Color(0xFF283548),
    subtleDivider = Color(0xFF1F2B3B),
    brandAccent = Color(0xFF38BDF8),
)

private val LightColorScheme = lightColorScheme(
    primary = Color(0xFF0B5E73),
    onPrimary = Color(0xFFFFFFFF),
    primaryContainer = Color(0xFFD4F1F8),
    onPrimaryContainer = Color(0xFF06323F),
    secondary = Color(0xFF1D4ED8),
    onSecondary = Color(0xFFFFFFFF),
    secondaryContainer = Color(0xFFDBEAFE),
    onSecondaryContainer = Color(0xFF1E3A8A),
    tertiary = Color(0xFF0F766E),
    onTertiary = Color(0xFFFFFFFF),
    background = Color(0xFFF4F7FA),
    onBackground = Color(0xFF0F172A),
    surface = Color(0xFFFFFFFF),
    onSurface = Color(0xFF0F172A),
    surfaceVariant = Color(0xFFEDF2F7),
    onSurfaceVariant = Color(0xFF334155),
    outline = Color(0xFF94A3B8),
    outlineVariant = Color(0xFFD7E0EA),
    error = Color(0xFFB91C1C),
    onError = Color(0xFFFFFFFF),
    errorContainer = Color(0xFFFEE2E2),
    onErrorContainer = Color(0xFF7F1D1D),
)

private val DarkColorScheme = darkColorScheme(
    primary = Color(0xFF4DD0E1),
    onPrimary = Color(0xFF002B33),
    primaryContainer = Color(0xFF0E4757),
    onPrimaryContainer = Color(0xFFCFF4FA),
    secondary = Color(0xFF93C5FD),
    onSecondary = Color(0xFF0F2557),
    secondaryContainer = Color(0xFF1E3A8A),
    onSecondaryContainer = Color(0xFFDBEAFE),
    tertiary = Color(0xFF34D399),
    onTertiary = Color(0xFF052E25),
    background = Color(0xFF0B1118),
    onBackground = Color(0xFFF1F5F9),
    surface = Color(0xFF131C26),
    onSurface = Color(0xFFF1F5F9),
    surfaceVariant = Color(0xFF1B2634),
    onSurfaceVariant = Color(0xFFCBD5E1),
    outline = Color(0xFF64748B),
    outlineVariant = Color(0xFF283548),
    error = Color(0xFFF87171),
    onError = Color(0xFF450A0A),
    errorContainer = Color(0xFF451217),
    onErrorContainer = Color(0xFFFECACA),
)

private val EyeGuideTypography = Typography(
    headlineMedium = TextStyle(
        fontSize = 26.sp,
        lineHeight = 34.sp,
        fontWeight = FontWeight.Bold,
        letterSpacing = (-0.3).sp,
    ),
    headlineSmall = TextStyle(
        fontSize = 22.sp,
        lineHeight = 30.sp,
        fontWeight = FontWeight.Bold,
        letterSpacing = (-0.2).sp,
    ),
    titleLarge = TextStyle(
        fontSize = 19.sp,
        lineHeight = 26.sp,
        fontWeight = FontWeight.SemiBold,
    ),
    titleMedium = TextStyle(
        fontSize = 16.sp,
        lineHeight = 24.sp,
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
        lineHeight = 19.sp,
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
    CompositionLocalProvider(LocalEyeGuideColors provides semanticColors) {
        MaterialTheme(
            colorScheme = colorScheme,
            typography = EyeGuideTypography,
            shapes = EyeGuideShapes,
            content = content,
        )
    }
}
