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

function provenance(record) {
  const details = document.createElement("details");
  const summary = document.createElement("summary");
  summary.textContent = "Source, dates, and scores";
  details.append(summary);
  const sourceName = (source, explicit) => {
    if (source === "auto" && explicit) return "Requested in conversation";
    if (source === "auto") return "Extracted from conversation";
    if (source === "manual") return "Manual entry";
    return source || "Unknown";
  };
  for (const [label, value] of [
    ...(record.superseded_by ? [
      ["Replaced by", record.superseded_by],
      ["Replaced on", record.superseded_at],
    ] : []),
    ...(record.reviewed_at ? [["Reviewed", record.reviewed_at]] : []),
    ...(record.speaker ? [["Speaker", record.speaker]] : []),
    ...(record.verification ? [
      ["Local check", record.verification],
      ...(record.evidence ? [["Evidence", record.evidence]] : []),
    ] : []),
    ["Confidence", record.confidence],
    ["Importance", record.importance],
    ["Original source", sourceName(record.origin_source, record.origin_explicit)],
    ["Original wording", record.origin_text],
    ["Created", record.created_at],
    ["Latest source", sourceName(record.source, record.explicit)],
    ["Latest wording", record.source_text],
    ["Last seen", record.last_seen],
  ]) {
    const line = document.createElement("div");
    line.textContent = label + ": " + (value ?? "Unknown");
    details.append(line);
  }
  return details;
}

function reviewControls(record) {
  const controls = document.createElement("div");
  controls.className = "header-buttons";
  if (record.conflict) {
    const warning = document.createElement("strong");
    warning.textContent = "Conflicts with a saved preference. Review before approving.";
    controls.append(warning);
  }
  for (const action of ["Approve", "Edit and approve", "Reject"]) {
    const approve = action !== "Reject";
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = action;
    button.className = approve ? "button primary" : "button secondary";
    button.onclick = async () => {
      const wording = action === "Edit and approve" ? window.prompt("Review wording", record.text) : undefined;
      if (wording === null) return;
      controls.inert = true;
      try {
        await request("/api/memories/review", {
          method: "POST", headers: {"Content-Type": "application/json"},
          body: JSON.stringify({token: record.review_token, approve, wording})
        });
        await refreshOpinions();
        byId("memoryStatus").textContent = approve ? "Memory approved." : "Memory rejected.";
      } catch (error) {
        byId("memoryStatus").textContent = error.message;
      } finally {
        controls.inert = false;
      }
    };
    controls.append(button);
  }
  return controls;
}

function managementControls(record) {
  const controls = document.createElement("div");
  controls.className = "header-buttons";
  const actions = ["Delete"];
  if (record.status === "active") actions.unshift("Forget");
  if (record.status === "forgotten") actions.unshift("Restore");
  for (const action of actions) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = action === "Delete" ? "button danger" : "button secondary";
    button.textContent = action;
    button.onclick = async () => {
      if (action === "Delete" && !confirm(
        "Permanently delete this memory and matching memory snippets? Chat history and prior exports are separate.\n\n" + record.text
      )) return;
      controls.inert = true;
      try {
        await request("/api/memories/manage", {
          method: "POST", headers: {"Content-Type": "application/json"},
          body: JSON.stringify({token: record.token, action: action.toLowerCase()})
        });
        if (record.category === "akira_opinion" && previous === record.text) edit(null);
        await refreshOpinions();
      } catch (error) {
        byId("memoryStatus").textContent = error.message;
      } finally {
        controls.inert = false;
      }
    };
    controls.append(button);
  }
  return controls;
}

byId("export").onclick = async () => {
  byId("export").disabled = true;
  try {
    const path = await request("/api/memories/export", {
      method: "POST", headers: {"Content-Type": "application/json"}, body: "{}"
    });
    byId("exportStatus").textContent = "All memories and stored turns saved to " + path;
  } catch (error) {
    byId("exportStatus").textContent = error.message;
  } finally {
    byId("export").disabled = false;
  }
};

function renderMemories() {
  const list = byId("memories");
  const candidates = byId("candidates");
  candidates.replaceChildren();
  list.replaceChildren();
  const query = byId("filter").value.trim().toLowerCase();
  for (const memory of memories) {
    const description = memory.category.replaceAll("_", " ") + " · " + memory.status;
    if (!(memory.text + " " + description).toLowerCase().includes(query)) continue;
    const item = document.createElement("li");
    const detail = document.createElement("small");
    detail.textContent = description;
    item.append(memory.text, document.createElement("br"), detail, provenance(memory));
    item.append(managementControls(memory));
    if (memory.status === "review") {
      item.append(reviewControls(memory));
      candidates.prepend(item);
    }
    else list.append(item);
  }
  const count = candidates.children.length;
  byId("pending").hidden = count === 0;
  byId("pendingHeading").textContent = "Pending review (" + count + ")";
  byId("memoryStatus").textContent = count || list.children.length ? "" : query ? "No matching memories." : "No saved memories.";
}

async function refreshOpinions() {
  const records = await request("/api/memories?include_opinions=true");
  const isOpinion = record => record.category === "akira_opinion" && ["active", "review"].includes(record.status);
  memories = records.filter(record => !isOpinion(record));
  renderMemories();
  const opinions = records.filter(isOpinion);
  const list = byId("opinions");
  list.replaceChildren();
  for (const record of opinions) {
    const text = record.text;
    const item = document.createElement("li");
    const description = document.createElement("div");
    description.append(text, provenance(record), managementControls(record));
    if (record.status === "review") {
      const label = document.createElement("strong");
      label.textContent = "Pending review";
      description.prepend(label, document.createElement("br"));
      description.append(reviewControls(record));
      item.append(description);
      list.prepend(item);
      continue;
    }
    const button = document.createElement("button");
    button.type = "button";
    button.className = "button secondary";
    button.textContent = "Edit";
    button.setAttribute("aria-label", "Edit opinion: " + text);
    button.addEventListener("click", () => edit(text));
    item.append(description, button);
    list.append(item);
  }
  if (!opinions.length) byId("status").textContent = "No saved opinions.";
  else if (byId("status").textContent === "No saved opinions.") byId("status").textContent = "";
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
async function reloadMemories() {
  byId("refresh").disabled = true;
  try {
    await refreshOpinions();
  } catch (error) {
    byId("memoryStatus").textContent = error.message;
  } finally {
    byId("refresh").disabled = false;
  }
}
byId("refresh").onclick = reloadMemories;
window.addEventListener("pageshow", reloadMemories);

const verification = byId("verification");
const verificationState = byId("verificationState");
let verificationBusy = false;
let lastCheck;

async function syncVerification(save = false) {
  if (verificationBusy) return;
  verificationBusy = true;
  verification.disabled = true;
  try {
    if (save) {
      await request("/api/settings", {
        method: "PATCH", headers: {"Content-Type": "application/json"},
        body: JSON.stringify({changes: {memory: {live_verification: verification.checked}}})
      });
    }
    const info = await request("/api/memories/verification");
    verification.checked = info.enabled;
    verificationState.textContent = info.state + " · " + info.detail;
    verification.disabled = false;
    if (lastCheck !== undefined && info.completed !== lastCheck && !byId("editor").inert) {
      await refreshOpinions();
    }
    lastCheck = info.completed;
  } catch (error) {
    verification.disabled = true;
    verificationState.textContent = "Could not confirm verification setting. " + error.message;
  } finally {
    verificationBusy = false;
  }
}
verification.onchange = () => syncVerification(true);
syncVerification();
setInterval(() => { if (!document.hidden) syncVerification(); }, 4000);
