package com.shiyinbox.app.ui

import android.content.Context
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Slider
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.findViewTreeLifecycleOwner
import androidx.media3.common.AudioAttributes
import androidx.media3.common.C
import androidx.media3.common.MediaItem
import androidx.media3.common.PlaybackException
import androidx.media3.common.Player
import androidx.media3.common.util.UnstableApi
import androidx.media3.datasource.HttpDataSource
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.exoplayer.source.DefaultMediaSourceFactory
import java.util.Locale
import kotlinx.coroutines.delay

@androidx.annotation.OptIn(UnstableApi::class)
internal class PreviewPlayer(private val context: Context) {
    private val sources = PreviewSources()
    private var engine: ExoPlayer? = null

    var track by mutableStateOf<UiTrack?>(null)
        private set
    var positionSeconds by mutableStateOf(0.0)
        private set
    var durationSeconds by mutableStateOf(0.0)
        private set
    var isPlaying by mutableStateOf(false)
        private set
    var wantsPlayback by mutableStateOf(false)
        private set
    var buffering by mutableStateOf(false)
        private set
    var seekable by mutableStateOf(false)
        private set
    var error by mutableStateOf<String?>(null)
        private set
    val playingKey: String? get() = if (wantsPlayback) track?.key else null

    private val listener = object : Player.Listener {
        override fun onEvents(player: Player, events: Player.Events) = refresh()

        override fun onPlayerError(error: PlaybackException) {
            val http = generateSequence<Throwable>(error) { it.cause }
                .filterIsInstance<HttpDataSource.InvalidResponseCodeException>().firstOrNull()
            this@PreviewPlayer.error = if (http != null) "试听失败 · HTTP ${http.responseCode}"
                else "试听失败 · ${error.errorCodeName}"
        }
    }

    fun toggle(item: UiTrack) {
        val current = track
        val sameSource = current != null && current.key == item.key &&
            current.mediaUrl == item.mediaUrl && current.headers == item.headers
        val player = engine
        if (sameSource && error == null && player != null) {
            if (wantsPlayback) player.pause() else {
                if (player.playbackState == Player.STATE_ENDED) player.seekToDefaultPosition()
                player.play()
            }
            return
        }

        clear()
        track = item
        durationSeconds = item.durationSeconds.takeIf { it.isFinite() && it > 0 } ?: 0.0
        if (item.mediaUrl.isBlank()) {
            error = "这首音轨没有试听地址"
            return
        }
        try {
            val active = engine ?: ExoPlayer.Builder(context).build().also {
                engine = it
                it.setAudioAttributes(AudioAttributes.DEFAULT, true)
                it.setHandleAudioBecomingNoisy(true)
                it.trackSelectionParameters = it.trackSelectionParameters.buildUpon()
                    .setTrackTypeDisabled(C.TRACK_TYPE_VIDEO, true).build()
                it.addListener(listener)
            }
            val dataSource = sources.forTrack(item)
            val source = DefaultMediaSourceFactory(dataSource)
                .createMediaSource(MediaItem.fromUri(item.mediaUrl))
            active.setMediaSource(source)
            active.prepare()
            active.play()
            refresh()
        } catch (failure: RuntimeException) {
            engine?.stop()
            error = "无法打开试听音源 · ${failure.javaClass.simpleName}"
        }
    }

    fun pause() { engine?.pause() }

    fun refresh() {
        val player = engine ?: return
        positionSeconds = player.currentPosition.coerceAtLeast(0L) / 1000.0
        durationSeconds = player.duration.takeIf { it > 0L }?.div(1000.0)
            ?: track?.durationSeconds?.takeIf { it.isFinite() && it > 0 } ?: 0.0
        isPlaying = player.isPlaying
        buffering = player.playbackState == Player.STATE_BUFFERING
        wantsPlayback = error == null && player.playWhenReady &&
            player.playbackState != Player.STATE_ENDED && player.playbackState != Player.STATE_IDLE
        seekable = player.isCurrentMediaItemSeekable
    }

    fun currentSeconds(): Double {
        refresh()
        return positionSeconds
    }

    fun seek(seconds: Double) {
        if (!seekable || !seconds.isFinite() || durationSeconds <= 0) return
        engine?.seekTo((seconds.coerceIn(0.0, durationSeconds) * 1000.0).toLong())
        refresh()
    }

    fun clear() {
        engine?.pause()
        engine?.stop()
        engine?.clearMediaItems()
        track = null
        error = null
        isPlaying = false
        wantsPlayback = false
        buffering = false
        seekable = false
        positionSeconds = 0.0
        durationSeconds = 0.0
    }

    fun release() {
        engine?.removeListener(listener)
        engine?.release()
        engine = null
    }
}

@Composable
internal fun rememberPreviewPlayer(): PreviewPlayer {
    val context = LocalContext.current.applicationContext
    val player = remember(context) { PreviewPlayer(context) }
    val owner = LocalView.current.findViewTreeLifecycleOwner()
    DisposableEffect(owner, player) {
        val observer = LifecycleEventObserver { _, event ->
            if (event == Lifecycle.Event.ON_STOP) player.pause()
        }
        owner?.lifecycle?.addObserver(observer)
        onDispose { owner?.lifecycle?.removeObserver(observer) }
    }
    DisposableEffect(player) { onDispose { player.release() } }
    LaunchedEffect(player, player.isPlaying) {
        while (player.isPlaying) {
            player.refresh()
            delay(250)
        }
    }
    return player
}

internal fun previewClock(seconds: Double): String {
    val total = seconds.takeIf { it.isFinite() && it > 0 }?.toLong() ?: 0L
    return if (total >= 3600L) String.format(Locale.ROOT, "%d:%02d:%02d", total / 3600, total / 60 % 60, total % 60)
    else String.format(Locale.ROOT, "%d:%02d", total / 60, total % 60)
}

@Composable
internal fun MiniPlayerBar(
    player: PreviewPlayer,
    onTrim: (UiTrack) -> Unit,
    modifier: Modifier = Modifier,
) {
    val track = player.track
    Surface(modifier = modifier.fillMaxWidth(), tonalElevation = 2.dp) {
        Column(Modifier.padding(horizontal = 16.dp, vertical = 4.dp)) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                val action = when {
                    player.error != null -> "重试试听"
                    player.wantsPlayback -> "暂停试听"
                    else -> "播放试听"
                }
                IconButton(
                    enabled = track != null,
                    onClick = { track?.let(player::toggle) },
                    modifier = Modifier.semantics { contentDescription = action },
                ) {
                    val color = MaterialTheme.colorScheme.onPrimaryContainer
                    Box(
                        Modifier.size(38.dp).background(MaterialTheme.colorScheme.primaryContainer, RoundedCornerShape(12.dp)),
                        contentAlignment = Alignment.Center,
                    ) {
                        if (player.buffering && player.wantsPlayback) {
                            CircularProgressIndicator(Modifier.size(22.dp), strokeWidth = 2.dp, color = color)
                        } else Canvas(Modifier.size(18.dp)) {
                            val w = size.width
                            val h = size.height
                            if (player.wantsPlayback) {
                                drawRect(color, Offset(w * .17f, h * .12f), Size(w * .22f, h * .76f))
                                drawRect(color, Offset(w * .61f, h * .12f), Size(w * .22f, h * .76f))
                            } else {
                                drawPath(Path().apply {
                                    moveTo(w * .25f, h * .08f)
                                    lineTo(w * .9f, h * .5f)
                                    lineTo(w * .25f, h * .92f)
                                    close()
                                }, color)
                            }
                        }
                    }
                }
                Column(Modifier.weight(1f)) {
                    Text(track?.title ?: "音轨试听", style = MaterialTheme.typography.titleSmall,
                        maxLines = 1, overflow = TextOverflow.Ellipsis)
                    val error = player.error
                    Text(
                        text = error ?: if (track == null) "从队列选择音轨播放"
                            else "${previewClock(player.positionSeconds)} / ${if (player.durationSeconds > 0) previewClock(player.durationSeconds) else "待获取"}",
                        style = MaterialTheme.typography.labelSmall,
                        fontFamily = if (track != null && error == null) FontFamily.Monospace else null,
                        color = if (error == null) MaterialTheme.colorScheme.onSurfaceVariant else MaterialTheme.colorScheme.error,
                        maxLines = 2, overflow = TextOverflow.Ellipsis,
                    )
                }
                if (track != null) TextButton(onClick = { onTrim(track) }) { Text("裁剪") }
            }
            if (track != null && player.durationSeconds > 0 && player.error == null) {
                PreviewSeekBar(player)
            }
        }
    }
}

@Composable
internal fun PreviewSeekBar(player: PreviewPlayer) {
    val total = player.durationSeconds
    if (total <= 0) return
    var dragFraction by remember(player.track?.key) { mutableStateOf<Float?>(null) }
    Slider(
        value = dragFraction ?: (player.positionSeconds / total).toFloat().coerceIn(0f, 1f),
        onValueChange = { dragFraction = it },
        onValueChangeFinished = {
            dragFraction?.let { player.seek(it * total) }
            dragFraction = null
        },
        enabled = player.seekable,
        modifier = Modifier.fillMaxWidth().semantics { contentDescription = "试听进度" },
    )
}
