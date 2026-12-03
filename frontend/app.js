(() => {
  "use strict";
  const byId = id => document.getElementById(id);
  function icon(name, size = 18) {
    return '<svg class="ui-icon" aria-hidden="true" width="' + size + '" height="' + size +
      '"><use href="#i-' + name + '"/></svg>';
  }
  const source = byId("source-text");
  const isFile = location.protocol === "file:";
  let config = { save_dir: "", cookies: {} };
  let parsing = false;
  let exporting = false;
  let changingFolder = false;
  let queue;
  let player;
  let panels;

  function preference(name, value) {
    try {
      if (value === undefined) return localStorage.getItem("shiyin." + name);
      localStorage.setItem("shiyin." + name, value);
    } catch { /* The controls still work when browser storage is unavailable. */ }
  }
  function notify(message, type = "") {
    const stack = byId("toast-stack");
    const toast = document.createElement("div");
    toast.className = "toast" + (type === "error" ? " error" : "");
    toast.textContent = message;
    while (stack.children.length >= 3) stack.firstElementChild.remove();
    stack.append(toast);
    setTimeout(() => toast.remove(), type === "error" ? 6800 : 3600);
  }
  function connection(connected) {
    const status = byId("service-status");
    status.classList.toggle("connected", connected);
    status.lastElementChild.textContent = connected ? "本地服务在线" : isFile ? "本地预览" : "服务未连接";
  }
  const startService = "请通过项目的「启动拾音盒」打开工作台，以连接本地服务。";
  async function api(path, { method = "GET", body } = {}) {
    if (isFile) throw new Error(startService);
    const options = { method, cache: "no-store", mode: "same-origin", credentials: "same-origin" };
    if (body !== undefined) {
      options.headers = { "Content-Type": "application/json" };
      options.body = JSON.stringify(body);
    }
    let response;
    try { response = await fetch(path, options); }
    catch {
      connection(false);
      throw new Error("无法连接本地服务，请检查拾音盒是否正在运行。");
    }
    const data = await response.json().catch(() => null);
    if (!response.ok || data == null) {
      if (data == null || response.status === 404 && path === "/api/config") connection(false);
      const detail = data?.detail ?? data?.message;
      const message = Array.isArray(detail) ? detail.map(item => item.msg).filter(Boolean).join("、") : detail;
      throw new Error(typeof message === "string" && message || "本地服务请求失败（" + response.status + "），请重试。");
    }
    connection(true);
    return data;
  }
  function applyConfig(next) {
    if (!next || typeof next !== "object") return;
    config = { ...config, ...next, cookies: { ...config.cookies, ...next.cookies } };
    const lan = config.lan === true;
    byId("local-directory").hidden = lan;
    byId("lan-save-hint").hidden = !lan;
    document.querySelector('[data-panel="settings"]').hidden = lan;
    byId("directory-path").textContent = config.save_dir || "选择文件夹";
    byId("pick-folder").title = config.save_dir ? "选择文件夹 · " + config.save_dir : "选择文件夹";
    byId("pick-folder").setAttribute("aria-label", byId("pick-folder").title);
  }
  // Only the workspace is needed for first paint. Load each tool with its stylesheet on first use.
  const files = new Map();
  function loadFile(filename) {
    if (files.has(filename)) return files.get(filename);
    const css = filename.endsWith(".css");
    const element = document.createElement(css ? "link" : "script");
    if (css) { element.rel = "stylesheet"; element.href = "./" + filename; }
    else element.src = "./" + filename;
    const loaded = new Promise((resolve, reject) => {
      element.onload = resolve;
      element.onerror = () => {
        files.delete(filename);
        element.remove();
        reject(new Error("无法加载本地组件 " + filename + "，请检查前端文件是否完整。"));
      };
      document.head.append(element);
    });
    files.set(filename, loaded);
    return loaded;
  }
  async function loadTool(name) {
    await Promise.all([loadFile(name + ".css"), loadFile(name + ".js")]);
  }
  async function getPanels() {
    if (!panels) {
      await loadTool("panels");
      if (!panels) {
        panels = window.PanelsUI.create({ api, notify, onConfig: applyConfig, getConfig: () => config });
        panels.setTaskCountHandler(count => {
          byId("task-count").hidden = count === 0;
          byId("task-count").textContent = count > 99 ? "99+" : count;
        });
      }
    }
    return panels;
  }
  async function preview(track) {
    try {
      if (!player) {
        await loadTool("player");
        player ??= window.PlayerUI.create({ icon, notify, onState(id, active, status, title) {
          queue.setPlaying(id, active);
          document.querySelector(".deck").classList.toggle("is-playing", active);
          byId("deck-status").textContent = status;
          byId("deck-caption").textContent = title || "等待载入音轨";
        } });
      }
      player.preview(track);
    } catch (error) { notify(error.message, "error"); }
  }
  async function getQueue() {
    if (!queue) {
      await loadTool("queue");
      queue ??= window.QueueUI.create({
        root: byId("queue-root"), onChange: updateQueue, getPosition: id => player?.position(id),
        onPreview: preview, notify, icon
      });
    }
    return queue;
  }
  function updateQueue() {
    if (!queue) return;
    const { total, selected, allSelected, errors, duration } = queue.counts();
    byId("queue-count").textContent = total;
    byId("empty-queue").hidden = total + errors > 0;
    byId("clear-queue").hidden = total + errors === 0;
    byId("select-all").disabled = total === 0;
    byId("select-all").checked = allSelected;
    byId("select-all").indeterminate = selected > 0 && !allSelected;
    byId("invert").disabled = total === 0;
    byId("download").disabled = selected === 0 || exporting || changingFolder;
    const minutes = Math.floor(duration / 60);
    const seconds = String(Math.floor(duration % 60)).padStart(2, "0");
    byId("selection-summary").textContent = "已选 " + selected + " 项" + (duration > 0 ? " · " + minutes + ":" + seconds : "");
  }
  function updateTheme() {
    const dark = document.documentElement.dataset.theme === "dark";
    const button = byId("theme-toggle");
    button.title = dark ? "切换到浅色主题" : "切换到深色主题";
    button.setAttribute("aria-label", button.title);
    button.innerHTML = icon(dark ? "sun" : "moon");
    document.querySelector('meta[name="theme-color"]').content = dark ? "#111916" : "#f5f7f5";
  }
  byId("theme-toggle").addEventListener("click", () => {
    document.documentElement.dataset.theme = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
    preference("theme", document.documentElement.dataset.theme);
    updateTheme();
  });
  updateTheme();
  document.querySelectorAll("[data-panel]").forEach(button => {
    button.addEventListener("click", async () => {
      try { (await getPanels()).open(button.dataset.panel); }
      catch (error) { notify(error.message, "error"); }
    });
  });
  byId("work-nav").addEventListener("click", () => { panels?.close(); byId("workspace").scrollTo(0, 0); source.focus({ preventScroll:true }); });

  function parseError(message = "") {
    byId("parse-error").hidden = !message;
    byId("parse-error").textContent = message;
  }
  function parseBusy(value) {
    parsing = value;
    byId("parse").disabled = value;
    byId("paste-parse").disabled = value;
    byId("clear-input").disabled = value;
    byId("parse-form").setAttribute("aria-busy", value);
    byId("parse-label").textContent = value ? "正在解析" : "开始解析";
    const glyph = byId("parse").firstElementChild;
    glyph.innerHTML = icon(value ? "loader" : "scan-line");
    glyph.classList.toggle("spin", value);
  }
  async function parse(paste) {
    if (parsing) return;
    parseError();
    parseBusy(true);
    try {
      if (paste) {
        let content;
        try { content = await navigator.clipboard.readText(); }
        catch {
          source.focus();
          throw new Error("浏览器未能读取剪贴板，请手动粘贴到输入框。");
        }
        if (!content.trim()) throw new Error("剪贴板中没有文字。");
        source.value = content;
      }
      if (!source.value.trim()) { source.focus(); throw new Error("请先粘贴分享链接或口令。"); }
      const [payload, list] = await Promise.all([
        api("/api/parse", { method: "POST", body: { text: source.value } }), getQueue()
      ]);
      const { added, errors } = list.add(payload);
      if (added > 0) notify("已添加 " + added + " 首音轨" + (errors ? "，另有 " + errors + " 条解析失败。" : "。"));
      else if (errors > 0) notify(errors + " 条解析失败，详情见解析队列。", "error");
      else if (payload.items?.length) notify("这些音轨已在队列中。");
      else parseError("没有找到音轨，请检查链接后重试。");
    } catch (error) { parseError(error.message); }
    finally { parseBusy(false); }
  }
  byId("parse-form").addEventListener("submit", e => { e.preventDefault(); parse(false); });
  byId("paste-parse").addEventListener("click", () => parse(true));
  source.addEventListener("input", () => parseError());
  source.addEventListener("keydown", e => {
    if ((e.ctrlKey || e.metaKey) && e.key === "Enter" && !e.isComposing) { e.preventDefault(); parse(false); }
  });
  byId("clear-input").addEventListener("click", () => { source.value = ""; parseError(); source.focus(); });
  byId("select-all").addEventListener("change", e => queue.selectAll(e.target.checked));
  byId("invert").addEventListener("click", () => queue.invert());
  byId("clear-queue").addEventListener("click", () => { player?.close(); queue.clear(); });

  const format = byId("format");
  const grouping = byId("group-folders");
  format.value = preference("format") === "m4a" ? "m4a" : "mp3";
  grouping.checked = preference("group-folders") === "true";
  format.addEventListener("change", () => preference("format", format.value));
  grouping.addEventListener("change", () => preference("group-folders", String(grouping.checked)));
  const folderButtons = ["pick-folder", "create-folder", "open-folder"];
  async function folderAction(action) {
    if (changingFolder) return;
    changingFolder = true;
    folderButtons.forEach(id => byId(id).disabled = true);
    updateQueue();
    try {
      let result;
      if (action === "pick-folder") {
        result = await api("/api/folders/pick", { method: "POST" });
      } else {
        if (!config.save_dir) applyConfig(await api("/api/config"));
        if (config.lan) return;
        if (action === "open-folder") {
          await api("/api/folders/open", { method: "POST", body: { path: config.save_dir } });
          return;
        }
        result = await (await getPanels()).createFolder();
      }
      if (result?.path) {
        applyConfig(await api("/api/config", { method: "POST", body: { save_dir: result.path } }));
        notify(action === "create-folder" ? "已创建子文件夹并设为保存目录。" : "保存目录已更新。");
      }
    } catch (error) { notify(error.message, "error"); }
    finally {
      changingFolder = false;
      folderButtons.forEach(id => byId(id).disabled = false);
      updateQueue();
    }
  }
  folderButtons.forEach(id => byId(id).addEventListener("click", () => folderAction(id)));

  byId("download").addEventListener("click", async () => {
    if (exporting || changingFolder) return;
    const items = queue.selection();
    if (!items.length) return;
    exporting = true;
    updateQueue();
    byId("download-label").textContent = "正在提交";
    try {
      const tasks = items.map(item => ({
        track_id: String(item.track_id), title: item.filename,
        start_sec: item.start_sec, end_sec: item.end_sec, format: format.value,
        save_dir: config.save_dir,
        subfolder: grouping.checked ? folderName(item.group_title) : ""
      }));
      const taskPanel = await getPanels();
      await api("/api/download", { method: "POST", body: { tasks } });
      taskPanel.open("tasks");
      taskPanel.watchTasks();
    } catch (error) { notify(error.message, "error"); }
    finally {
      exporting = false;
      byId("download-label").textContent = "下载选中";
      updateQueue();
    }
  });
  function folderName(value) {
    return String(value || "").replace(/[<>:"/\\|?*\u0000-\u001f]/g, "_").replace(/[. ]+$/g, "").trim();
  }
  if (isFile) connection(false);
  else api("/api/config").then(initial => {
    if (!config.save_dir) applyConfig(initial);
  }).catch(error => { byId("service-status").title = error.message; });
})();
