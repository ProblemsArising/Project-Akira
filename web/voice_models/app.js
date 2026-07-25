(() => {
  "use strict";

  const panel = document.getElementById("voiceModelPanel");
  if (!panel) return;

  const elements = {
    directory: document.getElementById("voiceModelDirectory"),
    select: document.getElementById("voiceModelSelect"),
    enabled: document.getElementById("voiceModelEnabled"),
    tune: document.getElementById("voiceModelTune"),
    tuneValue: document.getElementById("voiceModelTuneValue"),
    outputGain: document.getElementById("voiceModelOutputGain"),
    outputGainValue: document.getElementById("voiceModelOutputGainValue"),
    refresh: document.getElementById("voiceModelRefresh"),
    save: document.getElementById("voiceModelSave"),
    status: document.getElementById("voiceModelStatus"),
  };

  async function api(path, options = {}) {
    const response = await fetch(path, {
      headers: { "Content-Type": "application/json", ...(options.headers || {}) },
      ...options,
    });
    const payload = await response.json().catch(() => null);
    if (!response.ok) throw new Error(payload?.detail || `Request failed (${response.status})`);
    return payload;
  }

  function setStatus(text) {
    elements.status.textContent = text;
  }

  function formatTune(value) {
    const tune = Number(value);
    const prefix = tune > 0 ? "+" : "";
    return `${prefix}${tune} semitone${Math.abs(tune) === 1 ? "" : "s"}`;
  }

  function formatGain(value) {
    return `${Number(value).toFixed(2)}×`;
  }

  function updateControlLabels() {
    elements.tuneValue.textContent = formatTune(elements.tune.value);
    elements.outputGainValue.textContent = formatGain(elements.outputGain.value);
  }

  function setControlsDisabled(disabled) {
    elements.tune.disabled = disabled;
    elements.outputGain.disabled = disabled;
  }

  function render(payload) {
    elements.directory.textContent = payload.directory;
    elements.enabled.checked = Boolean(payload.enabled);
    elements.tune.value = String(payload.pitch_shift ?? 0);
    elements.outputGain.value = String(payload.output_gain ?? 1);
    updateControlLabels();
    elements.select.replaceChildren();

    if (!payload.models.length) {
      const option = document.createElement("option");
      option.value = "";
      option.textContent = "No .pth voice models found";
      elements.select.appendChild(option);
      elements.select.disabled = true;
      setControlsDisabled(true);
      elements.save.disabled = true;
      setStatus("Copy an RVC .pth file into the directory above, then refresh.");
      return;
    }

    for (const model of payload.models) {
      const option = document.createElement("option");
      option.value = model.id;
      option.textContent = model.index_path ? `${model.name} · index found` : model.name;
      elements.select.appendChild(option);
    }

    elements.select.disabled = false;
    setControlsDisabled(false);
    elements.save.disabled = false;
    elements.select.value = payload.selected_id || payload.models[0].id;
    setStatus(payload.enabled ? "Voice conversion is enabled." : "Voice conversion is disabled.");
  }

  async function refresh() {
    elements.refresh.disabled = true;
    try {
      render(await api("/api/voice-models"));
    } catch (error) {
      setStatus(`Could not load voice models: ${error.message}`);
    } finally {
      elements.refresh.disabled = false;
    }
  }

  async function save() {
    elements.save.disabled = true;
    try {
      let payload;
      if (!elements.enabled.checked && !elements.select.value) {
        payload = await api("/api/voice-models/disable", { method: "POST" });
      } else {
        payload = await api("/api/voice-models/select", {
          method: "POST",
          body: JSON.stringify({
            model_id: elements.select.value,
            enabled: elements.enabled.checked,
            pitch_shift: Number(elements.tune.value),
            output_gain: Number(elements.outputGain.value),
          }),
        });
      }
      await refresh();
      setStatus(payload.restart_required
        ? "Saved. Restart Akira to apply the voice model, tune, and output gain."
        : "Voice-model controls saved.");
    } catch (error) {
      setStatus(`Could not save voice model: ${error.message}`);
    } finally {
      elements.save.disabled = false;
    }
  }

  elements.tune.addEventListener("input", updateControlLabels);
  elements.outputGain.addEventListener("input", updateControlLabels);
  elements.refresh.addEventListener("click", refresh);
  elements.save.addEventListener("click", save);
  refresh();
})();
