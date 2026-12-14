"use strict";

const DEFAULT_SERVER_URL = "http://127.0.0.1:8765";

const frame = document.getElementById("nemo-frame");
const setupPanel = document.getElementById("setup-panel");
const settingsBtn = document.getElementById("settings-btn");
const closeSettingsBtn = document.getElementById("close-settings-btn");
const includeTabToggle = document.getElementById("include-tab-toggle");
const tabPill = document.getElementById("tab-pill");

const serverUrlInput = document.getElementById("server-url-input");
const tokenInput = document.getElementById("token-input");
const connectForm = document.getElementById("connect-form");
const connectBtn = document.getElementById("connect-btn");
const statusMsg = document.getElementById("status-msg");

const extIdCode = document.getElementById("ext-id-code");
const allowCmdCode = document.getElementById("allow-cmd-code");
const copyAllowBtn = document.getElementById("copy-allow-btn");
const copyIdBtn = document.getElementById("copy-id-btn");
const copyTokenCmdBtn = document.getElementById("copy-token-cmd-btn");

let state = {
  serverUrl: DEFAULT_SERVER_URL,
  token: "",
  includeTab: true,
  connected: false,
};

function normalizeServerUrl(raw) {
  const trimmed = (raw || "").trim().replace(/\/+$/, "");
  if (!trimmed) return DEFAULT_SERVER_URL;
  const parsed = new URL(trimmed);
  if (parsed.protocol !== "http:" || (parsed.hostname !== "127.0.0.1" && parsed.hostname !== "localhost")) {
    throw new Error("Server URL must be http://127.0.0.1:<port> or http://localhost:<port>.");
  }
  return `${parsed.protocol}//${parsed.host}`;
}

function showStatus(text, kind) {
  if (!text) {
    statusMsg.hidden = true;
    statusMsg.textContent = "";
    statusMsg.className = "status-msg";
    return;
  }
  statusMsg.textContent = text;
  statusMsg.className = `status-msg ${kind || ""}`.trim();
  statusMsg.hidden = false;
}

function showSettings(show) {
  setupPanel.hidden = !show;
  frame.hidden = show || !state.connected;
  settingsBtn.setAttribute("aria-expanded", String(show));
  closeSettingsBtn.hidden = !state.connected;
}

async function copyText(btn, text) {
  try {
    await navigator.clipboard.writeText(text);
    const prev = btn.textContent;
    btn.textContent = "Copied!";
    setTimeout(() => {
      btn.textContent = prev;
    }, 1200);
  } catch {
    showStatus("Clipboard copy blocked by browser.", "error");
  }
}

async function queryActiveTab() {
  try {
    const tabs = await chrome.tabs.query({ active: true, currentWindow: true });
    return tabs && tabs.length ? tabs[0] : null;
  } catch {
    return null;
  }
}

function formatTabHost(url) {
  if (!url) return "";
  try {
    const u = new URL(url);
    if (u.protocol === "http:" || u.protocol === "https:") {
      return u.hostname || url;
    }
    return "";
  } catch {
    return "";
  }
}

async function syncTabContext() {
  const tab = await queryActiveTab();
  const host = tab ? formatTabHost(tab.url) : "";
  if (state.includeTab && host) {
    tabPill.textContent = host;
    tabPill.title = `${tab.title || ""}\n${tab.url || ""}`.trim();
    tabPill.classList.remove("muted");
  } else if (!state.includeTab) {
    tabPill.textContent = "Tab off";
    tabPill.title = "Current tab sharing is turned off";
    tabPill.classList.add("muted");
  } else {
    tabPill.textContent = "No webpage";
    tabPill.title = "Active tab is not a standard http/https page";
    tabPill.classList.add("muted");
  }

  if (!frame.contentWindow || frame.hidden || !state.connected) return;
  let targetOrigin = "*";
  try {
    targetOrigin = new URL(state.serverUrl).origin;
  } catch {
    return;
  }

  frame.contentWindow.postMessage(
    {
      type: "nemo_tab_context",
      url: tab && host ? tab.url : "",
      title: tab && host ? tab.title || "" : "",
      attach: Boolean(state.includeTab && host),
    },
    targetOrigin
  );
}

async function testAndConnect(serverUrlRaw, tokenRaw) {
  let cleanUrl;
  try {
    cleanUrl = normalizeServerUrl(serverUrlRaw);
  } catch (err) {
    showStatus(err.message, "error");
    return false;
  }

  const token = (tokenRaw || "").trim();
  if (!token) {
    showStatus("Please paste your Nemo access token.", "error");
    return false;
  }

  connectBtn.disabled = true;
  connectBtn.textContent = "Connecting...";
  showStatus("", "");

  try {
    const res = await fetch(`${cleanUrl}/api/health`, {
      method: "GET",
      headers: {
        "X-Nemo-Token": token,
      },
    });

    if (res.status === 401 || res.status === 403) {
      showStatus("Invalid token. Run `nemo web --show-token` in PowerShell and paste it again.", "error");
      return false;
    }
    if (!res.ok) {
      showStatus(`Server returned HTTP ${res.status}.`, "error");
      return false;
    }

    await res.json();
    state.serverUrl = cleanUrl;
    state.token = token;
    state.connected = true;

    await chrome.storage.local.set({
      serverUrl: cleanUrl,
      token,
      includeTab: state.includeTab,
    });

    const targetSrc = `${cleanUrl}/?token=${encodeURIComponent(token)}&embed=1`;
    if (frame.src !== targetSrc) {
      frame.src = targetSrc;
    }
    showSettings(false);
    await syncTabContext();
    return true;
  } catch {
    const extId = chrome.runtime.id;
    showStatus(
      `Could not connect to ${cleanUrl}. Check that Nemo is running (nemo service status) and that this extension is allowed (nemo extension allow ${extId}).`,
      "error"
    );
    return false;
  } finally {
    connectBtn.disabled = false;
    connectBtn.textContent = "Test & Connect";
  }
}

async function init() {
  const extId = chrome.runtime.id;
  const allowCmd = `nemo extension allow ${extId}`;
  extIdCode.textContent = extId;
  allowCmdCode.textContent = allowCmd;

  copyAllowBtn.addEventListener("click", () => copyText(copyAllowBtn, allowCmd));
  copyIdBtn.addEventListener("click", () => copyText(copyIdBtn, extId));
  copyTokenCmdBtn.addEventListener("click", () => copyText(copyTokenCmdBtn, "nemo web --show-token"));

  settingsBtn.addEventListener("click", () => {
    const currentlyOpen = !setupPanel.hidden;
    if (currentlyOpen && state.connected) {
      showSettings(false);
    } else {
      showSettings(true);
    }
  });

  closeSettingsBtn.addEventListener("click", () => {
    if (state.connected) showSettings(false);
  });

  includeTabToggle.addEventListener("change", async () => {
    state.includeTab = includeTabToggle.checked;
    await chrome.storage.local.set({ includeTab: state.includeTab });
    await syncTabContext();
  });

  connectForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    await testAndConnect(serverUrlInput.value, tokenInput.value);
  });

  frame.addEventListener("load", () => {
    void syncTabContext();
  });

  chrome.tabs.onActivated.addListener(() => {
    void syncTabContext();
  });

  chrome.tabs.onUpdated.addListener((_tabId, changeInfo, tab) => {
    if (tab && tab.active && (changeInfo.url || changeInfo.title || changeInfo.status === "complete")) {
      void syncTabContext();
    }
  });

  const saved = await chrome.storage.local.get({
    serverUrl: DEFAULT_SERVER_URL,
    token: "",
    includeTab: true,
  });

  state.serverUrl = saved.serverUrl || DEFAULT_SERVER_URL;
  state.token = saved.token || "";
  state.includeTab = saved.includeTab !== false;

  serverUrlInput.value = state.serverUrl;
  tokenInput.value = state.token;
  includeTabToggle.checked = state.includeTab;

  await syncTabContext();

  if (state.token) {
    const ok = await testAndConnect(state.serverUrl, state.token);
    if (!ok) {
      showSettings(true);
    }
  } else {
    showSettings(true);
  }
}

void init();
