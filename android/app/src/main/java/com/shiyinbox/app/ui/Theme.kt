package com.shiyinbox.app.ui

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Icon
import androidx.compose.material3.LocalContentColor
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Shapes
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.graphics.vector.PathParser
import androidx.compose.ui.unit.dp

private val Mist = lightColorScheme(
    primary = Color(0xFF1B6A53),
    onPrimary = Color.White,
    primaryContainer = Color(0xFFD1F3E4),
    onPrimaryContainer = Color(0xFF074432),
    secondary = Color(0xFF51695E),
    onSecondary = Color.White,
    secondaryContainer = Color(0xFFE1EDE5),
    onSecondaryContainer = Color(0xFF253E32),
    tertiary = Color(0xFF386976),
    onTertiary = Color.White,
    tertiaryContainer = Color(0xFFC7EEF5),
    onTertiaryContainer = Color(0xFF154651),
    background = Color(0xFFF3F7F4),
    onBackground = Color(0xFF16271F),
    surface = Color(0xFFFCFEFC),
    onSurface = Color(0xFF16271F),
    surfaceVariant = Color(0xFFE7EEE9),
    onSurfaceVariant = Color(0xFF53645B),
    surfaceTint = Color(0xFF1B6A53),
    surfaceContainerLowest = Color.White,
    surfaceContainerLow = Color(0xFFF3F7F4),
    surfaceContainer = Color(0xFFEEF4EF),
    surfaceContainerHigh = Color(0xFFE6EEE8),
    surfaceContainerHighest = Color(0xFFDDE7DF),
    outline = Color(0xFF788980),
    outlineVariant = Color(0xFFCFDCD3),
    inverseSurface = Color(0xFF24372D),
    inverseOnSurface = Color(0xFFF1F8F1),
    inversePrimary = Color(0xFF98D9BB)
)

private val Forest = darkColorScheme(
    primary = Color(0xFF92DBB9),
    onPrimary = Color(0xFF083A2B),
    primaryContainer = Color(0xFF1E503D),
    onPrimaryContainer = Color(0xFFB7F3D8),
    secondary = Color(0xFFB5CABB),
    onSecondary = Color(0xFF21382B),
    secondaryContainer = Color(0xFF334B3F),
    onSecondaryContainer = Color(0xFFD3E7D7),
    tertiary = Color(0xFF9CD0DA),
    onTertiary = Color(0xFF003740),
    tertiaryContainer = Color(0xFF1D4D57),
    onTertiaryContainer = Color(0xFFBFECF5),
    background = Color(0xFF101A16),
    onBackground = Color(0xFFE2EFE6),
    surface = Color(0xFF18251E),
    onSurface = Color(0xFFE2EFE6),
    surfaceVariant = Color(0xFF2A3B31),
    onSurfaceVariant = Color(0xFFB2C4B7),
    surfaceTint = Color(0xFF92DBB9),
    surfaceContainerLowest = Color(0xFF0C1510),
    surfaceContainerLow = Color(0xFF16221B),
    surfaceContainer = Color(0xFF1B2921),
    surfaceContainerHigh = Color(0xFF23332A),
    surfaceContainerHighest = Color(0xFF2C3D33),
    outline = Color(0xFF879B8B),
    outlineVariant = Color(0xFF3A4D40),
    inverseSurface = Color(0xFFE1EDE3),
    inverseOnSurface = Color(0xFF23352A),
    inversePrimary = Color(0xFF206950)
)

private val AppShapes = Shapes(
    extraSmall = RoundedCornerShape(6.dp),
    small = RoundedCornerShape(10.dp),
    medium = RoundedCornerShape(16.dp),
    large = RoundedCornerShape(22.dp),
    extraLarge = RoundedCornerShape(28.dp)
)

@Composable
internal fun ShiyinTheme(
    darkTheme: Boolean = isSystemInDarkTheme(),
    content: @Composable () -> Unit
) {
    MaterialTheme(colorScheme = if (darkTheme) Forest else Mist, shapes = AppShapes, content = content)
}

/** Shared outline icons, drawn on a 24 dp grid. */
internal enum class AppGlyph(private val path: String) {
    Folder("M3 7V5h6l2 3h10v11H3z"),
    Trash("M4 7h16M9 7V4h6v3M6 7l1 14h10l1 -14M10 11v6m4 -6v6"),
    Play("M7 4.5l13 7.5L7 19.5z"),
    Pause("M8 5v14M16 5v14"),
    Scissors("M9 9l11 11M9 15L20 4M9.5 7a3 3 0 1 1 -6 0a3 3 0 1 1 6 0M9.5 17a3 3 0 1 1 -6 0a3 3 0 1 1 6 0"),
    Pencil("M4 16l11 -11 4 4L8 20l-5 1zM14 6l4 4"),
    ChevronDown("M5 9l7 7 7 -7"),
    Copy("M8 8h12v13H8zM5 16H3V3h12v2"),
    Music("M8 16V6l11 -3v11M8 16a3 2.5 0 1 1 -6 1a3 2.5 0 0 1 6 -1M19 14a3 2.5 0 1 1 -6 1a3 2.5 0 0 1 6 -1"),
    Alert("M12 3L2 20h20zM12 9v5m0 3v.1");

    val vector: ImageVector by lazy {
        ImageVector.Builder(name, 24.dp, 24.dp, 24f, 24f)
            .addPath(
                pathData = PathParser().parsePathString(path).toNodes(),
                stroke = SolidColor(Color.Black),
                strokeLineWidth = 1.75f,
                strokeLineCap = StrokeCap.Round,
                strokeLineJoin = StrokeJoin.Round
            )
            .build()
    }
}

@Composable
internal fun AppIcon(
    icon: AppGlyph,
    description: String? = null,
    modifier: Modifier = Modifier.size(20.dp),
    tint: Color = LocalContentColor.current
) {
    Icon(icon.vector, contentDescription = description, modifier = modifier, tint = tint)
}
