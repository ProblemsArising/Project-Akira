"use strict";
const byId = id => document.getElementById(id);
let memories = [];
let previous = null;

async function request(url, options) {
  const response = await fetch(url, {cache: "no-store", ...options});
  if (!response.ok) {
    const error = await response.json().catch(() => ({}));
    throw new Error(typeof error.detail === "string" ? error.detail : "Request failed (" + response.status + ")");
  }
  return response.json();
}

function edit(text) {
  previous = text;
  byId("wording").value = text ?? "";
  byId("label").textContent = text === null ? "New opinion" : "Edit opinion";
  byId("cancel").hidden = text === null;
  byId("wording").focus();
}

function renderMemories() {
  const list = byId("memories");
  list.replaceChildren();
  const query = byId("filter").value.trim().toLowerCase();
  for (const memory of memories) {
    const description = memory.category.replaceAll("_", " ") + " · " + memory.status;
    if (!(memory.text + " " + description).toLowerCase().includes(query)) continue;
    const item = document.createElement("li");
    const detail = document.createElement("small");
    detail.textContent = description;
    item.append(memory.text, document.createElement("br"), detail);
    list.append(item);
  }
  byId("memoryStatus").textContent = list.children.length ? "" : query ? "No matching memories." : "No saved memories.";
}

async function refreshOpinions() {
  const opinions = await request("/api/opinions");
  const list = byId("opinions");
  list.replaceChildren();
  for (const text of opinions) {
    const item = document.createElement("li");
    const button = document.createElement("button");
    button.type = "button";
    button.className = "button secondary";
    button.textContent = "Edit";
    button.setAttribute("aria-label", "Edit opinion: " + text);
    button.addEventListener("click", () => edit(text));
    item.append(text, " ", button);
    list.append(item);
  }
  if (!opinions.length) byId("status").textContent = "No saved opinions.";
}

byId("cancel").onclick = () => edit(null);
byId("filter").oninput = renderMemories;
byId("editor").onsubmit = async event => {
  event.preventDefault();
  const text = byId("wording").value.trim();
  if (!text) {
    byId("status").textContent = "Enter an opinion first.";
    return;
  }
  if (byId("editor").inert) return;
  byId("editor").inert = true;
  byId("opinions").inert = true;
  try {
    await request("/api/opinions", {
      method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({text, previous_text: previous})
    });
    edit(null);
    byId("status").textContent = "Opinion saved.";
    await refreshOpinions();
  } catch (error) {
    byId("status").textContent = error.message;
  } finally {
    byId("editor").inert = false;
    byId("opinions").inert = false;
  }
};
request("/api/memories").then(records => {
  memories = records;
  renderMemories();
}).catch(error => { byId("memoryStatus").textContent = error.message; });
refreshOpinions().catch(error => { byId("status").textContent = error.message; });
