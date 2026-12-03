(() => {
  "use strict";

  const escapeHTML = (value) => String(value ?? "").replace(/[&<>"']/g, char =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[char]);
  const round = value => Math.round(value * 1000) / 1000;

  function seconds(value) {
    if (typeof value !== "number" && typeof value !== "string") return null;
    const input = String(value).trim();
    if (!/^\d+(?::\d{1,2}){0,2}(?:\.\d+)?$/.test(input)) return null;
    const number = input.split(":").reduce((total, part) => total * 60 + Number(part), 0);
    return Number.isFinite(number) ? round(number) : null;
  }

  function timeLabel(value) {
    if (value === null) return "末尾";
    const total = Math.max(0, Math.floor(value));
    const h = Math.floor(total / 3600);
    const m = Math.floor(total / 60) % 60;
    const s = String(total % 60).padStart(2, "0");
    return h ? h + ":" + String(m).padStart(2, "0") + ":" + s : m + ":" + s;
  }

  function localCover(value, trackId) {
    if (typeof value !== "string" || !value.trim()) return "";
    if (/^data:image\/(?:png|gif|jpe?g|webp|avif);base64,/i.test(value)) return value;
    try {
      const url = new URL(value, document.baseURI);
      if (!/^https?:$/.test(url.protocol) || url.username || url.password) return "";
      return url.origin === location.origin ? url.href : "/api/cover?track_id=" + encodeURIComponent(trackId);
    } catch {
      return "";
    }
  }

  function labelOf(value) {
    if (typeof value === "string" || typeof value === "number") return String(value);
    return String(value?.title || value?.name || value?.nickname || value?.message || "");
  }

  function platformOf(value, source) {
    const name = (labelOf(value) + " " + labelOf(source)).toLowerCase();
    if (/bilibili|b23\.tv|b站|哔哩|^bili\b/.test(name)) return ["bili", "哔哩哔哩"];
    if (/douyin|抖音|iesdouyin/.test(name)) return ["dy", "抖音"];
    if (/xiaohongshu|小红书|xhs|xhslink|rednote/.test(name)) return ["xhs", "小红书"];
    return ["other", labelOf(value) || "音频"];
  }

  function parseChapters(raw, duration) {
    if (!Array.isArray(raw)) return [];
    const chapters = raw.map((entry, index) => ({
      title: labelOf(entry?.title || entry?.name) || "章节 " + (index + 1),
      start: seconds(entry?.start_sec ?? entry?.start_time ?? entry?.start),
      end: seconds(entry?.end_sec ?? entry?.end_time ?? entry?.end),
      checked: false
    })).filter(chapter => chapter.start !== null).sort((a, b) => a.start - b.start);
    return chapters.filter((chapter, i) => {
      const bounds = [chapter.end, chapters[i + 1]?.start, duration]
        .filter(value => typeof value === "number" && value > chapter.start);
      chapter.end = bounds.length ? Math.min(...bounds) : null;
      return duration === null || chapter.start < duration;
    });
  }

  function normalize(raw, inherited) {
    const id = raw.track_id ?? raw.id;
    const duration = seconds(raw.duration_sec ?? raw.duration_seconds ?? raw.duration) || null;
    const [platformKey, platform] = platformOf(raw.platform || inherited.platform,
      raw.webpage_url || raw.source_url || raw.url || id);
    const title = labelOf(raw.title || raw.name || raw.filename) || "未命名音频";
    return {
      id, title, duration, platformKey, platform,
      filename: labelOf(raw.filename || raw.export_name) || title,
      author: labelOf(raw.author || raw.uploader || raw.artist || raw.owner),
      collection: labelOf(raw.group_title || raw.collection || raw.collection_name || raw.collection_title ||
        raw.playlist_title || raw.album || inherited.collection),
      cover: localCover(raw.cover_url || raw.cover || raw.thumbnail, id),
      chapters: parseChapters(raw.chapters, duration),
      checked: true, split: false, showChapters: false, showTrim: false, start: 0, end: null
    };
  }

  function parseResult(payload, onTrack, onError) {
    const error = (entry, context) => {
      const source = labelOf(entry?.url || entry?.source_url || entry?.input || context.source);
      const platform = labelOf(entry?.platform || context.platform);
      const message = (typeof entry === "string" ? entry : labelOf(entry?.message || entry?.error || entry?.reason))
        || "请检查分享链接后重试。";
      const detail = labelOf(entry?.detail) || [
        source && "[链接] " + source, platform && "[平台] " + platform, "[解析] " + message
      ].filter(Boolean).join("\n");
      onError({ source, platform, message, detail, expanded: false });
    };
    function visit(node, context = {}) {
      if (!node || typeof node !== "object") return;
      if (Array.isArray(node)) {
        node.forEach(entry => visit(entry, context));
        return;
      }
      const inherited = {
        collection: node.group_title || node.collection_name || node.collection_title || node.collection ||
          node.playlist_title || context.collection,
        platform: node.platform || context.platform,
        source: node.input || node.url || node.source_url || context.source
      };
      if (node.errors) {
        const entries = Array.isArray(node.errors) ? node.errors : [node.errors];
        entries.forEach(entry => error(entry, inherited));
      }
      if (node.error || node.ok === false || node.success === false || node.status === "error") {
        error(node, inherited);
        return;
      }
      const children = node.tracks ?? node.results ?? node.items ?? node.data ?? node.track;
      if (Array.isArray(children) || (children && typeof children === "object")) {
        visit(children, inherited);
        return;
      }
      const id = node.track_id ?? node.id;
      if ((typeof id === "string" && id.trim()) || (typeof id === "number" && Number.isFinite(id))) {
        onTrack(normalize(node, inherited));
      } else if (node.title || node.name || node.message) {
        error(node.message ? node : "解析结果缺少曲目标识。", inherited);
      }
    }
    visit(payload);
  }

  function chapterBounds(track, chapter) {
    const start = Math.max(track.start, chapter.start);
    const ends = [track.end, chapter.end, track.duration].filter(value => value !== null);
    const end = ends.length ? Math.min(...ends) : null;
    return { start, end, available: end === null || end > start };
  }

  function exportItems(track) {
    const item = (name, start, end) => {
      const title = name.trim() || track.title;
      return { track_id: track.id, filename: title, title, group_title: track.collection,
        start_sec: start, end_sec: end };
    };
    if (!track.split) return track.checked ? [item(track.filename, track.start, track.end)] : [];
    return track.chapters.flatMap(chapter => {
      const bounds = chapterBounds(track, chapter);
      return chapter.checked && bounds.available
        ? [item(chapter.filename || chapter.title, bounds.start, bounds.end)] : [];
    });
  }

  function create({ root, onChange, onPreview, getPosition, notify, icon }) {
    const tracks = new Map();
    const errors = [];
    let nextKey = 0;
    let playing = null;
    let active = false;

    function isPlaying(track) {
      return active && String(playing) === String(track.id);
    }

    function rowStatus(track) {
      if (!track.split) return { some: track.checked, all: track.checked };
      const available = track.chapters.filter(chapter => chapterBounds(track, chapter).available);
      return { some: available.some(chapter => chapter.checked),
        all: available.length > 0 && available.every(chapter => chapter.checked) };
    }

    function counts() {
      let selected = 0;
      let duration = 0;
      let allSelected = tracks.size > 0;
      for (const track of tracks.values()) {
        const items = exportItems(track);
        selected += items.length;
        for (const item of items) {
          duration += Math.max(0, (item.end_sec ?? track.duration ?? item.start_sec) - item.start_sec);
        }
        if (!rowStatus(track).all) allSelected = false;
      }
      return { total: tracks.size, selected, duration: round(duration), errors: errors.length, allSelected };
    }

    function selection() {
      return [...tracks.values()].flatMap(exportItems);
    }

    const esc = escapeHTML;
    const checked = value => value ? " checked" : "";

    function previewMarkup(track) {
      return icon(isPlaying(track) ? "pause" : "play", 15) + (isPlaying(track) ? "暂停" : "试听");
    }

    function chapterMarkup(track) {
      const controls = '<div class="q-panel-head"><strong>' + icon("list", 16) +
        '章节拆分</strong><div class="q-inline-actions"><button type="button" data-do="whole">选整首</button>' +
        '<button type="button" data-do="all-chapters">全选章节</button></div></div>';
      const items = track.chapters.map((chapter, index) => {
        const bounds = chapterBounds(track, chapter);
        return '<div class="q-chapter" data-chapter="' + index + '"><input class="q-check" type="checkbox" ' +
          'data-do="select-chapter" aria-label="选择章节 ' + esc(chapter.title) + '"' +
          checked(track.split && chapter.checked && bounds.available) + (bounds.available ? "" : " disabled") + '>' +
          '<input type="text" class="q-name q-chapter-name" data-do="chapter-name" aria-label="章节导出文件名" value="' +
          esc(chapter.filename ?? chapter.title) + '">' +
          '<span class="q-time">' + (bounds.available ? timeLabel(bounds.start) + ' – ' +
            timeLabel(bounds.end) : "裁剪范围外") + '</span></div>';
      }).join("");
      return '<section class="q-panel q-chapters" aria-label="章节拆分">' + controls + items + '</section>';
    }

    function trimMarkup(track) {
      const end = track.end ?? track.duration;
      const field = (isEnd) => {
        const which = isEnd ? "end" : "start";
        const text = isEnd ? "终点" : "起点";
        const value = isEnd ? end : track.start;
        return '<div class="q-time-field"><label><span>' + text + '</span><span class="q-number"><input ' +
          'type="number" step="any" min="0" ' + (track.duration !== null ? 'max="' + track.duration + '" ' : "") +
          'data-do="time-' + which + '" value="' + (value ?? "") + '" placeholder="末尾" aria-label="裁剪' +
          text + '（秒）"><span>秒</span></span></label><button type="button" class="q-set-time" data-do="current-' +
          which + '">从播放位置设为' + text + '</button></div>';
      };
      const ranges = track.duration === null ? "" : '<div class="q-ranges">' +
        '<div class="q-range-track"><i></i></div>' + ["start", "end"].map(which =>
          '<input type="range" min="0" max="' + track.duration + '" step="any" data-do="range-' + which +
          '" value="' + (which === "start" ? track.start : end) + '" aria-label="拖动裁剪' +
          (which === "start" ? "起点" : "终点") + '">').join("") + '</div>';
      return '<section class="q-panel q-trim" aria-label="头尾裁剪"><div class="q-panel-head"><strong>' +
        icon("scissors", 16) + '头尾裁剪</strong><button type="button" class="q-reset" data-do="reset-trim">重置</button></div>' +
        ranges + '<div class="q-time-fields">' + field(false) + field(true) + '</div></section>';
    }

    function trackMarkup(track) {
      const status = rowStatus(track);
      const cover = '<div class="q-cover q-' + track.platformKey + '">' + icon("music", 24) +
        (track.cover ? '<img src="' + esc(track.cover) + '" alt="" loading="lazy" decoding="async">' : "") + '</div>';
      const chapters = track.chapters.length ? '<button type="button" data-do="chapters" aria-expanded="' +
        track.showChapters + '" class="q-action">' + icon("list", 15) + '章节 ' + track.chapters.length + '</button>' : "";
      return '<article class="q-row" data-key="' + track.key + '"><div class="q-main"><input type="checkbox" ' +
        'class="q-check q-track-check" data-do="select" aria-label="选择 ' + esc(track.title) + '"' +
        checked(status.all) + '>' + cover +
        '<div class="q-info"><div class="q-name-line"><input class="q-name" data-do="name" aria-label="导出文件名" ' +
        'title="点击编辑导出文件名" value="' + esc(track.filename) + '"><button class="q-edit" data-do="edit" ' +
        'type="button" aria-label="编辑导出文件名">' + icon("pencil", 12) + '</button></div><div class="q-meta">' +
        '<span class="q-badge q-' + track.platformKey + '">' + esc(track.platform) + '</span>' +
        (track.author ? '<span class="q-author">' + esc(track.author) + '</span>' : "") +
        '<span class="q-duration">' + icon("clock", 12) + (track.duration === null ? "时长未知" : timeLabel(track.duration)) +
        '</span></div></div><div class="q-actions"><button type="button" data-do="preview" class="q-action"' +
        ' aria-pressed="' + isPlaying(track) + '">' + previewMarkup(track) + '</button>' + chapters +
        '<button type="button" data-do="trim" class="q-action" aria-expanded="' + track.showTrim + '">' +
        icon("scissors", 15) + '裁剪</button></div></div>' + (track.showTrim ? trimMarkup(track) : "") +
        (track.showChapters ? chapterMarkup(track) : "") + '</article>';
    }

    function errorMarkup(error, index) {
      const [platformKey, platform] = platformOf(error.platform, error.source);
      const label = (platformKey === "other" ? "" : platform) + "解析失败";
      const detailId = "queue-error-detail-" + index;
      return '<div class="q-error" data-error="' + index + '">' + icon("alert", 17) +
        '<p class="q-error-summary" role="status"><strong>' + label + '</strong> · ' + esc(error.message) + '</p>' +
        '<div class="q-error-actions"><button type="button" class="q-action" data-do="toggle-error" ' +
        'aria-controls="' + detailId + '" aria-expanded="' + error.expanded + '">' +
        (error.expanded ? "收起详情" : "展开详情") + '</button>' +
        '<button type="button" class="q-action" data-do="copy-error">复制错误</button></div>' +
        '<pre class="q-error-detail" id="' + detailId + '"' + (error.expanded ? "" : " hidden") + '>' +
        esc(error.detail) + '</pre></div>';
    }

    function refreshTrim(row, track) {
      const ranges = row.querySelector(".q-ranges");
      if (ranges) {
        const end = track.end ?? track.duration;
        ranges.style.setProperty("--q-start", (100 * track.start / track.duration) + "%");
        ranges.style.setProperty("--q-end", (100 * end / track.duration) + "%");
        ranges.querySelector('[data-do="range-start"]').value = track.start;
        ranges.querySelector('[data-do="range-end"]').value = end;
      }
      const startInput = row.querySelector('[data-do="time-start"]');
      const endInput = row.querySelector('[data-do="time-end"]');
      if (startInput) startInput.value = track.start;
      if (endInput) endInput.value = track.end ?? track.duration ?? "";
      const trackCheck = row.querySelector(".q-track-check");
      const status = rowStatus(track);
      trackCheck.checked = status.all;
      trackCheck.indeterminate = status.some && !status.all;
      for (const chapterRow of row.querySelectorAll("[data-chapter]")) {
        const chapter = track.chapters[Number(chapterRow.dataset.chapter)];
        const bounds = chapterBounds(track, chapter);
        const box = chapterRow.querySelector(".q-check");
        box.disabled = !bounds.available;
        box.checked = track.split && chapter.checked && bounds.available;
        chapterRow.querySelector(".q-time").textContent = bounds.available
          ? timeLabel(bounds.start) + " – " + timeLabel(bounds.end) : "裁剪范围外";
      }
    }

    function render() {
      const focused = root.contains(document.activeElement) ? document.activeElement : null;
      const key = focused?.closest("[data-key]")?.dataset.key;
      const chapter = focused?.closest("[data-chapter]")?.dataset.chapter;
      const action = focused?.dataset.do;
      const groups = new Map();
      tracks.forEach(track => {
        if (!groups.has(track.collection)) groups.set(track.collection, []);
        groups.get(track.collection).push(track);
      });
      root.innerHTML = [...groups].map(([name, items]) =>
        '<div class="q-group">' + (name ? '<div class="q-group-title">' + icon("disc", 15) +
          '<span>' + esc(name) + '</span><small>' + items.length + ' 首</small></div>' : "") +
        items.map(trackMarkup).join("") + '</div>').join("") +
        errors.map(errorMarkup).join("");
      root.querySelectorAll("[data-key]").forEach(row => refreshTrim(row, tracks.get(row.dataset.key)));
      if (key && action) {
        const selector = '[data-key="' + key + '"] ' + (chapter !== undefined ? '[data-chapter="' + chapter + '"] ' : "") +
          '[data-do="' + action + '"]';
        root.querySelector(selector)?.focus({ preventScroll: true });
      }
    }

    function changed() {
      render();
      onChange();
    }

    function add(payload) {
      const ids = new Set([...tracks.values()].map(track => String(track.id)));
      const before = tracks.size;
      const beforeErrors = errors.length;
      parseResult(payload, track => {
        if (ids.has(String(track.id))) return;
        ids.add(String(track.id));
        track.key = String(++nextKey);
        tracks.set(track.key, track);
      }, error => errors.push(error));
      changed();
      return { added: tracks.size - before, errors: errors.length - beforeErrors };
    }

    function setChecked(track, value) {
      if (!track.split) track.checked = value;
      else track.chapters.forEach(chapter => { chapter.checked = value; });
    }

    function selectAll(value = true) {
      tracks.forEach(track => setChecked(track, Boolean(value)));
      changed();
    }

    function invert() {
      tracks.forEach(track => {
        if (track.split) track.chapters.forEach(chapter => { chapter.checked = !chapter.checked; });
        else track.checked = !track.checked;
      });
      changed();
    }

    function setTrim(track, which, value, clamp) {
      const max = track.end ?? track.duration;
      if (which === "end" && value === null) {
        track.end = null;
        return true;
      }
      if (value === null || !Number.isFinite(value) || value < 0) return false;
      if (clamp) {
        if (which === "start" && max !== null) value = Math.min(value, Math.max(0, max - 0.001));
        if (which === "end") value = Math.max(value, track.start + 0.001);
      }
      value = round(value);
      if (track.duration !== null && value > track.duration) return false;
      if (which === "start") {
        if (max !== null && value >= max) return false;
        track.start = value;
      } else {
        if (value <= track.start) return false;
        track.end = value;
      }
      return true;
    }

    function context(target) {
      const row = target.closest("[data-key]");
      const track = tracks.get(row?.dataset.key);
      const chapterEl = target.closest("[data-chapter]");
      return { row, track, chapter: chapterEl && track?.chapters[Number(chapterEl.dataset.chapter)] };
    }

    root.addEventListener("error", event => {
      if (event.target.matches?.(".q-cover img")) event.target.remove();
    }, true);

    root.addEventListener("input", event => {
      const el = event.target;
      const { row, track, chapter } = context(el);
      if (!track) return;
      const action = el.dataset.do;
      if (action === "name") track.filename = el.value;
      if (action === "chapter-name") chapter.filename = el.value;
      if (action === "range-start" || action === "range-end") {
        setTrim(track, action.slice(6), Number(el.value), true);
        refreshTrim(row, track);
        onChange();
      }
    });

    root.addEventListener("change", event => {
      const el = event.target;
      const { track, chapter, row } = context(el);
      if (!track) return;
      switch (el.dataset.do) {
        case "select": setChecked(track, el.checked); break;
        case "select-chapter":
          track.split = true;
          chapter.checked = el.checked;
          break;
        case "time-start":
        case "time-end": {
          const which = el.dataset.do.slice(5);
          const value = el.value === "" && which === "start" ? 0 : seconds(el.value);
          if (el.validity.badInput || !setTrim(track, which, value, false)) {
            notify("起点需早于终点，且两个时间均须在音频时长内。");
          }
          refreshTrim(row, track);
          onChange();
          return;
        }
        case "range-start":
        case "range-end": return;
        case "name":
          el.value = track.filename = el.value.trim() || track.title;
          return;
        case "chapter-name":
          el.value = chapter.filename = el.value.trim() || chapter.title;
          return;
        default: return;
      }
      changed();
    });

    root.addEventListener("keydown", event => {
      if (event.key === "Enter" && event.target.matches('input[type="text"],input[type="number"],input.q-name')) {
        event.preventDefault();
        event.target.blur();
      }
    });

    root.addEventListener("click", event => {
      const button = event.target.closest("button[data-do]");
      if (!button) return;
      const card = button.closest("[data-error]");
      if (card) {
        const error = errors[Number(card.dataset.error)];
        if (button.dataset.do === "toggle-error") {
          error.expanded = !error.expanded;
          card.querySelector("pre").hidden = !error.expanded;
          button.setAttribute("aria-expanded", String(error.expanded));
          button.textContent = error.expanded ? "收起详情" : "展开详情";
        } else if (button.dataset.do === "copy-error") {
          copyError(error);
        }
        return;
      }
      const { track, row } = context(button);
      if (!track) return;
      switch (button.dataset.do) {
        case "preview":
          onPreview({ id: track.id, title: track.filename.trim() || track.title, author: track.author,
            cover: track.cover, duration: track.duration, platform: track.platform });
          return;
        case "edit":
          row.querySelector('[data-do="name"]').select();
          return;
        case "chapters": track.showChapters = !track.showChapters; break;
        case "trim": track.showTrim = !track.showTrim; break;
        case "whole":
          track.split = false;
          track.checked = true;
          track.chapters.forEach(chapter => { chapter.checked = false; });
          break;
        case "all-chapters":
          track.split = true;
          setChecked(track, true);
          break;
        case "reset-trim": track.start = 0; track.end = null; break;
        case "current-start":
        case "current-end": {
          const position = getPosition(track.id);
          if (!Number.isFinite(position) || position < 0) {
            notify("请先试听这首音频，再从当前播放位置设置时间。");
            return;
          }
          if (!setTrim(track, button.dataset.do.slice(8), position, false)) {
            notify("所选位置超出范围，请确保起点早于终点。");
            return;
          }
          break;
        }
        default: return;
      }
      changed();
      if (button.dataset.do === "trim" && track.showTrim) {
        root.querySelector('[data-key="' + track.key + '"] .q-trim')?.scrollIntoView({ block: "nearest" });
      }
    });

    async function copyError(error) {
      const text = ["链接：" + (error.source || "未识别"), "错误提示：" + error.message, error.detail].join("\n");
      try {
        await navigator.clipboard.writeText(text);
        notify("已复制错误信息。");
      } catch {
        notify("复制失败，请展开详情后手动复制。", "error");
      }
    }

    return {
      add, selection, counts, selectAll, invert,
      clear() { tracks.clear(); errors.length = 0; changed(); },
      setPlaying(trackId, isActive) {
        playing = trackId;
        active = isActive;
        for (const button of root.querySelectorAll('[data-do="preview"]')) {
          const { track } = context(button);
          button.innerHTML = previewMarkup(track);
          button.setAttribute("aria-pressed", String(isPlaying(track)));
        }
      }
    };
  }

  window.QueueUI = { create };
})();

