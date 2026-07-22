(function() {
  let pickingMode = null;
  let highlightEl = null;
  let previewMode = null;
  let previewSelector = null;
  let previewElements = [];
  let widgetVisible = true;

  function buildSelector(el) {
    if (!el || el === document.body || el === document.documentElement) return "body";
    if (el.id) return `#${el.id}`;
    if (el.className && typeof el.className === "string") {
      const classes = el.className.trim().split(/\s+/).filter(c => c && !c.startsWith("wte-"));
      if (classes.length > 0) {
        const sel = `${el.tagName.toLowerCase()}.${classes.join(".")}`;
        if (document.querySelectorAll(sel).length === 1) return sel;
      }
    }
    const path = [];
    let current = el;
    while (current && current !== document.body && current !== document.documentElement) {
      let segment = current.tagName.toLowerCase();
      if (current.id) {
        segment = `#${current.id}`;
        path.unshift(segment);
        break;
      }
      const parent = current.parentElement;
      if (parent) {
        const siblings = Array.from(parent.children).filter(s => s.tagName === current.tagName);
        if (siblings.length > 1) {
          const index = siblings.indexOf(current) + 1;
          segment += `:nth-of-type(${index})`;
        }
      }
      path.unshift(segment);
      current = current.parentElement;
    }
    return path.join(" > ");
  }

  function getSelector(el) {
    if (!el || el === document.body || el === document.documentElement) return "body";
    
    const isLink = el.tagName.toLowerCase() === 'a';
    
    if (isLink) {
      let bestParent = el.parentElement;
      let bestCount = 1;
      let current = el.parentElement;
      
      while (current && current !== document.body) {
        const links = current.querySelectorAll('a');
        if (links.length > bestCount) {
          bestCount = links.length;
          bestParent = current;
        }
        current = current.parentElement;
      }
      
      if (bestCount > 1 && bestParent !== el.parentElement) {
        const parentSel = buildSelector(bestParent);
        if (parentSel) return `${parentSel} a`;
      }
    }
    
    return buildSelector(el);
  }

  function onMouseOver(e) {
    if (!pickingMode) return;
    e.stopPropagation();
    if (highlightEl) {
      highlightEl.style.outline = highlightEl._prevOutline || "";
      highlightEl.style.backgroundColor = highlightEl._prevBg || "";
    }
    highlightEl = e.target;
    highlightEl._prevOutline = highlightEl.style.outline;
    highlightEl._prevBg = highlightEl.style.backgroundColor;
    highlightEl.style.outline = "3px solid #2563eb";
    highlightEl.style.backgroundColor = "rgba(37,99,235,0.15)";
  }

  function onMouseOut(e) {
    if (!pickingMode) return;
    e.stopPropagation();
  }

  function onClick(e) {
    if (!pickingMode) return;
    e.preventDefault();
    e.stopPropagation();
    const el = e.target;
    const selector = getSelector(el);
    exitPicker();
    showPreview(selector);
  }

  function onKeydown(e) {
    if (e.key === "Escape") {
      if (previewMode) {
        exitPreview();
      } else {
        exitPicker();
      }
    }
  }

  function exitPicker() {
    pickingMode = null;
    document.removeEventListener("mouseover", onMouseOver, true);
    document.removeEventListener("mouseout", onMouseOut, true);
    document.removeEventListener("click", onClick, true);
    document.removeEventListener("keydown", onKeydown, true);
    if (highlightEl) {
      highlightEl.style.outline = highlightEl._prevOutline || "";
      highlightEl.style.backgroundColor = highlightEl._prevBg || "";
      highlightEl = null;
    }
    const banner = document.getElementById("wte-picker-banner");
    if (banner) banner.remove();
    document.body.style.cursor = "";
  }

  function showPreview(selector) {
    previewMode = pickingMode || "content";
    previewSelector = selector;
    pickingMode = null;
    
    const elements = document.querySelectorAll(selector);
    previewElements = Array.from(elements);
    
    previewElements.forEach(el => {
      el._wtePrevOutline = el.style.outline;
      el._wtePrevBg = el.style.backgroundColor;
      el.style.outline = "3px solid #16a34a";
      el.style.backgroundColor = "rgba(22,163,74,0.15)";
    });
    
    const banner = document.createElement("div");
    banner.id = "wte-picker-banner";
    const count = previewElements.length;
    const countColor = count > 1 ? "#22c55e" : "#ef4444";
    const countText = count > 1 ? `${count} elements found` : `${count} element (may be too specific)`;
    banner.innerHTML = `
      <div style="background:#1f2937;color:white;padding:12px 16px;border-radius:8px;
                  font-family:sans-serif;font-size:13px;display:flex;align-items:center;gap:12px;
                  box-shadow:0 4px 12px rgba(0,0,0,0.3);max-width:600px;">
        <span style="background:${countColor};color:white;padding:2px 8px;border-radius:4px;font-weight:600;font-size:12px;">
          ${countText}
        </span>
        <code style="background:#374151;padding:4px 8px;border-radius:4px;font-size:11px;word-break:break-all;flex:1;">
          ${selector}
        </code>
        <button id="wte-confirm-pick"
                style="background:#16a34a;color:white;border:none;padding:6px 16px;
                       border-radius:4px;cursor:pointer;font-weight:600;font-size:12px;white-space:nowrap;">
          Confirm
        </button>
        <button id="wte-cancel-pick"
                style="background:#6b7280;color:white;border:none;padding:6px 12px;
                       border-radius:4px;cursor:pointer;font-size:12px;white-space:nowrap;">
          Retry
        </button>
      </div>
    `;
    banner.style.cssText = `position:fixed;top:12px;left:50%;transform:translateX(-50%);z-index:2147483647;`;
    document.body.appendChild(banner);
    
    document.getElementById("wte-confirm-pick").addEventListener("click", confirmPick);
    document.getElementById("wte-cancel-pick").addEventListener("click", exitPreview);
  }

  function confirmPick() {
    const selector = previewSelector;
    const type = previewMode;
    exitPreview();
    
    chrome.storage.local.set({
      pickedElement: {
        selector: selector,
        type: type,
        url: window.location.href,
        timestamp: Date.now()
      }
    });
    
    chrome.runtime.sendMessage({
      action: "elementPicked",
      selector: selector,
      type: type,
      url: window.location.href,
    });
  }

  function exitPreview() {
    previewElements.forEach(el => {
      el.style.outline = el._wtePrevOutline || "";
      el.style.backgroundColor = el._wtePrevBg || "";
    });
    previewElements = [];
    previewMode = null;
    previewSelector = null;
    const banner = document.getElementById("wte-picker-banner");
    if (banner) banner.remove();
  }

  function startPicker(type) {
    pickingMode = type;
    document.addEventListener("mouseover", onMouseOver, true);
    document.addEventListener("mouseout", onMouseOut, true);
    document.addEventListener("click", onClick, true);
    document.addEventListener("keydown", onKeydown, true);
    document.body.style.cursor = "crosshair";
    const banner = document.createElement("div");
    banner.id = "wte-picker-banner";
    banner.innerHTML = `
      <div style="background:#2563eb;color:white;padding:8px 16px;border-radius:8px;
                  font-family:sans-serif;font-size:14px;display:flex;align-items:center;gap:12px;
                  box-shadow:0 4px 12px rgba(0,0,0,0.3);">
        <span>Click an element to select it. Press <b>Esc</b> to cancel.</span>
        <button onclick="this.closest('#wte-picker-banner').remove()" 
                style="background:white;color:#2563eb;border:none;padding:4px 12px;
                       border-radius:4px;cursor:pointer;font-weight:600;">Cancel</button>
      </div>
    `;
    banner.style.cssText = `position:fixed;top:12px;left:50%;transform:translateX(-50%);z-index:2147483647;`;
    document.body.appendChild(banner);
  }

  function createWidget() {
    const widget = document.createElement("div");
    widget.id = "wte-widget";
    widget.innerHTML = `
      <div id="wte-widget-toggle" style="
        width:48px;height:48px;border-radius:50%;background:#2563eb;color:white;
        display:flex;align-items:center;justify-content:center;cursor:pointer;
        box-shadow:0 4px 12px rgba(0,0,0,0.3);font-size:20px;font-weight:bold;
        transition:transform 0.2s;">
        W
      </div>
      <div id="wte-widget-panel" style="
        display:none;position:absolute;bottom:56px;right:0;width:200px;
        background:white;border-radius:8px;box-shadow:0 4px 12px rgba(0,0,0,0.2);
        padding:12px;font-family:sans-serif;">
        <div style="font-size:13px;font-weight:600;margin-bottom:8px;color:#1f2937;">
          WebNovelCrawler
        </div>
        <button id="wte-pick-content" style="
          width:100%;padding:8px;margin-bottom:6px;background:#2563eb;color:white;
          border:none;border-radius:4px;cursor:pointer;font-size:12px;font-weight:500;">
          Pick Content
        </button>
        <button id="wte-pick-list" style="
          width:100%;padding:8px;background:#16a34a;color:white;
          border:none;border-radius:4px;cursor:pointer;font-size:12px;font-weight:500;">
          Pick Chapter List
        </button>
      </div>
    `;
    widget.style.cssText = `
      position:fixed;bottom:20px;right:20px;z-index:2147483647;
    `;
    document.body.appendChild(widget);

    const toggle = document.getElementById("wte-widget-toggle");
    const panel = document.getElementById("wte-widget-panel");
    const pickContent = document.getElementById("wte-pick-content");
    const pickList = document.getElementById("wte-pick-list");

    toggle.addEventListener("click", () => {
      widgetVisible = !widgetVisible;
      panel.style.display = widgetVisible ? "block" : "none";
    });

    pickContent.addEventListener("click", () => {
      startPicker("content");
    });

    pickList.addEventListener("click", () => {
      startPicker("list");
    });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", createWidget);
  } else {
    createWidget();
  }
})();
