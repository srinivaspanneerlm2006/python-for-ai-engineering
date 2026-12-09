// Web Scraper UI: vanilla JavaScript, no libraries.
// Scraped text is untrusted, so it is only ever put on the page with textContent
// (never innerHTML): a quote containing <script> stays harmless text.
"use strict";

const PAGE_SIZE = { books: 24, quotes: 18, arxiv: 20 };
const state = {
  tab: "overview",
  offsets: { books: 0, quotes: 0, arxiv: 0 },
  quoteTag: null,
  papersView: "live",
  lastSearch: null, // {topic, category, sort, limit, total, papers}
  polling: null,
};

// ---------------- small helpers ----------------

function el(tag, props = {}, children = []) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (value === undefined || value === null || value === false) continue;
    if (key === "text") node.textContent = value;
    else if (key === "class") node.className = value;
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else node.setAttribute(key, value === true ? "" : value);
  }
  for (const child of [].concat(children)) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

function safeUrl(url) {
  // Only http(s) links: a scraped "javascript:..." URL must never become clickable.
  try {
    const parsed = new URL(url);
    return parsed.protocol === "https:" || parsed.protocol === "http:" ? parsed.href : null;
  } catch {
    return null;
  }
}

function extLink(url, label, cls = "") {
  const href = safeUrl(url);
  if (!href) return null;
  return el("a", { href, target: "_blank", rel: "noopener noreferrer", class: cls, text: label });
}

async function api(path, options = {}) {
  const response = await fetch(path, options);
  let data = null;
  try {
    data = await response.json();
  } catch {
    /* non-JSON body */
  }
  if (!response.ok) throw new Error((data && data.error) || `HTTP ${response.status}`);
  return data;
}

let toastTimer = null;
function toast(message, kind = "") {
  const box = document.getElementById("toast");
  box.textContent = message;
  box.className = `toast ${kind}`;
  box.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (box.hidden = true), kind === "error" ? 7000 : 4000);
}

const number = new Intl.NumberFormat();
function when(iso) {
  if (!iso) return "";
  const date = new Date(iso);
  return date.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}
function day(iso) {
  return iso ? new Date(iso).toLocaleDateString(undefined, { dateStyle: "medium" }) : "";
}

function emptyState(title, hint) {
  return el("div", { class: "empty" }, [el("strong", { text: title }), hint]);
}

function pager(containerId, source, total, reload) {
  const box = document.getElementById(containerId);
  box.replaceChildren();
  const size = PAGE_SIZE[source];
  const offset = state.offsets[source];
  if (total <= size) return;
  const page = Math.floor(offset / size) + 1;
  const pages = Math.ceil(total / size);
  box.append(
    el("button", {
      text: "← Previous", disabled: page <= 1,
      onclick: () => { state.offsets[source] = Math.max(0, offset - size); reload(); },
    }),
    el("span", {
      class: "muted",
      text: `Page ${page} of ${pages} · showing ${offset + 1}–${Math.min(offset + size, total)} of ${number.format(total)}`,
    }),
    el("button", {
      text: "Next →", disabled: page >= pages,
      onclick: () => { state.offsets[source] = offset + size; reload(); },
    }),
  );
}

function formQuery(form, extra = {}) {
  const params = new URLSearchParams();
  for (const [key, value] of new FormData(form)) if (value !== "") params.set(key, value);
  for (const [key, value] of Object.entries(extra)) if (value !== null && value !== "") params.set(key, value);
  return params;
}

function debounce(fn, ms = 250) {
  let timer;
  return (...args) => { clearTimeout(timer); timer = setTimeout(() => fn(...args), ms); };
}

// ---------------- tabs ----------------

function showTab(name) {
  state.tab = name;
  for (const button of document.querySelectorAll("[data-tab]")) {
    button.setAttribute("aria-selected", String(button.dataset.tab === name));
  }
  for (const panel of document.querySelectorAll(".tab-panel")) {
    panel.hidden = panel.id !== `tab-${name}`;
  }
  if (location.hash.slice(1) !== name) history.pushState(null, "", `#${name}`);
  refreshTab();
}

function refreshTab() {
  if (state.tab === "overview") loadOverview();
  if (state.tab === "books") loadBooks();
  if (state.tab === "quotes") loadQuotes();
  if (state.tab === "papers") renderPapers();
}

// ---------------- overview ----------------

async function loadOverview() {
  const data = await api("/api/overview");
  for (const source of ["arxiv", "books", "quotes"]) {
    document.getElementById(`count-${source}`).textContent = number.format(data.counts[source]);
  }
  document.getElementById("db-path").textContent = `Database: ${data.db_path}`;
  const body = document.getElementById("runs-body");
  body.replaceChildren();
  if (!data.runs.length) {
    body.append(el("tr", {}, el("td", { colspan: 8, class: "muted", text: "No runs yet. Start a scrape on the left." })));
  }
  for (const run of data.runs) {
    const status = run.error
      ? el("span", { class: "badge err", title: run.error, text: "stopped" })
      : el("span", { class: "badge ok", text: "ok" });
    body.append(el("tr", {}, [
      el("td", { text: when(run.started_at) }),
      el("td", { text: run.source }),
      el("td", { text: number.format(run.new + run.updated + run.unchanged) }),
      el("td", { text: run.pages }),
      el("td", { text: run.new }),
      el("td", { text: run.updated }),
      el("td", { text: run.unchanged }),
      el("td", {}, status),
    ]));
  }
  if (data.job && data.job.state === "running") watchJob();
}

function syncScrapeForm() {
  const source = document.getElementById("scrape-source").value;
  const isArxiv = source === "arxiv";
  document.querySelector("#scrape-form .arxiv-only").hidden = !isArxiv;
  document.querySelector("#scrape-form .pages-only").hidden = isArxiv;
}

async function startScrape(payload) {
  try {
    await api("/api/scrape", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    watchJob();
  } catch (error) {
    toast(error.message, "error");
  }
}

function jobText(job) {
  const counts = `${job.new} new · ${job.updated} updated · ${job.unchanged} unchanged`;
  if (job.source === "arxiv") {
    const done = job.new + job.updated + job.unchanged;
    return `Scraping ${job.label} — ${done} papers so far, request ${job.pages + 1}… (${counts})`;
  }
  return `Scraping ${job.label} — page ${job.pages + 1}… (${counts})`;
}

function watchJob() {
  if (state.polling) return;
  const banner = document.getElementById("job-banner");
  const button = document.getElementById("scrape-btn");
  const tick = async () => {
    let job;
    try {
      job = await api("/api/job");
    } catch {
      return;
    }
    if (!job) return;
    if (job.state === "running") {
      banner.hidden = false;
      button.disabled = true;
      document.getElementById("job-text").textContent = jobText(job);
      return;
    }
    clearInterval(state.polling);
    state.polling = null;
    banner.hidden = true;
    button.disabled = false;
    if (job.state === "done") {
      toast(`Done: ${job.label} — ${job.new} new, ${job.updated} updated, ${job.unchanged} unchanged` +
        (job.rejected ? `, ${job.rejected} rejected` : ""), "ok");
    } else {
      toast(`Stopped: ${job.error}${job.pages ? ` (pages 1–${job.pages} were saved)` : ""}`, "error");
    }
    refreshTab();
  };
  state.polling = setInterval(tick, 1000);
  tick();
}

// ---------------- papers ----------------

function paperCard(paper) {
  const authors = paper.authors.length > 6
    ? `${paper.authors.slice(0, 6).join(", ")} + ${paper.authors.length - 6} more`
    : paper.authors.join(", ");
  const abstract = el("p", { class: "abstract clamped", text: paper.summary });
  const toggle = el("button", {
    class: "ghost", text: "Show abstract",
    onclick: () => {
      const open = abstract.classList.toggle("clamped");
      toggle.textContent = open ? "Show abstract" : "Hide abstract";
    },
  });
  return el("article", { class: "paper" }, [
    el("h3", {}, extLink(paper.abs_url, paper.title) || paper.title),
    el("div", { class: "meta" }, [
      el("span", { text: authors }),
      el("span", { text: day(paper.published) }),
      el("span", { class: "chip primary", text: paper.primary_category }),
      ...paper.categories.filter((c) => c !== paper.primary_category).slice(0, 4)
        .map((c) => el("span", { class: "chip", text: c })),
    ]),
    abstract,
    el("div", { class: "actions" }, [
      toggle,
      extLink(paper.pdf_url, "PDF ↗", "button ghost"),
      extLink(paper.abs_url, "arXiv page ↗", "button ghost"),
    ]),
  ]);
}

async function renderPapers() {
  const list = document.getElementById("papers-list");
  const summary = document.getElementById("papers-summary");
  const save = document.getElementById("papers-save");
  for (const button of document.querySelectorAll("[data-papers-view]")) {
    button.setAttribute("aria-pressed", String(button.dataset.papersView === state.papersView));
  }
  document.getElementById("papers-pager").replaceChildren();

  if (state.papersView === "live") {
    const search = state.lastSearch;
    save.hidden = !search || !search.papers.length;
    if (!search) {
      summary.textContent = "";
      list.replaceChildren(emptyState("Search AI research papers",
        "Try “retrieval augmented generation”, “LLM agents” or “vision transformer”."));
      return;
    }
    summary.textContent = `${search.papers.length} of ${number.format(search.total)} matching papers`;
    list.replaceChildren(...(search.papers.length
      ? search.papers.map(paperCard)
      : [emptyState("No papers found", "Try fewer or different words.")]));
    return;
  }

  save.hidden = true;
  const params = new URLSearchParams({ source: "arxiv", limit: PAGE_SIZE.arxiv, offset: state.offsets.arxiv });
  const data = await api(`/api/records?${params}`);
  summary.textContent = `${number.format(data.total)} saved papers`;
  list.replaceChildren(...(data.items.length
    ? data.items.map(paperCard)
    : [emptyState("No saved papers yet", "Search, then click “Save these”, or scrape arXiv from Overview.")]));
  pager("papers-pager", "arxiv", data.total, renderPapers);
}

async function searchPapers(event) {
  event.preventDefault();
  const form = event.target;
  const button = form.querySelector("button[type=submit]");
  const params = formQuery(form);
  button.disabled = true;
  button.textContent = "Searching…";
  try {
    const data = await api(`/api/papers/search?${params}`);
    state.lastSearch = {
      topic: params.get("topic"), category: params.get("category") || null,
      limit: Number(params.get("limit") || 10), total: data.total, papers: data.papers,
    };
    state.papersView = "live";
    renderPapers();
  } catch (error) {
    toast(error.message, "error");
  } finally {
    button.disabled = false;
    button.textContent = "Search";
  }
}

// ---------------- books ----------------

function stars(rating) {
  return el("span", { class: "stars", title: `${rating} of 5`, "aria-label": `${rating} of 5 stars` }, [
    "★".repeat(rating), el("span", { class: "off", text: "★".repeat(5 - rating) }),
  ]);
}

function bookCard(book) {
  const image = safeUrl(book.image_url);
  return el("article", { class: "book" }, [
    image ? el("img", { src: image, alt: "", loading: "lazy" }) : null,
    extLink(book.url, book.title, "title") || el("span", { class: "title", text: book.title }),
    el("span", { class: "price", text: `£${Number(book.price).toFixed(2)}` }),
    stars(book.rating),
    el("span", { class: `stock ${book.in_stock ? "in" : "out"}`, text: book.in_stock ? "In stock" : "Out of stock" }),
  ]);
}

async function loadBooks() {
  const form = document.getElementById("books-filter");
  const params = formQuery(form, { source: "books", limit: PAGE_SIZE.books, offset: state.offsets.books });
  const data = await api(`/api/records?${params}`);
  document.getElementById("books-summary").textContent = `${number.format(data.total)} books`;
  const grid = document.getElementById("books-grid");
  grid.replaceChildren(...(data.items.length
    ? data.items.map(bookCard)
    : [emptyState("No books here", "Scrape books from the Overview tab, or change the filters.")]));
  pager("books-pager", "books", data.total, loadBooks);
}

// ---------------- quotes ----------------

function quoteCard(quote) {
  return el("figure", { class: "quote" }, [
    el("blockquote", { text: quote.text }),
    el("figcaption", {}, ["— ", extLink(quote.author.profile_url, quote.author.name) || quote.author.name]),
    el("div", { class: "tags" }, quote.tags.map((tag) =>
      el("button", { class: "chip", text: tag, onclick: () => setQuoteTag(tag) }))),
  ]);
}

function setQuoteTag(tag) {
  state.quoteTag = state.quoteTag === tag ? null : tag;
  state.offsets.quotes = 0;
  loadQuotes();
}

async function loadQuotes() {
  const form = document.getElementById("quotes-filter");
  const params = formQuery(form, {
    source: "quotes", limit: PAGE_SIZE.quotes, offset: state.offsets.quotes, tag: state.quoteTag,
  });
  const data = await api(`/api/records?${params}`);
  document.getElementById("quotes-summary").textContent = `${number.format(data.total)} quotes`;
  const tags = document.getElementById("quote-tags");
  const facetTags = data.facets.tags || [];
  if (state.quoteTag && !facetTags.some(([t]) => t === state.quoteTag)) facetTags.unshift([state.quoteTag, data.total]);
  tags.replaceChildren(...facetTags.map(([tag, count]) =>
    el("button", {
      class: "chip", "aria-pressed": String(tag === state.quoteTag),
      text: `${tag} · ${count}`, onclick: () => setQuoteTag(tag),
    })));
  const list = document.getElementById("quotes-list");
  list.replaceChildren(...(data.items.length
    ? data.items.map(quoteCard)
    : [emptyState("No quotes here", "Scrape quotes from the Overview tab, or clear the search.")]));
  pager("quotes-pager", "quotes", data.total, loadQuotes);
}

// ---------------- wiring ----------------

function init() {
  for (const button of document.querySelectorAll("[data-tab]")) {
    button.addEventListener("click", () => showTab(button.dataset.tab));
  }
  for (const button of document.querySelectorAll("[data-papers-view]")) {
    button.addEventListener("click", () => {
      state.papersView = button.dataset.papersView;
      state.offsets.arxiv = 0;
      renderPapers();
    });
  }

  document.getElementById("scrape-source").addEventListener("change", syncScrapeForm);
  syncScrapeForm();
  document.getElementById("scrape-form").addEventListener("submit", (event) => {
    event.preventDefault();
    const data = Object.fromEntries(new FormData(event.target));
    if (data.source === "arxiv" && !data.topic.trim()) {
      toast("Type a topic for arXiv, e.g. retrieval augmented generation", "error");
      return;
    }
    startScrape({
      source: data.source,
      pages: Number(data.pages),
      topic: data.topic || null,
      category: data.category || null,
      max_results: Number(data.max_results),
    });
  });

  document.getElementById("paper-search").addEventListener("submit", searchPapers);
  document.getElementById("papers-save").addEventListener("click", () => {
    const search = state.lastSearch;
    if (!search) return;
    startScrape({ source: "arxiv", topic: search.topic, category: search.category, max_results: search.limit });
  });

  for (const [formId, source, loader] of [["books-filter", "books", loadBooks], ["quotes-filter", "quotes", loadQuotes]]) {
    const form = document.getElementById(formId);
    const reload = () => { state.offsets[source] = 0; loader().catch((e) => toast(e.message, "error")); };
    form.addEventListener("input", debounce(reload));
    form.addEventListener("change", reload);
    form.addEventListener("submit", (event) => { event.preventDefault(); reload(); });
  }

  const TABS = ["overview", "papers", "books", "quotes"];
  const fromHash = () => {
    const name = location.hash.slice(1);
    showTab(TABS.includes(name) ? name : "overview");
  };
  // Back/forward buttons and typed #links switch tabs too.
  window.addEventListener("hashchange", () => { if (location.hash.slice(1) !== state.tab) fromHash(); });
  fromHash();
  api("/api/job").then((job) => { if (job && job.state === "running") watchJob(); }).catch(() => {});
}

window.addEventListener("unhandledrejection", (event) => toast(event.reason?.message || "Something went wrong", "error"));
init();
