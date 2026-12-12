(() => {
  const qs = (id) => document.getElementById(id);

  const chatLog = qs("chat-log");
  const chatForm = qs("chat-form");
  const chatInput = qs("chat-input");
  const sendBtn = qs("send-btn");
  const stopBtn = qs("stop-btn");
  const newChatBtn = qs("new-chat-btn");
  const sessionListEl = qs("session-list");
  const modelSelect = qs("model-select");
  const modeSelect = qs("mode-select");
  const stepPill = qs("step-pill");
  const rpmText = qs("rpm-text");
  const rpmBarFill = qs("rpm-bar-fill");
  const statusBanner = qs("status-banner");
  const memoryPreview = qs("memory-preview");
  const memoryForm = qs("memory-form");
  const memoryInput = qs("memory-input");
  const approvalModal = qs("approval-modal");
  const approvalTool = qs("approval-tool");
  const approvalReason = qs("approval-reason");
  const approvalArgs = qs("approval-args");
  const approveBtn = qs("approve-btn");
  const denyBtn = qs("deny-btn");

  let ws = null;
  let currentSessionId = null;
  let activeTurn = null;
  let pendingApprovalId = null;
  let isRunning = false;

  function setStatus(msg) {
    if (!msg) {
      statusBanner.classList.add("hidden");
      statusBanner.textContent = "";
    } else {
      statusBanner.textContent = msg;
      statusBanner.classList.remove("hidden");
    }
  }

  function updateRpm(used, limit) {
    if (typeof used !== "number" || typeof limit !== "number") return;
    rpmText.textContent = `${used}/${limit} RPM`;
    const pct = Math.min(100, Math.round((used / Math.max(1, limit)) * 100));
    rpmBarFill.style.width = `${pct}%`;
  }

  function setRunning(running) {
    isRunning = running;
    sendBtn.disabled = running;
    stopBtn.disabled = !running;
  }

  function appendUserMessage(text) {
    const card = document.createElement("div");
    card.className = "msg user";
    const role = document.createElement("div");
    role.className = "msg-role";
    role.textContent = "You";
    const body = document.createElement("div");
    body.className = "msg-content";
    body.textContent = text;
    card.append(role, body);
    chatLog.appendChild(card);
    chatLog.scrollTop = chatLog.scrollHeight;
  }

  function createAssistantTurn() {
    const card = document.createElement("div");
    card.className = "msg assistant";
    const role = document.createElement("div");
    role.className = "msg-role";
    role.textContent = "Nemo";

    const reasoningDetails = document.createElement("details");
    reasoningDetails.className = "reasoning-box hidden";
    const summary = document.createElement("summary");
    summary.textContent = "Reasoning";
    const reasoningText = document.createElement("div");
    reasoningText.className = "reasoning-text";
    reasoningDetails.append(summary, reasoningText);

    const toolList = document.createElement("div");
    toolList.className = "tool-list";

    const content = document.createElement("div");
    content.className = "msg-content";

    card.append(role, reasoningDetails, toolList, content);
    chatLog.appendChild(card);
    chatLog.scrollTop = chatLog.scrollHeight;

    return {
      card,
      reasoningDetails,
      reasoningText,
      toolList,
      content,
      toolCards: [],
    };
  }

  function renderSavedMessages(messages) {
    chatLog.innerHTML = "";
    activeTurn = null;
    for (const m of messages || []) {
      if (m.role === "user") {
        appendUserMessage(m.content || "");
      } else if (m.role === "assistant") {
        const turn = createAssistantTurn();
        turn.content.textContent = m.content || "";
        for (const tc of m.tool_calls || []) {
          const fn = tc.function || {};
          const tcCard = document.createElement("div");
          tcCard.className = "tool-card";
          const hdr = document.createElement("div");
          hdr.className = "tool-header";
          hdr.textContent = fn.name || "tool";
          const argsEl = document.createElement("div");
          argsEl.className = "tool-args";
          argsEl.textContent = fn.arguments || "{}";
          tcCard.append(hdr, argsEl);
          turn.toolList.appendChild(tcCard);
        }
      }
    }
    chatLog.scrollTop = chatLog.scrollHeight;
  }

  async function refreshSessions() {
    const res = await fetch("/api/sessions");
    if (!res.ok) return;
    const data = await res.json();
    sessionListEl.innerHTML = "";
    for (const s of data.sessions || []) {
      const li = document.createElement("li");
      li.className = "session-item" + (s.id === currentSessionId ? " active" : "");
      const title = document.createElement("span");
      title.className = "session-title";
      title.textContent = s.title || s.id;
      title.title = `${s.id} (${s.mode})`;
      title.addEventListener("click", () => {
        ws?.send(JSON.stringify({ type: "select_session", session_id: s.id }));
      });
      const del = document.createElement("button");
      del.className = "session-del";
      del.textContent = "×";
      del.title = "Delete session";
      del.addEventListener("click", async (e) => {
        e.stopPropagation();
        await fetch(`/api/sessions/${encodeURIComponent(s.id)}`, { method: "DELETE" });
        refreshSessions();
      });
      li.append(title, del);
      sessionListEl.appendChild(li);
    }
  }

  async function refreshMemory() {
    const res = await fetch("/api/memory");
    if (!res.ok) return;
    const data = await res.json();
    memoryPreview.textContent = data.text || "(empty)";
  }

  function populateModels(defaultModel, altModel) {
    const options = Array.from(new Set([defaultModel, altModel].filter(Boolean)));
    modelSelect.innerHTML = "";
    for (const slug of options) {
      const opt = document.createElement("option");
      opt.value = slug;
      opt.textContent = slug;
      modelSelect.appendChild(opt);
    }
    if (defaultModel) modelSelect.value = defaultModel;
  }

  function showApproval(ev) {
    pendingApprovalId = ev.request_id;
    approvalTool.textContent = ev.tool;
    approvalReason.textContent = ev.reason || "";
    approvalArgs.textContent = JSON.stringify(ev.args || {}, null, 2);
    approvalModal.classList.remove("hidden");
  }

  function resolveApproval(approved) {
    if (!pendingApprovalId) return;
    ws?.send(
      JSON.stringify({
        type: "approval_response",
        request_id: pendingApprovalId,
        approved,
      })
    );
    pendingApprovalId = null;
    approvalModal.classList.add("hidden");
  }

  approveBtn.addEventListener("click", () => resolveApproval(true));
  denyBtn.addEventListener("click", () => resolveApproval(false));
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && pendingApprovalId) resolveApproval(false);
  });

  function connectWs() {
    const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
    const urlParams = new URLSearchParams(window.location.search);
    const token = urlParams.get("token");
    const wsUrl = token
      ? `${proto}//${window.location.host}/ws?token=${encodeURIComponent(token)}`
      : `${proto}//${window.location.host}/ws`;

    ws = new WebSocket(wsUrl);
    ws.onopen = () => setStatus("");
    ws.onclose = () => {
      setRunning(false);
      setStatus("Disconnected from Nemo server. Refresh to reconnect.");
    };
    ws.onmessage = (event) => {
      const ev = JSON.parse(event.data);
      updateRpm(ev.rpm_used, ev.rpm_limit);

      if (ev.type === "ready") {
        currentSessionId = ev.session_id;
        populateModels(ev.model, ev.alt_model);
        modeSelect.value = ev.mode || "readonly";
        stepPill.textContent = `Step 0/${ev.max_steps || 80}`;
        refreshSessions();
        refreshMemory();
      } else if (ev.type === "session_loaded") {
        currentSessionId = ev.session_id;
        modeSelect.value = ev.mode || "readonly";
        if (ev.model) modelSelect.value = ev.model;
        renderSavedMessages(ev.messages);
        refreshSessions();
      } else if (ev.type === "state") {
        if (ev.mode) modeSelect.value = ev.mode;
        if (ev.model) modelSelect.value = ev.model;
      } else if (ev.type === "step") {
        stepPill.textContent = `Step ${ev.step}/${ev.max_steps}`;
        setStatus("");
      } else if (ev.type === "reasoning") {
        if (!activeTurn) activeTurn = createAssistantTurn();
        activeTurn.reasoningDetails.classList.remove("hidden");
        activeTurn.reasoningText.textContent += ev.delta || "";
        chatLog.scrollTop = chatLog.scrollHeight;
      } else if (ev.type === "content") {
        if (!activeTurn) activeTurn = createAssistantTurn();
        activeTurn.content.textContent += ev.delta || "";
        chatLog.scrollTop = chatLog.scrollHeight;
      } else if (ev.type === "tool_start") {
        if (!activeTurn) activeTurn = createAssistantTurn();
        const card = document.createElement("div");
        card.className = "tool-card";
        const hdr = document.createElement("div");
        hdr.className = "tool-header";
        hdr.textContent = `tool: ${ev.tool}`;
        const argsEl = document.createElement("div");
        argsEl.className = "tool-args";
        argsEl.textContent = JSON.stringify(ev.args || {});
        const resEl = document.createElement("div");
        resEl.className = "tool-result";
        resEl.textContent = "running...";
        card.append(hdr, argsEl, resEl);
        activeTurn.toolList.appendChild(card);
        activeTurn.toolCards.push({ name: ev.tool, card, resEl });
        chatLog.scrollTop = chatLog.scrollHeight;
      } else if (ev.type === "tool_end") {
        if (activeTurn && activeTurn.toolCards.length) {
          const last = activeTurn.toolCards[activeTurn.toolCards.length - 1];
          const text = ev.result || "";
          last.resEl.textContent = `(${ev.length || text.length} chars) ${text}`;
          if (/^(Error|Blocked|User denied)/.test(text)) {
            last.card.classList.add("error");
          }
        }
      } else if (ev.type === "approval_request") {
        showApproval(ev);
      } else if (ev.type === "rate_limit") {
        setStatus(`Rate limited (HTTP 429, attempt ${ev.attempt}): retrying in ${ev.seconds_left}s...`);
      } else if (ev.type === "status") {
        setStatus(ev.message || "");
      } else if (ev.type === "turn_end") {
        setRunning(false);
        activeTurn = null;
        if (ev.stopped_reason && ev.stopped_reason !== "completed") {
          setStatus(`Turn stopped: ${ev.stopped_reason}`);
        } else {
          setStatus("");
        }
        refreshSessions();
      } else if (ev.type === "error") {
        setRunning(false);
        activeTurn = null;
        setStatus(`Error: ${ev.message}`);
      }
    };
  }

  chatForm.addEventListener("submit", (e) => {
    e.preventDefault();
    const text = chatInput.value.trim();
    if (!text || isRunning || !ws) return;
    if (text.startsWith("/remember ")) {
      const note = text.slice("/remember ".length).trim();
      if (note) {
        ws.send(JSON.stringify({ type: "remember", text: note }));
        chatInput.value = "";
        setTimeout(refreshMemory, 250);
      }
      return;
    }
    chatInput.value = "";
    appendUserMessage(text);
    activeTurn = createAssistantTurn();
    setRunning(true);
    ws.send(
      JSON.stringify({
        type: "chat",
        text,
        mode: modeSelect.value,
        model: modelSelect.value,
      })
    );
  });

  chatInput.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      chatForm.requestSubmit();
    }
  });

  stopBtn.addEventListener("click", () => {
    ws?.send(JSON.stringify({ type: "stop" }));
  });

  newChatBtn.addEventListener("click", () => {
    chatLog.innerHTML = "";
    ws?.send(JSON.stringify({ type: "select_session", session_id: null }));
  });

  modeSelect.addEventListener("change", () => {
    ws?.send(JSON.stringify({ type: "set_mode", mode: modeSelect.value }));
  });

  modelSelect.addEventListener("change", () => {
    ws?.send(JSON.stringify({ type: "set_model", model: modelSelect.value }));
  });

  memoryForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const note = memoryInput.value.trim();
    if (!note) return;
    const res = await fetch("/api/memory", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text: note }),
    });
    if (res.ok) {
      memoryInput.value = "";
      const data = await res.json();
      memoryPreview.textContent = data.text || "(empty)";
    }
  });

  connectWs();
})();
