"use strict";
const el = id => document.getElementById(id);
let version = 0;

function clearPreview() {
  version++;
  el("output").replaceChildren();
  el("title").textContent = "Request details";
  el("status").textContent = "Preview hidden.";
  el("message").value = "";
}

async function showPreview(message) {
  const current = ++version;
  el("title").textContent = message ? "Draft preview" : "Last request";
  el("output").replaceChildren();
  el("status").textContent = "Loading…";
  try {
    const response = await fetch("/api/prompt-preview", {
      cache: "no-store",
      ...(message ? {method: "POST", headers: {"Content-Type": "application/json"},
                     body: JSON.stringify({message})} : {})
    });
    if (!response.ok) throw new Error();
    const data = await response.json();
    if (current !== version) return;
    if (!data) {
      el("status").textContent = "No request yet. Send a chat message first.";
      return;
    }
    const parts = data.messages ?? [
      {role: "system_prompt", content: data.system_prompt},
      {role: "input", content: data.input}
    ];
    const count = parts.reduce((n, item) => n + item.content.length, 0);
    el("status").textContent = [data.model, data.messages ? "Chat messages" : "Native chat",
      count.toLocaleString() + " characters"].join(" · ");
    for (const {role, content} of parts) {
      const block = document.createElement("details");
      block.open = true;
      const label = document.createElement("summary");
      label.textContent = role + " · " + content.length.toLocaleString();
      const text = document.createElement("pre");
      text.textContent = content;
      block.append(label, text);
      el("output").append(block);
    }
  } catch {
    if (current === version) el("status").textContent = "Could not load the prompt. Please retry.";
  }
}

el("last").onclick = () => showPreview();
el("hide").onclick = clearPreview;
window.addEventListener("pagehide", clearPreview);
el("draft").onsubmit = event => {
  event.preventDefault();
  const message = el("message").value.trim();
  if (message) showPreview(message);
};
