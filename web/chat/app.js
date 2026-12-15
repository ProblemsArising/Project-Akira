(() => {
  "use strict";

  const elements = {
    partial: document.getElementById("partialTranscript"),
    messages: document.getElementById("messages"),
    welcomeCard: document.getElementById("welcomeCard"),
    composer: document.getElementById("composer"),
    messageInput: document.getElementById("messageInput"),
    sendButton: document.getElementById("sendButton"),
    speakToggle: document.getElementById("speakToggle"),
    listenButton: document.getElementById("listenButton"),
    listenButtonText: document.getElementById("listenButtonText"),
    newConversationButton: document.getElementById("newConversationButton"),
    connectionBadge: document.getElementById("connectionBadge"),
    connectionText: document.getElementById("connectionText"),
    activityBadge: document.getElementById("activityBadge"),
    conversationMeta: document.getElementById("conversationMeta"),
    errorBanner: document.getElementById("errorBanner"),
    errorText: document.getElementById("errorText"),
    dismissErrorButton: document.getElementById("dismissErrorButton"),
    messageTemplate: document.getElementById("messageTemplate"),
  };

  const state = {
    websocket: null,
    reconnectTimer: null,
    reconnectDelay: 1000,
    connected: false,
    busy: false,
    listening: false,
    running: false,
    conversationId: null,
    pendingTurn: null,
    eventTurn: null,
  };

  async function syncSpeech(save = false) {
    const toggle = elements.speakToggle;
    if (state.syncingSpeech) return;
    state.syncingSpeech = true;
    toggle.disabled = true;
    try {
      const response = await apiRequest("/api/settings", save ? {
        method: "PATCH",
        body: JSON.stringify({ changes: { tts: { speak_replies: toggle.checked } } }),
      } : {});
      toggle.checked = response.settings.tts.speak_replies === true;
      try {
        window.localStorage.removeItem("akira.speakReplies");
      } catch { /* Browser storage can be disabled. */ }
    } catch (error) {
      toggle.checked = false;
      showError("Could not confirm Speak replies. Check the setting before using voice. " + error.message);
    } finally {
      toggle.disabled = false;
      state.syncingSpeech = false;
    }
  }

  function setConnection(connected, label) {
    state.connected = connected;
    elements.connectionBadge.classList.toggle("online", connected);
    elements.connectionBadge.classList.toggle("offline", !connected);
    elements.connectionText.textContent = label;
  }

  function setActivity(label) {
    elements.activityBadge.textContent = label;
  }

  function showError(message) {
    elements.errorText.textContent = String(message || "Something went wrong.");
    elements.errorBanner.hidden = false;
  }

  function clearError() {
    elements.errorBanner.hidden = true;
    elements.errorText.textContent = "";
  }

  function normalizeError(payload, fallback) {
    if (payload && typeof payload.detail === "string") {
      return payload.detail;
    }
    if (payload && Array.isArray(payload.detail)) {
      return payload.detail.map((item) => item.msg || String(item)).join(", ");
    }
    return fallback;
  }

  async function apiRequest(path, options = {}) {
    const response = await fetch(path, {
      headers: {
        "Content-Type": "application/json",
        ...(options.headers || {}),
      },
      ...options,
    });

    const payload = await response.json().catch(() => null);
    if (!response.ok) {
      const error = new Error(normalizeError(payload, `Request failed (${response.status})`));
      error.status = response.status;
      throw error;
    }
    return payload;
  }

  function scrollToBottom() {
    window.requestAnimationFrame(() => {
      elements.messages.scrollTop = elements.messages.scrollHeight;
    });
  }

  function hideWelcome() {
    if (elements.welcomeCard) {
      elements.welcomeCard.hidden = true;
    }
  }

  function preview(text = "", waiting = false) {
    elements.partial.classList.toggle("waiting", waiting);
    elements.partial.hidden = !text;
    elements.partial.textContent = waiting ? text : (text ? "Hearing… " + text : "");
    elements.partial.scrollTop = elements.partial.scrollHeight;
  }

  function clearMessages() {
    preview();
    elements.messages.querySelectorAll(".message").forEach((node) => node.remove());
    if (elements.welcomeCard) {
      elements.welcomeCard.hidden = false;
    }
  }

  function createMessage(role, text = "", source = "text", pending = false) {
    hideWelcome();

    const fragment = elements.messageTemplate.content.cloneNode(true);
    const article = fragment.querySelector(".message");
    const avatar = fragment.querySelector(".message-avatar");
    const author = fragment.querySelector(".message-author");
    const sourceLabel = fragment.querySelector(".message-source");
    const bubble = fragment.querySelector(".message-bubble");

    article.classList.add(role);
    if (pending) {
      article.classList.add("pending");
    }

    const isUser = role === "user";
    avatar.textContent = isUser ? "Y" : "A";
    author.textContent = isUser ? "You" : "Akira";
    sourceLabel.textContent = source === "voice" ? "Voice" : source === "proactive" ? "Started by Akira" : "";
    bubble.textContent = text;

    if (pending) {
      bubble.innerHTML = [
        '<span class="typing-dots" aria-label="Akira is thinking">',
        "<span></span><span></span><span></span>",
        "</span>",
      ].join("");
    }

    elements.messages.appendChild(fragment);
    scrollToBottom();
    return article;
  }

  function setMessageText(messageElement, text) {
    if (!messageElement) {
      return;
    }
    const bubble = messageElement.querySelector(".message-bubble");
    messageElement.classList.remove("pending");
    bubble.textContent = text;
    scrollToBottom();
  }

  function setBusy(busy) {
    state.busy = busy;
    elements.sendButton.disabled = busy;
    elements.messageInput.disabled = busy;
    elements.newConversationButton.disabled = busy;
  }

  function autoResizeInput() {
    elements.messageInput.style.height = "auto";
    elements.messageInput.style.height =
      `${Math.min(elements.messageInput.scrollHeight, 150)}px`;
  }

  function updateListeningState(isListening, isRunning = isListening) {
    state.listening = Boolean(isListening);
    if (!state.listening) preview();
    state.running = Boolean(isRunning);

    elements.listenButton.classList.toggle("active", state.listening);
    elements.listenButton.setAttribute(
      "aria-label",
      state.listening ? "Stop microphone listening" : "Start microphone listening",
    );
    elements.listenButton.title =
      state.listening ? "Stop microphone listening" : "Start microphone listening";
    elements.listenButtonText.textContent = state.listening ? "Stop" : "Listen";

    if (state.listening) {
      setActivity("Listening");
    } else if (!state.busy) {
      setActivity("Ready");
    }
  }

  function updateConversation(conversationId) {
    state.conversationId =
      conversationId === null || conversationId === undefined
        ? null
        : Number(conversationId);

    elements.conversationMeta.textContent = state.conversationId
      ? `Conversation #${state.conversationId} · saved locally`
      : "Messages stay on this computer.";
  }

  function turnMatches(turn, data) {
    return Boolean(
      turn &&
      data &&
      String(turn.userText || "").trim() === String(data.user_text || "").trim(),
    );
  }

  function beginTurn(userText, source, ownedByRequest = false) {
    const userMessage = createMessage("user", userText, source);
    const assistantMessage = createMessage("assistant", "", source, true);
    return {
      userText,
      source,
      userMessage,
      assistantMessage,
      ownedByRequest,
      completed: false,
    };
  }

  function completeTurn(turn, data) {
    if (!turn || turn.completed) {
      return;
    }
    turn.completed = true;
    setMessageText(turn.assistantMessage, data.reply || "");
    updateConversation(data.conversation_id);
    setActivity(data.spoken ? "Finished speaking" : "Ready");
  }

  async function sendMessage(text) {
    const normalized = String(text || "").trim();
    if (!normalized || state.busy) {
      return;
    }

    clearError();
    setBusy(true);
    setActivity("Thinking");

    const turn = beginTurn(normalized, "text", true);
    state.pendingTurn = turn;

    elements.messageInput.value = "";
    autoResizeInput();

    try {
      const response = await apiRequest("/api/chat", {
        method: "POST",
        body: JSON.stringify({
          message: normalized,
          speak: !elements.speakToggle.disabled && elements.speakToggle.checked,
        }),
      });

      if (state.pendingTurn === turn && !turn.completed) {
        completeTurn(turn, response);
        state.pendingTurn = null;
      }
    } catch (error) {
      if (error.status === 409 && error.message === "Reply interrupted") {
        setMessageText(turn.assistantMessage, "Interrupted");
        state.pendingTurn = null;
        return;
      }
      if (state.pendingTurn === turn) {
        setMessageText(turn.assistantMessage, `Error: ${error.message}`);
        turn.assistantMessage.classList.add("error");
        state.pendingTurn = null;
      }
      showError(error.message);
      setActivity("Error");
    } finally {
      setBusy(false);
      elements.messageInput.focus();
      if (!state.listening && elements.activityBadge.textContent !== "Error") {
        setActivity("Ready");
      }
    }
  }

  function beginExternalTurn(data) {
    if (state.eventTurn && !state.eventTurn.completed) {
      return state.eventTurn;
    }
    state.eventTurn = beginTurn(data.user_text || "", data.source || "voice");
    return state.eventTurn;
  }

  let interruptTimer;
  function restoreVoice(status) {
    if (status.is_listening && status.voice_state) {
      handleEvent({ type: "voice.state", data: { state: status.voice_state } });
    }
  }

  function handleEvent(event) {
    const data = event.data || {};

    switch (event.type) {
      case "settings.updated":
        if (data.changed_sections?.includes("tts")) syncSpeech();
        break;

      case "connection.ready":
        setConnection(true, "Connected");
        state.reconnectDelay = 1000;
        if (data.status) {
          updateListeningState(
            data.status.is_listening,
            data.status.is_running,
          );
          restoreVoice(data.status);
          updateConversation(data.status.conversation_id);
        }
        break;

      case "connection.pong":
        break;

      case "status.snapshot":
        updateListeningState(data.is_listening, data.is_running);
        restoreVoice(data);
        updateConversation(data.conversation_id);
        break;

      case "listening.changed":
        updateListeningState(data.is_listening, data.is_running);
        break;

      case "voice.state": {
        if (data.state === "interrupted") {
          const notice = document.getElementById("interruptNotice");
          notice.hidden = false;
          clearTimeout(interruptTimer);
          interruptTimer = setTimeout(() => { notice.hidden = true; }, 1800);
        }
        const labels = { collecting: "Listening", waiting: "Waiting for more…", interrupted: "Interrupted",
          hearing: "Hearing you", thinking: "Thinking", transcribing: "Transcribing",
          listening: "Listening", speaking: "Speaking", idle: "Ready" };
        if (data.state === "waiting") {
          preview("Waiting for more… Finish your sentence now.", true);
          elements.partial.scrollIntoView({ block: "nearest" });
          scrollToBottom();
        } else if (elements.partial.classList.contains("waiting")) {
          preview();
        }
        if (labels[data.state]) setActivity(labels[data.state]);
        break;
      }

      case "chat.interrupted":
        if (turnMatches(state.pendingTurn, data)) {
          setMessageText(state.pendingTurn.assistantMessage, "Interrupted");
          break;
        }
        if (state.eventTurn) {
          setMessageText(state.eventTurn.assistantMessage, "Interrupted");
          state.eventTurn = null;
        }
        break;

      case "voice.command":
        preview();
        break;

      case "voice.transcription.partial":
        if (state.listening) preview(data.text);
        break;

      case "voice.recording.started":
        preview();
        setActivity("Listening");
        break;

      case "voice.recording.completed":
        preview();
        setActivity("Transcribing");
        break;

      case "voice.transcription.started":
        setActivity("Transcribing");
        break;

      case "voice.transcription.completed":
        preview();
        setActivity("Thinking");
        break;

      case "voice.recording.cancelled":
      case "voice.transcription.cancelled":
      case "voice.transcription.empty":
        preview();
        setActivity(state.listening ? "Listening" : "Ready");
        break;

      case "chat.started":
        setActivity("Thinking");
        if (turnMatches(state.pendingTurn, data)) {
          break;
        }
        beginExternalTurn(data);
        break;

      case "chat.reply_ready": {
        setActivity(data.will_speak ? "Speaking" : "Reply ready");
        const turn = turnMatches(state.pendingTurn, data)
          ? state.pendingTurn
          : turnMatches(state.eventTurn, data)
            ? state.eventTurn
            : beginExternalTurn(data);
        setMessageText(turn.assistantMessage, data.reply || "");
        break;
      }

      case "chat.proactive":
        if (state.conversationId === Number(data.conversation_id)) {
          createMessage("assistant", data.reply, "proactive");
        }
        break;

      case "chat.completed": {
        const turn = turnMatches(state.pendingTurn, data)
          ? state.pendingTurn
          : turnMatches(state.eventTurn, data)
            ? state.eventTurn
            : beginExternalTurn(data);

        completeTurn(turn, data);

        if (turn === state.pendingTurn) {
          state.pendingTurn = null;
        }
        if (turn === state.eventTurn) {
          state.eventTurn = null;
        }
        break;
      }

      case "chat.failed": {
        const turn = turnMatches(state.pendingTurn, data)
          ? state.pendingTurn
          : state.eventTurn;
        if (turn) {
          setMessageText(
            turn.assistantMessage,
            data.error || "Akira could not complete that reply.",
          );
        }
        showError(data.error || "Akira could not complete that reply.");
        setActivity("Error");
        break;
      }

      case "conversation.changed":
        updateConversation(data.conversation_id);
        clearMessages();
        if (data.resumed) loadConversation(data.conversation_id);
        setActivity(data.resumed ? "Ready" : "New conversation");
        break;

      case "history.error":
        showError(`History warning: ${data.error || "Unable to save conversation."}`);
        break;

      case "system.shutdown":
        setConnection(false, "Server stopped");
        setActivity("Offline");
        break;

      default:
        break;
    }
  }

  function connectWebSocket() {
    if (
      state.websocket &&
      (state.websocket.readyState === WebSocket.CONNECTING ||
        state.websocket.readyState === WebSocket.OPEN)
    ) {
      return;
    }

    const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
    const socket = new WebSocket(
      `${protocol}//${window.location.host}/api/events`,
    );
    state.websocket = socket;
    setConnection(false, "Connecting");

    socket.addEventListener("open", () => {
      socket.send(JSON.stringify({ type: "status" }));
    });

    socket.addEventListener("message", (message) => {
      try {
        handleEvent(JSON.parse(message.data));
      } catch (error) {
        console.error("Invalid Project Akira event", error);
      }
    });

    socket.addEventListener("close", () => {
      preview();
      if (state.websocket !== socket) {
        return;
      }
      setConnection(false, "Reconnecting");
      window.clearTimeout(state.reconnectTimer);
      state.reconnectTimer = window.setTimeout(
        connectWebSocket,
        state.reconnectDelay,
      );
      state.reconnectDelay = Math.min(state.reconnectDelay * 1.7, 10000);
    });

    socket.addEventListener("error", () => {
      socket.close();
    });
  }

  async function refreshStatus() {
    try {
      const status = await apiRequest("/api/status");
      updateListeningState(status.is_listening, status.is_running);
      restoreVoice(status);
      updateConversation(status.conversation_id);

      if (status.conversation_id) {
        await loadConversation(status.conversation_id);
      }
    } catch (error) {
      showError(`Unable to read server status: ${error.message}`);
    }
  }

  async function loadConversation(conversationId) {
    try {
      const turns = await apiRequest(
        `/api/conversations/${encodeURIComponent(conversationId)}`,
      );
      if (state.conversationId !== Number(conversationId)) return;
      if (!Array.isArray(turns) || turns.length === 0) {
        return;
      }

      clearMessages();
      for (const turn of turns) {
        if (turn.source !== "proactive") createMessage("user", turn.user_text, turn.source);
        createMessage("assistant", turn.assistant_text, turn.source);
      }
    } catch (error) {
      showError(`Unable to load current conversation: ${error.message}`);
    }
  }

  async function toggleListening() {
    clearError();
    elements.listenButton.disabled = true;

    try {
      const endpoint = state.listening
        ? "/api/listening/stop"
        : "/api/listening/start";
      const result = await apiRequest(endpoint, { method: "POST" });
      updateListeningState(result.is_listening, result.is_running);
    } catch (error) {
      showError(error.message);
    } finally {
      elements.listenButton.disabled = false;
    }
  }

  async function startNewConversation() {
    if (state.busy) {
      return;
    }

    clearError();
    elements.newConversationButton.disabled = true;

    try {
      const result = await apiRequest("/api/conversations", {
        method: "POST",
        body: JSON.stringify({ title: null }),
      });
      state.pendingTurn = null;
      state.eventTurn = null;
      updateConversation(result.conversation_id);
      clearMessages();
      setActivity("New conversation");
      elements.messageInput.focus();
    } catch (error) {
      showError(error.message);
    } finally {
      elements.newConversationButton.disabled = false;
    }
  }

  elements.composer.addEventListener("submit", (event) => {
    event.preventDefault();
    sendMessage(elements.messageInput.value);
  });

  elements.messageInput.addEventListener("input", autoResizeInput);
  elements.messageInput.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      elements.composer.requestSubmit();
    }
  });

  elements.speakToggle.addEventListener("change", () => syncSpeech(true));

  elements.listenButton.addEventListener("click", toggleListening);
  elements.newConversationButton.addEventListener(
    "click",
    startNewConversation,
  );
  elements.dismissErrorButton.addEventListener("click", clearError);

  window.addEventListener("beforeunload", () => {
    if (state.websocket) {
      state.websocket.close();
    }
  });

  // Preserve an existing mute when this WebView origin is still available.
  let legacyMute = false;
  try {
    legacyMute = window.localStorage.getItem("akira.speakReplies") === "false";
  } catch { /* The desktop settings file also works without browser storage. */ }
  syncSpeech(legacyMute);
  connectWebSocket();
  refreshStatus();
  autoResizeInput();
  elements.messageInput.focus();
})();
