"use strict";

async function enableSidePanelBehavior() {
  if (chrome.sidePanel && chrome.sidePanel.setPanelBehavior) {
    try {
      await chrome.sidePanel.setPanelBehavior({ openPanelOnActionClick: true });
    } catch (err) {
      console.warn("Failed to set sidePanel behavior:", err);
    }
  }
}

chrome.runtime.onInstalled.addListener(() => {
  void enableSidePanelBehavior();
});

chrome.runtime.onStartup.addListener(() => {
  void enableSidePanelBehavior();
});

void enableSidePanelBehavior();
