(() => {
  "use strict";

  function formatTime(seconds) {
    const value = Math.max(0, Math.floor(Number(seconds) || 0));
    const minutes = Math.floor(value / 60);
    const tail = String(value % 60).padStart(2, "0");
    if (minutes < 60) return minutes + ":" + tail;
    return Math.floor(minutes / 60) + ":" + String(minutes % 60).padStart(2, "0") + ":" + tail;
  }

  function create({ icon, notify, onState }) {
    const panel = document.createElement("section");
    panel.className = "mini-player";
    panel.hidden = true;
    panel.setAttribute("aria-label", "试听播放器");
    panel.innerHTML = `<div class="shell mini-player__bar">
      <div class="mini-player__heading">
        <div class="mini-player__art" aria-hidden="true">
          <svg width="30" height="30" viewBox="0 0 32 32" fill="none" focusable="false">
            <circle cx="16" cy="16" r="15" fill="#244741"/>
            <g stroke="#42665E" stroke-width=".7"><circle cx="16" cy="16" r="12.5"/><circle cx="16" cy="16" r="10"/><circle cx="16" cy="16" r="7.5"/></g>
            <path d="M5.7 12.1a11 11 0 0 1 6.4-6.4m14.1 14.2a11 11 0 0 1-6.3 6.3" stroke="#8BA79C" stroke-width="1.15" stroke-linecap="round"/>
            <circle cx="16" cy="16" r="5.4" fill="#88DCB0"/><circle cx="16" cy="16" r="1.35" fill="#284740"/>
          </svg>
        </div>
        <div class="mini-player__info">
          <strong class="mini-player__title"></strong>
          <span class="mini-player__artist"></span>
        </div>
      </div>
      <div class="mini-player__controls">
        <button type="button" class="mini-player__button mini-player__toggle"></button>
        <span class="mini-player__status" role="status"></span>
      </div>
      <div class="mini-player__progress">
        <input type="range" class="mini-player__range mini-player__seek" min="0" max="1" step="0.1" value="0" aria-label="试听进度" disabled>
        <div class="mini-player__times"><span class="mini-player__elapsed">0:00</span><span class="mini-player__duration">--:--</span></div>
      </div>
      <div class="mini-player__volume-controls">
        <button type="button" class="mini-player__button mini-player__mute"></button>
        <input type="range" class="mini-player__range mini-player__volume" min="0" max="100" value="80" aria-label="试听音量">
      </div>
      <button type="button" class="mini-player__button mini-player__close" aria-label="关闭试听" title="关闭试听">${icon("x", 17)}</button>
    </div>`;
    document.getElementById("export-dock").before(panel);

    const find = (part) => panel.querySelector(".mini-player__" + part);
    const art = find("art");
    const title = find("title");
    const artist = find("artist");
    const seek = find("seek");
    const elapsed = find("elapsed");
    const duration = find("duration");
    const toggle = find("toggle");
    const status = find("status");
    const volume = find("volume");
    const mute = find("mute");
    let audio = null;
    let track = null;
    let editingSeek = false;
    let volumeBeforeMute = 80;
    let opener = null;
    let playbackError = false;

    function setButton(button, graphic, label, size) {
      if (button.title === label) return;
      button.title = label;
      button.setAttribute("aria-label", label);
      button.innerHTML = icon(graphic, size);
    }

    function setLevel(range) {
      const percent = Math.min(100, Math.max(0, 100 * Number(range.value) / (Number(range.max) || 1)));
      range.style.setProperty("--mini-level", percent + "%");
    }

    function syncVolume() {
      const level = Number(volume.value);
      if (audio) audio.volume = level / 100;
      if (level > 0) volumeBeforeMute = level;
      setLevel(volume);
      volume.setAttribute("aria-valuetext", level + "%");
      setButton(mute, level > 0 ? "volume-2" : "volume-x", level > 0 ? "静音" : "恢复音量", 16);
    }

    function totalSeconds() {
      const value = audio && audio.duration;
      if (Number.isFinite(value) && value > 0) return value;
      const fallback = Number(track && track.duration);
      return Number.isFinite(fallback) && fallback > 0 ? fallback : 0;
    }

    function refreshTime() {
      const total = totalSeconds();
      seek.max = String(total || 1);
      seek.disabled = !audio || audio.readyState < 1 || !total || playbackError;
      if (!editingSeek) seek.value = String(Math.min(total, (audio && audio.currentTime) || 0));
      const current = editingSeek ? Number(seek.value) : (audio && audio.currentTime) || 0;
      elapsed.textContent = formatTime(current);
      duration.textContent = total ? formatTime(total) : "--:--";
      seek.setAttribute("aria-valuetext", total ? formatTime(current) + " / " + formatTime(total) : formatTime(current));
      setLevel(seek);
    }

    function showState(message) {
      const active = Boolean(audio && !audio.paused && !audio.ended && !playbackError);
      setButton(toggle, active ? "pause" : "play", active ? "暂停试听" : "播放试听", 16);
      if (message !== status.textContent) status.textContent = message;
      if (track) onState(track.id, active, message, track.title);
    }

    function failPlayback() {
      if (playbackError || !audio) return;
      playbackError = true;
      refreshTime();
      showState("试听失败");
      notify("试听流未能播放，请检查来源后重试。", "error");
    }

    function release() {
      art.querySelector("img")?.remove();
      const previousAudio = audio;
      const previousTrack = track;
      audio = null;
      track = null;
      if (previousAudio) {
        previousAudio.pause();
        previousAudio.removeAttribute("src");
        previousAudio.load();
      }
      if (previousTrack) onState(previousTrack.id, false, "待机", "");
      editingSeek = false;
      playbackError = false;
    }

    async function start(media) {
      try {
        await media.play();
      } catch (error) {
        if (audio !== media || error.name === "AbortError") return;
        if (error.name === "NotAllowedError") {
          showState("点击播放");
          return;
        }
        failPlayback();
      }
    }

    function loadTrack(nextTrack) {
      release();
      track = nextTrack;
      if (nextTrack.cover) {
        const image = new Image();
        image.alt = "";
        image.hidden = true;
        image.onload = () => { image.hidden = false; };
        image.onerror = () => image.remove();
        art.append(image);
        image.src = nextTrack.cover;
      }
      const media = new Audio();
      audio = media;
      media.preload = "metadata";
      title.textContent = nextTrack.title || "未命名音频";
      title.title = title.textContent;
      artist.textContent = nextTrack.author || "音频试听";
      syncVolume();
      refreshTime();
      showState("正在加载");
      const listen = (name, handler) => media.addEventListener(name, () => {
        if (audio === media) handler();
      });
      ["loadedmetadata", "durationchange", "timeupdate", "seeked"].forEach((event) => listen(event, refreshTime));
      listen("play", () => showState("正在加载"));
      listen("playing", () => showState("正在试听"));
      listen("waiting", () => { if (!media.paused) showState("正在缓冲"); });
      listen("pause", () => { if (!playbackError) showState(media.ended ? "已播完" : "已暂停"); });
      listen("ended", () => showState("已播完"));
      listen("error", failPlayback);
      media.src = "/api/stream?track_id=" + encodeURIComponent(String(nextTrack.id));
      start(media);
    }

    function togglePlay() {
      if (!audio || !track) return;
      if (playbackError) {
        loadTrack(track);
      } else if (audio.paused || audio.ended) {
        start(audio);
      } else {
        audio.pause();
      }
    }

    function preview(nextTrack) {
      if (nextTrack == null || nextTrack.id == null || nextTrack.id === "") return;
      if (!panel.contains(document.activeElement)) opener = document.activeElement;
      if (panel.hidden) {
        panel.hidden = false;
        const row = opener?.closest(".q-row");
        (row?.querySelector(".q-trim") || row)?.scrollIntoView({ block: "nearest" });
      }
      if (track && String(track.id) === String(nextTrack.id)) {
        togglePlay();
      } else {
        loadTrack(nextTrack);
      }
    }

    function position(trackId) {
      if (!track || String(track.id) !== String(trackId) || !audio || playbackError || audio.readyState < 1) return null;
      return Number.isFinite(audio.currentTime) ? audio.currentTime : null;
    }

    function close() {
      const returnFocus = panel.contains(document.activeElement);
      release();
      panel.hidden = true;
      if (returnFocus && opener && opener.isConnected) opener.focus({ preventScroll: true });
      opener = null;
    }

    seek.addEventListener("input", () => {
      editingSeek = true;
      refreshTime();
    });
    seek.addEventListener("change", () => {
      editingSeek = false;
      if (audio && !seek.disabled) {
        try { audio.currentTime = Number(seek.value); }
        catch { notify("当前试听流暂时无法跳转。", "error"); }
      }
      refreshTime();
    });
    seek.addEventListener("pointercancel", () => { editingSeek = false; refreshTime(); });
    volume.addEventListener("input", syncVolume);
    mute.addEventListener("click", () => {
      volume.value = Number(volume.value) > 0 ? "0" : String(volumeBeforeMute);
      syncVolume();
    });
    toggle.addEventListener("click", togglePlay);
    find("close").addEventListener("click", close);
    panel.addEventListener("keydown", (event) => {
      if (event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        close();
      }
    });
    return { preview, position, close };
  }

  window.PlayerUI = { create };
})();
