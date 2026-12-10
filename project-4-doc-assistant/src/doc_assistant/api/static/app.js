// The page for the Document Assistant API. Every text from the server (answers, titles,
// document text) is put on the page with textContent, never innerHTML: document text is
// untrusted, and textContent can never turn it into HTML or script.
"use strict";

const $ = (id) => document.getElementById(id);
const STATUS_TEXT = {
  answered: "Answered: every citation points to a real source",
  unsupported: "Unsupported: the answer cites no source, do not trust it",
  not_found: "Not in the documents",
  working: "Writing…",
  error: "Failed",
};

$("token").value = sessionStorage.getItem("token") || "";
$("token").addEventListener("change", () => sessionStorage.setItem("token", $("token").value));

function headers(extra = {}) {
  const token = $("token").value.trim();
  return token ? { ...extra, Authorization: `Bearer ${token}` } : extra;
}

async function problemText(response) {
  try {
    const body = await response.json();
    return body.detail || body.title || response.statusText;
  } catch {
    return `${response.status} ${response.statusText}`;
  }
}

function el(tag, text, attrs = {}) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  for (const [name, value] of Object.entries(attrs)) node.setAttribute(name, value);
  return node;
}

function setStatus(status) {
  $("status").className = `badge ${status}`;
  $("status").textContent = STATUS_TEXT[status] || status;
}

function safeLink(url) {
  // Only real web links become clickable (no javascript: or data: URLs from documents).
  return /^https?:\/\//i.test(url) ? url : null;
}

function showAnswer(answer) {
  setStatus(answer.status);
  $("answer-text").textContent = answer.text;
  const list = $("citations");
  list.replaceChildren();
  for (const c of answer.citations) {
    const item = el("li", undefined, { value: String(c.number) });
    const href = safeLink(c.url);
    item.append(href ? el("a", c.title, { href, target: "_blank", rel: "noopener noreferrer" })
                     : el("span", c.title));
    const where = [c.page ? `page ${c.page}` : "", href ? "" : c.url || c.document_key]
      .filter(Boolean).join(", ");
    if (where) item.append(el("span", ` (${where})`, { class: "muted" }));
    list.append(item);
  }
  $("warnings").replaceChildren(...answer.warnings.map((w) => el("li", w)));
  $("usage").textContent = answer.model
    ? `${answer.model} · ${answer.input_tokens} tokens in, ${answer.output_tokens} out` : "";
}

function showError(message) {
  setStatus("error");
  $("answer-text").textContent = message;
  $("citations").replaceChildren();
  $("warnings").replaceChildren();
  $("usage").textContent = "";
}

// POST + server-sent events: EventSource can only GET, so read the stream ourselves.
async function ask(event) {
  event.preventDefault();
  const button = $("ask-button");
  button.disabled = true;
  $("answer").hidden = false;
  setStatus("working");
  $("answer-text").textContent = "";
  $("citations").replaceChildren();
  $("warnings").replaceChildren();
  $("usage").textContent = "";
  try {
    const response = await fetch("/ask/stream", {
      method: "POST",
      headers: headers({ "Content-Type": "application/json" }),
      body: JSON.stringify({ question: $("question").value, source: $("source").value || null }),
    });
    if (!response.ok) return showError(await problemText(response));
    const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
    let buffer = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += value;
      let end;
      while ((end = buffer.indexOf("\n\n")) >= 0) {
        handleEvent(buffer.slice(0, end));
        buffer = buffer.slice(end + 2);
      }
    }
  } catch (error) {
    showError(`Network error: ${error.message}`);
  } finally {
    button.disabled = false;
  }
}

function handleEvent(block) {
  let name = "message";
  const data = [];
  for (const line of block.split("\n")) {
    if (line.startsWith("event:")) name = line.slice(6).trim();
    else if (line.startsWith("data:")) data.push(line.slice(5).trimStart());
  }
  if (!data.length) return; // keep-alive comment
  const payload = JSON.parse(data.join("\n"));
  if (name === "text") $("answer-text").textContent += payload;
  else if (name === "answer") showAnswer(payload);
  else if (name === "error") showError(payload.detail || payload.title);
}

async function loadDocuments() {
  const response = await fetch("/documents?limit=200", { headers: headers() });
  if (!response.ok) {
    $("doc-count").textContent = await problemText(response);
    return;
  }
  const page = await response.json();
  const rows = page.items.map((d) => {
    const row = el("tr");
    const href = safeLink(d.url);
    const title = el("td");
    title.append(href ? el("a", d.title, { href, target: "_blank", rel: "noopener noreferrer" })
                      : el("span", d.title));
    const remove = el("button", "Delete", { class: "link", type: "button",
                                            "aria-label": `Delete ${d.title}` });
    remove.addEventListener("click", () => deleteDocument(d));
    const action = el("td");
    action.append(remove);
    row.append(title, el("td", d.source), el("td", String(d.chunks)), action);
    return row;
  });
  $("documents").replaceChildren(...rows);
  $("doc-count").textContent = `Showing ${page.items.length} of ${page.total} documents.`;
}

async function deleteDocument(doc) {
  if (!confirm(`Delete "${doc.title}" and its chunks?`)) return;
  const response = await fetch(`/documents/${encodeURI(doc.key)}`,
                               { method: "DELETE", headers: headers() });
  if (!response.ok) alert(await problemText(response));
  loadDocuments();
}

async function upload(event) {
  event.preventDefault();
  const form = new FormData();
  form.append("file", $("file").files[0]);
  $("upload-result").textContent = "Uploading and embedding…";
  const response = await fetch("/documents", { method: "POST", headers: headers(), body: form });
  if (!response.ok) {
    $("upload-result").textContent = `Not added: ${await problemText(response)}`;
    return;
  }
  const result = await response.json();
  $("upload-result").textContent =
    `${result.title}: ${result.outcome} (${result.chunks_embedded} chunks embedded)`;
  $("upload-form").reset();
  loadDocuments();
}

async function loadHealth() {
  try {
    const response = await fetch("/health");
    if (!response.ok) {
      $("health").textContent = await problemText(response);
      return;
    }
    const h = await response.json();
    const parts = [`${h.documents} documents`, `embedder: ${h.embedder || "none"}`,
                   `model: ${h.llm || "none"}`];
    $("health").textContent = parts.join(" · ") + (h.problems.length ? ` · ${h.problems.join(" ")}` : "");
  } catch {
    $("health").textContent = "The server cannot be reached.";
  }
}

$("ask-form").addEventListener("submit", ask);
$("upload-form").addEventListener("submit", upload);
loadHealth();
loadDocuments();
