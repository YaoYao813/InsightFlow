const TOKEN_KEY = "insightflow.token";
const THEME_KEY = "insightflow.theme";
const MAX_TABLE_ROWS = 100;
const MAX_CHART_ROWS = 20;

const $ = (selector, root = document) => root.querySelector(selector);

const loginView = $("#login-view");
const appView = $("#app-view");
const loginForm = $("#login-form");
const loginError = $("#login-error");
const loginButton = $("#login-button");
const messagesEl = $("#messages");
const composer = $("#composer");
const promptEl = $("#prompt");
const sendButton = $("#send");
const statusLine = $("#status-line");
const userChip = $("#user-chip");
const samplesEl = $("#samples");
const themeButton = $("#theme-toggle");

const state = {
  token: sessionStorage.getItem(TOKEN_KEY),
  user: null,
  conversationId: null,
  busy: false,
  controller: null,
  timer: null,
  startedAt: 0,
  currentStatus: "",
};

const STAGE_LABELS = {
  context: "上下文",
  intent_llm: "意图 LLM",
  sql_llm: "SQL LLM",
  repair_llm: "修复 LLM",
  guard: "SQL 治理",
  execute: "只读执行",
  analyze: "分析",
  report: "报告",
  total: "总计",
};

const COLUMN_LABELS = {
  channel_name: "渠道",
  category_name: "品类",
  brand: "品牌",
  province: "省份",
  region: "区域",
  user_level: "用户等级",
  month: "月份",
  quarter: "季度",
  day: "日期",
  order_date_key: "日期",
  gmv: "GMV",
  order_count: "订单数",
  refund_amount: "退款金额",
  refund_rate: "退款率",
  aov: "客单价",
  paid_users: "支付用户数",
  paid_user_count: "支付用户数",
  new_user_gmv: "新客 GMV",
  new_user_count: "新客数",
  repurchase_rate: "复购率",
  item_quantity: "商品件数",
  discount_amount: "优惠金额",
  seckill_gmv: "秒杀 GMV",
  available_stock: "可用库存",
  sku_sell_through: "售罄率",
};

function friendlyName(name) {
  return COLUMN_LABELS[String(name)] || String(name);
}

const SAMPLES = [
  "2025 年各渠道 GMV 是多少？",
  "2025 年退款率是多少？",
  "2025 年 GMV 最高的前 5 个品类是哪些？",
  "2025 年每月支付订单数是多少？",
  "今天天气怎么样？",
];

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}

function setText(node, text) {
  node.textContent = text === undefined || text === null ? "" : String(text);
}

function formatNumber(value, compact = false) {
  if (value === null || value === undefined || value === "") return "";
  const number = typeof value === "number" ? value : Number(String(value).replace(/,/g, ""));
  if (!Number.isFinite(number)) return String(value);
  return new Intl.NumberFormat("zh-CN", {
    notation: compact ? "compact" : "standard",
    maximumFractionDigits: compact ? 1 : 2,
  }).format(number);
}

function numericValue(value) {
  if (typeof value === "number") return Number.isFinite(value) ? value : null;
  if (typeof value !== "string") return null;
  const cleaned = value.trim().replace(/,/g, "").replace(/^[¥$]/, "");
  if (!cleaned || cleaned === "-") return null;
  const number = Number(cleaned);
  return Number.isFinite(number) ? number : null;
}

function isNumericType(type, value) {
  if (typeof value === "number") return true;
  const normalized = String(type || "").toUpperCase();
  return /^(BIGINT|INTEGER|SMALLINT|TINYINT|HUGEINT|DECIMAL|NUMERIC|DOUBLE|FLOAT|REAL)/.test(
    normalized,
  );
}

function isRateName(name) {
  return /rate|ratio|率/i.test(String(name || ""));
}

function formatMeasure(value, rate = false, compact = false) {
  if (rate) {
    return new Intl.NumberFormat("zh-CN", {
      style: "percent",
      maximumFractionDigits: compact ? 1 : 2,
    }).format(value);
  }
  return formatNumber(value, compact);
}

function truncate(text, length) {
  const value = String(text ?? "");
  return value.length > length ? `${value.slice(0, length - 1)}…` : value;
}

/* ---------- Theme ---------- */

function applyTheme(theme) {
  if (theme === "light" || theme === "dark") {
    document.documentElement.dataset.theme = theme;
  } else {
    delete document.documentElement.dataset.theme;
  }
}

function initTheme() {
  const saved = localStorage.getItem(THEME_KEY);
  applyTheme(saved);
  themeButton.addEventListener("click", () => {
    const current =
      document.documentElement.dataset.theme ||
      (window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
    const next = current === "dark" ? "light" : "dark";
    applyTheme(next);
    localStorage.setItem(THEME_KEY, next);
  });
}

/* ---------- API ---------- */

class ApiError extends Error {
  constructor(message, status) {
    super(message);
    this.status = status;
  }
}

async function api(path, options = {}) {
  const headers = { "Content-Type": "application/json", ...(options.headers || {}) };
  if (state.token) headers.Authorization = `Bearer ${state.token}`;
  const response = await fetch(path, { ...options, headers });
  const body = await response.json().catch(() => null);
  if (!response.ok) {
    throw new ApiError(body?.message || `请求失败（HTTP ${response.status}）`, response.status);
  }
  if (body && body.code !== 0) {
    throw new ApiError(body.message || "请求失败", response.status);
  }
  return body?.data;
}

function clearSession() {
  state.token = null;
  state.user = null;
  state.conversationId = null;
  sessionStorage.removeItem(TOKEN_KEY);
}

/* ---------- Login / app shell ---------- */

function showLogin(message) {
  appView.hidden = true;
  loginView.hidden = false;
  if (message) {
    setText(loginError, message);
    loginError.hidden = false;
  } else {
    loginError.hidden = true;
  }
  window.setTimeout(() => $("#password")?.focus(), 0);
}

function showApp() {
  loginView.hidden = true;
  appView.hidden = false;
  renderSamples();
  renderEmptyState();
  promptEl.focus();
}

function renderUser() {
  if (!state.user) {
    setText(userChip, "");
    return;
  }
  const roles = state.user.roles?.join(" / ") || "";
  setText(userChip, roles ? `${state.user.display_name || state.user.username} · ${roles}` : state.user.username);
}

function renderSamples() {
  samplesEl.replaceChildren();
  for (const sample of SAMPLES) {
    const button = el("button", "sample", sample);
    button.type = "button";
    button.addEventListener("click", () => {
      promptEl.value = sample;
      promptEl.focus();
      promptEl.dispatchEvent(new Event("input"));
    });
    samplesEl.append(button);
  }
}

function renderEmptyState() {
  if (messagesEl.childElementCount > 0) return;
  const wrap = el("div", "empty-state");
  wrap.append(el("p", "eyebrow", "Read-only analytics"));
  wrap.append(el("h2", null, "从一个业务问题开始"));
  wrap.append(
    el(
      "p",
      null,
      "例如“2025 年各渠道 GMV 是多少？”。回答会附带生成的 SQL、结果表、引用来源和阶段耗时。",
    ),
  );
  messagesEl.append(wrap);
}

async function login(event) {
  event.preventDefault();
  loginError.hidden = true;
  loginButton.disabled = true;
  loginButton.textContent = "登录中…";
  try {
    const data = await api("/api/v1/auth/login", {
      method: "POST",
      body: JSON.stringify({
        username: $("#username").value.trim(),
        password: $("#password").value,
      }),
    });
    state.token = data.access_token;
    state.user = data.user;
    sessionStorage.setItem(TOKEN_KEY, state.token);
    renderUser();
    showApp();
    $("#password").value = "";
  } catch (error) {
    showLogin(error.message || "登录失败");
  } finally {
    loginButton.disabled = false;
    loginButton.textContent = "登录";
  }
}

async function restoreSession() {
  if (!state.token) {
    showLogin();
    return;
  }
  try {
    const me = await api("/api/v1/auth/me");
    state.user = me;
    renderUser();
    showApp();
  } catch {
    clearSession();
    showLogin();
  }
}

function logout() {
  clearSession();
  messagesEl.replaceChildren();
  showLogin();
}

/* ---------- Chat surface ---------- */

function setBusy(busy) {
  state.busy = busy;
  sendButton.textContent = busy ? "停止" : "发送";
  sendButton.classList.toggle("primary", !busy);
  sendButton.classList.toggle("ghost", busy);
  promptEl.disabled = busy;
  if (!busy) {
    window.clearInterval(state.timer);
    state.timer = null;
  }
}

function setComposerStatus(message) {
  state.currentStatus = message || "";
  statusLine.replaceChildren();
  if (state.busy) {
    const dot = el("span", "live-dot");
    dot.setAttribute("aria-hidden", "true");
    statusLine.append(dot);
  }
  statusLine.append(document.createTextNode(state.currentStatus));
}

function stopTimer() {
  window.clearInterval(state.timer);
  state.timer = null;
}

function startTimer(card) {
  state.startedAt = Date.now();
  stopTimer();
  state.timer = window.setInterval(() => {
    const seconds = ((Date.now() - state.startedAt) / 1000).toFixed(1);
    card.setStatus(`${state.currentStatus || "正在分析"} · ${seconds}s`);
  }, 300);
}

function createAssistantCard() {
  const card = el("article", "message assistant");
  const head = el("div", "assistant-head");
  const identity = el("div", "assistant-identity");
  identity.append(el("span", "dot"));
  identity.append(document.createTextNode("InsightFlow"));
  const status = el("span", "assistant-status", "正在分析");
  head.append(identity, status);
  const body = el("div", "assistant-body");
  const answer = el("div", "answer muted", "正在理解问题…");
  body.append(answer);

  const sqlBlock = el("section", "result-block");
  sqlBlock.hidden = true;
  const sqlLabel = el("div", "block-label", "SQL");
  const sqlMeta = el("div", "sql-meta");
  const sqlPre = el("pre", "sql-block");
  const sqlCode = el("code");
  sqlPre.append(sqlCode);
  sqlBlock.append(sqlLabel, sqlMeta, sqlPre);

  const tableBlock = el("section", "result-block");
  tableBlock.hidden = true;
  const tableLabel = el("div", "block-label", "查询结果");
  const chartHolder = el("div");
  const tableMeta = el("div", "table-meta");
  const tableWrap = el("div", "table-wrap");
  tableBlock.append(tableLabel, chartHolder, tableWrap, tableMeta);

  const exportActions = el("div", "export-actions");
  exportActions.hidden = true;
  const exportNote = el("span", "export-note", "确定性渲染报告");
  const xlsxButton = el("button", "button ghost", "导出 Excel");
  const pdfButton = el("button", "button ghost", "导出 PDF");
  xlsxButton.type = "button";
  pdfButton.type = "button";
  exportActions.append(xlsxButton, pdfButton, exportNote);

  const citations = el("div", "citations");
  citations.hidden = true;

  const details = el("details", "stage-details");
  details.hidden = true;
  details.append(el("summary", null, "阶段耗时"));
  const stageGrid = el("div", "stage-grid");
  details.append(stageGrid);

  body.append(sqlBlock, tableBlock, exportActions, citations, details);
  card.append(head, body);
  messagesEl.append(card);

  let currentRunId = null;
  let hasTable = false;
  const runExport = async (format, button) => {
    if (!currentRunId) return;
    const original = button.textContent;
    button.disabled = true;
    button.textContent = "导出中…";
    try {
      await downloadExport(currentRunId, format);
      button.textContent = "已下载";
    } catch (error) {
      button.textContent = "导出失败";
      button.title = error.message;
    } finally {
      window.setTimeout(() => {
        button.textContent = original;
        button.disabled = false;
      }, 1600);
    }
  };
  xlsxButton.addEventListener("click", () => runExport("xlsx", xlsxButton));
  pdfButton.addEventListener("click", () => runExport("pdf", pdfButton));

  const api = {
    element: card,
    answer,
    sqlBlock,
    sqlMeta,
    sqlCode,
    tableBlock,
    chartHolder,
    tableWrap,
    tableMeta,
    citations,
    details,
    stageGrid,
    setStatus(text) {
      setText(status, text);
    },
    setAnswer(text, { muted = false, refusal = false } = {}) {
      setText(answer, text);
      answer.classList.toggle("muted", muted);
      answer.classList.toggle("refusal", refusal);
    },
    showSql(data) {
      if (!data?.sql) return;
      setText(sqlCode, data.sql_pretty || data.sql);
      sqlMeta.replaceChildren();
      if (data.validated !== undefined) {
        sqlMeta.append(el("span", `badge ${data.validated ? "good" : "warn"}`, data.validated ? "已通过治理" : "未通过治理"));
      }
      for (const table of data.tables || []) {
        sqlMeta.append(el("span", "badge", table));
      }
      if (data.limit_applied) {
        sqlMeta.append(el("span", "badge", `LIMIT ${data.limit_applied}`));
      }
      sqlBlock.hidden = false;
    },
    showTable(data) {
      if (!data || !Array.isArray(data.columns) || !Array.isArray(data.rows)) return;
      renderTable(api, data);
      tableBlock.hidden = false;
      hasTable = true;
      renderChart(chartHolder, data.columns, data.rows);
    },
    showExport(runId) {
      if (!hasTable || !runId) return;
      currentRunId = runId;
      exportActions.hidden = false;
    },
    addCitation(data) {
      if (!data) return;
      citations.hidden = false;
      const item = el("div", "citation");
      item.append(el("span", "citation-source", data.title || data.source_type || "依据"));
      item.append(el("span", "citation-text", data.snippet || ""));
      citations.append(item);
    },
    showTimings(timings) {
      if (!timings || !Object.keys(timings).length) return;
      details.hidden = false;
      stageGrid.replaceChildren();
      for (const [name, value] of Object.entries(timings)) {
        stageGrid.append(el("span", "stage-pill", `${STAGE_LABELS[name] || name} ${value}ms`));
      }
    },
  };
  return api;
}

function renderTable(card, data) {
  card.tableWrap.replaceChildren();
  const columns = data.columns;
  const rows = data.rows.slice(0, MAX_TABLE_ROWS);
  const table = el("table");
  const caption = el("caption", "sr-only", "查询结果表");
  table.append(caption);
  const thead = el("thead");
  const headRow = el("tr");
  for (const column of columns) {
    const rawName = String(column?.name ?? column);
    const th = el("th", null, friendlyName(rawName));
    th.title = rawName;
    if (isNumericType(column?.type, null)) {
      th.classList.add("num");
    }
    headRow.append(th);
  }
  thead.append(headRow);
  const tbody = el("tbody");
  for (const row of rows) {
    const tr = el("tr");
    row.forEach((value, index) => {
      const column = columns[index];
      const rawName = String(column?.name ?? column ?? "");
      const numeric = isNumericType(column?.type, value);
      let text = value === null || value === undefined ? "—" : String(value);
      if (numeric) {
        const number = numericValue(value);
        if (number !== null) text = formatMeasure(number, isRateName(rawName));
      }
      const td = el("td", null, text);
      if (numeric) td.classList.add("num");
      tr.append(td);
    });
    tbody.append(tr);
  }
  table.append(thead, tbody);
  card.tableWrap.append(table);
  const count = data.row_count ?? data.rows.length;
  const parts = [`${count} 行`];
  if (data.truncated) parts.push("服务端已截断");
  if (data.rows.length > rows.length) parts.push(`界面展示前 ${rows.length} 行`);
  setText(card.tableMeta, parts.join(" · "));
}

/* ---------- Chart ---------- */

const SVG_NS = "http://www.w3.org/2000/svg";

function svg(tag, attrs = {}) {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [key, value] of Object.entries(attrs)) {
    node.setAttribute(key, String(value));
  }
  return node;
}

function niceStep(value) {
  if (value <= 0) return 1;
  const exponent = Math.floor(Math.log10(value));
  const fraction = value / 10 ** exponent;
  const nice =
    fraction <= 1 ? 1 : fraction <= 2 ? 2 : fraction <= 2.5 ? 2.5 : fraction <= 3 ? 3 : fraction <= 5 ? 5 : 10;
  return nice * 10 ** exponent;
}

function axisScale(maxValue, count = 4) {
  const step = niceStep(Math.max(maxValue, 1) / count);
  const max = step * count;
  return {
    max,
    ticks: Array.from({ length: count + 1 }, (_, index) => step * index),
  };
}

function roundedRightBarPath(x, y, width, height, radius = 4) {
  if (width <= 0) return "";
  const r = Math.min(radius, width, height / 2);
  const right = x + width;
  return [
    `M${x},${y}`,
    `H${right - r}`,
    `Q${right},${y} ${right},${y + r}`,
    `V${y + height - r}`,
    `Q${right},${y + height} ${right - r},${y + height}`,
    `H${x}`,
    "Z",
  ].join(" ");
}

function attachTooltip(card, mark, label, value) {
  let tooltip = card.querySelector(".chart-tooltip");
  if (!tooltip) {
    tooltip = el("div", "chart-tooltip");
    tooltip.hidden = true;
    card.append(tooltip);
  }
  const show = (x, y) => {
    tooltip.replaceChildren();
    tooltip.append(el("span", "tooltip-value", value));
    tooltip.append(el("span", "tooltip-label", label));
    tooltip.style.left = `${x}px`;
    tooltip.style.top = `${y}px`;
    tooltip.hidden = false;
  };
  const hide = () => {
    tooltip.hidden = true;
  };
  mark.addEventListener("pointerenter", (event) => {
    const rect = card.getBoundingClientRect();
    show(event.clientX - rect.left, event.clientY - rect.top);
  });
  mark.addEventListener("pointermove", (event) => {
    const rect = card.getBoundingClientRect();
    show(event.clientX - rect.left, event.clientY - rect.top);
  });
  mark.addEventListener("pointerleave", hide);
  mark.addEventListener("focus", () => {
    const markRect = mark.getBoundingClientRect();
    const cardRect = card.getBoundingClientRect();
    show(markRect.left - cardRect.left + markRect.width / 2, markRect.top - cardRect.top);
  });
  mark.addEventListener("blur", hide);
}

function chartCard(title, subtitle) {
  const card = el("div", "chart-card");
  card.append(el("p", "chart-title", title));
  if (subtitle) card.append(el("p", "chart-subtitle", subtitle));
  return card;
}

function renderChart(holder, columns, rows) {
  holder.replaceChildren();
  if (!Array.isArray(columns) || columns.length === 0 || rows.length === 0) return;

  const labelName = friendlyName(columns[0]?.name ?? "类别");
  if (columns.length === 1) {
    const rawName = String(columns[0]?.name ?? "指标");
    const value = rows.length === 1 ? numericValue(rows[0][0]) : null;
    if (value === null) return;
    const tile = el("div", "stat-tile");
    tile.append(el("p", "stat-label", friendlyName(rawName)));
    tile.append(el("p", "stat-value", formatMeasure(value, isRateName(rawName))));
    tile.append(el("p", "stat-note", "查询结果"));
    holder.append(tile);
    return;
  }
  const measures = [];
  for (let index = 1; index < columns.length; index += 1) {
    const rawName = String(columns[index]?.name ?? `指标 ${index}`);
    const values = rows.map((row) => numericValue(row[index]));
    if (values.every((value) => value !== null)) {
      measures.push({
        index,
        rawName,
        name: friendlyName(rawName),
        rate: isRateName(rawName),
        values,
      });
    }
  }
  if (!measures.length) return;
  const measure = measures[0];
  const labels = rows.map((row) => String(row[0] ?? ""));
  const values = measure.values;

  if (rows.length === 1) {
    const tile = el("div", "stat-tile");
    tile.append(el("p", "stat-label", measure.name));
    tile.append(el("p", "stat-value", formatMeasure(values[0], measure.rate)));
    tile.append(el("p", "stat-note", `${labelName}：${labels[0]}`));
    holder.append(tile);
    return;
  }

  if (values.some((value) => value < 0)) {
    return; // A signed measure needs a diverging chart; keep the table only.
  }
  if (values.length > MAX_CHART_ROWS) {
    labels.length = MAX_CHART_ROWS;
    values.length = MAX_CHART_ROWS;
  }

  const timeLike = /日期|时间|date|time|month|月份|季度|quarter|year|年份|day|天/i.test(labelName);
  if (timeLike) {
    renderLineChart(holder, labelName, measure.name, labels, values, measure.rate);
  } else {
    renderBarChart(holder, labelName, measure.name, labels, values, measure.rate);
  }
}

function renderBarChart(holder, labelName, measureName, labels, values, rate = false) {
  const order = labels
    .map((label, index) => ({ label, value: values[index] }))
    .sort((a, b) => b.value - a.value)
    .slice(0, MAX_CHART_ROWS);
  const longest = Math.max(...order.map((item) => item.label.length), 4);
  const left = Math.min(150, Math.max(78, longest * 11 + 16));
  const right = 64;
  const top = 16;
  const rowHeight = 30;
  const barHeight = 20;
  const width = 640;
  const height = top + order.length * rowHeight + 34;
  const plotWidth = width - left - right;
  const maxValue = Math.max(...order.map((item) => item.value), 1);
  const { max, ticks } = axisScale(maxValue, 4);

  const card = chartCard(`${measureName} · 按${labelName}`, `按数值降序 · ${order.length} 项`);
  const chart = svg("svg", {
    class: "chart-svg",
    viewBox: `0 0 ${width} ${height}`,
    role: "img",
    "aria-label": `${measureName} 按${labelName}的条形图`,
  });

  for (const tick of ticks) {
    const x = left + (tick / max) * plotWidth;
    chart.append(svg("line", { class: "grid-line", x1: x, x2: x, y1: top, y2: height - 24 }));
    const text = svg("text", { x, y: height - 8, "text-anchor": "middle" });
    text.textContent = formatMeasure(tick, rate, true);
    chart.append(text);
  }
  chart.append(svg("line", { class: "baseline", x1: left, x2: left, y1: top, y2: height - 24 }));

  order.forEach((item, index) => {
    const y = top + index * rowHeight + (rowHeight - barHeight) / 2;
    const barWidth = (item.value / max) * plotWidth;
    const path = svg("path", {
      class: "bar",
      d: roundedRightBarPath(left, y, barWidth, barHeight),
      tabindex: "0",
      role: "graphics-symbol",
      "aria-label": `${item.label}：${formatMeasure(item.value, rate)}`,
    });
    chart.append(path);
    const label = svg("text", { x: left - 8, y: y + barHeight / 2 + 4, "text-anchor": "end" });
    label.textContent = truncate(item.label, 16);
    chart.append(label);
    const valueLabel = svg("text", {
      class: "value-label",
      x: left + barWidth + 7,
      y: y + barHeight / 2 + 4,
    });
    valueLabel.textContent = formatMeasure(item.value, rate, true);
    chart.append(valueLabel);
    attachTooltip(card, path, item.label, formatMeasure(item.value, rate));
  });

  card.append(chart);
  holder.append(card);
}

function renderLineChart(holder, labelName, measureName, labels, values, rate = false) {
  const width = 640;
  const height = 300;
  const left = 58;
  const right = 24;
  const top = 18;
  const bottom = 42;
  const plotWidth = width - left - right;
  const plotHeight = height - top - bottom;
  const maxValue = Math.max(...values, 1);
  const { max, ticks } = axisScale(maxValue, 4);
  const step = values.length > 1 ? plotWidth / (values.length - 1) : 0;
  const xAt = (index) => left + index * step;
  const yAt = (value) => top + plotHeight - (value / max) * plotHeight;

  const card = chartCard(`${measureName} · 按${labelName}`, `按时间顺序 · ${values.length} 个点`);
  const chart = svg("svg", {
    class: "chart-svg",
    viewBox: `0 0 ${width} ${height}`,
    role: "img",
    "aria-label": `${measureName} 随${labelName}变化的折线图`,
  });

  for (const tick of ticks) {
    const y = yAt(tick);
    chart.append(svg("line", { class: "grid-line", x1: left, x2: width - right, y1: y, y2: y }));
    const text = svg("text", { x: left - 8, y: y + 4, "text-anchor": "end" });
    text.textContent = formatMeasure(tick, rate, true);
    chart.append(text);
  }
  chart.append(
    svg("line", {
      class: "baseline",
      x1: left,
      x2: width - right,
      y1: top + plotHeight,
      y2: top + plotHeight,
    }),
  );

  const path = values.map((value, index) => `${index === 0 ? "M" : "L"}${xAt(index)},${yAt(value)}`).join(" ");
  chart.append(svg("path", { class: "line-path", d: path }));

  const labelEvery = Math.max(1, Math.ceil(values.length / 6));
  values.forEach((value, index) => {
    const point = svg("circle", {
      class: "point",
      cx: xAt(index),
      cy: yAt(value),
      r: 4,
      tabindex: "0",
      role: "graphics-symbol",
      "aria-label": `${labels[index]}：${formatMeasure(value, rate)}`,
    });
    chart.append(point);
    attachTooltip(card, point, labels[index], formatMeasure(value, rate));
    if (index % labelEvery === 0 || index === values.length - 1) {
      const text = svg("text", {
        x: xAt(index),
        y: height - 18,
        "text-anchor": index === 0 ? "start" : index === values.length - 1 ? "end" : "middle",
      });
      text.textContent = truncate(labels[index], 10);
      chart.append(text);
    }
  });

  const maxIndex = values.indexOf(Math.max(...values));
  const maxLabel = svg("text", {
    class: "value-label",
    x: xAt(maxIndex),
    y: Math.max(12, yAt(values[maxIndex]) - 10),
    "text-anchor": "middle",
  });
  maxLabel.textContent = formatMeasure(values[maxIndex], rate, true);
  chart.append(maxLabel);

  card.append(chart);
  holder.append(card);
}

/* ---------- SSE ---------- */

function parseSseBlock(block) {
  let event = "message";
  const dataLines = [];
  for (const line of block.split("\n")) {
    if (line.startsWith("event:")) event = line.slice(6).trim();
    else if (line.startsWith("data:")) dataLines.push(line.slice(5).trimStart());
  }
  if (!dataLines.length) return null;
  const raw = dataLines.join("\n");
  try {
    return { event, data: JSON.parse(raw) };
  } catch {
    return null;
  }
}

function handleEvent(card, event) {
  const { event: name, data } = event;
  switch (name) {
    case "status": {
      const message = data?.message || "正在分析";
      state.currentStatus = message;
      card.setStatus(message);
      setComposerStatus(message);
      break;
    }
    case "sql":
      card.showSql(data);
      break;
    case "table":
      card.showTable(data);
      break;
    case "citation":
      card.addCitation(data);
      break;
    case "message":
      if (data?.content) card.setAnswer(data.content);
      break;
    case "clarify": {
      card.setAnswer("");
      const box = el("div", "clarify-box");
      box.append(el("strong", null, data?.question || "请补充更明确的条件。"));
      const options = el("div", "clarify-options");
      for (const option of data?.options || []) {
        const button = el("button", "clarify-option", option);
        button.type = "button";
        button.addEventListener("click", () => {
          promptEl.value = option;
          promptEl.focus();
        });
        options.append(button);
      }
      box.append(options);
      card.answer.append(box);
      card.answer.classList.remove("muted");
      state.currentStatus = "需要澄清";
      stopTimer();
      card.setStatus("需要澄清");
      break;
    }
    case "refusal": {
      card.setAnswer(data?.reason || "超出可回答范围。", { refusal: true });
      const suggestions = data?.suggestions || [];
      if (suggestions.length) {
        const list = el("div", "clarify-options");
        for (const suggestion of suggestions) {
          const button = el("button", "clarify-option", suggestion);
          button.type = "button";
          button.addEventListener("click", () => {
            promptEl.value = suggestion;
            promptEl.focus();
          });
          list.append(button);
        }
        card.answer.append(list);
      }
      state.currentStatus = "已拒答";
      stopTimer();
      card.setStatus("已拒答");
      break;
    }
    case "error":
      card.setAnswer(data?.message || "查询失败。", { refusal: true });
      state.currentStatus = "失败";
      stopTimer();
      card.setStatus("失败");
      break;
    case "done": {
      const seconds = ((data?.latency_ms || 0) / 1000).toFixed(2);
      const label =
        data?.status === "refused"
          ? "已拒答"
          : data?.status === "clarify"
            ? "需要澄清"
            : data?.status === "error"
              ? "失败"
              : "完成";
      state.currentStatus = label;
      stopTimer();
      card.setStatus(`${label} · ${seconds}s`);
      card.showTimings(data?.stage_timings || {});
      if (data?.status === "success") card.showExport(data?.run_id);
      if (data?.conversation_id) state.conversationId = data.conversation_id;
      break;
    }
    default:
      break;
  }
}

async function downloadExport(runId, format) {
  let response;
  try {
    response = await fetch(`/api/v1/runs/${runId}/export?format=${format}`, {
      headers: { Authorization: `Bearer ${state.token}` },
    });
  } catch {
    throw new ApiError("网络错误，无法下载报告", 0);
  }
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new ApiError(payload?.message || `导出失败（HTTP ${response.status}）`, response.status);
  }
  const blob = await response.blob();
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = `insightflow-${runId}.${format}`;
  document.body.append(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

async function streamChat(message, card) {
  state.controller = new AbortController();
  const headers = { "Content-Type": "application/json", Authorization: `Bearer ${state.token}` };
  const body = { message };
  if (state.conversationId) body.conversation_id = state.conversationId;
  let response;
  try {
    response = await fetch("/api/v1/chat", {
      method: "POST",
      headers,
      body: JSON.stringify(body),
      signal: state.controller.signal,
    });
  } catch (error) {
    if (error.name === "AbortError") throw error;
    throw new ApiError("网络错误，无法连接后端", 0);
  }
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new ApiError(payload?.message || `请求失败（HTTP ${response.status}）`, response.status);
  }
  if (!response.body) throw new ApiError("浏览器不支持流式响应", 0);

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer = (buffer + decoder.decode(value, { stream: true })).replace(/\r\n/g, "\n");
    let boundary = buffer.indexOf("\n\n");
    while (boundary !== -1) {
      const block = buffer.slice(0, boundary);
      buffer = buffer.slice(boundary + 2);
      const event = parseSseBlock(block);
      if (event) handleEvent(card, event);
      boundary = buffer.indexOf("\n\n");
    }
  }
  const tail = parseSseBlock(buffer);
  if (tail) handleEvent(card, tail);
}

async function sendMessage(event) {
  event.preventDefault();
  if (state.busy) {
    state.controller?.abort();
    return;
  }
  const message = promptEl.value.trim();
  if (!message) return;

  const empty = messagesEl.querySelector(".empty-state");
  if (empty) empty.remove();
  const user = el("div", "message user", message);
  messagesEl.append(user);
  promptEl.value = "";
  promptEl.style.height = "auto";

  const card = createAssistantCard();
  card.element.scrollIntoView({ behavior: "smooth", block: "end" });
  state.currentStatus = "正在分析";
  setComposerStatus("正在分析");
  setBusy(true);
  startTimer(card);

  try {
    await streamChat(message, card);
    if (!card.answer.textContent) {
      card.setAnswer("查询已完成，但没有可展示的结论。", { muted: true });
    }
  } catch (error) {
    if (error.name === "AbortError") {
      card.setStatus("已停止");
      card.setAnswer("请求已停止。", { muted: true });
    } else {
      card.setStatus("失败");
      card.setAnswer(error.message || "请求失败", { refusal: true });
      if (error.status === 401) {
        clearSession();
        showLogin("登录已失效，请重新登录。");
      }
    }
  } finally {
    setBusy(false);
    setComposerStatus("");
    state.controller = null;
    card.element.scrollIntoView({ behavior: "smooth", block: "end" });
  }
}

function newChat() {
  if (state.busy) return;
  state.conversationId = null;
  messagesEl.replaceChildren();
  renderEmptyState();
  promptEl.focus();
}

function autoResize() {
  promptEl.style.height = "auto";
  promptEl.style.height = `${Math.min(promptEl.scrollHeight, 180)}px`;
}

function bindEvents() {
  loginForm.addEventListener("submit", login);
  composer.addEventListener("submit", sendMessage);
  promptEl.addEventListener("input", autoResize);
  promptEl.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      composer.requestSubmit();
    }
  });
  sendButton.addEventListener("click", (event) => {
    if (state.busy) {
      event.preventDefault();
      state.controller?.abort();
    }
  });
  $("#logout").addEventListener("click", logout);
  $("#new-chat").addEventListener("click", newChat);
}

initTheme();
bindEvents();
restoreSession();
