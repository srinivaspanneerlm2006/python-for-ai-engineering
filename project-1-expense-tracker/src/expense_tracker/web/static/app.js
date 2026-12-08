// Expense Tracker web UI. Plain JavaScript, no libraries.
// Talks to the Python server's JSON API (src/expense_tracker/web/server.py).
// Security note: user text (notes) is always inserted with textContent, never innerHTML,
// so a note like "<script>..." is shown as text and cannot run (prevents XSS).
"use strict";

const $ = (sel) => document.querySelector(sel);
const reduceMotion = matchMedia("(prefers-reduced-motion: reduce)").matches;
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const ICONS = {
  food: "🍽️", transport: "🚌", rent: "🏠", bills: "💡", shopping: "🛍️", health: "💊",
  education: "📚", entertainment: "🎬", salary: "💼", freelance: "💻", export_business: "🚢",
  scrap_business: "♻️", research_paper: "📄", interest: "🏦", gift: "🎁", refund: "↩️", other: "📦",
};
const catLabel = (category) => category.replace(/_/g, " ");
const catTitle = (category) => catLabel(category)[0].toUpperCase() + catLabel(category).slice(1);

const state = {
  month: "", today: "", categories: [],
  kind: "", category: "", editingId: null, showTable: false, catView: "expense", summary: null,
  trendCategory: "food", trendKeyword: "", trends: null,
};

/** Categories allowed for a kind: its own ones plus the shared "other". */
const categoriesFor = (kind) => state.categories.filter((c) => c.applies_to === kind || c.applies_to === "both");
const optionFor = (c) => el("option", { value: c.value }, `${ICONS[c.value] || ""} ${c.label}`);

// ---------- helpers ----------

/** Integer paise -> "₹1,234.50". Same rule as Python's format_paise: integers only, no float maths. */
function money(paise) {
  const sign = paise < 0 ? "-" : "";
  const abs = Math.abs(Math.round(paise));
  const rupees = Math.trunc(abs / 100).toLocaleString("en-US");
  return `${sign}₹${rupees}.${String(abs % 100).padStart(2, "0")}`;
}

/** Build a DOM element: el("div", {class: "x"}, "text", childNode) */
function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (key === "class") node.className = value;
    else if (key === "style") Object.entries(value).forEach(([p, v]) => node.style.setProperty(p, v));
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else node.setAttribute(key, value);
  }
  for (const child of children) node.append(child instanceof Node ? child : document.createTextNode(child));
  return node;
}

function svg(tag, attrs = {}) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (key === "style") Object.entries(value).forEach(([p, v]) => node.style.setProperty(p, v));
    else node.setAttribute(key, value);
  }
  return node;
}

async function api(path, options = {}) {
  const response = await fetch(path, {
    ...options,
    headers: options.body ? { "Content-Type": options.contentType || "application/json" } : {},
  });
  if (response.status === 204) return null;
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || `Request failed (${response.status})`);
  return data;
}

function monthName(month) {
  const [y, m] = month.split("-").map(Number);
  return `${["January", "February", "March", "April", "May", "June", "July", "August",
    "September", "October", "November", "December"][m - 1]} ${y}`;
}

function shiftMonth(month, delta) {
  const [y, m] = month.split("-").map(Number);
  const d = new Date(y, m - 1 + delta, 1);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`;
}

/** Animate a money value from its previous number to a new one (count-up effect). */
function countTo(node, target) {
  const start = Number(node.dataset.paise || 0);
  node.dataset.paise = target;
  node.classList.toggle("negative", target < 0);
  if (reduceMotion || start === target) { node.textContent = money(target); return; }
  const duration = 900;
  const t0 = performance.now();
  const frame = (now) => {
    const p = Math.min(1, (now - t0) / duration);
    const eased = 1 - Math.pow(1 - p, 3); // easeOutCubic
    node.textContent = money(start + (target - start) * eased);
    if (p < 1) requestAnimationFrame(frame);
  };
  requestAnimationFrame(frame);
}

function toast(message, type = "ok") {
  const node = el("div", { class: `toast ${type}` }, type === "error" ? "⚠️" : "✅", message);
  $("#toasts").append(node);
  setTimeout(() => {
    node.classList.add("out");
    node.addEventListener("animationend", () => node.remove(), { once: true });
    if (reduceMotion) node.remove();
  }, 2800);
}

// ---------- tooltip ----------

const tooltip = $("#tooltip");
function showTooltip(event, title, rows) {
  tooltip.replaceChildren(el("b", {}, title),
    ...rows.map(([label, value, swatch]) => el("div", { class: "tt-row" },
      el("span", {}, ...(swatch ? [el("i", { class: `swatch ${swatch}` })] : []), label),
      el("span", {}, value))));
  tooltip.hidden = false;
  moveTooltip(event);
}
function moveTooltip(event) {
  const pad = 14;
  const { innerWidth: w } = window;
  const rect = tooltip.getBoundingClientRect();
  let x = event.clientX + pad;
  if (x + rect.width > w - 8) x = event.clientX - rect.width - pad;
  tooltip.style.left = `${x}px`;
  tooltip.style.top = `${event.clientY - rect.height - pad}px`;
}
const hideTooltip = () => { tooltip.hidden = true; };

// ---------- rendering ----------

function renderStats(summary) {
  countTo($("#balance"), summary.balance_paise);
  countTo($("#income"), summary.income_paise);
  countTo($("#expense"), summary.expense_paise);
  const hint = summary.income_paise > 0
    ? `${Math.round((summary.expense_paise * 100) / summary.income_paise)}% of income spent`
    : summary.expense_paise > 0 ? "No income recorded this month" : "No transactions yet this month";
  $("#balanceHint").textContent = hint;
}

function emptyState(icon, text) {
  return el("div", { class: "empty" }, el("div", { class: "float" }, icon), el("p", {}, text));
}

function renderCategories(summary) {
  const view = state.catView; // "expense" or "income"
  $("#catTitle").textContent = view === "income" ? "Income by source" : "Spending by category";
  const box = $("#categoryBars");
  const rows = view === "income" ? summary.income_by_category : summary.by_category;
  if (!rows.length) {
    box.replaceChildren(emptyState(view === "income" ? "💰" : "🧾", view === "income" ? "No income this month" : "No spending this month"));
    return;
  }
  const max = rows[0].paise;
  const total = view === "income" ? summary.income_paise : summary.expense_paise;
  const fills = [];
  box.replaceChildren(...rows.map((row, i) => {
    const fill = el("div", { class: `fill ${view}`, style: { "--i": i } });
    fills.push([fill, (row.paise / max) * 100]);
    return el("div", {
      class: "hbar",
      onmousemove: (e) => showTooltip(e, catTitle(row.category), [
        [view === "income" ? "Received" : "Spent", money(row.paise), view],
        ["Share", `${Math.round((row.paise * 100) / total)}%`],
      ]),
      onmouseleave: hideTooltip,
    },
    el("span", { class: "name" }, `${ICONS[row.category] || ""} ${catLabel(row.category)}`),
    el("div", { class: "track" }, fill),
    el("span", { class: "amt" }, money(row.paise)));
  }));
  // Set the widths on the next frame so the CSS transition animates from 0.
  requestAnimationFrame(() => requestAnimationFrame(() => {
    for (const [fill, pct] of fills) fill.style.width = `${Math.max(pct, 1.5)}%`;
  }));
}

function budgetLevel(b) {
  if (b.exceeded) return ["critical", "✕ Exceeded"];
  if (b.percent_used >= 80) return ["warning", "! Near limit"];
  return ["good", "✓ On track"];
}

function renderBudgets(summary) {
  const box = $("#budgetList");
  if (!summary.budgets.length) {
    box.replaceChildren(emptyState("🎯", "No budgets for this month. Click “Set budget”."));
    return;
  }
  const fills = [];
  box.replaceChildren(...summary.budgets.map((b, i) => {
    const [level, statusText] = budgetLevel(b);
    const fill = el("div", { class: `fill ${level}`, style: { "--i": i } });
    fills.push([fill, Math.min(b.percent_used, 100)]);
    const remaining = b.remaining_paise >= 0 ? `${money(b.remaining_paise)} left` : `${money(-b.remaining_paise)} over`;
    return el("div", { class: `budget${b.exceeded ? " over" : ""}`, style: { "--i": i } },
      el("div", { class: "row" },
        el("span", { class: "name" }, `${ICONS[b.category] || ""} ${catLabel(b.category)}`),
        el("span", { class: `status ${level}` }, statusText)),
      el("div", {
        class: "track", role: "progressbar", "aria-valuemin": 0, "aria-valuemax": 100,
        "aria-valuenow": Math.min(b.percent_used, 100), "aria-label": `${catLabel(b.category)} budget used`,
      }, fill),
      el("div", { class: "row muted small" },
        el("span", {}, `${money(b.spent_paise)} of ${money(b.limit_paise)} · ${b.percent_used}%`),
        el("span", {}, remaining)));
  }));
  requestAnimationFrame(() => requestAnimationFrame(() => {
    for (const [fill, pct] of fills) fill.style.width = `${Math.max(pct, 1.5)}%`;
  }));
}

/** Rounded top corners only: the bar's data end is rounded, the baseline end is square. */
function barPath(x, y, w, h, r) {
  if (h <= 0) return "";
  r = Math.min(r, h, w / 2);
  return `M${x},${y + h} V${y + r} Q${x},${y} ${x + r},${y} H${x + w - r} Q${x + w},${y} ${x + w},${y + r} V${y + h} Z`;
}

function niceMax(value) {
  if (value <= 0) return 100;
  const exp = Math.pow(10, Math.floor(Math.log10(value)));
  for (const step of [1, 2, 2.5, 5, 10]) if (step * exp >= value) return step * exp;
  return 10 * exp;
}

function shortMoney(paise) {
  const r = paise / 100;
  if (r >= 1e7) return `₹${+(r / 1e7).toFixed(1)}Cr`;
  if (r >= 1e5) return `₹${+(r / 1e5).toFixed(1)}L`;
  if (r >= 1e3) return `₹${+(r / 1e3).toFixed(1)}K`;
  return `₹${Math.round(r)}`;
}

function renderMonthly(months, year) {
  $("#yearLabel").textContent = year;
  const byMonth = new Map(months.map((m) => [m.month, m]));
  const data = MONTHS.map((label, i) => {
    const key = `${year}-${String(i + 1).padStart(2, "0")}`;
    return { key, label, ...(byMonth.get(key) || { income_paise: 0, expense_paise: 0, balance_paise: 0 }) };
  });

  // Table view (accessible alternative to the chart)
  $("#monthlyTable").replaceChildren(el("table", {},
    el("thead", {}, el("tr", {}, ...["Month", "Income", "Expense", "Balance"].map((h) => el("th", {}, h)))),
    el("tbody", {}, ...data.map((d) => el("tr", {},
      el("td", {}, `${d.label} ${year}`), el("td", {}, money(d.income_paise)),
      el("td", {}, money(d.expense_paise)), el("td", {}, money(d.balance_paise)))))));

  const W = 920, H = 260, left = 52, bottom = 26, top = 10;
  const plotH = H - bottom - top;
  const max = niceMax(Math.max(...data.map((d) => Math.max(d.income_paise, d.expense_paise))));
  const root = svg("svg", { viewBox: `0 0 ${W} ${H}`, role: "img",
    "aria-label": `Monthly income and expense for ${year}. Use Table view for exact numbers.` });

  for (let t = 0; t <= 4; t++) {
    const y = top + plotH - (plotH * t) / 4;
    root.append(svg("line", { class: "gridline", x1: left, x2: W, y1: y, y2: y }));
    const label = svg("text", { class: "axis-label", x: left - 8, y: y + 4, "text-anchor": "end" });
    label.textContent = shortMoney((max * t) / 4);
    root.append(label);
  }

  const slot = (W - left) / 12;
  const barW = Math.min(18, slot * 0.3);
  const gap = 2; // surface gap between the two bars of a month
  data.forEach((d, i) => {
    const x0 = left + slot * i;
    const g = svg("g", { class: `group${d.key === state.month ? " selected" : ""}` });
    g.append(svg("rect", { class: "band", x: x0 + 2, y: top, width: slot - 4, height: plotH, rx: 8 }));
    const cx = x0 + slot / 2;
    [["income", d.income_paise, cx - barW - gap / 2], ["expense", d.expense_paise, cx + gap / 2]].forEach(([kind, v, x], k) => {
      const h = (v / max) * plotH;
      if (h > 0) g.append(svg("path", { class: `bar ${kind}`, d: barPath(x, top + plotH - h, barW, h, 4), style: { "--i": i * 2 + k } }));
    });
    const label = svg("text", { class: "axis-label", x: cx, y: H - 6, "text-anchor": "middle" });
    label.textContent = d.label;
    g.append(label);
    // Hit target: the whole column, bigger than the bars themselves.
    g.append(svg("rect", { x: x0, y: top, width: slot, height: plotH + bottom, fill: "transparent" }));
    g.addEventListener("mousemove", (e) => showTooltip(e, `${d.label} ${year}`, [
      ["Income", money(d.income_paise), "income"],
      ["Expense", money(d.expense_paise), "expense"],
      ["Balance", money(d.balance_paise)],
    ]));
    g.addEventListener("mouseleave", hideTooltip);
    g.addEventListener("click", () => { hideTooltip(); goToMonth(d.key); });
    root.append(g);
  });
  $("#monthlyChart").replaceChildren(root);
}

function renderTransactions(list, flashId) {
  $("#txCount").textContent = list.length;
  const ul = $("#txList");
  if (!list.length) { ul.replaceChildren(el("li", {}, emptyState("🌱", "No transactions match. Press N to add one."))); return; }
  ul.replaceChildren(...list.map((tx, i) => {
    const sign = tx.kind === "income" ? "+" : "−";
    const [y, m, d] = tx.date.split("-");
    const li = el("li", { class: `tx${tx.id === flashId ? " flash" : ""}`, style: { "--i": Math.min(i, 15) } },
      el("div", { class: "avatar", "aria-hidden": "true" }, ICONS[tx.category] || "•"),
      el("div", {},
        el("div", { class: "title" }, tx.note || catTitle(tx.category)),
        el("div", { class: "meta" }, `${catLabel(tx.category)} · ${Number(d)} ${MONTHS[Number(m) - 1]} ${y} · #${tx.id}`)),
      el("div", { class: `amount ${tx.kind}` }, `${sign}${money(tx.amount_paise)}`),
      el("div", { class: "row-actions" },
        el("button", { class: "icon-btn", "aria-label": `Edit transaction ${tx.id}`, onclick: () => openDrawer(tx) }, "✎"),
        el("button", { class: "icon-btn", "aria-label": `Delete transaction ${tx.id}`, onclick: () => removeTx(tx, li) }, "🗑")));
    return li;
  }));
}


// ---------- monthly report: this month vs last month + 12-month trend ----------

function changeBadge(now, before, kind) {
  if (before === 0 && now === 0) return el("span", { class: "delta" }, "no change");
  if (before === 0) return el("span", { class: "delta" }, "new this month");
  const diff = now - before;
  if (diff === 0) return el("span", { class: "delta" }, "same as last month");
  const pct = Math.round((Math.abs(diff) * 100) / before);
  const up = diff > 0;
  // More income is good; more spending is bad. Arrow + words carry the meaning, colour only supports it.
  const good = kind === "income" ? up : !up;
  return el("span", { class: `delta ${good ? "good" : "bad"}` },
    `${up ? "▲" : "▼"} ${money(Math.abs(diff))} (${pct}%) ${up ? "more" : "less"}`);
}

function renderCompare(box, kind, now, prev) {
  const cats = categoriesFor(kind).map((c) => c.value);
  const rows = cats
    .map((c) => ({ c, now: now.by_category[c] || 0, prev: prev.by_category[c] || 0 }))
    .filter((r) => r.now || r.prev)
    .sort((a, b) => b.now - a.now || b.prev - a.prev);
  if (!rows.length) {
    box.replaceChildren(emptyState(kind === "income" ? "💰" : "🧾", "Nothing in these two months"));
    return;
  }
  const max = Math.max(...rows.map((r) => Math.max(r.now, r.prev)));
  const salary = now.by_category.salary || 0;
  const widths = [];
  box.replaceChildren(...rows.map((r, i) => {
    const nowBar = el("div", { class: `now ${kind}` });
    const prevBar = el("div", { class: "prev" });
    widths.push([nowBar, r.now], [prevBar, r.prev]);
    const meta = [changeBadge(r.now, r.prev, kind), el("span", {}, `last month ${money(r.prev)}`)];
    if (kind === "income" && r.c !== "salary" && salary > 0 && r.now > 0) {
      meta.push(el("span", { class: "pill share" }, `${Math.round((r.now * 100) / salary)}% of salary`));
    }
    return el("div", {
      class: "cmp", style: { "--i": i },
      onmousemove: (e) => showTooltip(e, catTitle(r.c), [
        ["This month", money(r.now), kind], ["Last month", money(r.prev)],
      ]),
      onmouseleave: hideTooltip,
    },
    el("span", { class: "name" }, `${ICONS[r.c] || ""} ${catLabel(r.c)}`),
    el("span", { class: "amt" }, money(r.now)),
    el("div", { class: "bars" }, nowBar, prevBar),
    el("div", { class: "meta" }, ...meta));
  }));
  requestAnimationFrame(() => requestAnimationFrame(() => {
    for (const [bar, v] of widths) bar.style.width = v ? `${Math.max((v / max) * 100, 1.5)}%` : "0";
  }));
}

function renderTrendChart(points, kind) {
  const W = 920, H = 220, left = 52, bottom = 26, top = 12;
  const plotH = H - bottom - top;
  const values = points.map((p) => p.value);
  const max = niceMax(Math.max(...values));
  const root = svg("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": "Twelve month trend" });
  for (let t = 0; t <= 4; t++) {
    const y = top + plotH - (plotH * t) / 4;
    root.append(svg("line", { class: "gridline", x1: left, x2: W, y1: y, y2: y }));
    const tick = svg("text", { class: "axis-label", x: left - 8, y: y + 4, "text-anchor": "end" });
    tick.textContent = shortMoney((max * t) / 4);
    root.append(tick);
  }
  const slot = (W - left) / points.length;
  const barW = Math.min(30, slot * 0.5);
  points.forEach((p, i) => {
    const x0 = left + slot * i;
    const g = svg("g", { class: `group${p.month === state.month ? " selected" : ""}` });
    g.append(svg("rect", { class: "band", x: x0 + 2, y: top, width: slot - 4, height: plotH, rx: 8 }));
    const h = (p.value / max) * plotH;
    if (h > 0) g.append(svg("path", { class: `bar ${kind}`, d: barPath(x0 + (slot - barW) / 2, top + plotH - h, barW, h, 4), style: { "--i": i } }));
    const [y, m] = p.month.split("-");
    const tick = svg("text", { class: "axis-label", x: x0 + slot / 2, y: H - 6, "text-anchor": "middle" });
    tick.textContent = `${MONTHS[Number(m) - 1]}${m === "01" ? ` ${y.slice(2)}` : ""}`;
    g.append(tick);
    g.append(svg("rect", { x: x0, y: top, width: slot, height: plotH + bottom, fill: "transparent" }));
    const rows = [[kind === "income" ? "Received" : "Spent", money(p.value), kind]];
    if (p.count !== undefined) rows.push(["Entries", String(p.count)]);
    g.addEventListener("mousemove", (e) => showTooltip(e, monthName(p.month), rows));
    g.addEventListener("mouseleave", hideTooltip);
    g.addEventListener("click", () => { hideTooltip(); goToMonth(p.month); });
    root.append(g);
  });
  const total = values.reduce((a, b) => a + b, 0);
  const avg = Math.round(total / values.length);
  if (avg > 0) {
    const y = top + plotH - (avg / max) * plotH;
    root.append(svg("line", { class: "avg-line", x1: left, x2: W, y1: y, y2: y }));
    const t = svg("text", { class: "avg-label", x: W, y: y - 5, "text-anchor": "end" });
    t.textContent = `average ${shortMoney(avg)}`;
    root.append(t);
  }
  $("#trendChart").replaceChildren(root);
  return { total, avg };
}

function renderTrend() {
  if (!state.trends) return;
  const keyword = state.trendKeyword;
  let points, kind, name;
  if (keyword) {
    kind = "expense";
    name = `“${keyword}” in notes`;
    points = state.trends.map((t) => ({ month: t.month, value: t.keyword_expense_paise, count: t.keyword_count }));
  } else {
    const cat = state.categories.find((c) => c.value === state.trendCategory) || state.categories[0];
    kind = cat.applies_to === "income" ? "income" : "expense";
    name = catTitle(cat.value);
    points = state.trends.map((t) => ({ month: t.month, value: t.by_category[cat.value] || 0 }));
  }
  const { total, avg } = renderTrendChart(points, kind);
  const thisMonth = points.find((p) => p.month === state.month)?.value || 0;
  const peak = points.reduce((a, b) => (b.value > a.value ? b : a));
  const verb = kind === "income" ? "received" : "spent";
  $("#trendSummary").replaceChildren(
    el("b", {}, name), ` · ${verb} `, el("b", {}, money(thisMonth)), ` in ${monthName(state.month)} · 12-month total `,
    el("b", {}, money(total)), " · average ", el("b", {}, money(avg)), "/month",
    // Only name a "highest" month when it actually stands out from the others.
    ...(peak.value > Math.min(...points.map((p) => p.value)) ? [" · highest in ", el("b", {}, monthName(peak.month))] : []));
}

async function loadReport() {
  const params = new URLSearchParams({ end: state.month, months: 12 });
  if (state.trendKeyword) params.set("q", state.trendKeyword);
  const data = await api(`/api/trends?${params}`);
  state.trends = data.months;
  const now = data.months[data.months.length - 1];
  const prev = data.months[data.months.length - 2];
  $("#reportMonth").textContent = monthName(now.month);
  $("#reportPrev").textContent = monthName(prev.month);
  renderCompare($("#incomeCompare"), "income", now, prev);
  renderCompare($("#expenseCompare"), "expense", now, prev);
  renderTrend();
}


// ---------- GPay statement import ----------

const importDrawer = $("#importDrawer");
const SOURCE_TEXT = { rule: "your rule", builtin: "guessed", none: "needs review", you: "you chose" };

function openImport() {
  state.importRows = [];
  $("#gpayFile").value = "";
  $("#dzText").textContent = "Choose your Google Pay statement PDF";
  $("#importReview").hidden = true;
  $("#dropzone").classList.remove("compact");
  $("#importError").textContent = "";
  updateImportButton();
  importDrawer.hidden = false;
  requestAnimationFrame(() => importDrawer.classList.add("open"));
}

function closeImport() {
  importDrawer.classList.remove("open");
  setTimeout(() => { importDrawer.hidden = true; }, reduceMotion ? 0 : 400);
}

function updateImportButton() {
  const rows = state.importRows || [];
  const count = rows.filter((r) => r.include).length;
  const waiting = rows.filter((r) => r.include && r.source === "none").length;
  $("#importBtn").disabled = count === 0;
  $("#importBtn").textContent = count
    ? `Import ${count} transaction${count === 1 ? "" : "s"}${waiting ? ` (${waiting} still “other”)` : ""}`
    : "Import";
}

function renderImportRows() {
  const rows = state.importRows;
  $("#importRows").replaceChildren(...rows.map((row, i) => {
    const select = el("select", { "aria-label": `Category for ${row.payee}` }, ...categoriesFor(row.kind).map(optionFor));
    select.value = row.category;
    select.disabled = row.duplicate;
    select.addEventListener("change", () => {
      // Same payee still waiting for review? Give it the same answer: one choice per payee.
      for (const other of rows) {
        if (other === row || (other.payee === row.payee && other.kind === row.kind && other.source === "none")) {
          other.category = select.value;
          other.source = "you";
        }
      }
      renderImportRows();
    });
    const include = el("input", { type: "checkbox", "aria-label": `Import ${row.payee}` });
    include.checked = row.include;
    include.disabled = row.duplicate;
    include.addEventListener("change", () => { row.include = include.checked; updateImportButton(); });
    const [y, m, d] = row.date.split("-");
    const status = row.duplicate ? "already imported" : SOURCE_TEXT[row.source];
    return el("div", {
      class: `imp-row${row.source === "none" && !row.duplicate ? " needs" : ""}${row.duplicate ? " dup" : ""}`,
      style: { "--i": i },
    },
    include,
    el("span", { class: "date muted" }, `${Number(d)} ${MONTHS[Number(m) - 1]} ${y}`),
    el("span", { class: "payee" }, el("b", { title: row.payee }, row.payee),
      el("span", { class: `pill${row.source === "none" && !row.duplicate ? " needs" : ""}` },
        `${row.kind === "income" ? "received" : "paid"} · ${status}`)),
    el("span", { class: `amt ${row.kind}` }, `${row.kind === "income" ? "+" : "−"}${money(row.amount_paise)}`),
    select);
  }));
  updateImportButton();
}

async function previewStatement(file) {
  $("#importError").textContent = "";
  if (!file) return;
  if (file.size > 10 * 1024 * 1024) {
    $("#importError").textContent = "That file is larger than 10 MB.";
    return;
  }
  const zone = $("#dropzone");
  zone.classList.add("busy");
  $("#dzText").textContent = `Reading ${file.name}…`;
  try {
    const data = await api("/api/gpay/preview", { method: "POST", body: file, contentType: "application/pdf" });
    state.importRows = data.rows.map((r) => ({ ...r, include: !r.duplicate }));
    const needs = state.importRows.filter((r) => r.source === "none" && !r.duplicate).length;
    const dups = state.importRows.filter((r) => r.duplicate).length;
    const skipped = data.self_transfers + data.unreadable;
    $("#importSummary").replaceChildren(
      el("b", {}, `${data.rows.length} payments found. `),
      needs ? el("span", {}, `${needs} need a category (highlighted). `) : "Every payment has a category. ",
      dups ? `${dups} already imported (skipped). ` : "",
      skipped ? `${skipped} self transfer / unreadable row(s) left out.` : "");
    $("#dzText").textContent = `${file.name} · choose another file`;
    $("#importReview").hidden = false;
    zone.classList.add("compact");
    renderImportRows();
  } catch (error) {
    $("#dzText").textContent = "Choose your Google Pay statement PDF";
    $("#importError").textContent = error.message;
  } finally {
    zone.classList.remove("busy");
  }
}

async function submitImport(event) {
  event.preventDefault();
  const rows = state.importRows.filter((r) => r.include);
  if (!rows.length) return;
  $("#importBtn").disabled = true;
  try {
    const result = await api("/api/gpay/import", {
      method: "POST",
      body: JSON.stringify({
        remember: $("#rememberRules").checked,
        rows: rows.map(({ date, kind, amount_paise, payee, reference, category }) => ({ date, kind, amount_paise, payee, reference, category })),
      }),
    });
    closeImport();
    toast(`Imported ${result.imported}` +
      (result.duplicates ? ` · ${result.duplicates} duplicate(s) skipped` : "") +
      (result.rules_saved ? ` · remembered ${result.rules_saved} payee(s)` : ""));
    await refresh();
  } catch (error) {
    $("#importError").textContent = error.message;
    updateImportButton();
  }
}

function setupImport() {
  $("#gpayBtn").addEventListener("click", openImport);
  importDrawer.querySelectorAll("[data-close]").forEach((n) => n.addEventListener("click", closeImport));
  $("#gpayFile").addEventListener("change", (e) => previewStatement(e.target.files[0]));
  const zone = $("#dropzone");
  zone.addEventListener("dragover", (e) => { e.preventDefault(); zone.classList.add("over"); });
  zone.addEventListener("dragleave", () => zone.classList.remove("over"));
  zone.addEventListener("drop", (e) => {
    e.preventDefault();
    zone.classList.remove("over");
    previewStatement(e.dataTransfer.files[0]);
  });
  $("#importForm").addEventListener("submit", submitImport);
}

// ---------- data loading ----------

async function loadTransactions(flashId) {
  const params = new URLSearchParams({ month: state.month });
  if (state.kind) params.set("kind", state.kind);
  if (state.category) params.set("category", state.category);
  const data = await api(`/api/transactions?${params}`);
  renderTransactions(data.transactions, flashId);
}

async function refresh(flashId) {
  const year = state.month.slice(0, 4);
  const [summary, monthly] = await Promise.all([
    api(`/api/summary?month=${state.month}`),
    api(`/api/monthly?year=${year}`),
    loadTransactions(flashId),
    loadReport(),
  ]);
  state.summary = summary;
  renderStats(summary);
  renderCategories(summary);
  renderBudgets(summary);
  renderMonthly(monthly.months, year);
}

function goToMonth(month) {
  state.month = month;
  const label = $("#monthLabel");
  label.textContent = monthName(month);
  label.classList.remove("swap"); void label.offsetWidth; label.classList.add("swap");
  refresh().catch((e) => toast(e.message, "error"));
}

// ---------- actions ----------

const drawer = $("#drawer");
const form = $("#txForm");

/** Switch the drawer between income and expense: the category list changes with it. */
function setKind(kind, selected = null) {
  form.querySelector(`input[name=kind][value=${kind}]`).checked = true;
  form.querySelector(".segmented").classList.toggle("income", kind === "income");
  const select = $("#fCategory");
  const keep = selected || select.value;
  const allowed = categoriesFor(kind);
  select.replaceChildren(...allowed.map(optionFor));
  select.value = allowed.some((c) => c.value === keep) ? keep : allowed[0].value;
  $("#amountLabel").textContent = kind === "income" ? "Amount received (₹)" : "Amount spent (₹)";
}

function openDrawer(tx = null) {
  state.editingId = tx ? tx.id : null;
  $("#drawerTitle").textContent = tx ? `Edit transaction #${tx.id}` : "Add transaction";
  $("#submitBtn").textContent = tx ? "Save changes" : "Add transaction";
  $("#formError").textContent = "";
  setKind(tx ? tx.kind : "expense", tx ? tx.category : null);
  $("#fAmount").value = tx ? (tx.amount_paise / 100).toFixed(2) : "";
  const defaultDate = state.today.startsWith(state.month) ? state.today : `${state.month}-01`;
  $("#fDate").value = tx ? tx.date : defaultDate;
  $("#fNote").value = tx ? tx.note : "";
  drawer.hidden = false;
  requestAnimationFrame(() => { drawer.classList.add("open"); $("#fAmount").focus(); });
}

function closeDrawer() {
  drawer.classList.remove("open");
  setTimeout(() => { drawer.hidden = true; }, reduceMotion ? 0 : 400);
}

async function submitForm(event) {
  event.preventDefault();
  const body = {
    kind: form.querySelector("input[name=kind]:checked").value,
    amount: $("#fAmount").value,
    category: $("#fCategory").value,
    date: $("#fDate").value,
    note: $("#fNote").value,
  };
  const button = $("#submitBtn");
  button.disabled = true;
  try {
    const editing = state.editingId !== null;
    const tx = await api(editing ? `/api/transactions/${state.editingId}` : "/api/transactions", {
      method: editing ? "PATCH" : "POST",
      body: JSON.stringify(body),
    });
    closeDrawer();
    toast(editing ? `Transaction #${tx.id} updated` : `Saved ${money(tx.amount_paise)} · ${catLabel(tx.category)}`);
    const txMonth = tx.date.slice(0, 7);
    if (txMonth !== state.month) { state.month = txMonth; $("#monthLabel").textContent = monthName(txMonth); }
    await refresh(tx.id);
  } catch (error) {
    // The server's validation message (from Python's ValidationError) is shown as-is.
    $("#formError").textContent = error.message;
    form.classList.remove("shake"); void form.offsetWidth; form.classList.add("shake");
  } finally {
    button.disabled = false;
  }
}

async function removeTx(tx, li) {
  if (!confirm(`Delete ${tx.note || tx.category} (${money(tx.amount_paise)})?`)) return;
  try {
    await api(`/api/transactions/${tx.id}`, { method: "DELETE" });
    li.classList.add("leaving");
    setTimeout(() => refresh().catch((e) => toast(e.message, "error")), reduceMotion ? 0 : 380);
    toast(`Deleted transaction #${tx.id}`);
  } catch (error) {
    toast(error.message, "error");
  }
}

async function saveBudget(event) {
  event.preventDefault();
  try {
    const b = await api("/api/budgets", {
      method: "POST",
      body: JSON.stringify({ category: $("#budgetCategory").value, amount: $("#budgetAmount").value, month: state.month }),
    });
    toast(`Budget for ${catLabel(b.category)}: ${money(b.limit_paise)}`);
    $("#budgetAmount").value = "";
    $("#budgetForm").hidden = true;
    await refresh();
  } catch (error) {
    toast(error.message, "error");
  }
}

// ---------- theme ----------

function applyTheme(theme) {
  document.documentElement.dataset.theme = theme;
  localStorage.setItem("theme", theme);
  $("#themeBtn").textContent = theme === "dark" ? "☀" : "☾"; // icon shows the theme you switch TO
}

// ---------- start ----------

async function init() {
  applyTheme(localStorage.getItem("theme") || (matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark"));
  document.querySelectorAll(".reveal").forEach((node, i) => node.style.setProperty("--d", i));

  const meta = await api("/api/meta");
  state.today = meta.today;
  state.categories = meta.categories;
  // Budgets are spending limits, so only expense categories are offered there.
  $("#budgetCategory").replaceChildren(...categoriesFor("expense").map(optionFor));
  $("#categoryFilter").replaceChildren(
    el("option", { value: "" }, "All categories"),
    el("optgroup", { label: "Income" }, ...meta.categories.filter((c) => c.applies_to === "income").map(optionFor)),
    el("optgroup", { label: "Expense" }, ...meta.categories.filter((c) => c.applies_to === "expense").map(optionFor)),
    el("optgroup", { label: "Both" }, ...meta.categories.filter((c) => c.applies_to === "both").map(optionFor)),
  );
  setKind("expense");
  $("#trendCategory").replaceChildren(
    el("optgroup", { label: "Expense" }, ...categoriesFor("expense").map(optionFor)),
    el("optgroup", { label: "Income" }, ...meta.categories.filter((c) => c.applies_to === "income").map(optionFor)),
  );
  $("#trendCategory").value = state.trendCategory;
  $("#trendCategory").addEventListener("change", (e) => {
    state.trendCategory = e.target.value;
    state.trendKeyword = "";
    $("#trendKeyword").value = "";
    renderTrend();
  });
  let keywordTimer;
  $("#trendKeyword").addEventListener("input", (e) => {
    clearTimeout(keywordTimer); // debounce: wait until typing pauses before asking the server
    keywordTimer = setTimeout(() => {
      state.trendKeyword = e.target.value.trim();
      loadReport().catch((err) => toast(err.message, "error"));
    }, 300);
  });

  $("#prevMonth").addEventListener("click", () => goToMonth(shiftMonth(state.month, -1)));
  $("#nextMonth").addEventListener("click", () => goToMonth(shiftMonth(state.month, 1)));
  $("#addBtn").addEventListener("click", () => openDrawer());
  $("#themeBtn").addEventListener("click", () =>
    applyTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark"));
  drawer.querySelectorAll("[data-close]").forEach((node) => node.addEventListener("click", closeDrawer));
  form.addEventListener("submit", submitForm);
  form.querySelectorAll("input[name=kind]").forEach((r) => r.addEventListener("change", () => setKind(r.value)));
  $("#budgetToggle").addEventListener("click", () => {
    $("#budgetForm").hidden = !$("#budgetForm").hidden;
    if (!$("#budgetForm").hidden) $("#budgetAmount").focus();
  });
  $("#budgetForm").addEventListener("submit", saveBudget);
  $("#tableToggle").addEventListener("click", (e) => {
    state.showTable = !state.showTable;
    e.currentTarget.setAttribute("aria-pressed", state.showTable);
    e.currentTarget.textContent = state.showTable ? "Chart view" : "Table view";
    $("#monthlyChart").hidden = state.showTable;
    $("#monthlyTable").hidden = !state.showTable;
  });
  document.querySelectorAll(".cat-tab").forEach((tab) => tab.addEventListener("click", () => {
    document.querySelectorAll(".cat-tab").forEach((t) => t.classList.toggle("active", t === tab));
    state.catView = tab.dataset.view;
    if (state.summary) renderCategories(state.summary);
  }));
  document.querySelectorAll(".kind-chip").forEach((chip) => chip.addEventListener("click", () => {
    document.querySelectorAll(".kind-chip").forEach((c) => c.classList.toggle("active", c === chip));
    state.kind = chip.dataset.kind;
    loadTransactions().catch((e) => toast(e.message, "error"));
  }));
  $("#categoryFilter").addEventListener("change", (e) => {
    state.category = e.target.value;
    loadTransactions().catch((err) => toast(err.message, "error"));
  });
  document.addEventListener("keydown", (e) => {
    const typing = ["INPUT", "SELECT", "TEXTAREA"].includes(document.activeElement.tagName);
    if (e.key === "Escape" && !importDrawer.hidden) closeImport();
    else if (e.key === "Escape" && !drawer.hidden) closeDrawer();
    else if ((e.key === "n" || e.key === "N") && !typing && drawer.hidden && importDrawer.hidden && !e.ctrlKey && !e.metaKey) {
      e.preventDefault();
      openDrawer();
    }
  });

  setupImport();

  const requested = new URLSearchParams(location.search).get("month");
  goToMonth(/^\d{4}-\d{2}$/.test(requested || "") ? requested : meta.current_month);
}

init().catch((error) => toast(`Could not load data: ${error.message}`, "error"));
