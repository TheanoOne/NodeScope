const $ = (selector) => document.querySelector(selector);
const $$ = (selector) => Array.from(document.querySelectorAll(selector));
window.__appScriptRan = true;

const DEFAULT_SETTINGS = {
  ping_count: 3,
  timeout_seconds: 3,
  speed_duration_seconds: 4,
  speed_cap_mb: 32,
  latency_url: "https://www.gstatic.com/generate_204",
  speed_url: "https://dl.google.com/chrome/mac/universal/stable/GGRO/googlechrome.dmg",
  name_filter: "",
  parallel_nodes: 3,
};

const state = {
  nodes: [],
  results: [],
  summary: { completed_nodes: 0, total_nodes: 0, total_bytes: 0, elapsed_seconds: 0 },
  busy: false,
  activeNodes: new Set(),
  selectedName: null,
  sortKey: "http",
  sortDesc: false,
  initialized: false,
  bootstrapping: false,
  polling: false,
  pollInFlight: false,
  pollTimer: null,
  bridgeRetryTimer: null,
  themeMode: "System",
  material: "Acrylic",
  backgroundPath: "",
  openDropdown: null,
  bridgeAttempts: 0,
  lastPollError: "",
  dragRequested: false,
  settings: { ...DEFAULT_SETTINGS },
  lastTheme: null,
};

const resultRows = new Map();

function readEmbeddedBootstrap() {
  try {
    const node = document.getElementById("bootstrap-data");
    return node ? JSON.parse(node.textContent || "null") : null;
  } catch {
    return null;
  }
}

function pywebviewApi() {
  return window.pywebview?.api;
}

function reportClientLog(level, message, context = {}) {
  try {
    const api = pywebviewApi();
    if (api && typeof api.log_client === "function") {
      Promise.resolve(
        api.log_client(level, String(message).slice(0, 1000), context),
      ).catch(() => {});
    }
  } catch {
    // Logging must never create another frontend failure.
  }
}

function escapeText(value) {
  return String(value ?? "");
}

function formatNumber(value, digits = 1, unit = "") {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return "—";
  return `${Number(value).toFixed(digits)} ${unit}`.trim();
}

function formatBytes(value) {
  let number = Number(value || 0);
  const units = ["B", "KB", "MB", "GB"];
  for (const unit of units) {
    if (number < 1000 || unit === "GB") {
      return unit === "B" ? `${Math.round(number)} B` : `${number.toFixed(2)} ${unit}`;
    }
    number /= 1000;
  }
  return `${number.toFixed(2)} GB`;
}

function formatDuration(seconds) {
  const total = Math.max(0, Math.floor(Number(seconds || 0)));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  return h
    ? `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`
    : `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
}

function latencyClass(value) {
  if (value === null || value === undefined) return "muted-cell";
  if (value <= 100) return "latency-good";
  if (value <= 200) return "latency-blue";
  if (value <= 400) return "latency-warn";
  return "latency-bad";
}

function notify(message, isError = false) {
  const toast = $("#toast");
  toast.textContent = message;
  toast.classList.toggle("error", Boolean(isError));
  toast.classList.remove("hidden");
  clearTimeout(notify.timer);
  notify.timer = setTimeout(() => toast.classList.add("hidden"), 3200);
}

function openModal(id) {
  $(`#${id}`).classList.remove("hidden");
}

function closeModal(id) {
  $(`#${id}`).classList.add("hidden");
}

function setBusy(busy) {
  state.busy = Boolean(busy);
  $("#btn-import").disabled = state.busy;
  $("#btn-subscribe").disabled = state.busy;
  $("#btn-settings").disabled = state.busy;
  $("#btn-start").disabled = state.busy || !state.nodes.length;
  $("#btn-stop").disabled = !state.busy;
  $("#btn-export-json").disabled = state.busy || !hasMeasuredResults();
  $("#btn-export-csv").disabled = state.busy || !hasMeasuredResults();
}

function hasMeasuredResults() {
  return state.results.some((result) => ["success", "failed", "cancelled"].includes(result.status));
}

function setTheme(resolvedTheme, mode = null) {
  const theme = String(resolvedTheme || "Light").toLowerCase();
  document.documentElement.dataset.theme = theme;
  state.lastTheme = theme;
  if (mode && ["System", "Light", "Dark"].includes(mode)) {
    state.themeMode = mode;
    setDropdownValue("theme", mode);
  }
}

function setMaterial(material) {
  const valid = new Set(["None", "Acrylic", "Mica", "MicaAlt"]);
  const value = valid.has(material) ? material : "Acrylic";
  document.documentElement.dataset.material = value;
  state.material = value;
  setDropdownValue("material", value);
}

function dropdownElements(kind) {
  const wrapper = document.querySelector(`.dropdown[data-dropdown="${kind}"]`);
  if (!wrapper) return null;
  return {
    wrapper,
    trigger: wrapper.querySelector(".select-pill"),
    menu: wrapper.querySelector(".dropdown-menu"),
    options: Array.from(wrapper.querySelectorAll(".dropdown-option")),
  };
}

function setDropdownValue(kind, value) {
  const elements = dropdownElements(kind);
  if (!elements) return;
  const selected = elements.options.find(
    (option) => option.dataset.value === value,
  );
  if (!selected) return;
  if (elements.wrapper.dataset.value === value) return;
  elements.wrapper.dataset.value = value;
  elements.trigger.dataset.value = value;
  elements.trigger.querySelector(".select-value").textContent =
    selected.querySelector("span").textContent.trim();
  elements.options.forEach((option) => {
    const isSelected = option === selected;
    option.classList.toggle("selected", isSelected);
    option.setAttribute("aria-selected", String(isSelected));
  });
}

function openDropdown(kind, focusSelected = false) {
  const elements = dropdownElements(kind);
  if (!elements) return;
  if (state.openDropdown && state.openDropdown !== kind) {
    closeDropdown(state.openDropdown);
  }
  elements.menu.classList.remove("hidden");
  elements.wrapper.classList.add("open");
  elements.trigger.setAttribute("aria-expanded", "true");
  state.openDropdown = kind;
  if (focusSelected) {
    const selected =
      elements.options.find((option) => option.dataset.value === elements.trigger.dataset.value)
      || elements.options[0];
    selected?.focus();
  }
}

function closeDropdown(kind = null, restoreFocus = false) {
  const kinds = kind ? [kind] : ["theme", "material"];
  for (const currentKind of kinds) {
    const elements = dropdownElements(currentKind);
    if (!elements) continue;
    elements.menu.classList.add("hidden");
    elements.wrapper.classList.remove("open");
    elements.trigger.setAttribute("aria-expanded", "false");
    if (restoreFocus) elements.trigger.focus();
  }
  if (!kind || state.openDropdown === kind) {
    state.openDropdown = null;
  }
}

async function selectDropdownOption(kind, value) {
  closeDropdown(kind, true);
  const api = pywebviewApi();
  if (!api) return;
  try {
    const result =
      kind === "theme"
        ? await api.set_theme(value)
        : await api.set_material(value);
    if (!result?.ok) {
      notify(result?.message || "设置保存失败", true);
      return;
    }
    if (kind === "theme") {
      setTheme(result.resolved_theme, result.theme_mode || value);
    } else {
      setMaterial(result.material || value);
    }
  } catch (error) {
    notify(String(error.message || error), true);
  }
}

function initializeDropdowns() {
  for (const kind of ["theme", "material"]) {
    const elements = dropdownElements(kind);
    if (!elements || elements.wrapper.dataset.bound === "true") continue;
    elements.wrapper.dataset.bound = "true";

    elements.trigger.addEventListener("click", (event) => {
      event.stopPropagation();
      if (state.openDropdown === kind) closeDropdown(kind);
      else openDropdown(kind);
    });

    elements.trigger.addEventListener("keydown", (event) => {
      if (["ArrowDown", "ArrowUp"].includes(event.key)) {
        event.preventDefault();
        if (state.openDropdown === kind) {
          const selected =
            elements.options.find(
              (option) => option.dataset.value === elements.trigger.dataset.value,
            ) || elements.options[0];
          selected?.focus();
        } else {
          openDropdown(kind, true);
        }
      } else if (["Enter", " "].includes(event.key)) {
        event.preventDefault();
        if (state.openDropdown === kind) closeDropdown(kind);
        else openDropdown(kind, true);
      } else if (event.key === "Escape" && state.openDropdown === kind) {
        event.preventDefault();
        closeDropdown(kind, true);
      }
    });

    elements.options.forEach((option, index) => {
      option.addEventListener("click", (event) => {
        event.stopPropagation();
        selectDropdownOption(kind, option.dataset.value);
      });
      option.addEventListener("keydown", (event) => {
        if (event.key === "Escape") {
          event.preventDefault();
          closeDropdown(kind, true);
          return;
        }
        if (event.key === "Tab") {
          closeDropdown(kind);
          return;
        }
        if (["Enter", " "].includes(event.key)) {
          event.preventDefault();
          option.click();
          return;
        }
        const targets = {
          ArrowDown: Math.min(elements.options.length - 1, index + 1),
          ArrowUp: Math.max(0, index - 1),
          Home: 0,
          End: elements.options.length - 1,
        };
        if (event.key in targets) {
          event.preventDefault();
          elements.options[targets[event.key]].focus();
        }
      });
    });
  }

  if (document.body.dataset.dropdownOutsideBound !== "true") {
    document.body.dataset.dropdownOutsideBound = "true";
    document.addEventListener("click", (event) => {
      if (!event.target.closest(".dropdown")) closeDropdown();
    });
  }
}

function setWindowMaximized(maximized) {
  const button = $("#btn-maximize");
  const isMaximized = Boolean(maximized);
  button.classList.toggle("is-maximized", isMaximized);
  const label = isMaximized ? "恢复" : "最大化";
  button.title = label;
  button.setAttribute("aria-label", label);
}

function setBackground(dataUrl) {
  if (!dataUrl) return;
  $("#wallpaper").style.backgroundImage = `url("${dataUrl}")`;
}

function updateBackgroundPathField() {
  const value = $("#background-path-value");
  if (!value) return;
  const path = state.backgroundPath.trim();
  value.textContent = path || "使用内置默认背景图";
  value.title = path || "当前使用程序内置的默认背景图";
}

function applyState(data, includeBackground = false) {
  if (!data) return;
  if (data.version) {
    $("#version").textContent = `v${data.version}`;
    $("#top-version").textContent = `v${data.version}`;
  }
  if (Array.isArray(data.nodes)) state.nodes = data.nodes;
  if (Array.isArray(data.results)) state.results = data.results;
  if (data.summary) state.summary = data.summary;
  if (data.settings) state.settings = { ...state.settings, ...data.settings };
  if (data.source) $("#source-label").textContent = data.source;
  if (data.status) $("#status-label").textContent = data.status;
  if (includeBackground && data.background) setBackground(data.background);
  if (typeof data.background_path === "string") {
    state.backgroundPath = data.background_path;
    updateBackgroundPathField();
  }
  if (data.resolved_theme) setTheme(data.resolved_theme, data.theme_mode);
  if (data.material) setMaterial(data.material);
  if (typeof data.window_maximized === "boolean") {
    setWindowMaximized(data.window_maximized);
  }
  setBusy(Boolean(data.busy));
  updateSummary();
  renderTable();
  updateControls();
}

function updateControls() {
  setBusy(state.busy);
  $("#empty-state").classList.toggle("hidden", Boolean(state.results.length));
}

function updateSummary() {
  const summary = state.summary || {};
  const total = Number(summary.total_nodes || state.nodes.length || 0);
  const completed = Number(summary.completed_nodes || 0);
  // The bar and the "x / total" label deliberately share the exact same
  // completed-node count. Running nodes must not contribute partial progress.
  const progress = total > 0 ? Math.min(100, (completed / total) * 100) : 0;
  $("#progress-fill").style.width = `${progress}%`;
  $("#progress-label").textContent = `${completed} / ${total}`;
  $("#traffic-label").textContent = `流量 ${formatBytes(summary.total_bytes || 0)}`;
  $("#elapsed-label").textContent = `耗时 ${formatDuration(summary.elapsed_seconds || 0)}`;
  if (state.activeNodes.size) {
    $("#current-label").textContent = `并行测试：${Array.from(state.activeNodes).join("、")}`;
  } else if (completed >= total && total > 0) {
    $("#current-label").textContent = "测速完成";
  } else {
    $("#current-label").textContent = state.busy ? "正在启动 Mihomo…" : "等待开始测速";
  }
}

function sortedResults() {
  if (state.busy) {
    return [...state.results].sort(
      (a, b) => Number(a.index) - Number(b.index),
    );
  }
  const successful = state.results.filter((result) => result.status === "success");
  const others = state.results.filter((result) => result.status !== "success")
    .sort((a, b) => Number(a.index) - Number(b.index));
  const numericKeys = new Set(["index", "rtt", "rtt_std", "http", "average", "maximum"]);
  successful.sort((a, b) => {
    if (state.sortKey === "name" || state.sortKey === "type") {
      const av = escapeText(a[state.sortKey]).toLocaleLowerCase();
      const bv = escapeText(b[state.sortKey]).toLocaleLowerCase();
      return state.sortDesc ? bv.localeCompare(av, "zh-CN") : av.localeCompare(bv, "zh-CN");
    }
    if (!numericKeys.has(state.sortKey)) return Number(a.index) - Number(b.index);
    const av = Number(a[state.sortKey] ?? (state.sortDesc ? -1 : 1e12));
    const bv = Number(b[state.sortKey] ?? (state.sortDesc ? -1 : 1e12));
    return state.sortDesc ? bv - av : av - bv;
  });
  return successful.concat(others);
}

function renderTable() {
  const body = $("#result-body");
  const rows = sortedResults();
  const activeNames = new Set(rows.map((result) => result.name));

  for (const [name, row] of resultRows) {
    if (!activeNames.has(name)) {
      row.remove();
      resultRows.delete(name);
    }
  }

  for (const result of rows) {
    let row = resultRows.get(result.name);
    if (!row) {
      row = document.createElement("tr");
      row.dataset.name = result.name;
      resultRows.set(result.name, row);
    }
    updateResultRow(row, result);
    row.classList.toggle("selected", state.selectedName === result.name);
    row.classList.toggle("row-testing", result.status === "testing");
    row.classList.toggle("row-pending", result.status === "pending");
  }

  if (state.selectedName && !activeNames.has(state.selectedName)) {
    state.selectedName = null;
  }

  rows.forEach((result, index) => {
    const row = resultRows.get(result.name);
    const current = body.children[index] || null;
    if (current !== row) body.insertBefore(row, current);
  });

  $("#empty-state").classList.toggle("hidden", Boolean(rows.length));
  updateSortMarks();
}

function updateResultRow(row, result) {
  const snapshot = JSON.stringify(result);
  if (row.dataset.snapshot === snapshot) return;

  const index = cell(String(result.index), "col-index");
  const name = cell(result.name, "col-name cell-name");
  if (["failed", "cancelled"].includes(result.status)) {
    name.classList.add("failed");
  }
  if (result.status === "testing") {
    const badge = document.createElement("span");
    badge.className = "node-status-badge testing";
    const dot = document.createElement("span");
    dot.className = "status-dot";
    badge.append(dot, document.createTextNode("测试中"));
    name.append(badge);
  } else if (result.status === "pending") {
    const badge = document.createElement("span");
    badge.className = "node-status-badge pending";
    badge.textContent = "等待";
    name.append(badge);
  }
  name.title = result.name;
  const type = cell(result.type, "col-type");
  const errors = result.errors || {};
  const rtt = metricNumberCell(
    result.rtt,
    "ms",
    "col-num",
    latencyClass(result.rtt),
    errors.rtt,
  );
  const std = metricNumberCell(
    result.rtt_std,
    "ms",
    "col-num",
    latencyClass(result.rtt_std),
    errors.rtt,
  );
  const http = metricNumberCell(
    result.http,
    "ms",
    "col-num",
    latencyClass(result.http),
    errors.http,
  );
  const average = metricNumberCell(
    result.average,
    "MB/s",
    "col-speed",
    "speed-cell",
    errors.download,
  );
  const maximum = metricNumberCell(
    result.maximum,
    "MB/s",
    "col-speed",
    "speed-cell",
    errors.download,
  );
  const sparkline = chartCell(
    Array.isArray(result.samples) ? result.samples : [],
    errors.download,
  );
  const udp = cell(result.udp || "未测试", "col-udp muted-cell");

  row.replaceChildren(
    index,
    name,
    type,
    rtt,
    std,
    http,
    average,
    maximum,
    sparkline,
    udp,
  );
  row.dataset.snapshot = snapshot;
  row.dataset.status = result.status;
}

function cell(text, className) {
  const td = document.createElement("td");
  td.className = className;
  td.textContent = text;
  return td;
}

function numberCell(value, unit, columnClass, colorClass = "") {
  const td = cell(formatNumber(value, value >= 100 ? 1 : 2, unit), `${columnClass} ${colorClass}`);
  return td;
}

function metricNumberCell(
  value,
  unit,
  columnClass,
  colorClass = "",
  error = "",
) {
  if (error) {
    const td = cell("失败", `${columnClass} metric-failed`);
    td.title = error;
    return td;
  }
  return numberCell(value, unit, columnClass, colorClass);
}

function chartCell(samples, error = "") {
  const td = document.createElement("td");
  td.className = "col-chart";
  if (error) {
    td.classList.add("metric-failed");
    td.textContent = "失败";
    td.title = error;
    return td;
  }
  const source = samples.map(Number).filter(Number.isFinite);
  if (!source.length) {
    td.textContent = "—";
    return td;
  }

  const chart = document.createElementNS(SVG_NS, "svg");
  chart.setAttribute("class", "sparkline");
  chart.setAttribute("viewBox", "0 0 200 24");
  chart.setAttribute("preserveAspectRatio", "none");
  chart.setAttribute("role", "img");
  chart.setAttribute(
    "aria-label",
    `速度样本 ${source.length} 个，最高 ${Math.max(...source).toFixed(2)} MB/s`,
  );

  chartCell.serial = (chartCell.serial || 0) + 1;
  const gradientId = `speed-gradient-${chartCell.serial}`;
  const defs = document.createElementNS(SVG_NS, "defs");
  const gradient = document.createElementNS(SVG_NS, "linearGradient");
  gradient.setAttribute("id", gradientId);
  gradient.setAttribute("x1", "0");
  gradient.setAttribute("y1", "0");
  gradient.setAttribute("x2", "0");
  gradient.setAttribute("y2", "1");
  const topStop = document.createElementNS(SVG_NS, "stop");
  topStop.setAttribute("offset", "0%");
  topStop.style.stopColor = "var(--blue)";
  topStop.style.stopOpacity = ".95";
  const bottomStop = document.createElementNS(SVG_NS, "stop");
  bottomStop.setAttribute("offset", "100%");
  bottomStop.style.stopColor = "var(--blue)";
  bottomStop.style.stopOpacity = ".45";
  gradient.append(topStop, bottomStop);
  defs.append(gradient);
  chart.append(defs);

  const visible = compactSpeedSamples(source);
  const maximum = Math.max(0.001, ...visible.map((item) => item.value));
  const gap =
    visible.length > 36 ? 0.65 : visible.length > 24 ? 1.2 : 2.2;
  const barWidth = Math.max(
    0.55,
    (200 - gap * (visible.length - 1)) / visible.length,
  );
  const baseline = 23.2;
  const plotHeight = 20.8;

  visible.forEach((item, index) => {
    const barHeight =
      item.value === 0
        ? 0
        : Math.max(1, (item.value / maximum) * plotHeight);
    const barX = index * (barWidth + gap);
    const barTop = baseline - barHeight;
    const radius = Math.min(barWidth / 2, 2.6, barHeight / 2);
    const bar = document.createElementNS(SVG_NS, "path");
    bar.setAttribute("class", "speed-bar");
    bar.setAttribute(
      "d",
      barHeight === 0
        ? `M ${barX} ${baseline} H ${barX + barWidth}`
        : [
            `M ${barX} ${baseline}`,
            `L ${barX} ${barTop + radius}`,
            `Q ${barX} ${barTop} ${barX + radius} ${barTop}`,
            `L ${barX + barWidth - radius} ${barTop}`,
            `Q ${barX + barWidth} ${barTop} ${barX + barWidth} ${barTop + radius}`,
            `L ${barX + barWidth} ${baseline}`,
            "Z",
          ].join(" "),
    );
    bar.setAttribute("fill", `url(#${gradientId})`);
    const start = (
      item.startIndex * SPEED_SAMPLE_INTERVAL_SECONDS
    ).toFixed(2);
    const end = (item.endIndex * SPEED_SAMPLE_INTERVAL_SECONDS).toFixed(2);
    const title = document.createElementNS(SVG_NS, "title");
    title.textContent =
      item.startIndex + 1 === item.endIndex
        ? `${end} 秒：${item.value.toFixed(2)} MB/s`
        : `${start}–${end} 秒峰值：${item.value.toFixed(2)} MB/s`;
    bar.append(title);
    chart.append(bar);
  });

  const baselineLine = document.createElementNS(SVG_NS, "line");
  baselineLine.setAttribute("class", "speed-baseline");
  baselineLine.setAttribute("x1", "0");
  baselineLine.setAttribute("y1", String(baseline + 0.35));
  baselineLine.setAttribute("x2", "200");
  baselineLine.setAttribute("y2", String(baseline + 0.35));
  chart.append(baselineLine);
  td.append(chart);
  return td;
}

const SVG_NS = "http://www.w3.org/2000/svg";
const SPEED_SAMPLE_INTERVAL_SECONDS = 0.25;
const MAX_SPEED_BARS = 48;

function compactSpeedSamples(samples) {
  if (samples.length <= MAX_SPEED_BARS) {
    return samples.map((value, index) => ({
      value,
      startIndex: index,
      endIndex: index + 1,
    }));
  }
  const compacted = [];
  for (let index = 0; index < MAX_SPEED_BARS; index += 1) {
    const startIndex = Math.floor((index * samples.length) / MAX_SPEED_BARS);
    const endIndex = Math.max(
      startIndex + 1,
      Math.floor(((index + 1) * samples.length) / MAX_SPEED_BARS),
    );
    const bucket = samples.slice(startIndex, endIndex);
    compacted.push({
      value: Math.max(...bucket),
      startIndex,
      endIndex,
    });
  }
  return compacted;
}

function updateSortMarks() {
  $$("#result-table th").forEach((th) => {
    const mark = th.querySelector(".sort-mark");
    if (mark) mark.remove();
    if (th.dataset.key === state.sortKey) {
      const span = document.createElement("span");
      span.className = "sort-mark";
      span.textContent = state.sortDesc ? " ▼" : " ▲";
      th.append(span);
    }
  });
}

function mergeResult(result) {
  const index = state.results.findIndex((item) => item.name === result.name);
  if (index >= 0) state.results[index] = result;
  else state.results.push(result);
}

function schedulePoll(delay) {
  if (state.pollTimer !== null) clearTimeout(state.pollTimer);
  state.pollTimer = null;
  if (!state.initialized || !pywebviewApi()) {
    state.polling = false;
    return;
  }
  state.polling = true;
  state.pollTimer = setTimeout(pollBackend, delay);
}

function startPolling() {
  if (!state.initialized) return;
  schedulePoll(250);
}

function scheduleBridgeInit(delay = 350) {
  if (state.initialized || state.bridgeRetryTimer !== null) return;
  state.bridgeRetryTimer = setTimeout(() => {
    state.bridgeRetryTimer = null;
    init();
  }, delay);
}

async function init() {
  if (state.initialized || state.bootstrapping) return;
  state.bridgeAttempts += 1;
  const api = pywebviewApi();
  if (!api || typeof api.bootstrap !== "function") {
    $("#status-label").textContent = "正在初始化界面桥接…";
    if (state.bridgeAttempts === 1 || state.bridgeAttempts % 10 === 0) {
      reportClientLog("warning", "界面桥接方法尚未就绪", {
        attempt: state.bridgeAttempts,
        apiPresent: Boolean(api),
        apiKeys: api ? Object.keys(api).slice(0, 20) : [],
      });
    }
    scheduleBridgeInit(350);
    return;
  }
  state.bootstrapping = true;
  if (state.bridgeRetryTimer !== null) {
    clearTimeout(state.bridgeRetryTimer);
    state.bridgeRetryTimer = null;
  }
  populateSettings();
  $("#status-label").textContent = "正在加载上次配置和背景…";
  try {
    const data = await api.bootstrap();
    applyState(data, true);
    state.initialized = true;
    state.bridgeAttempts = 0;
    reportClientLog("info", "前端桥接初始化成功", {
      version: data.version || "",
    });
    $("#status-label").textContent = data.status || "就绪。";
    startPolling();
  } catch (error) {
    state.initialized = false;
    $("#status-label").textContent = "界面桥接正在就绪，正在重试…";
    reportClientLog("error", "前端启动加载失败", {
      attempt: state.bridgeAttempts,
      error: String(error?.message || error),
    });
    scheduleBridgeInit(500);
  } finally {
    state.bootstrapping = false;
  }
}

async function pollBackend() {
  state.pollTimer = null;
  const api = pywebviewApi();
  if (
    !state.initialized ||
    !api ||
    typeof api.poll !== "function"
  ) {
    const message = "轮询接口尚未就绪";
    if (message !== state.lastPollError) {
      state.lastPollError = message;
      reportClientLog("warning", message, {
        apiPresent: Boolean(api),
      });
    }
    if (state.initialized) schedulePoll(500);
    return;
  }
  if (state.pollInFlight) {
    schedulePoll(500);
    return;
  }
  state.pollInFlight = true;
  try {
    const data = await api.poll();
    let tableChanged = false;
    if (data.resolved_theme) setTheme(data.resolved_theme, data.theme_mode);
    if (data.status) $("#status-label").textContent = data.status;
    if (data.summary) state.summary = data.summary;
    for (const event of data.events || []) {
      if (event.type === "node_started") {
        state.activeNodes.add(event.result.name);
        mergeResult(event.result);
        tableChanged = true;
      } else if (event.type === "node_progress") {
        mergeResult(event.result);
        tableChanged = true;
      } else if (event.type === "node_finished") {
        state.activeNodes.delete(event.result.name);
        mergeResult(event.result);
        tableChanged = true;
      } else if (event.type === "complete") {
        state.results = event.results || state.results;
        state.activeNodes.clear();
        tableChanged = true;
      } else if (event.type === "cancelled") {
        state.activeNodes.clear();
        tableChanged = true;
      } else if (event.type === "error") {
        notify(event.message || "测速失败", true);
      }
    }
    if (typeof data.window_maximized === "boolean") {
      setWindowMaximized(data.window_maximized);
    }
    setBusy(Boolean(data.busy));
    updateSummary();
    if (tableChanged) renderTable();
    if (state.lastPollError) {
      reportClientLog("info", "轮询已恢复", {
        previousError: state.lastPollError,
      });
      state.lastPollError = "";
    }
  } catch (error) {
    const message = String(error?.message || error);
    if (message !== state.lastPollError) {
      state.lastPollError = message;
      reportClientLog("warning", "轮询接口调用失败", { error: message });
    }
  } finally {
    state.pollInFlight = false;
    schedulePoll(state.busy ? 300 : 800);
  }
}

function populateSettings() {
  const s = state.settings;
  $("#set-ping").value = s.ping_count;
  $("#set-timeout").value = s.timeout_seconds;
  $("#set-duration").value = s.speed_duration_seconds;
  $("#set-cap").value = s.speed_cap_mb;
  $("#set-latency-url").value = s.latency_url;
  $("#set-speed-url").value = s.speed_url;
  $("#set-filter").value = s.name_filter;
  $("#set-parallel").value = s.parallel_nodes;
  updateBackgroundPathField();
}

function readSettingsFromForm() {
  const settings = {
    ping_count: Number($("#set-ping").value),
    timeout_seconds: Number($("#set-timeout").value),
    speed_duration_seconds: Number($("#set-duration").value),
    speed_cap_mb: Number($("#set-cap").value),
    latency_url: $("#set-latency-url").value.trim(),
    speed_url: $("#set-speed-url").value.trim(),
    name_filter: $("#set-filter").value.trim(),
    parallel_nodes: Number($("#set-parallel").value),
  };
  if (!Number.isInteger(settings.ping_count) || settings.ping_count < 1 || settings.ping_count > 50) throw new Error("Ping 次数无效");
  if (settings.timeout_seconds < 0.5 || settings.timeout_seconds > 30) throw new Error("超时时间无效");
  if (settings.speed_duration_seconds < 1 || settings.speed_duration_seconds > 120) throw new Error("测速时长无效");
  if (!Number.isInteger(settings.speed_cap_mb) || settings.speed_cap_mb < 1) throw new Error("流量上限无效");
  if (!Number.isInteger(settings.parallel_nodes) || settings.parallel_nodes < 1 || settings.parallel_nodes > 8) throw new Error("并行数无效");
  new URL(settings.latency_url);
  new URL(settings.speed_url);
  if (settings.name_filter) new RegExp(settings.name_filter);
  return settings;
}

async function saveSettings() {
  const api = pywebviewApi();
  if (!api) {
    notify("设置保存失败：界面桥接尚未就绪", true);
    return;
  }
  let settings;
  try {
    settings = readSettingsFromForm();
  } catch (error) {
    notify(String(error.message || error), true);
    return;
  }

  const button = $("#btn-save-settings");
  const originalText = button.textContent;
  button.disabled = true;
  button.textContent = "正在保存…";
  try {
    const result = await api.save_settings(settings);
    if (!result?.ok) {
      notify(result?.message || "设置保存失败", true);
      return;
    }
    state.settings = { ...state.settings, ...(result.settings || settings) };
    populateSettings();
    closeModal("settings-modal");
    notify("测速设置已保存");
  } catch (error) {
    notify(`设置保存失败：${error.message || error}`, true);
  } finally {
    button.disabled = false;
    button.textContent = originalText;
  }
}

async function chooseYaml() {
  const api = pywebviewApi();
  if (!api) return;
  const result = await api.choose_yaml();
  if (result?.ok) {
    applyState({ ...result, busy: false });
    notify(`已加载 ${state.nodes.length} 个节点`);
  } else if (!result?.cancelled) {
    notify(result?.message || "配置导入失败", true);
  }
}

async function startTest() {
  const api = pywebviewApi();
  if (!api || state.busy || !state.nodes.length) return;
  setBusy(true);
  $("#status-label").textContent = "正在启动测速…";
  try {
    const result = await api.start_test(state.settings);
    if (!result?.ok) {
      setBusy(false);
      notify(result?.message || "无法开始测速", true);
      return;
    }
    state.activeNodes.clear();
    applyState(result);
    notify("测速已开始");
  } catch (error) {
    setBusy(false);
    notify(`无法开始测速：${error.message || error}`, true);
  }
}

async function chooseBackground() {
  const button = $("#btn-background-path");
  if (!button || button.disabled) return;
  button.disabled = true;
  try {
    const result = await pywebviewApi()?.choose_background();
    if (result?.ok) {
      setBackground(result.background);
      if (typeof result.background_path === "string") {
        state.backgroundPath = result.background_path;
      }
      updateBackgroundPathField();
      notify("背景图片已更换");
    } else if (!result?.cancelled && result?.message) {
      notify(result.message, true);
    }
  } catch (error) {
    notify(`背景图片更换失败：${error.message || error}`, true);
  } finally {
    button.disabled = false;
  }
}

function releaseWindowDrag() {
  state.dragRequested = false;
}

async function startWindowDrag(event) {
  if (event.button !== 0 || state.dragRequested) return;
  const api = pywebviewApi();
  if (!api || typeof api.start_window_drag !== "function") {
    reportClientLog("warning", "标题栏拖动接口尚未就绪");
    return;
  }
  event.preventDefault();
  state.dragRequested = true;
  try {
    const result = await api.start_window_drag();
    if (!result?.ok) {
      reportClientLog("warning", "标题栏原生拖动未启动");
    }
  } catch (error) {
    reportClientLog("error", "标题栏拖动调用失败", {
      error: String(error?.message || error),
    });
  } finally {
    // Do not keep a time-based lock here. While the native move loop owns
    // the mouse the next mousedown cannot arrive; once the bridge call
    // returns, the following drag must be accepted immediately.
    releaseWindowDrag();
  }
}

function bindEvents() {
  initializeDropdowns();
  if ($("#result-body").dataset.clickBound !== "true") {
    $("#result-body").dataset.clickBound = "true";
    $("#result-body").addEventListener("click", (event) => {
      const row = event.target.closest("tr[data-name]");
      if (!row) return;
      const result = state.results.find(
        (item) => item.name === row.dataset.name,
      );
      if (!result) return;
      state.selectedName = result.name;
      $("#status-label").textContent = result.error
        ? `${result.name}：${result.error}`
        : result.status === "success"
          ? `${result.name}：RTT ${formatNumber(result.rtt, 1, "ms")}，平均 ${formatNumber(result.average, 2, "MB/s")}`
          : `${result.name}：等待测试`;
      $$("#result-body tr").forEach((item) => {
        item.classList.remove("selected");
      });
      row.classList.add("selected");
    });
  }
  $("#btn-import").addEventListener("click", chooseYaml);
  $("#btn-subscribe").addEventListener("click", () => openModal("subscribe-modal"));
  $("#btn-settings").addEventListener("click", () => {
    populateSettings();
    openModal("settings-modal");
  });
  $("#btn-start").addEventListener("click", startTest);
  $("#btn-stop").addEventListener("click", async () => {
    try {
      await pywebviewApi()?.cancel_test();
    } catch (error) {
      reportClientLog("error", "停止测速调用失败", {
        error: String(error?.message || error),
      });
    }
  });
  $("#btn-help").addEventListener("click", () => openModal("help-modal"));
  $("#btn-background-path").addEventListener("click", chooseBackground);
  $("#btn-export-json").addEventListener("click", () => exportResult("json"));
  $("#btn-export-csv").addEventListener("click", () => exportResult("csv"));
  $("#btn-subscribe-confirm").addEventListener("click", loadSubscription);
  $("#subscribe-url").addEventListener("keydown", (event) => {
    if (event.key === "Enter") loadSubscription();
  });
  $("#btn-save-settings").addEventListener("click", saveSettings);
  const windowAction = async (action) => {
    const api = pywebviewApi();
    if (!api || typeof api.window_action !== "function") {
      reportClientLog("error", "窗口控制接口不可用", { action });
      $("#status-label").textContent = "窗口控制接口尚未就绪，请稍后重试";
      return;
    }
    try {
      const result = await api.window_action(action);
      if (typeof result?.maximized === "boolean") {
        setWindowMaximized(result.maximized);
      }
    } catch (error) {
      reportClientLog("error", "窗口控制操作失败", {
        action,
        error: String(error?.message || error),
      });
    }
  };
  $("#btn-minimize").addEventListener("click", () => windowAction("minimize"));
  $("#btn-maximize").addEventListener("click", () => windowAction("maximize"));
  $("#btn-close").addEventListener("click", () => windowAction("close"));
  $(".title-drag").addEventListener("mousedown", startWindowDrag);
  $(".title-drag").addEventListener("dblclick", () => windowAction("maximize"));
  window.addEventListener("mouseup", releaseWindowDrag, true);
  window.addEventListener("blur", releaseWindowDrag);

  $$(".modal-close, [data-close]").forEach((button) => {
    button.addEventListener("click", () => closeModal(button.dataset.close));
  });
  $$(".modal").forEach((modal) => {
    modal.addEventListener("mousedown", (event) => {
      if (event.target === modal) modal.classList.add("hidden");
    });
  });
  $$("#result-table th").forEach((th) => {
    th.addEventListener("click", () => {
      const key = th.dataset.key;
      if (state.sortKey === key) state.sortDesc = !state.sortDesc;
      else {
        state.sortKey = key;
        const ascendingFirst = new Set([
          "index",
          "name",
          "type",
          "rtt",
          "rtt_std",
          "http",
        ]);
        state.sortDesc = !ascendingFirst.has(key);
      }
      renderTable();
    });
  });

  let dragDepth = 0;
  window.addEventListener("dragenter", (event) => {
    if (!event.dataTransfer?.types.includes("Files")) return;
    event.preventDefault();
    dragDepth += 1;
    if (!state.busy) $("#drop-mask").classList.remove("hidden");
  });
  window.addEventListener("dragover", (event) => event.preventDefault());
  window.addEventListener("dragleave", () => {
    dragDepth = Math.max(0, dragDepth - 1);
    if (!dragDepth) $("#drop-mask").classList.add("hidden");
  });
  window.addEventListener("drop", async (event) => {
    event.preventDefault();
    dragDepth = 0;
    $("#drop-mask").classList.add("hidden");
    if (state.busy) {
      notify("当前正在测速，暂时不能切换配置。", true);
      return;
    }
    const file = event.dataTransfer?.files?.[0];
    if (!file) return;
    if (!/\.(ya?ml)$/i.test(file.name)) {
      notify("请拖入 YAML 或 YML 文件", true);
      return;
    }
    try {
      const content = await file.text();
      const result = await pywebviewApi().load_yaml_content(file.name, content);
      window.NodeScope.applyDroppedState(result);
    } catch (error) {
      notify(`YAML 加载失败：${error}`, true);
    }
  });
}

async function loadSubscription() {
  const url = $("#subscribe-url").value.trim();
  if (!url) {
    notify("请输入订阅链接", true);
    return;
  }
  const button = $("#btn-subscribe-confirm");
  button.disabled = true;
  button.textContent = "正在导入…";
  try {
    const result = await pywebviewApi().load_subscription(url);
    if (result?.ok) {
      $("#subscribe-url").value = "";
      closeModal("subscribe-modal");
      applyState(result);
      notify(`已加载 ${state.nodes.length} 个节点`);
    } else {
      notify(result?.message || "订阅导入失败", true);
    }
  } finally {
    button.disabled = false;
    button.textContent = "导入";
  }
}

async function exportResult(kind) {
  const result = await pywebviewApi()?.export_results(kind);
  if (result?.ok) notify(`已导出：${result.path}`);
  else if (!result?.cancelled && result?.message) notify(result.message, true);
}

window.NodeScope = {
  applyDroppedState(data) {
    if (data?.ok) {
      applyState({ ...data, busy: false });
      notify(`已拖入并加载 ${state.nodes.length} 个节点`);
    } else {
      notify(data?.message || "YAML 加载失败", true);
    }
  },
  notify,
};

document.getElementById("status-label").textContent = "界面脚本已加载，等待桥接…";
const embeddedBootstrap = readEmbeddedBootstrap();
if (embeddedBootstrap) {
  populateSettings();
  applyState(embeddedBootstrap, true);
  state.initialized = true;
  $("#status-label").textContent = embeddedBootstrap.status || "就绪。";
  startPolling();
} else {
  scheduleBridgeInit(120);
}
document.addEventListener("DOMContentLoaded", () => {
  bindEvents();
});
window.addEventListener("pywebviewready", init);
window.addEventListener("error", (event) => {
  reportClientLog("error", "前端未捕获异常", {
    message: String(event.message || ""),
    source: String(event.filename || ""),
    line: Number(event.lineno || 0),
  });
});
window.addEventListener("unhandledrejection", (event) => {
  const reason = event.reason;
  reportClientLog("error", "前端未处理 Promise 异常", {
    message: String(reason?.message || reason || ""),
  });
});
