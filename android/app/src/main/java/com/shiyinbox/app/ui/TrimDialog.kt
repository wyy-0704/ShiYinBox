package com.shiyinbox.app.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.RangeSlider
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import java.math.BigDecimal
import java.math.RoundingMode

private fun secondsText(value: Double): String =
    BigDecimal.valueOf(value).setScale(3, RoundingMode.DOWN).stripTrailingZeros().toPlainString()

private fun parseSeconds(text: String): Double? =
    text.trim().replace(',', '.').toDoubleOrNull()?.takeIf { it.isFinite() }

@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun TrimDialog(
    track: UiTrack,
    initial: ClipRange,
    player: PreviewPlayer,
    onDismiss: () -> Unit,
    onApply: (ClipRange) -> Unit,
) {
    val active = player.track?.key == track.key
    val duration = (if (active) player.durationSeconds else track.durationSeconds)
        .takeIf { it.isFinite() && it > 0.0 }
    var startText by rememberSaveable(track.key, initial.startSeconds) {
        mutableStateOf(secondsText(initial.startSeconds.takeIf { it.isFinite() } ?: 0.0))
    }
    var endText by rememberSaveable(track.key, initial.endSeconds) {
        mutableStateOf(initial.endSeconds?.takeIf { it.isFinite() }?.let(::secondsText).orEmpty())
    }
    val start = parseSeconds(startText)
    val end = parseSeconds(endText)
    val effectiveEnd = end ?: duration
    val error = when {
        start == null || start < 0.0 -> "起点须为大于或等于 0 的秒数"
        endText.isNotBlank() && (end == null || end <= 0.0) -> "终点须为大于 0 的秒数"
        duration != null && start >= duration -> "起点须在音轨结束之前"
        end != null && duration != null && end > duration -> "终点超过了音轨时长"
        effectiveEnd != null && effectiveEnd <= start -> "终点须晚于起点"
        else -> null
    }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text("裁剪音轨") },
        text = {
            Column(
                Modifier.fillMaxWidth().verticalScroll(rememberScrollState()),
                verticalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                Text(track.title, style = MaterialTheme.typography.titleMedium,
                    maxLines = 2, overflow = TextOverflow.Ellipsis)
                val subtitle = if (duration != null) "原时长 ${previewClock(duration)}"
                    else "时长待获取，可直接输入起止秒数"
                Text(subtitle, style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant)
                if (duration != null) {
                    val first = ((start ?: 0.0) / duration).toFloat().coerceIn(0f, 1f)
                    val last = ((end ?: duration) / duration).toFloat().coerceIn(first, 1f)
                    RangeSlider(
                        value = first..last,
                        onValueChange = {
                            startText = secondsText(duration * it.start)
                            endText = if (it.endInclusive == 1f) "" else secondsText(duration * it.endInclusive)
                        },
                        modifier = Modifier.fillMaxWidth().semantics { contentDescription = "裁剪起点和终点" },
                    )
                }
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    OutlinedTextField(
                        value = startText, onValueChange = { startText = it },
                        label = { Text("起点（秒）") }, singleLine = true,
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal),
                        modifier = Modifier.weight(1f),
                    )
                    OutlinedTextField(
                        value = endText, onValueChange = { endText = it },
                        label = { Text("终点（秒）") }, placeholder = { Text("至结尾") }, singleLine = true,
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal),
                        modifier = Modifier.weight(1f),
                    )
                }
                if (error != null) {
                    Text(error, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error)
                }
                Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                    val position = if (active) player.positionSeconds else 0.0
                    Text("播放位置  ${previewClock(position)}", modifier = Modifier.weight(1f),
                        style = MaterialTheme.typography.bodySmall)
                    TextButton(onClick = { player.toggle(track) }) {
                        Text(when {
                            active && player.error != null -> "重试试听"
                            active && player.wantsPlayback -> "暂停"
                            else -> "试听"
                        })
                    }
                }
                if (active && player.error == null && player.durationSeconds > 0) {
                    PreviewSeekBar(player)
                }
                if (active) player.error?.let {
                    Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error)
                }
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                    TextButton(
                        onClick = { startText = secondsText(player.currentSeconds()) },
                        enabled = active && player.error == null,
                        modifier = Modifier.weight(1f),
                    ) { Text("当前位置设起点") }
                    TextButton(
                        onClick = { endText = secondsText(player.currentSeconds()) },
                        enabled = active && player.error == null,
                        modifier = Modifier.weight(1f),
                    ) { Text("当前位置设终点") }
                }
                TextButton(onClick = { startText = "0"; endText = "" }) { Text("恢复整首") }
            }
        },
        confirmButton = {
            Button(
                enabled = error == null,
                onClick = {
                    if (start != null && error == null) {
                        onApply(ClipRange(start, end?.takeUnless { it == duration }))
                    }
                },
            ) { Text("应用裁剪") }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text("取消") } },
    )
}
