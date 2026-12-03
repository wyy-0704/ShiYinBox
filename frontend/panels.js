(() => {
  "use strict";

  const glyphs = {
    tasks: '<path d="M12 3v12m-4-4 4 4 4-4M4 15v4a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-4"/>',
    history: '<path d="M3 11a9 9 0 1 1 2.6 7M3 4v7h7m2-5v6l4 2"/>',
    settings: '<path d="M4 7h7m5 0h4M4 17h3m5 0h8"/><circle cx="13.5" cy="7" r="2.5"/><circle cx="9.5" cy="17" r="2.5"/>',
    close: '<path d="m6 6 12 12M18 6 6 18"/>',
    folder: '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z"/>',
    refresh: '<path d="M20 8a8 8 0 0 0-14-2L3 9m0-5v5h5m-4 7a8 8 0 0 0 14 2l3-3m0 5v-5h-5"/>',
    music: '<path d="M9 17V5l11-2v12M9 9l11-2"/><ellipse cx="6" cy="18" rx="3" ry="2.5"/><ellipse cx="17" cy="16" rx="3" ry="2.5"/>',
    eye: '<path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12Z"/><circle cx="12" cy="12" r="2.5"/>',
    eyeOff: '<path d="m3 3 18 18M10.5 5.1 12 5c6.5 0 10 7 10 7a20 20 0 0 1-3.2 4M6.3 6.3A20 20 0 0 0 2 12s3.5 7 10 7a11 11 0 0 0 5.4-1.5"/>'
  };
  const views = {
    tasks: ["下载任务", "查看每首音频的导出进度"],
    history: ["下载历史", "已导出的音频记录"],
    settings: ["设置", "管理本地平台登录信息"]
  };
  const platforms = [["bilibili", "哔哩哔哩"], ["douyin", "抖音"], ["xiaohongshu", "小红书"]];
  const finished = new Set(["completed", "complete", "done", "success", "finished"]);
  const failed = new Set(["failed", "error", "cancelled", "canceled", "skipped"]);
  const statusLabels = {
    pending: "等待中", queued: "排队中", running: "处理中", processing: "处理中",
    downloading: "下载中", converting: "转换中", transcoding: "转换中", encoding: "转换中", postprocessing: "后处理中",
    failed: "失败", error: "失败", cancelled: "已取消", canceled: "已取消", skipped: "已跳过"
  };

  function el(tag, cls, text) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }
  function glyph(name, size = 19) {
    const icon = el("span", "pn-glyph");
    icon.innerHTML = '<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" width="' + size + '" height="' + size + '">' + glyphs[name] + '</svg>';
    return icon;
  }
  function button(label, cls, action, icon) {
    const node = el("button", cls);
    node.type = "button";
    if (icon) node.append(glyph(icon));
    node.append(document.createTextNode(label));
    node.addEventListener("click", action);
    return node;
  }
  function iconButton(label, action, icon) {
    const b = button("", "pn-icon-button", action, icon);
    b.title = label;
    b.setAttribute("aria-label", label);
    return b;
  }
  function emptyState(icon, title, subtitle) {
    const box = el("div", "pn-empty");
    const badge = el("span", "pn-empty-glyph");
    badge.append(glyph(icon, 26));
    box.append(badge, el("strong", "", title), el("p", "", subtitle));
    return box;
  }
  function records(payload, key) {
    const value = payload?.[key] ?? payload?.items ?? payload?.records ?? payload?.data ?? payload;
    if (Array.isArray(value)) return value;
    if (value && typeof value === "object" && Array.isArray(value[key])) return value[key];
    return [];
  }
  function configData(value) { return value?.config ?? value?.data ?? value ?? {}; }
  function folderOf(item) {
    if (item.output_dir || item.folder || item.directory) return item.output_dir || item.folder || item.directory;
    const file = item.file_path || item.output_path || item.path || item.filepath;
    if (typeof file !== "string") return "";
    const end = Math.max(file.lastIndexOf("/"), file.lastIndexOf("\\"));
    if (end < 0) return "";
    return end === 0 || file[end - 1] === ":" ? file.slice(0, end + 1) : file.slice(0, end);
  }
  function errorText(error) { return error instanceof Error ? error.message : String(error || "请求失败"); }
  function displayTime(value) {
    if (!value) return "";
    const raw = typeof value === "number" && value < 1e11 ? value * 1000 : value;
    const date = new Date(raw);
    if (Number.isNaN(date.getTime())) return String(value);
    return date.toLocaleString("zh-CN", { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", year: "numeric", hour12: false });
  }
  function create({ api, notify, onConfig, getConfig }) {
    const drawer = el("dialog", "pn-drawer");
    const head = el("header", "pn-head");
    const headIcon = el("div", "pn-head-mark");
    const title = el("h2");
    title.id = "pn-drawer-title";
    drawer.setAttribute("aria-labelledby", title.id);
    const subtitle = el("p");
    const heading = el("div", "pn-heading");
    heading.append(title, subtitle);
    head.append(headIcon, heading, iconButton("关闭抽屉", () => drawer.close(), "close"));
    const body = el("div", "pn-body");
    drawer.append(head, body);
    document.body.append(drawer);
    let view = "";
    let generation = 0;
    let taskCountHandler = () => {};
    let timer = 0;
    let polling = false;
    let pollAgain = false;
    let watching = false;
    let activeCount = 0;
    let taskCache = [];
    let haveTaskCache = false;
    let revision = "";
    let folderDialog = null;

    function note(text) {
      const n = el("p", "pn-feedback", text);
      n.setAttribute("role", "alert");
      return n;
    }
    function loading(label) {
      const n = el("p", "pn-loading", label);
      n.setAttribute("role", "status");
      return n;
    }
    function showError(error, retry) {
      const retryButton = button("重试", "pn-button", retry, "refresh");
      body.replaceChildren(note(errorText(error)), retryButton);
    }
    function summary(text, reload, label) {
      const row = el("div", "pn-summary");
      row.append(el("span", "", text), iconButton(label, reload, "refresh"));
      return row;
    }
    async function openLocation(item, target) {
      const path = folderOf(item);
      if (!path) return;
      target.disabled = true;
      try {
        await api("/api/folders/open", { method: "POST", body: { path } });
      } catch (error) {
        notify(errorText(error), "error");
      } finally { target.disabled = false; }
    }
    function locationButton(item) {
      const b = button("打开所在目录", "pn-location", (event) => openLocation(item, event.currentTarget), "folder");
      b.title = folderOf(item);
      return b;
    }
    function recordCard(item, history) {
      const card = el("article", "pn-record");
      const top = el("div", "pn-record-head");
      const marker = el("span", "pn-record-icon");
      marker.append(glyph("music", 17));
      const info = el("div", "pn-record-info");
      const file = item.file_path || item.output_path || item.path || "";
      const name = item.filename || item.file_name || item.title || item.name || String(file).split(/[\\/]/).pop() || "音频文件";
      const detail = [item.author || item.uploader, item.format?.toUpperCase?.(), history && displayTime(item.finished_at || item.completed_at || item.downloaded_at || item.created_at || item.timestamp || item.time)].filter(Boolean).join(" · ");
      info.append(el("h3", "", name));
      if (detail) info.append(el("p", "", detail));
      top.append(marker, info);
      card.append(top);
      if (!history) {
        const status = String(item.status || item.state || "pending").toLowerCase();
        const ok = finished.has(status);
        const err = failed.has(status);
        const label = ok ? "已完成" : statusLabels[status] || status;
        const n = Number.parseFloat(item.progress ?? item.percent ?? 0);
        const pct = ok ? 100 : Math.max(0, Math.min(100, Number.isFinite(n) ? n : 0));
        const row = el("div", "pn-progress-info");
        row.append(el("span", err ? "pn-status-error" : "", label), el("span", "", Math.round(pct) + "%"));
        const progress = el("progress", "pn-progress");
        progress.max = 100;
        progress.value = pct;
        progress.setAttribute("aria-label", name + " 导出进度");
        card.append(row, progress);
        if (err && (item.error || item.message)) card.append(el("p", "pn-task-error", item.error || item.message));
      }
      if (folderOf(item)) card.append(locationButton(item));
      return card;
    }
    function replaceRecords(items, history) {
      const list = el("div", "pn-records");
      for (const item of items) {
        if (item && typeof item === "object") list.append(recordCard(item, history));
      }
      const tools = history
        ? summary("共 " + items.length + " 条记录", loadHistory, "刷新历史记录")
        : summary(activeCount + " 项进行中，共 " + items.length + " 项", pollTasks, "刷新下载任务");
      const oldFocus = body.contains(document.activeElement) ? Array.from(body.querySelectorAll("button")).indexOf(document.activeElement) : -1;
      body.replaceChildren(tools, list.children.length ? list : emptyState(history ? "history" : "tasks", history ? "暂无下载记录" : "暂无下载任务", history ? "导出完成后，可在这里找到音频的保存位置。" : "在解析队列中勾选音频，再点击「下载选中」。"));
      if (oldFocus >= 0) body.querySelectorAll("button")[oldFocus]?.focus({ preventScroll: true });
    }
    async function pollTasks() {
      clearTimeout(timer);
      if (polling) { pollAgain = true; return; }
      polling = true;
      try {
        const result = await api("/api/tasks");
        taskCache = records(result, "tasks");
        haveTaskCache = true;
        activeCount = taskCache.filter(item => {
          const status = String(item?.status || item?.state || "pending").toLowerCase();
          return item && !finished.has(status) && !failed.has(status);
        }).length;
        taskCountHandler(activeCount);
        if (taskCache.length && !activeCount && !pollAgain) watching = false;
        if (view === "tasks") {
          const next = JSON.stringify(taskCache);
          if (next !== revision) replaceRecords(taskCache, false);
          revision = next;
        }
      } catch (error) {
        if (view === "tasks") {
          revision = "";
          if (haveTaskCache) {
            body.querySelector(".pn-feedback")?.remove();
            body.prepend(note(errorText(error)));
          } else showError(error, pollTasks);
        }
      } finally {
        polling = false;
        if (pollAgain) {
          pollAgain = false;
          timer = setTimeout(pollTasks, 0);
        } else if (view === "tasks" || watching) timer = setTimeout(pollTasks, 1600);
      }
    }
    async function loadHistory() {
      const token = ++generation;
      body.replaceChildren(loading("正在读取下载记录…"));
      try {
        const payload = await api("/api/history");
        if (token === generation && view === "history") {
          const saved = records(payload, "history").filter(item => item && (!item.status || finished.has(String(item.status).toLowerCase()) || item.output_path));
          replaceRecords(saved, true);
        }
      } catch (error) {
        if (token === generation && view === "history") showError(error, loadHistory);
      }
    }
    async function loadSettings() {
      const token = ++generation;
      body.replaceChildren(loading("正在读取设置…"));
      try {
        const config = configData(await api("/api/config"));
        if (token !== generation || view !== "settings") return;
        if (config.lan) body.replaceChildren(note("请在电脑的本机模式下设置平台 Cookie。"));
        else cookieForm(config);
      } catch (error) {
        if (token === generation && view === "settings") showError(error, loadSettings);
      }
    }
    function cookieForm(config) {
      const form = el("form", "pn-form");
      const fields = new Map();
      form.append(el("h3", "pn-section-heading", "平台 Cookie"), el("p", "pn-help", "登录信息仅保存至本机，可按需填写对应平台的 Cookie。"));
      for (const [key, name] of platforms) {
        const field = el("div", "pn-field");
        const label = el("label", "pn-label");
        const dot = el("span", "pn-dot pn-" + key);
        label.append(dot, document.createTextNode(name));
        const input = el("input", "pn-input");
        input.id = "pn-cookie-" + key;
        label.htmlFor = input.id;
        input.type = "password";
        input.spellcheck = false;
        input.autocomplete = "off";
        input.placeholder = "粘贴 " + name + " Cookie";
        const original = config.cookies?.[key] ?? config[key + "_cookie"];
        input.value = typeof original === "string" ? original : "";
        fields.set(key, { input, original: input.value });
        const inputRow = el("div", "pn-secret");
        const reveal = iconButton("显示" + name + " Cookie", () => {
          const hidden = input.type === "password";
          input.type = hidden ? "text" : "password";
          reveal.replaceChildren(glyph(hidden ? "eyeOff" : "eye"));
          reveal.setAttribute("aria-pressed", String(hidden));
          reveal.title = (hidden ? "隐藏" : "显示") + name + " Cookie";
          reveal.setAttribute("aria-label", reveal.title);
        }, "eye");
        reveal.setAttribute("aria-pressed", "false");
        inputRow.append(input, reveal);
        field.append(label, inputRow);
        form.append(field);
      }
      const save = el("button", "pn-primary", "保存设置");
      save.type = "submit";
      const message = el("p", "pn-form-status");
      message.setAttribute("role", "status");
      form.append(save, message);
      form.addEventListener("submit", async (event) => {
        event.preventDefault();
        if (save.disabled) return;
        const cookies = {};
        for (const [key, field] of fields) {
          const value = field.input.value.trim();
          if (value !== field.original) cookies[key] = value;
        }
        save.disabled = true;
        message.textContent = "正在保存…";
        try {
          const result = await api("/api/config", { method: "POST", body: { cookies } });
          const saved = configData(result);
          onConfig?.({ ...getConfig(), ...saved, cookies: saved.cookies || { ...config.cookies, ...cookies } });
          for (const [key, value] of Object.entries(cookies)) fields.get(key).original = value;
          message.textContent = "设置已保存至本机。";
          notify("设置已保存");
        } catch (error) { message.textContent = errorText(error); }
        finally { save.disabled = false; }
      });
      body.replaceChildren(form);
    }
    function open(name) {
      if (!views[name]) return;
      ++generation;
      view = name;
      revision = "";
      title.textContent = views[name][0];
      subtitle.textContent = views[name][1];
      headIcon.replaceChildren(glyph(name, 22));
      body.scrollTop = 0;
      if (!drawer.open) drawer.showModal();
      if (name === "tasks") {
        if (haveTaskCache) replaceRecords(taskCache, false);
        else body.replaceChildren(loading("正在读取下载任务…"));
        pollTasks();
      } else if (name === "history") loadHistory();
      else loadSettings();
    }
    drawer.addEventListener("close", () => {
      if (drawer.open) return;
      view = "";
      ++generation;
      body.replaceChildren();
      if (!watching) clearTimeout(timer);
    });
    function backdropClose(dialog) {
      let startedOutside = false;
      function outside(event) {
        const r = dialog.getBoundingClientRect();
        return event.target === dialog && (event.clientX < r.left || event.clientX > r.right || event.clientY < r.top || event.clientY > r.bottom);
      }
      dialog.addEventListener("pointerdown", event => { startedOutside = outside(event); });
      dialog.addEventListener("click", event => { if (startedOutside && outside(event)) dialog.close(); });
    }
    backdropClose(drawer);
    function createFolder() {
      if (folderDialog) return folderDialog;
      const dialog = el("dialog", "pn-folder");
      const form = el("form", "pn-folder-form");
      const row = el("div", "pn-folder-head");
      const h = el("h2", "", "新建子文件夹");
      h.id = "pn-folder-title";
      dialog.setAttribute("aria-labelledby", h.id);
      row.append(h, iconButton("关闭弹窗", () => dialog.close(), "close"));
      const current = getConfig();
      const parent = current?.save_dir || current?.output_dir || "";
      const label = el("label", "pn-label", "文件夹名称");
      const input = el("input", "pn-input");
      input.id = "pn-folder-name";
      input.placeholder = "输入子文件夹名称";
      input.autocomplete = "off";
      input.required = true;
      input.autofocus = true;
      label.htmlFor = input.id;
      const status = el("p", "pn-form-status");
      status.setAttribute("role", "status");
      const actions = el("div", "pn-folder-actions");
      const submit = el("button", "pn-primary", "创建文件夹");
      submit.type = "submit";
      actions.append(button("取消", "pn-button", () => dialog.close()), submit);
      form.append(row);
      if (parent) form.append(el("p", "pn-parent", "当前位置　" + parent));
      form.append(label, input, status, actions);
      dialog.append(form);
      document.body.append(dialog);
      let response = null;
      let submitting = false;
      folderDialog = new Promise(resolve => dialog.addEventListener("close", () => {
        dialog.remove();
        folderDialog = null;
        resolve(response);
      }, { once: true }));
      form.addEventListener("submit", async (event) => {
        event.preventDefault();
        const name = input.value.trim();
        if (submitting) return;
        if (!name) { status.textContent = "请输入文件夹名称。"; input.focus(); return; }
        submitting = true;
        for (const control of form.elements) control.disabled = true;
        status.textContent = "正在创建…";
        try {
          response = await api("/api/folders/create", { method: "POST", body: { name, parent_dir: parent } });
          dialog.close();
        } catch (error) {
          status.textContent = errorText(error);
          for (const control of form.elements) control.disabled = false;
          input.focus();
        } finally { submitting = false; }
      });
      dialog.addEventListener("cancel", event => { if (submitting) event.preventDefault(); });
      dialog.showModal();
      return folderDialog;
    }
    return {
      open,
      close() { if (drawer.open) drawer.close(); },
      watchTasks() { watching = true; pollTasks(); },
      createFolder,
      setTaskCountHandler(fn) { taskCountHandler = fn; fn(activeCount); }
    };
  }
  window.PanelsUI = { create };
})();
