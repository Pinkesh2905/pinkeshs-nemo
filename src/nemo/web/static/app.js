(() => {
  const qs = (id) => document.getElementById(id);

  const chatLog = qs("chat-log");
  const heroWelcome = qs("hero-welcome");
  const stageScroll = qs("stage-scroll");
  const chatForm = qs("chat-form");
  const chatInput = qs("chat-input");
  const sendBtn = qs("send-btn");
  const stopBtn = qs("stop-btn");
  const newChatBtn = qs("new-chat-btn");
  const sessionListEl = qs("session-list");
  const auditListEl = qs("audit-list");
  const refreshAuditBtn = qs("refresh-audit-btn");
  const modelSelect = qs("model-select");
  const thinkingSelect = qs("thinking-select");
  const modeSelect = qs("mode-select");
  const composerModeLabel = qs("composer-mode-label");
  const composerThinkingLabel = qs("composer-thinking-label");
  const toolsModeBtn = qs("tools-mode-btn");
  const composerThinkingBtn = qs("composer-thinking-btn");
  const quickRememberBtn = qs("quick-remember-btn");
  const rootsPill = qs("roots-pill");
  const stepPill = qs("step-pill");
  const rpmText = qs("rpm-text");
  const rpmBarFill = qs("rpm-bar-fill");
  const statusBanner = qs("status-banner");
  const memoryPreview = qs("memory-preview");
  const memoryForm = qs("memory-form");
  const memoryInput = qs("memory-input");
  const sideDrawer = qs("side-drawer");
  const drawerCloseBtn = qs("drawer-close-btn");
  const toggleDrawerBtn = qs("toggle-drawer-btn");
  const tabSessionsBtn = qs("tab-sessions-btn");
  const tabAuditBtn = qs("tab-audit-btn");
  const tabMemoryBtn = qs("tab-memory-btn");
  const paneSessions = qs("pane-sessions");
  const paneMemory = qs("pane-memory");
  const paneAudit = qs("pane-audit");
  const approvalModal = qs("approval-modal");
  const approvalTool = qs("approval-tool");
  const approvalReason = qs("approval-reason");
  const approvalArgs = qs("approval-args");
  const approveBtn = qs("approve-btn");
  const approveSessionBtn = qs("approve-session-btn");
  const denyBtn = qs("deny-btn");

  const THINKING_LABELS = {
    fast: "Fast",
    balanced: "Balanced",
    deep: "Deep",
    off: "Off",
  };
  const THINKING_ORDER = ["fast", "balanced", "deep", "off"];

  let ws = null;
  let currentSessionId = null;
  let activeTurn = null;
  let pendingApprovalId = null;
  let isRunning = false;
  let renderTimer = null;
  let rafScheduled = false;
  let lastMarkdownRenderAt = 0;
  let activeTabContext = null;
  let reconnectTimer = null;
  let pingTimer = null;
  let reconnectAttempt = 0;

  const pageParams = new URLSearchParams(window.location.search);
  const pageToken = pageParams.get("token") || "";
  const isEmbedMode = pageParams.get("embed") === "1";

  if (isEmbedMode) {
    document.body.classList.add("embed-mode");
    sideDrawer.classList.add("collapsed");
  }

  function apiFetch(url, opts = {}) {
    const headers = new Headers(opts.headers || {});
    if (pageToken) headers.set("X-Nemo-Token", pageToken);
    return fetch(url, { ...opts, headers });
  }

  window.addEventListener("message", (event) => {
    if (!event.origin || !event.origin.startsWith("chrome-extension://")) return;
    const msg = event.data;
    if (!msg || msg.type !== "nemo_tab_context") return;
    if (msg.attach && msg.url) {
      activeTabContext = { url: String(msg.url), title: String(msg.title || "") };
    } else {
      activeTabContext = null;
    }
  });

  function syncHeroVisibility() {
    heroWelcome.classList.toggle("hidden", chatLog.children.length > 0);
  }

  function switchDrawerTab(tabName) {
    sideDrawer.classList.remove("collapsed");
    [tabSessionsBtn, tabAuditBtn, tabMemoryBtn].forEach((b) =>
      b.classList.toggle("active", b.dataset.drawer === tabName)
    );
    paneSessions.classList.toggle("hidden", tabName !== "sessions");
    paneAudit.classList.toggle("hidden", tabName !== "audit");
    paneMemory.classList.toggle("hidden", tabName !== "memory");
    if (tabName === "audit") refreshAudit();
    if (tabName === "memory") refreshMemory();
    if (tabName === "sessions") refreshSessions();
  }

  tabSessionsBtn.addEventListener("click", () => switchDrawerTab("sessions"));
  tabAuditBtn.addEventListener("click", () => switchDrawerTab("audit"));
  tabMemoryBtn.addEventListener("click", () => switchDrawerTab("memory"));
  drawerCloseBtn.addEventListener("click", () => sideDrawer.classList.add("collapsed"));
  toggleDrawerBtn.addEventListener("click", () => sideDrawer.classList.toggle("collapsed"));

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

  function syncModeLabels(mode) {
    modeSelect.value = mode;
    composerModeLabel.textContent = `Mode: ${mode}`;
  }

  function syncThinkingLabels(level) {
    if (!THINKING_LABELS[level]) return;
    thinkingSelect.value = level;
    composerThinkingLabel.textContent = `Thinking: ${THINKING_LABELS[level]}`;
  }

  function setRunning(running) {
    isRunning = running;
    sendBtn.disabled = running;
    stopBtn.disabled = !running;
    stopBtn.classList.toggle("hidden", !running);
  }

  function scrollToBottomIfNear() {
    const distance =
      stageScroll.scrollHeight - stageScroll.scrollTop - stageScroll.clientHeight;
    if (distance < 180) {
      stageScroll.scrollTop = stageScroll.scrollHeight;
    }
  }

  function copyWithFeedback(btn, text) {
    navigator.clipboard?.writeText(text).then(() => {
      const prev = btn.textContent;
      btn.textContent = "Copied";
      setTimeout(() => {
        btn.textContent = prev;
      }, 1200);
    });
  }

  function createInlineFragment(text) {
    const frag = document.createDocumentFragment();
    const parts = text.split(/(<br\s*\/?>|`[^`]+`|\*\*[^*]+\*\*)/gi);
    for (const part of parts) {
      if (!part) continue;
      if (/^<br\s*\/?>$/i.test(part)) {
        frag.appendChild(document.createElement("br"));
      } else if (part.startsWith("`") && part.endsWith("`") && part.length >= 2) {
        const code = document.createElement("code");
        code.textContent = part.slice(1, -1);
        frag.appendChild(code);
      } else if (part.startsWith("**") && part.endsWith("**") && part.length >= 4) {
        const strong = document.createElement("strong");
        strong.textContent = part.slice(2, -2);
        frag.appendChild(strong);
      } else {
        frag.appendChild(document.createTextNode(part));
      }
    }
    return frag;
  }

  function renderMarkdownInto(container, mdText) {
    container.innerHTML = "";
    const text = (mdText || "").replace(/\r\n/g, "\n");
    const lines = text.split("\n");
    let i = 0;

    while (i < lines.length) {
      const startI = i;
      const line = lines[i];

      if (line.trim().startsWith("```")) {
        const lang = line.trim().slice(3).trim() || "text";
        const codeLines = [];
        i++;
        while (i < lines.length && !lines[i].trim().startsWith("```")) {
          codeLines.push(lines[i]);
          i++;
        }
        i++;
        const rawCode = codeLines.join("\n");
        const block = document.createElement("div");
        block.className = "code-block";
        const head = document.createElement("div");
        head.className = "code-block-head";
        const langEl = document.createElement("span");
        langEl.textContent = lang;
        const cp = document.createElement("button");
        cp.type = "button";
        cp.className = "copy-btn";
        cp.textContent = "Copy";
        cp.addEventListener("click", () => copyWithFeedback(cp, rawCode));
        head.append(langEl, cp);
        const pre = document.createElement("pre");
        const code = document.createElement("code");
        code.textContent = rawCode;
        pre.appendChild(code);
        block.append(head, pre);
        container.appendChild(block);
        continue;
      }

      if (
        line.trim().startsWith("|") &&
        i + 1 < lines.length &&
        /^\|[\s:|-]+\|/.test(lines[i + 1].trim())
      ) {
        const parseRow = (r) =>
          r
            .trim()
            .replace(/^\|/, "")
            .replace(/\|$/, "")
            .split("|")
            .map((c) => c.trim());

        const headers = parseRow(line);
        i += 2;
        const table = document.createElement("table");
        const thead = document.createElement("thead");
        const htr = document.createElement("tr");
        headers.forEach((h) => {
          const th = document.createElement("th");
          th.appendChild(createInlineFragment(h));
          htr.appendChild(th);
        });
        thead.appendChild(htr);
        table.appendChild(thead);

        const tbody = document.createElement("tbody");
        while (i < lines.length && lines[i].trim().startsWith("|")) {
          const cols = parseRow(lines[i]);
          const tr = document.createElement("tr");
          headers.forEach((_, idx) => {
            const td = document.createElement("td");
            td.appendChild(createInlineFragment(cols[idx] || ""));
            tr.appendChild(td);
          });
          tbody.appendChild(tr);
          i++;
        }
        table.appendChild(tbody);
        container.appendChild(table);
        continue;
      }

      if (/^\s*[-*]\s+/.test(line)) {
        const ul = document.createElement("ul");
        while (i < lines.length && /^\s*[-*]\s+/.test(lines[i])) {
          const li = document.createElement("li");
          li.appendChild(createInlineFragment(lines[i].replace(/^\s*[-*]\s+/, "")));
          ul.appendChild(li);
          i++;
        }
        container.appendChild(ul);
        continue;
      }

      if (/^\s*\d+\.\s+/.test(line)) {
        const ol = document.createElement("ol");
        while (i < lines.length && /^\s*\d+\.\s+/.test(lines[i])) {
          const li = document.createElement("li");
          li.appendChild(createInlineFragment(lines[i].replace(/^\s*\d+\.\s+/, "")));
          ol.appendChild(li);
          i++;
        }
        container.appendChild(ol);
        continue;
      }

      const hMatch = line.match(/^(#{1,6})\s+(.*)$/);
      if (hMatch) {
        const level = Math.min(3, hMatch[1].length);
        const h = document.createElement(`h${level}`);
        h.appendChild(createInlineFragment(hMatch[2]));
        container.appendChild(h);
        i++;
        continue;
      }

      if (!line.trim()) {
        i++;
        continue;
      }

      const pLines = [];
      while (i < lines.length) {
        const cur = lines[i];
        const trimmed = cur.trim();
        if (!trimmed) break;
        if (pLines.length > 0) {
          if (
            trimmed.startsWith("```") ||
            trimmed.startsWith("|") ||
            /^\s*[-*]\s+/.test(cur) ||
            /^\s*\d+\.\s+/.test(cur) ||
            /^#{1,6}\s+/.test(cur)
          ) {
            break;
          }
        }
        pLines.push(cur);
        i++;
      }
      if (pLines.length === 0 && i === startI) {
        pLines.push(lines[i]);
        i++;
      }
      const p = document.createElement("p");
      pLines.forEach((pl, idx) => {
        if (idx > 0) p.appendChild(document.createElement("br"));
        p.appendChild(createInlineFragment(pl));
      });
      container.appendChild(p);
    }
  }

  function flushTurnRender(forceFullMarkdown = false) {
    rafScheduled = false;
    if (renderTimer) {
      clearTimeout(renderTimer);
      renderTimer = null;
    }
    if (!activeTurn) return;

    if (activeTurn.dirtyReasoning) {
      activeTurn.reasoningDetails.classList.remove("hidden");
      activeTurn.reasoningText.textContent = activeTurn.rawReasoning;
      activeTurn.dirtyReasoning = false;
    }

    if (activeTurn.dirtyContent) {
      const now = performance.now();
      if (forceFullMarkdown || now - lastMarkdownRenderAt >= 160) {
        renderMarkdownInto(activeTurn.content, activeTurn.rawContent);
        lastMarkdownRenderAt = now;
        activeTurn.dirtyContent = false;
      } else if (!renderTimer) {
        renderTimer = setTimeout(() => flushTurnRender(true), 160);
      }
    }

    scrollToBottomIfNear();
  }

  function scheduleTurnRender() {
    if (rafScheduled) return;
    rafScheduled = true;
    requestAnimationFrame(() => flushTurnRender(false));
  }

  function appendUserMessage(text) {
    const bubble = document.createElement("div");
    bubble.className = "msg-user";
    bubble.textContent = text;
    chatLog.appendChild(bubble);
    syncHeroVisibility();
    stageScroll.scrollTop = stageScroll.scrollHeight;
  }

  function createAssistantTurn() {
    const row = document.createElement("div");
    row.className = "msg-assistant";

    const avatar = document.createElement("div");
    avatar.className = "assistant-avatar";
    const avatarImg = document.createElement("img");
    avatarImg.src = "/static/nemo-icon.svg";
    avatarImg.alt = "Nemo";
    avatarImg.className = "assistant-avatar-img";
    avatar.appendChild(avatarImg);

    const body = document.createElement("div");
    body.className = "assistant-body";

    const head = document.createElement("div");
    head.className = "assistant-head";
    const nameEl = document.createElement("span");
    nameEl.className = "assistant-name";
    nameEl.textContent = "Nemo";
    const copyAnswerBtn = document.createElement("button");
    copyAnswerBtn.type = "button";
    copyAnswerBtn.className = "copy-btn";
    copyAnswerBtn.textContent = "Copy";
    head.append(nameEl, copyAnswerBtn);

    const traceBox = document.createElement("details");
    traceBox.className = "trace-box";
    const traceSummary = document.createElement("summary");
    traceSummary.className = "trace-summary";
    const traceLeft = document.createElement("span");
    traceLeft.className = "trace-left";
    const traceDot = document.createElement("span");
    traceDot.className = "trace-dot running";
    const traceLabel = document.createElement("span");
    traceLabel.textContent = "Starting...";
    traceLeft.append(traceDot, traceLabel);
    const traceChevron = document.createElement("span");
    traceChevron.className = "trace-chevron";
    traceChevron.textContent = "Details";
    traceSummary.append(traceLeft, traceChevron);

    const traceBody = document.createElement("div");
    traceBody.className = "trace-body";

    const reasoningDetails = document.createElement("details");
    reasoningDetails.className = "reasoning-box hidden";
    const rSummary = document.createElement("summary");
    rSummary.textContent = "Thinking process";
    const reasoningText = document.createElement("div");
    reasoningText.className = "reasoning-text";
    reasoningDetails.append(rSummary, reasoningText);

    const toolRows = document.createElement("div");
    toolRows.className = "tool-rows";

    traceBody.append(reasoningDetails, toolRows);
    traceBox.append(traceSummary, traceBody);

    const content = document.createElement("div");
    content.className = "msg-content";

    const turn = {
      row,
      traceBox,
      traceDot,
      traceLabel,
      reasoningDetails,
      reasoningText,
      toolRows,
      content,
      rawContent: "",
      rawReasoning: "",
      dirtyContent: false,
      dirtyReasoning: false,
      toolCards: [],
      startedAt: performance.now(),
    };

    copyAnswerBtn.addEventListener("click", () =>
      copyWithFeedback(copyAnswerBtn, turn.rawContent)
    );

    body.append(head, traceBox, content);
    row.append(avatar, body);
    chatLog.appendChild(row);
    syncHeroVisibility();
    stageScroll.scrollTop = stageScroll.scrollHeight;
    return turn;
  }

  function renderSavedMessages(messages) {
    chatLog.innerHTML = "";
    activeTurn = null;
    for (const m of messages || []) {
      if (m.role === "user") {
        appendUserMessage(m.content || "");
      } else if (m.role === "assistant") {
        const turn = createAssistantTurn();
        turn.traceDot.classList.remove("running");
        turn.rawContent = m.content || "";
        renderMarkdownInto(turn.content, turn.rawContent);
        const toolCalls = m.tool_calls || [];
        if (toolCalls.length === 0) {
          turn.traceBox.classList.add("hidden");
        } else {
          turn.traceLabel.textContent = `Ran ${toolCalls.length} tool call(s)`;
        }
        for (const tc of toolCalls) {
          const fn = tc.function || {};
          const tcCard = document.createElement("div");
          tcCard.className = "tool-row";
          const hdr = document.createElement("div");
          hdr.className = "tool-row-head";
          const nEl = document.createElement("span");
          nEl.className = "tool-name";
          nEl.textContent = fn.name || "tool";
          hdr.appendChild(nEl);
          const argsEl = document.createElement("div");
          argsEl.className = "tool-args";
          argsEl.textContent = fn.arguments || "{}";
          tcCard.append(hdr, argsEl);
          turn.toolRows.appendChild(tcCard);
        }
      }
    }
    syncHeroVisibility();
    stageScroll.scrollTop = stageScroll.scrollHeight;
  }

  async function refreshHealth() {
    const res = await apiFetch("/api/health");
    if (!res.ok) return;
    const data = await res.json();
    if (Array.isArray(data.allowed_roots) && data.allowed_roots.length) {
      rootsPill.textContent = data.allowed_roots.join(", ");
      rootsPill.title = data.allowed_roots.join("\n");
    }
  }

  async function refreshSessions() {
    const res = await apiFetch("/api/sessions");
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
        await apiFetch(`/api/sessions/${encodeURIComponent(s.id)}`, { method: "DELETE" });
        refreshSessions();
      });
      li.append(title, del);
      sessionListEl.appendChild(li);
    }
  }

  async function refreshMemory() {
    const res = await apiFetch("/api/memory");
    if (!res.ok) return;
    const data = await res.json();
    memoryPreview.textContent = data.text || "(empty)";
  }

  async function refreshAudit() {
    const res = await apiFetch("/api/audit?limit=30");
    if (!res.ok) return;
    const data = await res.json();
    auditListEl.innerHTML = "";
    const entries = (data.entries || []).slice().reverse();
    for (const entry of entries) {
      const li = document.createElement("li");
      li.className = "audit-item";
      const top = document.createElement("div");
      top.className = "audit-top";
      const toolEl = document.createElement("span");
      toolEl.textContent = entry.tool || "tool";
      const decEl = document.createElement("span");
      decEl.className = `audit-decision-${entry.decision || "allowed"}`;
      decEl.textContent = entry.decision || "";
      top.append(toolEl, decEl);
      const argsEl = document.createElement("div");
      argsEl.textContent = JSON.stringify(entry.args || {});
      li.append(top, argsEl);
      auditListEl.appendChild(li);
    }
  }

  refreshAuditBtn.addEventListener("click", refreshAudit);

  function populateModels(defaultModel, altModel) {
    const options = Array.from(new Set([defaultModel, altModel].filter(Boolean)));
    modelSelect.innerHTML = "";
    for (const slug of options) {
      const opt = document.createElement("option");
      opt.value = slug;
      opt.textContent = slug.split("/").pop() || slug;
      opt.title = slug;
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

  function resolveApproval(approved, allowSession = false) {
    if (!pendingApprovalId) return;
    ws?.send(
      JSON.stringify({
        type: "approval_response",
        request_id: pendingApprovalId,
        approved,
        allow_session: Boolean(approved && allowSession),
      })
    );
    pendingApprovalId = null;
    approvalModal.classList.add("hidden");
  }

  approveBtn.addEventListener("click", () => resolveApproval(true, false));
  approveSessionBtn?.addEventListener("click", () => resolveApproval(true, true));
  denyBtn.addEventListener("click", () => resolveApproval(false, false));
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && pendingApprovalId) resolveApproval(false);
  });

  function sendPrompt(text) {
    const cleaned = text.trim();
    if (!cleaned || isRunning) return;
    if (!ws || ws.readyState !== WebSocket.OPEN) {
      setStatus("Not connected to Nemo server. Reconnecting...");
      connectWs();
      return;
    }
    if (cleaned.startsWith("/remember ")) {
      const note = cleaned.slice("/remember ".length).trim();
      if (note) {
        ws.send(JSON.stringify({ type: "remember", text: note }));
        chatInput.value = "";
        setTimeout(refreshMemory, 250);
      }
      return;
    }
    chatInput.value = "";
    appendUserMessage(cleaned);
    activeTurn = createAssistantTurn();
    setRunning(true);
    let promptPayload = cleaned;
    if (activeTabContext && activeTabContext.url && !cleaned.includes(activeTabContext.url)) {
      const titlePart = activeTabContext.title ? `${activeTabContext.title} — ` : "";
      promptPayload = `[Active Chrome tab: ${titlePart}${activeTabContext.url}]\n\n${cleaned}`;
    }
    ws.send(
      JSON.stringify({
        type: "chat",
        text: promptPayload,
        mode: modeSelect.value,
        model: modelSelect.value,
        thinking: thinkingSelect.value,
      })
    );
  }

  document.querySelectorAll(".quick-card").forEach((card) => {
    card.addEventListener("click", () => {
      const prompt = card.dataset.prompt || "";
      if (prompt) {
        chatInput.value = prompt;
        chatInput.focus();
      }
    });
  });

  function clearWsTimers() {
    if (reconnectTimer) {
      clearTimeout(reconnectTimer);
      reconnectTimer = null;
    }
    if (pingTimer) {
      clearInterval(pingTimer);
      pingTimer = null;
    }
  }

  function scheduleReconnect() {
    if (reconnectTimer) return;
    const delayMs = Math.min(10000, 1000 * Math.pow(2, Math.min(reconnectAttempt, 4)));
    reconnectAttempt += 1;
    setStatus(`Connection paused — reconnecting in ${Math.round(delayMs / 1000)}s...`);
    reconnectTimer = setTimeout(() => {
      reconnectTimer = null;
      connectWs();
    }, delayMs);
  }

  function connectWs() {
    clearWsTimers();
    if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) {
      return;
    }

    const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
    const urlParams = new URLSearchParams(window.location.search);
    const token = urlParams.get("token");
    const qsParams = new URLSearchParams();
    if (token) qsParams.set("token", token);
    if (currentSessionId && chatLog.children.length > 0) {
      qsParams.set("session_id", currentSessionId);
    }
    const qsStr = qsParams.toString();
    const wsUrl = qsStr ? `${proto}//${window.location.host}/ws?${qsStr}` : `${proto}//${window.location.host}/ws`;

    const socket = new WebSocket(wsUrl);
    ws = socket;

    socket.onopen = () => {
      if (socket !== ws) return;
      reconnectAttempt = 0;
      setStatus("");
      pingTimer = setInterval(() => {
        if (socket === ws && socket.readyState === WebSocket.OPEN) {
          socket.send(JSON.stringify({ type: "ping" }));
        }
      }, 25000);
    };

    socket.onclose = () => {
      if (socket !== ws) return;
      clearWsTimers();
      setRunning(false);
      scheduleReconnect();
    };

    socket.onerror = () => {
      if (socket !== ws) return;
      try {
        socket.close();
      } catch {}
    };

    socket.onmessage = (event) => {
      if (socket !== ws) return;
      const ev = JSON.parse(event.data);
      updateRpm(ev.rpm_used, ev.rpm_limit);
      if (ev.type === "pong") return;

      if (ev.type === "ready") {
        const hadChat = chatLog.children.length > 0 && currentSessionId === ev.session_id;
        currentSessionId = ev.session_id;
        if (!hadChat) {
          populateModels(ev.model, ev.alt_model);
          syncModeLabels(ev.mode || "readonly");
          syncThinkingLabels(ev.thinking || "balanced");
          stepPill.textContent = `Step 0/${ev.max_steps || 80}`;
        } else {
          // Keep user's selected mode/model/thinking synced after seamless reconnect
          socket.send(JSON.stringify({ type: "set_mode", mode: modeSelect.value }));
          if (modelSelect.value) socket.send(JSON.stringify({ type: "set_model", model: modelSelect.value }));
          if (thinkingSelect.value) socket.send(JSON.stringify({ type: "set_thinking", level: thinkingSelect.value }));
        }
        refreshHealth();
        refreshSessions();
        refreshMemory();
        syncHeroVisibility();
      } else if (ev.type === "session_loaded") {
        currentSessionId = ev.session_id;
        syncModeLabels(ev.mode || "readonly");
        if (ev.model) modelSelect.value = ev.model;
        renderSavedMessages(ev.messages);
        refreshSessions();
      } else if (ev.type === "state") {
        if (ev.mode) syncModeLabels(ev.mode);
        if (ev.model) modelSelect.value = ev.model;
        if (ev.thinking) syncThinkingLabels(ev.thinking);
      } else if (ev.type === "step") {
        stepPill.textContent = `Step ${ev.step}/${ev.max_steps}`;
        setStatus("");
        if (activeTurn) {
          activeTurn.traceLabel.textContent = `Step ${ev.step}/${ev.max_steps} • Thinking...`;
        }
      } else if (ev.type === "reasoning") {
        if (!activeTurn) activeTurn = createAssistantTurn();
        activeTurn.rawReasoning += ev.delta || "";
        activeTurn.dirtyReasoning = true;
        scheduleTurnRender();
      } else if (ev.type === "content") {
        if (!activeTurn) activeTurn = createAssistantTurn();
        activeTurn.rawContent += ev.delta || "";
        activeTurn.dirtyContent = true;
        scheduleTurnRender();
      } else if (ev.type === "tool_start") {
        if (!activeTurn) activeTurn = createAssistantTurn();
        flushTurnRender(true);
        activeTurn.traceLabel.textContent = `Running ${ev.tool}... (${activeTurn.toolCards.length + 1})`;
        const row = document.createElement("div");
        row.className = "tool-row";
        const head = document.createElement("div");
        head.className = "tool-row-head";
        const nameEl = document.createElement("span");
        nameEl.className = "tool-name";
        nameEl.textContent = ev.tool;
        const badgeEl = document.createElement("span");
        badgeEl.className = "tool-badge";
        badgeEl.textContent = "running...";
        head.append(nameEl, badgeEl);
        const argsEl = document.createElement("div");
        argsEl.className = "tool-args";
        argsEl.textContent = JSON.stringify(ev.args || {});
        const resEl = document.createElement("div");
        resEl.className = "tool-result";
        row.append(head, argsEl, resEl);
        activeTurn.toolRows.appendChild(row);
        activeTurn.toolCards.push({ name: ev.tool, row, badgeEl, resEl });
        scrollToBottomIfNear();
      } else if (ev.type === "tool_end") {
        if (activeTurn && activeTurn.toolCards.length) {
          const last = activeTurn.toolCards[activeTurn.toolCards.length - 1];
          const text = ev.result || "";
          const isErr = /^(Error|Blocked|User denied)/.test(text);
          last.badgeEl.textContent = isErr
            ? "blocked"
            : `done (${ev.length || text.length} chars)`;
          last.resEl.textContent = text;
          if (isErr) last.row.classList.add("error");
        }
      } else if (ev.type === "approval_request") {
        showApproval(ev);
      } else if (ev.type === "rate_limit") {
        setStatus(`Rate limited (HTTP 429, attempt ${ev.attempt}): retrying in ${ev.seconds_left}s...`);
      } else if (ev.type === "status") {
        setStatus(ev.message || "");
      } else if (ev.type === "turn_end") {
        flushTurnRender(true);
        setRunning(false);
        if (activeTurn) {
          activeTurn.traceDot.classList.remove("running");
          const secs = ((performance.now() - activeTurn.startedAt) / 1000).toFixed(1);
          const count = activeTurn.toolCards.length;
          if (count === 0 && !activeTurn.rawReasoning) {
            activeTurn.traceBox.classList.add("hidden");
          } else {
            activeTurn.traceLabel.textContent =
              count > 0
                ? `Worked ${secs}s • ${count} tool call(s)`
                : `Thought for ${secs}s`;
          }
          activeTurn.traceBox.open = false;
        }
        activeTurn = null;
        if (ev.stopped_reason && ev.stopped_reason !== "completed") {
          setStatus(`Turn stopped: ${ev.stopped_reason}`);
        } else {
          setStatus("");
        }
        refreshSessions();
      } else if (ev.type === "error") {
        flushTurnRender(true);
        setRunning(false);
        const errMsg = ev.message || "Unknown error";
        if (activeTurn) {
          activeTurn.traceDot.classList.remove("running");
          activeTurn.traceDot.classList.add("error");
          activeTurn.traceLabel.textContent = "Failed";
          const errRow = document.createElement("div");
          errRow.className = "tool-row error";
          const errText = document.createElement("div");
          errText.className = "tool-result";
          errText.textContent = errMsg;
          errRow.appendChild(errText);
          activeTurn.toolRows.appendChild(errRow);
          activeTurn.traceBox.open = true;
          if (!activeTurn.rawContent) {
            const p = document.createElement("p");
            p.textContent = `Error: ${errMsg}`;
            activeTurn.content.appendChild(p);
          }
        }
        activeTurn = null;
        setStatus(`Error: ${errMsg}`);
      }
    };
  }

  chatForm.addEventListener("submit", (e) => {
    e.preventDefault();
    sendPrompt(chatInput.value);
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
    syncHeroVisibility();
    ws?.send(JSON.stringify({ type: "select_session", session_id: null }));
  });

  modeSelect.addEventListener("change", () => {
    syncModeLabels(modeSelect.value);
    ws?.send(JSON.stringify({ type: "set_mode", mode: modeSelect.value }));
  });

  toolsModeBtn.addEventListener("click", () => {
    const next = modeSelect.value === "readonly" ? "edit" : "readonly";
    syncModeLabels(next);
    ws?.send(JSON.stringify({ type: "set_mode", mode: next }));
  });

  thinkingSelect.addEventListener("change", () => {
    syncThinkingLabels(thinkingSelect.value);
    ws?.send(JSON.stringify({ type: "set_thinking", level: thinkingSelect.value }));
  });

  composerThinkingBtn.addEventListener("click", () => {
    const idx = THINKING_ORDER.indexOf(thinkingSelect.value);
    const next = THINKING_ORDER[(idx + 1) % THINKING_ORDER.length];
    syncThinkingLabels(next);
    ws?.send(JSON.stringify({ type: "set_thinking", level: next }));
  });

  quickRememberBtn.addEventListener("click", () => {
    switchDrawerTab("memory");
    memoryInput.focus();
  });

  modelSelect.addEventListener("change", () => {
    ws?.send(JSON.stringify({ type: "set_model", model: modelSelect.value }));
  });

  memoryForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const note = memoryInput.value.trim();
    if (!note) return;
    const res = await apiFetch("/api/memory", {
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

  function reconnectIfNeeded() {
    if (!ws || ws.readyState === WebSocket.CLOSED || ws.readyState === WebSocket.CLOSING) {
      clearWsTimers();
      reconnectAttempt = 0;
      connectWs();
    }
  }

  window.addEventListener("focus", reconnectIfNeeded);
  window.addEventListener("online", reconnectIfNeeded);
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") reconnectIfNeeded();
  });

  connectWs();
})();
