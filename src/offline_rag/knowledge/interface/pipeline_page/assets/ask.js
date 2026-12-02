// Ask page (spec §8.4): a Node's question answered from the knowledge it may see. The answer
// comes from POST /rag/answers with numbered citations; each citation opens its KnowledgeItem
// on the Versions page. The server enforces scope and rules; its refusals are shown as is.
"use strict";

const ASK_PREFERRED_NODE = "platform_sp12";

function askProblem(error) {
  return error.code ? `${error.code}: ${error.message}` : error.message;
}

function askOption(value, text) {
  const entry = element("option", "", text);
  entry.value = value;
  return entry;
}

async function loadAskNodes() {
  const select = document.getElementById("ask-node");
  const chosen = select.value;
  try {
    const body = await getJson("/nodes");
    const ids = body.nodes.map((node) => node.node_id);
    select.replaceChildren(...ids.map((id) => askOption(id, id)));
    select.value = ids.includes(chosen) ? chosen : ids.includes(ASK_PREFERRED_NODE) ? ASK_PREFERRED_NODE : ids[0] || "";
  } catch (error) {
    select.replaceChildren(askOption("", "Node registry unavailable"));
    document.getElementById("ask-error").textContent = askProblem(error);
  }
}

async function loadIndexStatus() {
  const target = document.getElementById("ask-index-status");
  try {
    const body = await getJson("/rag/index-status");
    const count = body.indexed_chunk_count;
    target.textContent = `${count} chunk${count === 1 ? "" : "s"} indexed.`;
  } catch (error) {
    target.textContent = `Index status unavailable. ${askProblem(error)}`;
  }
}

// "a=b, c=d" becomes {a: "b", c: "d"}. A part without "=" is sent as is, so the server
// refuses it with RAG_FILTER_INVALID.
function parseMetadata(text) {
  const metadata = {};
  for (const part of text.split(",")) {
    const trimmed = part.trim();
    if (!trimmed) continue;
    const at = trimmed.indexOf("=");
    if (at < 0) metadata[trimmed] = "";
    else metadata[trimmed.slice(0, at).trim()] = trimmed.slice(at + 1).trim();
  }
  return metadata;
}

function askRequestBody() {
  const value = (id) => document.getElementById(id).value.trim() || null;
  return {
    node_id: document.getElementById("ask-node").value,
    question: document.getElementById("ask-question").value,
    filters: {
      document_type: value("ask-document-type"),
      from_date: value("ask-from-date"),
      to_date: value("ask-to-date"),
      metadata: parseMetadata(document.getElementById("ask-metadata").value),
    },
  };
}

function citationItem(citation, number) {
  const item = element("li", "ask-citation");
  item.append(element("span", "ask-citation-number", `[${number}]`));
  const source = element("button", "ask-citation-source",
    `${citation.knowledge_item_id} · ${citation.version} · ${citation.page_or_section}`);
  source.type = "button";
  source.title = "Open this item on the Versions page";
  source.addEventListener("click", () => showItem(citation.knowledge_item_id));
  item.append(source);
  const quote = element("p", "ask-citation-quote", `“${citation.quote}”`);
  quote.dir = "auto";
  item.append(quote);
  return item;
}

function renderAnswer(answer) {
  const result = document.getElementById("ask-result");
  result.dataset.sufficient = String(answer.is_knowledge_sufficient);
  const pill = document.getElementById("ask-result-pill");
  pill.textContent = answer.is_knowledge_sufficient ? "answered" : "insufficient knowledge";
  pill.className = answer.is_knowledge_sufficient ? "pill accent" : "pill attention";
  document.getElementById("ask-result-title").textContent =
    answer.is_knowledge_sufficient ? "Answer" : "Not enough knowledge";

  const text = document.getElementById("ask-answer");
  text.textContent = answer.answer;
  text.dir = "auto";
  text.hidden = !answer.answer;
  const missing = document.getElementById("ask-missing");
  missing.textContent = answer.missing_information;
  missing.hidden = !answer.missing_information;

  const list = document.getElementById("ask-citations");
  list.replaceChildren(...answer.citations.map((citation, index) => citationItem(citation, index + 1)));
  document.getElementById("ask-citations-title").hidden = answer.citations.length === 0;
  document.getElementById("ask-chunk-count").textContent =
    `${answer.retrieved_chunk_count} passage${answer.retrieved_chunk_count === 1 ? "" : "s"} read.`;
  result.hidden = false;
}

function setUpAskForm() {
  const form = document.getElementById("ask-form");
  const button = document.getElementById("ask-button");
  const error = document.getElementById("ask-error");
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    button.disabled = true;
    button.textContent = "Asking…";
    error.textContent = "";
    try {
      renderAnswer(await getJson("/rag/answers", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(askRequestBody()),
      }));
    } catch (failure) {
      error.textContent = askProblem(failure);
      document.getElementById("ask-result").hidden = true;
    } finally {
      button.disabled = false;
      button.textContent = "Ask";
    }
  });
}

function refreshAskPage() {
  loadAskNodes();
  loadIndexStatus();
}

document.addEventListener("viewchange", (event) => {
  if (event.detail === "ask") refreshAskPage();
});
setUpAskForm();
// The first viewchange fired before this script loaded.
if (location.hash === "#ask") refreshAskPage();
