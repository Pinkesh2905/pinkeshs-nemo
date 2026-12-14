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
  const modelDropdown = qs("model-dropdown");
  const modelTrigger = qs("model-trigger");
  const modelTriggerLabel = qs("model-trigger-label");
  const modelMenu = qs("model-menu");
  const thinkingSelect = qs("thinking-select");
  const thinkingDropdown = qs("thinking-dropdown");
  const thinkingMenu = qs("thinking-menu");
  const modeSelect = qs("mode-select");
  const modeDropdown = qs("mode-dropdown");
  const modeMenu = qs("mode-menu");
  const composerModeLabel = qs("composer-mode-label");
  const composerThinkingLabel = qs("composer-thinking-label");
  const toolsModeBtn = qs("tools-mode-btn");
  const composerThinkingBtn = qs("composer-thinking-btn");
  const quickRememberBtn = qs("quick-remember-btn");
  const jumpBottomBtn = qs("jump-bottom-btn");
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
  const xmasToggleBtn = qs("xmas-toggle-btn");
  const xmasSnowCanvas = qs("xmas-snow-canvas");

  const THINKING_LABELS = {
    fast: "Fast",
    balanced: "Balanced",
    deep: "Deep",
    off: "Off",
  };

  const MODE_ITEMS = [
    {
      value: "readonly",
      title: "Read-only",
      badge: "Safe",
      desc: "Browse, inspect logs, run SQL & export reports",
    },
    {
      value: "edit",
      title: "Edit Mode",
      badge: "Write",
      desc: "Allow file edits, shell commands & app building",
    },
  ];

  const THINKING_ITEMS = [
    { value: "fast", title: "Fast", badge: "512", desc: "Quick everyday answers & low latency" },
    { value: "balanced", title: "Balanced", badge: "1024", desc: "Best mix of reasoning speed and depth" },
    { value: "deep", title: "Deep", badge: "4096", desc: "Complex audits, multi-table SQL & debugging" },
    { value: "off", title: "Off", badge: "Direct", desc: "Skip reasoning block for instant replies" },
  ];

  function describeModel(slug) {
    const shortName = (slug || "").split("/").pop() || slug;
    if (/lightning/i.test(slug)) {
      return {
        value: slug,
        short: "Lightning 30B",
        title: "Nemotron 3.5 Lightning (30B)",
        badge: "Fast",
        desc: "Speedy everyday coding, SQL & tool calls",
      };
    }
    if (/super/i.test(slug)) {
      return {
        value: slug,
        short: "Super VL 120B",
        title: "Nemotron 3.5 Super VL (120B)",
        badge: "Pro",
        desc: "Deeper reasoning, vision & complex audits",
      };
    }
    return { value: slug, short: shortName, title: shortName, badge: "", desc: slug };
  }

  const openMenus = new Set();

  function closeAllMenus(except = null) {
    for (const ctrl of openMenus) {
      if (ctrl !== except) ctrl.close();
    }
  }

  document.addEventListener("click", (e) => {
    for (const ctrl of openMenus) {
      if (ctrl.isOpen() && !ctrl.wrapperEl.contains(e.target)) {
        ctrl.close();
      }
    }
  });

  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") closeAllMenus();
  });

  function createCheckSvg() {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("width", "14");
    svg.setAttribute("height", "14");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("fill", "none");
    svg.setAttribute("stroke", "currentColor");
    svg.setAttribute("stroke-width", "2.5");
    svg.setAttribute("stroke-linecap", "round");
    svg.setAttribute("stroke-linejoin", "round");
    const poly = document.createElementNS("http://www.w3.org/2000/svg", "polyline");
    poly.setAttribute("points", "20 6 9 17 4 12");
    svg.appendChild(poly);
    return svg;
  }

  function createCustomMenu({ wrapperEl, triggerEl, menuEl, items = [], value = "", header = "", onSelect }) {
    let currentItems = items.slice();
    let currentValue = value;
    let isOpenState = false;

    function render() {
      menuEl.innerHTML = "";
      if (header) {
        const hdr = document.createElement("div");
        hdr.className = "nemo-menu-header";
        hdr.textContent = header;
        menuEl.appendChild(hdr);
      }
      for (const item of currentItems) {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "nemo-menu-item" + (item.value === currentValue ? " active" : "");
        btn.setAttribute("role", "option");
        btn.setAttribute("aria-selected", item.value === currentValue ? "true" : "false");
        btn.dataset.value = item.value;

        const main = document.createElement("div");
        main.className = "nemo-menu-main";

        const titleRow = document.createElement("div");
        titleRow.className = "nemo-menu-title-row";
        const titleEl = document.createElement("span");
        titleEl.className = "nemo-menu-title";
        titleEl.textContent = item.title;
        titleRow.appendChild(titleEl);
        if (item.badge) {
          const badgeEl = document.createElement("span");
          badgeEl.className = "nemo-menu-badge";
          badgeEl.textContent = item.badge;
          titleRow.appendChild(badgeEl);
        }
        main.appendChild(titleRow);
        if (item.desc) {
          const descEl = document.createElement("div");
          descEl.className = "nemo-menu-desc";
          descEl.textContent = item.desc;
          main.appendChild(descEl);
        }

        const check = document.createElement("span");
        check.className = "nemo-menu-check";
        check.appendChild(createCheckSvg());

        btn.append(main, check);
        btn.addEventListener("click", (e) => {
          e.stopPropagation();
          const prev = currentValue;
          currentValue = item.value;
          render();
          ctrl.close();
          if (onSelect && (prev !== item.value || item.alwaysNotify)) {
            onSelect(item.value, item);
          }
          triggerEl.focus();
        });
        menuEl.appendChild(btn);
      }
    }

    function clampHorizontal() {
      menuEl.style.transform = "";
      const rect = menuEl.getBoundingClientRect();
      const pad = 10;
      let shiftX = 0;
      if (rect.right > window.innerWidth - pad) {
        shiftX = (window.innerWidth - pad) - rect.right;
      } else if (rect.left < pad) {
        shiftX = pad - rect.left;
      }
      if (shiftX !== 0) menuEl.style.transform = `translateX(${Math.round(shiftX)}px)`;
    }

    const ctrl = {
      wrapperEl,
      isOpen: () => isOpenState,
      open() {
        closeAllMenus(ctrl);
        render();
        isOpenState = true;
        wrapperEl.classList.add("is-open");
        menuEl.classList.remove("hidden");
        triggerEl.setAttribute("aria-expanded", "true");
        requestAnimationFrame(clampHorizontal);
      },
      close() {
        if (!isOpenState) return;
        isOpenState = false;
        wrapperEl.classList.remove("is-open");
        menuEl.classList.add("hidden");
        menuEl.style.transform = "";
        triggerEl.setAttribute("aria-expanded", "false");
      },
      toggle() {
        if (isOpenState) ctrl.close();
        else ctrl.open();
      },
      setItems(nextItems) {
        currentItems = nextItems.slice();
        render();
      },
      setValue(nextVal) {
        currentValue = nextVal;
        render();
      },
    };

    triggerEl.addEventListener("click", (e) => {
      e.stopPropagation();
      ctrl.toggle();
    });

    menuEl.addEventListener("keydown", (e) => {
      const opts = Array.from(menuEl.querySelectorAll(".nemo-menu-item"));
      if (!opts.length) return;
      const curIdx = opts.indexOf(document.activeElement);
      if (e.key === "ArrowDown") {
        e.preventDefault();
        opts[(curIdx + 1) % opts.length].focus();
      } else if (e.key === "ArrowUp") {
        e.preventDefault();
        opts[(curIdx - 1 + opts.length) % opts.length].focus();
      }
    });

    openMenus.add(ctrl);
    render();
    return ctrl;
  }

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

  const DRAFT_KEY = "nemo_composer_draft";
  const HISTORY_KEY = "nemo_prompt_history";
  let promptHistory = [];
  try {
    const savedHist = JSON.parse(localStorage.getItem(HISTORY_KEY) || "[]");
    if (Array.isArray(savedHist)) promptHistory = savedHist.slice(0, 30);
  } catch {}
  let historyIndex = -1;
  let historyStash = "";

  const isCompactViewport = () => window.innerWidth <= 820;

  if (isEmbedMode || isCompactViewport()) {
    if (isEmbedMode) document.body.classList.add("embed-mode");
    sideDrawer.classList.add("collapsed");
  }

  function autoResizeInput() {
    chatInput.style.height = "auto";
    const nextH = Math.min(160, Math.max(44, chatInput.scrollHeight));
    chatInput.style.height = `${nextH}px`;
  }

  function saveDraft(val) {
    try {
      if (val) localStorage.setItem(DRAFT_KEY, val);
      else localStorage.removeItem(DRAFT_KEY);
    } catch {}
  }

  function recordPromptHistory(text) {
    promptHistory = [text, ...promptHistory.filter((p) => p !== text)].slice(0, 30);
    historyIndex = -1;
    historyStash = "";
    try {
      localStorage.setItem(HISTORY_KEY, JSON.stringify(promptHistory));
    } catch {}
  }

  try {
    const restored = localStorage.getItem(DRAFT_KEY);
    if (restored) {
      chatInput.value = restored;
      autoResizeInput();
    }
  } catch {}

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

  function updateJumpBottomBtn() {
    if (!jumpBottomBtn) return;
    const distance =
      stageScroll.scrollHeight - stageScroll.scrollTop - stageScroll.clientHeight;
    const hasChat = chatLog.children.length > 0;
    jumpBottomBtn.classList.toggle("hidden", !hasChat || distance <= 160);
  }

  function syncHeroVisibility() {
    const isEmpty = chatLog.children.length === 0;
    heroWelcome.classList.toggle("hidden", !isEmpty);
    if (isEmpty) stageScroll.scrollTop = 0;
    updateJumpBottomBtn();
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
  stageScroll.addEventListener("click", () => {
    if ((isEmbedMode || isCompactViewport()) && !sideDrawer.classList.contains("collapsed")) {
      sideDrawer.classList.add("collapsed");
    }
  });
  stageScroll.addEventListener("scroll", updateJumpBottomBtn, { passive: true });
  jumpBottomBtn?.addEventListener("click", () => {
    stageScroll.scrollTo({ top: stageScroll.scrollHeight, behavior: "smooth" });
  });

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

  let modelMenuCtrl = null;
  let modeMenuCtrl = null;
  let thinkingMenuCtrl = null;

  function syncModelLabels(slug) {
    if (!slug) return;
    modelSelect.value = slug;
    const info = describeModel(slug);
    if (modelTriggerLabel) {
      modelTriggerLabel.textContent = info.short;
      modelTriggerLabel.title = slug;
    }
    modelMenuCtrl?.setValue(slug);
  }

  function syncModeLabels(mode) {
    modeSelect.value = mode;
    composerModeLabel.textContent = `Mode: ${mode}`;
    toolsModeBtn.classList.toggle("mode-edit", mode === "edit");
    modeMenuCtrl?.setValue(mode);
  }

  function syncThinkingLabels(level) {
    if (!THINKING_LABELS[level]) return;
    thinkingSelect.value = level;
    composerThinkingLabel.textContent = `Thinking: ${THINKING_LABELS[level]}`;
    thinkingMenuCtrl?.setValue(level);
  }

  function setRunning(running) {
    isRunning = running;
    sendBtn.disabled = running;
    stopBtn.disabled = !running;
    stopBtn.classList.toggle("hidden", !running);
    stepPill.classList.toggle("hidden", !running);
    stepPill.classList.toggle("is-running", running);
  }

  function scrollToBottomIfNear() {
    const distance =
      stageScroll.scrollHeight - stageScroll.scrollTop - stageScroll.clientHeight;
    if (distance < 180) {
      stageScroll.scrollTop = stageScroll.scrollHeight;
    }
    updateJumpBottomBtn();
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

  const CHART_PALETTE = [
    "#1F1F22",
    "#E6A800",
    "#2563EB",
    "#059669",
    "#DC2626",
    "#7C3AED",
    "#D97706",
    "#0891B2",
  ];

  function renderInteractiveChartBlock(container, rawCode) {
    let spec;
    try {
      spec = JSON.parse(rawCode);
    } catch {
      const pending = document.createElement("div");
      pending.className = "chart-pending";
      pending.textContent = "Preparing interactive chart...";
      container.appendChild(pending);
      return;
    }
    if (!spec || !Array.isArray(spec.labels) || !Array.isArray(spec.datasets)) {
      const fallback = document.createElement("pre");
      fallback.textContent = rawCode;
      container.appendChild(fallback);
      return;
    }

    const card = document.createElement("div");
    card.className = "nemo-chart-card";

    const hdr = document.createElement("div");
    hdr.className = "nemo-chart-head";
    const titleWrap = document.createElement("div");
    const titleEl = document.createElement("div");
    titleEl.className = "nemo-chart-title";
    titleEl.textContent = spec.title || "Chart";
    titleWrap.appendChild(titleEl);
    if (spec.summary) {
      const subEl = document.createElement("div");
      subEl.className = "nemo-chart-sub";
      subEl.textContent = spec.summary;
      titleWrap.appendChild(subEl);
    }

    const controls = document.createElement("div");
    controls.className = "nemo-chart-actions";
    const CHART_TYPES = [
      { value: "bar", title: "Bar", desc: "Compare values side-by-side" },
      { value: "line", title: "Line", desc: "Show trend across categories" },
      { value: "pie", title: "Pie", desc: "Proportional share breakdown" },
      { value: "doughnut", title: "Doughnut", desc: "Ring share comparison" },
    ];
    const initType = String(spec.type || spec.chart_type || "bar").toLowerCase();
    let currentChartType = ["bar", "line", "pie", "doughnut"].includes(initType) ? initType : "bar";

    const typeWrapper = document.createElement("div");
    typeWrapper.className = "nemo-select nemo-select-sm";
    const typeTrigger = document.createElement("button");
    typeTrigger.type = "button";
    typeTrigger.className = "nemo-select-trigger";
    typeTrigger.setAttribute("aria-haspopup", "listbox");
    typeTrigger.setAttribute("aria-expanded", "false");
    const typeLabel = document.createElement("span");
    typeLabel.textContent = CHART_TYPES.find((t) => t.value === currentChartType)?.title || "Bar";
    const caret = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    caret.setAttribute("class", "nemo-caret");
    caret.setAttribute("width", "11");
    caret.setAttribute("height", "11");
    caret.setAttribute("viewBox", "0 0 24 24");
    caret.setAttribute("fill", "none");
    caret.setAttribute("stroke", "currentColor");
    caret.setAttribute("stroke-width", "2.2");
    caret.setAttribute("stroke-linecap", "round");
    caret.setAttribute("stroke-linejoin", "round");
    const poly = document.createElementNS("http://www.w3.org/2000/svg", "polyline");
    poly.setAttribute("points", "6 9 12 15 18 9");
    caret.appendChild(poly);
    typeTrigger.append(typeLabel, caret);

    const typeMenu = document.createElement("div");
    typeMenu.className = "nemo-menu nemo-menu-right hidden";
    typeMenu.setAttribute("role", "listbox");
    typeWrapper.append(typeTrigger, typeMenu);

    const pngBtn = document.createElement("button");
    pngBtn.type = "button";
    pngBtn.className = "copy-btn";
    pngBtn.textContent = "PNG";

    const csvBtn = document.createElement("button");
    csvBtn.type = "button";
    csvBtn.className = "copy-btn";
    csvBtn.textContent = "CSV";

    controls.append(typeWrapper, pngBtn, csvBtn);
    hdr.append(titleWrap, controls);

    const canvasWrap = document.createElement("div");
    canvasWrap.className = "nemo-chart-canvas-wrap";
    const cv = document.createElement("canvas");
    const tip = document.createElement("div");
    tip.className = "nemo-chart-tip hidden";
    canvasWrap.append(cv, tip);

    const legend = document.createElement("div");
    legend.className = "nemo-chart-legend";

    card.append(hdr, canvasWrap, legend);
    container.appendChild(card);

    let hitTargets = [];
    const hiddenSeries = new Set();

    function niceChartMax(rawMax) {
      const m = Math.max(1, rawMax);
      const stepRaw = m / 4;
      const mag = Math.pow(10, Math.floor(Math.log10(stepRaw)));
      const norm = stepRaw / mag;
      const niceNorm = norm <= 1 ? 1 : norm <= 1.25 ? 1.25 : norm <= 2 ? 2 : norm <= 2.5 ? 2.5 : norm <= 5 ? 5 : 10;
      return niceNorm * mag * 4;
    }

    function formatAxisTick(v, compact) {
      if (v === 0) return "0";
      if (compact && Math.abs(v) >= 1_000_000) return `${(v / 1_000_000).toFixed(v % 1_000_000 === 0 ? 0 : 1)}M`;
      if (compact && Math.abs(v) >= 1000) return `${(v / 1000).toFixed(v % 1000 === 0 ? 0 : 1)}k`;
      return Math.round(v).toLocaleString();
    }

    function draw() {
      const ctype = currentChartType;
      const dpr = window.devicePixelRatio || 1;
      const W = Math.max(180, canvasWrap.clientWidth || 320);
      const compact = W < 400;
      const labels = spec.labels;
      const dsList = spec.datasets.map((d, idx) => ({ ...d, _idx: idx }));
      const preliminarySlot = (W - (compact ? 56 : 74)) / Math.max(1, labels.length);
      const angleLabels = ctype !== "pie" && ctype !== "doughnut" && (preliminarySlot < 64 || labels.length > 6);
      const H = angleLabels ? 286 : 260;
      cv.width = W * dpr;
      cv.height = H * dpr;
      cv.style.width = `${W}px`;
      cv.style.height = `${H}px`;
      const ctx = cv.getContext("2d");
      ctx.scale(dpr, dpr);
      ctx.clearRect(0, 0, W, H);
      hitTargets = [];

      if (ctype === "pie" || ctype === "doughnut") {
        const ds = dsList.find((d) => !hiddenSeries.has(d._idx)) || dsList[0];
        if (!ds) return;
        const vals = labels.map((_, i) => Math.max(0, Number(ds.data[i] || 0)));
        const total = vals.reduce((a, b) => a + b, 0) || 1;
        const cx = W / 2, cy = H / 2, r = Math.min(W, H) * 0.38;
        let ang = -Math.PI / 2;
        vals.forEach((v, i) => {
          const slice = (v / total) * Math.PI * 2;
          ctx.beginPath();
          ctx.moveTo(cx, cy);
          ctx.arc(cx, cy, r, ang, ang + slice);
          ctx.closePath();
          ctx.fillStyle = CHART_PALETTE[i % CHART_PALETTE.length];
          ctx.fill();
          ctx.strokeStyle = "#FFFFFF";
          ctx.lineWidth = 2;
          ctx.stroke();
          hitTargets.push({
            kind: "arc",
            cx,
            cy,
            r,
            r0: ctype === "doughnut" ? r * 0.52 : 0,
            a0: ang,
            a1: ang + slice,
            label: `${labels[i]}: ${v.toLocaleString()} (${((v / total) * 100).toFixed(1)}%)`,
          });
          ang += slice;
        });
        if (ctype === "doughnut") {
          ctx.beginPath();
          ctx.arc(cx, cy, r * 0.52, 0, Math.PI * 2);
          ctx.fillStyle = "#FFFFFF";
          ctx.fill();
        }
      } else {
        const pad = { l: compact ? 42 : 58, r: 14, t: 16, b: angleLabels ? 68 : 42 };
        const pw = Math.max(80, W - pad.l - pad.r);
        const ph = Math.max(80, H - pad.t - pad.b);
        const activeDs = dsList.filter((d) => !hiddenSeries.has(d._idx));
        const allVals = activeDs.flatMap((d) => (d.data || []).map((x) => Number(x || 0)));
        const maxV = niceChartMax(Math.max(1, ...allVals));

        ctx.strokeStyle = "#E7E3DA";
        ctx.fillStyle = "#6B6A66";
        ctx.font = "11px Segoe UI, sans-serif";
        ctx.textAlign = "right";
        for (let s = 0; s <= 4; s++) {
          const y = pad.t + ph - (ph * s) / 4;
          ctx.beginPath();
          ctx.moveTo(pad.l, y);
          ctx.lineTo(W - pad.r, y);
          ctx.stroke();
          ctx.fillText(formatAxisTick((maxV * s) / 4, compact), pad.l - 6, y + 4);
        }

        const slotW = pw / Math.max(1, labels.length);
        if (ctype === "line") {
          for (const ds of activeDs) {
            const col = CHART_PALETTE[ds._idx % CHART_PALETTE.length];
            ctx.strokeStyle = col;
            ctx.lineWidth = 2.5;
            ctx.beginPath();
            labels.forEach((lbl, i) => {
              const v = Number((ds.data || [])[i] || 0);
              const x = pad.l + slotW * (i + 0.5);
              const y = pad.t + ph - (v / maxV) * ph;
              if (i === 0) ctx.moveTo(x, y);
              else ctx.lineTo(x, y);
              hitTargets.push({ kind: "pt", x, y, r: 8, label: `${ds.label || "Value"} — ${lbl}: ${v.toLocaleString()}` });
            });
            ctx.stroke();
            labels.forEach((_lbl, i) => {
              const v = Number((ds.data || [])[i] || 0);
              const x = pad.l + slotW * (i + 0.5);
              const y = pad.t + ph - (v / maxV) * ph;
              ctx.beginPath();
              ctx.arc(x, y, 4, 0, Math.PI * 2);
              ctx.fillStyle = col;
              ctx.fill();
            });
          }
        } else {
          const gw = slotW * 0.72;
          const bw = gw / Math.max(1, activeDs.length);
          labels.forEach((lbl, i) => {
            const gx = pad.l + slotW * i + (slotW - gw) / 2;
            activeDs.forEach((ds, j) => {
              const v = Number((ds.data || [])[i] || 0);
              const bh = (v / maxV) * ph;
              const x = gx + j * bw + 1;
              const y = pad.t + ph - bh;
              const w = Math.max(3, bw - 2);
              ctx.fillStyle = CHART_PALETTE[ds._idx % CHART_PALETTE.length];
              ctx.fillRect(x, y, w, bh);
              hitTargets.push({ kind: "rect", x, y, w, h: bh, label: `${ds.label || "Value"} — ${lbl}: ${v.toLocaleString()}` });
            });
          });
        }

        ctx.fillStyle = "#1F1F22";
        ctx.font = compact ? "10px Segoe UI, sans-serif" : "11px Segoe UI, sans-serif";
        const maxTicks = compact ? 7 : 12;
        const stride = Math.max(1, Math.ceil(labels.length / maxTicks));
        labels.forEach((lbl, i) => {
          if (i % stride !== 0) return;
          const x = pad.l + slotW * (i + 0.5);
          const text = String(lbl).length > 13 ? `${String(lbl).slice(0, 12)}…` : String(lbl);
          if (angleLabels) {
            ctx.save();
            ctx.translate(x, pad.t + ph + 10);
            ctx.rotate(-0.55);
            ctx.textAlign = "right";
            ctx.fillText(text, 0, 4);
            ctx.restore();
          } else {
            ctx.textAlign = "center";
            ctx.fillText(text, x, pad.t + ph + 16);
          }
        });
      }

      legend.innerHTML = "";
      const items = (ctype === "pie" || ctype === "doughnut")
        ? labels.map((l, i) => ({ label: l, color: CHART_PALETTE[i % CHART_PALETTE.length], toggle: false }))
        : dsList.map((d) => ({ label: d.label || `Series ${d._idx + 1}`, color: CHART_PALETTE[d._idx % CHART_PALETTE.length], idx: d._idx, toggle: true }));
      for (const it of items) {
        const span = document.createElement("span");
        span.className = "nemo-legend-item";
        span.style.opacity = it.toggle && hiddenSeries.has(it.idx) ? "0.4" : "1";
        const sw = document.createElement("span");
        sw.className = "nemo-legend-swatch";
        sw.style.background = it.color;
        const tx = document.createElement("span");
        tx.textContent = it.label;
        span.append(sw, tx);
        if (it.toggle) {
          span.addEventListener("click", () => {
            if (hiddenSeries.has(it.idx)) hiddenSeries.delete(it.idx);
            else hiddenSeries.add(it.idx);
            draw();
          });
        }
        legend.appendChild(span);
      }
    }

    cv.addEventListener("mousemove", (e) => {
      const rect = cv.getBoundingClientRect();
      const mx = e.clientX - rect.left;
      const my = e.clientY - rect.top;
      let hit = null;
      for (const t of hitTargets) {
        if (t.kind === "rect" && mx >= t.x && mx <= t.x + t.w && my >= t.y && my <= t.y + t.h) {
          hit = t;
          break;
        }
        if (t.kind === "pt" && Math.hypot(mx - t.x, my - t.y) <= t.r) {
          hit = t;
          break;
        }
        if (t.kind === "arc") {
          const dist = Math.hypot(mx - t.cx, my - t.cy);
          if (dist >= t.r0 && dist <= t.r) {
            let a = Math.atan2(my - t.cy, mx - t.cx);
            if (a < -Math.PI / 2) a += Math.PI * 2;
            if (a >= t.a0 && a <= t.a1) {
              hit = t;
              break;
            }
          }
        }
      }
      if (hit) {
        tip.textContent = hit.label;
        tip.classList.remove("hidden");
        const maxLeft = Math.max(4, (canvasWrap.clientWidth || 300) - tip.offsetWidth - 6);
        tip.style.left = `${Math.max(4, Math.min(mx + 10, maxLeft))}px`;
        tip.style.top = `${Math.max(4, my - 26)}px`;
      } else {
        tip.classList.add("hidden");
      }
    });
    cv.addEventListener("mouseleave", () => tip.classList.add("hidden"));
    createCustomMenu({
      wrapperEl: typeWrapper,
      triggerEl: typeTrigger,
      menuEl: typeMenu,
      items: CHART_TYPES,
      value: currentChartType,
      header: "Chart Type",
      onSelect(val, item) {
        currentChartType = val;
        typeLabel.textContent = item.title;
        draw();
      },
    });

    pngBtn.addEventListener("click", () => {
      const a = document.createElement("a");
      a.download = `${(spec.title || "nemo-chart").replace(/[^a-z0-9_-]+/gi, "_")}.png`;
      a.href = cv.toDataURL("image/png");
      a.click();
    });
    csvBtn.addEventListener("click", () => {
      const rows = [["Label", ...spec.datasets.map((d, i) => d.label || `Series ${i + 1}`)]];
      spec.labels.forEach((l, i) => rows.push([l, ...spec.datasets.map((d) => (d.data || [])[i] ?? "")]));
      const txt = rows.map((r) => r.map((c) => `"${String(c ?? "").replace(/"/g, '""')}"`).join(",")).join("\r\n");
      const a = document.createElement("a");
      a.href = URL.createObjectURL(new Blob([txt], { type: "text/csv;charset=utf-8" }));
      a.download = `${(spec.title || "nemo-chart").replace(/[^a-z0-9_-]+/gi, "_")}.csv`;
      a.click();
    });

    requestAnimationFrame(draw);
    if (typeof ResizeObserver !== "undefined") {
      const ro = new ResizeObserver(() => draw());
      ro.observe(canvasWrap);
    }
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
        if (lang.toLowerCase() === "nemo-chart") {
          renderInteractiveChartBlock(container, rawCode);
          continue;
        }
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
    avatarImg.src = document.body.classList.contains("theme-christmas")
      ? "/static/nemo-icon-xmas.svg"
      : "/static/nemo-icon.svg";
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
    const reportActions = document.createElement("div");
    reportActions.className = "report-file-actions";

    const turn = {
      row,
      traceBox,
      traceDot,
      traceLabel,
      reasoningDetails,
      reasoningText,
      toolRows,
      content,
      reportActions,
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

    body.append(head, traceBox, content, reportActions);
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
      li.title = `${s.title || s.id} (${s.mode})`;
      li.addEventListener("click", (e) => {
        if (e.target.closest(".session-del")) return;
        ws?.send(JSON.stringify({ type: "select_session", session_id: s.id }));
        if (isEmbedMode || isCompactViewport()) sideDrawer.classList.add("collapsed");
      });
      const title = document.createElement("span");
      title.className = "session-title";
      title.textContent = s.title || s.id;
      const del = document.createElement("button");
      del.className = "session-del";
      del.textContent = "×";
      del.title = "Delete session";
      del.setAttribute("aria-label", "Delete session");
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
    const menuItems = [];
    for (const slug of options) {
      const info = describeModel(slug);
      const opt = document.createElement("option");
      opt.value = slug;
      opt.textContent = info.short;
      opt.title = slug;
      modelSelect.appendChild(opt);
      menuItems.push({
        value: slug,
        title: info.title,
        badge: info.badge,
        desc: info.desc,
      });
    }
    modelMenuCtrl?.setItems(menuItems);
    if (defaultModel) syncModelLabels(defaultModel);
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
        saveDraft("");
        autoResizeInput();
        setTimeout(refreshMemory, 250);
      }
      return;
    }
    recordPromptHistory(cleaned);
    chatInput.value = "";
    saveDraft("");
    autoResizeInput();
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
        saveDraft(prompt);
        autoResizeInput();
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
        if (ev.model) syncModelLabels(ev.model);
        renderSavedMessages(ev.messages);
        refreshSessions();
        updateJumpBottomBtn();
        chatInput.focus();
      } else if (ev.type === "state") {
        if (ev.mode) syncModeLabels(ev.mode);
        if (ev.model) syncModelLabels(ev.model);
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
          if (isErr) {
            last.row.classList.add("error");
          } else if (last.name === "generate_chart" || last.name === "generate_report") {
            const m = text.match(/^Generated .*? at (.+?) \(\d+/);
            if (m && m[1]) {
              const filePath = m[1].trim();
              const buildActions = () => {
                const actions = document.createElement("div");
                actions.className = "report-file-actions";
                const base = `/api/files/download?path=${encodeURIComponent(filePath)}${pageToken ? `&token=${encodeURIComponent(pageToken)}` : ""}`;
                if (/\.(html|pdf)$/i.test(filePath)) {
                  const openLink = document.createElement("a");
                  openLink.className = "report-action-pill primary";
                  openLink.href = `${base}&inline=1`;
                  openLink.target = "_blank";
                  openLink.rel = "noopener";
                  openLink.textContent = /\.html$/i.test(filePath) ? "Open Interactive Chart" : "Open PDF";
                  actions.appendChild(openLink);
                }
                const dlLink = document.createElement("a");
                dlLink.className = "report-action-pill";
                dlLink.href = base;
                dlLink.textContent = `Download ${filePath.split(/[\\/]/).pop()}`;
                actions.appendChild(dlLink);
                return actions;
              };
              last.row.appendChild(buildActions());
              if (activeTurn.reportActions) {
                activeTurn.reportActions.appendChild(buildActions());
              }
            }
          }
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

  chatInput.addEventListener("input", () => {
    saveDraft(chatInput.value);
    autoResizeInput();
  });

  chatInput.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      chatForm.requestSubmit();
      return;
    }
    if (e.key === "ArrowUp" && chatInput.selectionStart === 0 && chatInput.selectionEnd === 0 && promptHistory.length) {
      e.preventDefault();
      if (historyIndex === -1) historyStash = chatInput.value;
      if (historyIndex < promptHistory.length - 1) {
        historyIndex += 1;
        chatInput.value = promptHistory[historyIndex];
        autoResizeInput();
      }
    } else if (e.key === "ArrowDown" && historyIndex >= 0 && chatInput.selectionStart === chatInput.value.length) {
      e.preventDefault();
      historyIndex -= 1;
      chatInput.value = historyIndex === -1 ? historyStash : promptHistory[historyIndex];
      autoResizeInput();
    }
  });

  stopBtn.addEventListener("click", () => {
    ws?.send(JSON.stringify({ type: "stop" }));
  });

  newChatBtn.addEventListener("click", () => {
    chatLog.innerHTML = "";
    syncHeroVisibility();
    ws?.send(JSON.stringify({ type: "select_session", session_id: null }));
    if (isEmbedMode || isCompactViewport()) sideDrawer.classList.add("collapsed");
    chatInput.focus();
  });

  if (modelDropdown && modelTrigger && modelMenu) {
    modelMenuCtrl = createCustomMenu({
      wrapperEl: modelDropdown,
      triggerEl: modelTrigger,
      menuEl: modelMenu,
      items: [],
      value: modelSelect.value,
      header: "Select Model",
      onSelect(val) {
        syncModelLabels(val);
        ws?.send(JSON.stringify({ type: "set_model", model: val }));
      },
    });
  }

  if (modeDropdown && toolsModeBtn && modeMenu) {
    modeMenuCtrl = createCustomMenu({
      wrapperEl: modeDropdown,
      triggerEl: toolsModeBtn,
      menuEl: modeMenu,
      items: MODE_ITEMS,
      value: modeSelect.value || "readonly",
      header: "Execution Mode",
      onSelect(val) {
        syncModeLabels(val);
        ws?.send(JSON.stringify({ type: "set_mode", mode: val }));
      },
    });
  }

  if (thinkingDropdown && composerThinkingBtn && thinkingMenu) {
    thinkingMenuCtrl = createCustomMenu({
      wrapperEl: thinkingDropdown,
      triggerEl: composerThinkingBtn,
      menuEl: thinkingMenu,
      items: THINKING_ITEMS,
      value: thinkingSelect.value || "balanced",
      header: "Thinking Depth",
      onSelect(val) {
        syncThinkingLabels(val);
        ws?.send(JSON.stringify({ type: "set_thinking", level: val }));
      },
    });
  }

  modeSelect.addEventListener("change", () => {
    syncModeLabels(modeSelect.value);
    ws?.send(JSON.stringify({ type: "set_mode", mode: modeSelect.value }));
  });

  thinkingSelect.addEventListener("change", () => {
    syncThinkingLabels(thinkingSelect.value);
    ws?.send(JSON.stringify({ type: "set_thinking", level: thinkingSelect.value }));
  });

  quickRememberBtn.addEventListener("click", () => {
    switchDrawerTab("memory");
    memoryInput.focus();
  });

  modelSelect.addEventListener("change", () => {
    syncModelLabels(modelSelect.value);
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

  // --- Optional Christmas Theme (Santa Nemo, Frosted Glass & Gentle Snow) ---
  const XMAS_KEY = "nemo_xmas_theme";
  let snowRaf = null;
  let snowFlakes = [];
  let snowBound = false;

  function resizeSnowCanvas() {
    if (!xmasSnowCanvas) return;
    xmasSnowCanvas.width = window.innerWidth;
    xmasSnowCanvas.height = window.innerHeight;
  }

  function initSnowFlakes() {
    const w = window.innerWidth || 1200;
    const h = window.innerHeight || 800;
    const count = w <= 600 ? 22 : 36;
    snowFlakes = Array.from({ length: count }, () => ({
      x: Math.random() * w,
      y: Math.random() * h,
      r: 1.6 + Math.random() * 2.6,
      vy: 0.45 + Math.random() * 0.85,
      vx: -0.25 + Math.random() * 0.5,
      phase: Math.random() * Math.PI * 2,
      alpha: 0.45 + Math.random() * 0.45,
    }));
  }

  function drawSnowStep(animate) {
    if (!xmasSnowCanvas || !document.body.classList.contains("theme-christmas")) return;
    const ctx = xmasSnowCanvas.getContext("2d");
    if (!ctx) return;
    const w = xmasSnowCanvas.width;
    const h = xmasSnowCanvas.height;
    ctx.clearRect(0, 0, w, h);
    for (const f of snowFlakes) {
      if (animate) {
        f.phase += 0.015;
        f.y += f.vy;
        f.x += f.vx + Math.sin(f.phase) * 0.25;
        if (f.y > h + 6) {
          f.y = -6;
          f.x = Math.random() * w;
        }
        if (f.x > w + 6) f.x = -6;
        else if (f.x < -6) f.x = w + 6;
      }
      ctx.beginPath();
      ctx.arc(f.x, f.y, f.r, 0, Math.PI * 2);
      ctx.fillStyle = `rgba(255, 255, 255, ${f.alpha})`;
      ctx.fill();
    }
    if (animate && !document.hidden) {
      snowRaf = requestAnimationFrame(() => drawSnowStep(true));
    } else {
      snowRaf = null;
    }
  }

  function startSnow() {
    if (!xmasSnowCanvas) return;
    xmasSnowCanvas.classList.remove("hidden");
    resizeSnowCanvas();
    if (!snowFlakes.length) initSnowFlakes();
    if (!snowBound) {
      snowBound = true;
      window.addEventListener("resize", resizeSnowCanvas);
    }
    if (snowRaf) cancelAnimationFrame(snowRaf);
    const reduced = window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches;
    drawSnowStep(!reduced);
  }

  function stopSnow() {
    if (snowRaf) {
      cancelAnimationFrame(snowRaf);
      snowRaf = null;
    }
    if (xmasSnowCanvas) {
      const ctx = xmasSnowCanvas.getContext("2d");
      ctx?.clearRect(0, 0, xmasSnowCanvas.width, xmasSnowCanvas.height);
      xmasSnowCanvas.classList.add("hidden");
    }
  }

  function applyChristmasIcons(enabled) {
    const iconSrc = enabled ? "/static/nemo-icon-xmas.svg" : "/static/nemo-icon.svg";
    const heroSrc = enabled ? "/static/nemo-hero-xmas.svg" : "/static/nemo-hero.svg";
    document.querySelectorAll(".rail-logo-img, .assistant-avatar-img").forEach((img) => {
      img.src = iconSrc;
    });
    document.querySelectorAll(".hero-logo-img").forEach((img) => {
      img.src = heroSrc;
    });
  }

  function setChristmasTheme(enabled) {
    document.body.classList.toggle("theme-christmas", Boolean(enabled));
    xmasToggleBtn?.setAttribute("aria-pressed", enabled ? "true" : "false");
    applyChristmasIcons(Boolean(enabled));
    try {
      localStorage.setItem(XMAS_KEY, enabled ? "1" : "0");
    } catch {}
    if (enabled) startSnow();
    else stopSnow();
  }

  xmasToggleBtn?.addEventListener("click", () => {
    setChristmasTheme(!document.body.classList.contains("theme-christmas"));
  });

  try {
    if (localStorage.getItem(XMAS_KEY) === "1") {
      setChristmasTheme(true);
    }
  } catch {}

  window.addEventListener("focus", reconnectIfNeeded);
  window.addEventListener("online", reconnectIfNeeded);
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") {
      reconnectIfNeeded();
      if (document.body.classList.contains("theme-christmas")) startSnow();
    } else if (snowRaf) {
      cancelAnimationFrame(snowRaf);
      snowRaf = null;
    }
  });

  connectWs();
})();
