(() => {
  "use strict";
  const $ = id => document.getElementById(id);
  const base = new URL(document.documentElement.dataset.root, location.href);
  const entry = Number(document.documentElement.dataset.task);
  // Some browsers isolate localStorage by file path. Use one file for all offline tasks.
  if (location.protocol === "file:" && entry) {
    location.replace(new URL("index.html?task=" + entry, base));
    return;
  }
  const queryTask = Number(new URL(location.href).searchParams.get("task"));
  const task = entry || (Number.isInteger(queryTask) && queryTask >= 1 && queryTask <= 10 ? queryTask : 0);
  const {emotions, samples} = window.PORTRAIT_QA;
  const ids = new Set(samples.map(row => row.id));
  const names = new Map(emotions);
  const verdicts = new Map([["pass", "通过"], ["unsure", "待定"], ["failed", "失败"]]);
  const group = samples.filter(row => row.task === task);
  const prefix = "portrait-sticker-qa.v2.";
  const sheetHashes = new Map(samples.map(row => [row.id, row.sheet_sha256 || ""]));
  const marks = new Map();
  let index = 0;
  let emotion = 0;
  let previousDecision = null;
  let loaded = false;
  let saveAvailable = true;

  function storageWarning() {
    saveAvailable = false;
    $("storage").textContent = "本地保存不可用，请导出 CSV";
    $("storage").classList.add("warning");
  }
  function save(key, value) {
    try { localStorage.setItem(prefix + key, value); }
    catch { storageWarning(); }
  }
  function get(key) {
    try { return localStorage.getItem(prefix + key); }
    catch { storageWarning(); return null; }
  }
  function markKey(id, code) { return id + "/" + code; }
  function refreshMarks() {
    if (!saveAvailable) return;
    marks.clear();
    try {
      for (let i = 0; i < localStorage.length; i++) {
        const key = localStorage.key(i);
        if (!key?.startsWith(prefix)) continue;
        const [id, code] = key.slice(prefix.length).split("/");
        if (!ids.has(id) || !names.has(code)) continue;
        const value = localStorage.getItem(key);
        if (verdicts.has(value)) marks.set(markKey(id, code), value);
      }
    } catch { storageWarning(); }
  }
  function record(id, code, value) {
    const key = markKey(id, code);
    marks.set(key, value);
    save(key, value);
  }
  function tally(rows) {
    let count = 0;
    for (const {id} of rows) {
      for (const [code] of emotions) if (marks.has(markKey(id, code))) count++;
    }
    return count;
  }
  function taskLabel(n) { return "任务 " + String(n).padStart(2, "0"); }
  function sampleId(n) { return "p" + String(n).padStart(4, "0"); }
  function element(tag, text, className) {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (className) node.className = className;
    return node;
  }
  function notice(message) { $("notice").textContent = message; }
  function renderHome() {
    const done = tally(samples);
    const max = samples.length * emotions.length;
    $("published").textContent = samples.length + " / 1000";
    $("total").textContent = done + " / " + max;
    $("all-progress").value = max ? 100 * done / max : 0;
    const cards = document.createDocumentFragment();
    for (let n = 1; n <= 10; n++) {
      const rows = samples.filter(row => row.task === n);
      const ready = rows.length > 0;
      const card = element(ready ? "a" : "div", undefined, "task-card" + (ready ? "" : " pending"));
      card.dataset.task = n;
      if (ready) card.href = new URL("task" + String(n).padStart(2, "0") + "/index.html", base);
      const title = element("div");
      title.append(element("strong", taskLabel(n)), element("span", sampleId(100*n-99) + "–" + sampleId(100*n), "range"));
      const state = ready ? (rows.length + " 张人像 · 已判定 " + tally(rows) + " / " + rows.length * emotions.length) : "等待发布";
      const summary = element("div", state, "ready");
      if (ready) summary.append(element("span", "→", "arrow"));
      card.append(title, summary);
      cards.append(card);
    }
    $("tasks").replaceChildren(cards);
  }
  function setPosition(sampleIndex, cellIndex) {
    index = sampleIndex;
    emotion = cellIndex;
    save("position." + task, JSON.stringify([group[index].id, emotions[emotion][0]]));
    renderWork();
  }
  function nextEmpty(id, after) {
    for (let i = 1; i <= emotions.length; i++) {
      const pos = (after + i) % emotions.length;
      if (!marks.has(markKey(id, emotions[pos][0]))) return pos;
    }
    return -1;
  }
  function openSample(pos) {
    if (pos >= 0 && pos < group.length) setPosition(pos, Math.max(0, nextEmpty(group[pos].id, -1)));
  }
  function choose(value) {
    if (!loaded || !group.length) return;
    const row = group[index];
    const [code, label] = emotions[emotion];
    previousDecision = [index, emotion];
    record(row.id, code, value);
    const next = nextEmpty(row.id, emotion);
    notice(row.id + " · " + label + " 已判为" + verdicts.get(value));
    if (next >= 0) return setPosition(index, next);
    for (let i = 1; i < group.length; i++) {
      const pos = (index + i) % group.length;
      const cell = nextEmpty(group[pos].id, -1);
      if (cell >= 0) return setPosition(pos, cell);
    }
    renderWork();
    notice("本组已发布的表情全部判定完毕，可导出本组 CSV。");
  }
  function httpLink(value) {
    if (!value) return null;
    try {
      const url = new URL(value);
      return ["https:", "http:"].includes(url.protocol) ? url.href : null;
    } catch { return null; }
  }
  function mediaURL(value) {
    if (!value) return null;
    try {
      const url = new URL(value, base);
      return ["https:", "http:"].includes(url.protocol) || (url.protocol === "file:" && location.protocol === "file:") ? url.href : null;
    } catch { return null; }
  }
  function setLoaded(ready) {
    loaded = ready;
    for (const button of document.querySelectorAll("[data-verdict]")) button.disabled = !ready;
  }
  function creditLink(label, url) {
    const link = element("a", label);
    link.href = url;
    link.target = "_blank";
    link.rel = "noopener";
    return link;
  }
  function showSheet(row) {
    const img = $("sheet");
    img.dataset.id = row.id;
    img.alt = row.id + " 人像原图与十五种表情";
    setLoaded(false);
    const url = mediaURL(row.sheet);
    img.onload = () => setLoaded(true);
    img.onerror = () => {
      setLoaded(false);
      notice("图片加载失败，请检查图片地址或网络后刷新页面。");
    };
    if (url) img.src = url;
    else { img.removeAttribute("src"); img.onerror(); }
    if (url && img.complete && img.naturalWidth > 0) setLoaded(true);
    const credit = $("credit");
    credit.replaceChildren(document.createTextNode("原图 · " + row.author + " · "));
    const license = httpLink(row.license);
    if (license) {
      const cc = /^https?:\/\/creativecommons\.org\/licenses\/([a-z-]+)\/([\d.]+)\/?$/i.exec(license);
      credit.append(creditLink(cc ? "CC " + cc[1].toUpperCase() + " " + cc[2] : "许可条款", license));
    } else credit.append(document.createTextNode(row.license));
    const source = httpLink(row.original_url);
    if (source) credit.append(document.createTextNode("　"), creditLink("原始链接 ↗", source));
    const full = mediaURL(row.sheet_png);
    $("full-png").hidden = !full;
    if (full) $("full-png").href = full;
  }
  function renderWork() {
    const done = tally(group);
    $("task-progress").textContent = "已判定 " + done + " / " + group.length * emotions.length;
    if (!group.length) return;
    const row = group[index];
    if ($("sheet").dataset.id !== row.id) showSheet(row);
    $("sample").value = row.id;
    $("previous").disabled = index === 0;
    $("next").disabled = index === group.length - 1;
    $("back").disabled = !previousDecision;
    const count = tally([row]);
    $("sample-count").textContent = count + " / 15 项";
    $("sample-bar").value = count;
    $("number").textContent = (emotion + 1) + " / 15";
    const [code, label] = emotions[emotion];
    $("emotion").textContent = label;
    $("verdict").textContent = verdicts.get(marks.get(markKey(row.id, code))) || "未判定";
    for (const [i, cell] of [...$("cells").children].entries()) {
      const [key, name] = emotions[i];
      const status = verdicts.get(marks.get(markKey(row.id, key))) || "未判定";
      cell.setAttribute("aria-pressed", String(i === emotion));
      cell.setAttribute("aria-label", name + " · " + status);
      cell.title = name + " · " + status;
    }
  }
  function initWork() {
    document.title = taskLabel(task) + " · 人像贴纸";
    $("task-name").textContent = taskLabel(task);
    $("work").hidden = false;
    $("review").hidden = !group.length;
    $("empty").hidden = !!group.length;
    $("export-task").hidden = false;
    $("import-task-label").hidden = false;
    if (!group.length) return renderWork();
    group.forEach(row => $("sample").add(new Option(row.id, row.id)));
    $("sample").onchange = e => openSample(group.findIndex(row => row.id === e.target.value));
    $("next").onclick = () => openSample(index + 1);
    $("previous").onclick = () => openSample(index - 1);
    $("back").onclick = () => { if (previousDecision) setPosition(...previousDecision); };
    for (const [i, [code]] of emotions.entries()) {
      const tile = i + 1;
      const cell = element("button", undefined, "hotspot");
      cell.type = "button";
      cell.dataset.emotion = code;
      cell.style.left = ((8 + tile % 4 * 518) / 2082 * 100) + "%";
      cell.style.top = ((8 + Math.floor(tile / 4) * 568) / 2282 * 100) + "%";
      cell.style.width = (512 / 2082 * 100) + "%";
      cell.style.height = (562 / 2282 * 100) + "%";
      cell.append(element("span", undefined, "dot"));
      cell.onclick = () => setPosition(index, i);
      $("cells").append(cell);
    }
    for (const button of document.querySelectorAll("[data-verdict]")) {
      button.onclick = () => choose(button.dataset.verdict);
    }
    const keys = {"1": "pass", "2": "unsure", "3": "failed"};
    document.addEventListener("keydown", e => {
      if (e.isComposing || e.repeat || e.altKey || e.ctrlKey || e.metaKey || e.shiftKey ||
          e.target.matches("input,select,textarea,[contenteditable=true]") || !Object.hasOwn(keys, e.key)) return;
      e.preventDefault();
      choose(keys[e.key]);
    });
    const saved = get("position." + task);
    if (saved) {
      try {
        const [id, code] = JSON.parse(saved);
        const pos = group.findIndex(row => row.id === id);
        const cell = emotions.findIndex(([key]) => key === code);
        if (pos >= 0 && cell >= 0) return setPosition(pos, cell);
      } catch { /* A stale navigation position never invalidates annotations. */ }
    }
    openSample(Math.max(0, group.findIndex(row => nextEmpty(row.id, -1) >= 0)));
  }

  function exportCSV(rows, scope) {
    const lines = [["id", "emotion", "label", "verdict", "sheet_sha256"]];
    for (const {id} of rows) {
      for (const [code, label] of emotions) lines.push([id, code, label, marks.get(markKey(id, code)) || "", sheetHashes.get(id)]);
    }
    const csv = lines.map(line => line.map(field => '"' + field.replaceAll('"', '""') + '"').join(",")).join("\r\n");
    const url = URL.createObjectURL(new Blob(["\uFEFF", csv, "\r\n"], {type:"text/csv;charset=utf-8"}));
    const link = element("a");
    link.href = url;
    link.download = "portrait-qa-v2-" + scope + ".csv";
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  function parseCSV(text) {
    text = text.replace(/^\uFEFF/, "");
    const rows = [];
    let row = [], field = "", quoted = false, closed = false;
    const finishField = () => { row.push(field); field = ""; closed = false; };
    const finishRow = () => { finishField(); if (row.some(value => value.trim())) rows.push(row); row = []; };
    for (let i = 0; i < text.length; i++) {
      const ch = text[i];
      if (quoted) {
        if (ch !== '"') field += ch;
        else if (text[i+1] === '"') { field += '"'; i++; }
        else { quoted = false; closed = true; }
      } else if (ch === ",") finishField();
      else if (ch === "\r" || ch === "\n") {
        if (ch === "\r" && text[i+1] === "\n") i++;
        finishRow();
      } else if (ch === '"' && !field && !closed) quoted = true;
      else if (closed || ch === '"') throw new Error("CSV 引号格式错误");
      else field += ch;
    }
    if (quoted) throw new Error("CSV 引号尚未闭合");
    finishRow();
    return rows;
  }
  async function importCSV(input, scoped) {
    const file = input.files[0];
    if (!file) return;
    try {
      const [header, ...rows] = parseCSV(await file.text());
      const cols = (header || []).map(field => field.trim().toLowerCase());
      const fields = ["id","emotion","verdict"];
      if (fields.some(field => cols.indexOf(field) < 0 || cols.indexOf(field) !== cols.lastIndexOf(field))) {
        throw new Error("表头须包含唯一的 id、emotion 和 verdict 列");
      }
      const [idCol, codeCol, verdictCol] = fields.map(field => cols.indexOf(field));
      const hashCol = cols.indexOf("sheet_sha256");
      const allowedIds = scoped ? new Set(group.map(row => row.id)) : ids;
      let valid = 0, invalid = 0, blank = 0;
      for (const row of rows) {
        const id = (row[idCol] || "").trim(), code = (row[codeCol] || "").trim(), value = (row[verdictCol] || "").trim();
        if (row.length !== cols.length || !allowedIds.has(id) || !names.has(code) ||
            (sheetHashes.get(id) && row[hashCol] !== sheetHashes.get(id))) invalid++;
        else if (!value) blank++;
        else if (!verdicts.has(value)) invalid++;
        else { record(id, code, value); valid++; }
      }
      if (task) renderWork(); else renderHome();
      notice("已导入 " + valid + " 项，跳过 " + invalid + " 条无效或范围外记录、" + blank + " 项空判定。");
    } catch (e) { notice("导入失败，" + e.message + "。"); }
    finally { input.value = ""; }
  }

  refreshMarks();
  if (task) initWork();
  else { $("home").hidden = false; renderHome(); }
  $("export-all").onclick = () => exportCSV(samples, "all");
  $("export-task").onclick = () => exportCSV(group, "task" + String(task).padStart(2, "0"));
  $("import").onchange = e => importCSV(e.target, false);
  $("import-task").onchange = e => importCSV(e.target, true);
  function sync() { refreshMarks(); if (task) renderWork(); else renderHome(); }
  window.addEventListener("pageshow", e => { if (e.persisted) sync(); });
  let queued = false;
  window.addEventListener("storage", e => {
    if (e.key !== null && (!e.key.startsWith(prefix) || e.key.startsWith(prefix + "position."))) return;
    if (!queued) {
      queued = true;
      requestAnimationFrame(() => { queued = false; sync(); });
    }
  });
})();
