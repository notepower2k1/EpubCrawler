(function() {
  if (["localhost", "127.0.0.1"].includes(location.hostname) && location.port === "5000"
      && (location.pathname.startsWith("/dashboard") || location.pathname.startsWith("/reader/"))) return;

  let pickingMode = null;
  let highlightEl = null;
  let previewMode = null;
  let previewSelector = null;
  let previewElements = [];
  let widgetVisible = false;
  let listPickStage = null;
  let listContainer = null;
  let sampleLinks = [];
  let pickedExcludeSelectors = [];
  let excludeElements = [];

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

  function linkPattern(anchor) {
    try {
      const url = new URL(anchor.href, window.location.href);
      return {
        origin: url.origin,
        path: url.pathname.replace(/\/+/g, "/").replace(/\d+/g, "{number}"),
        queryKeys: Array.from(url.searchParams.keys()).sort().join("&"),
      };
    } catch (error) {
      return null;
    }
  }

  function looksLikeChapterContainer(el) {
    const marker = `${el.id || ""} ${typeof el.className === "string" ? el.className : ""}`.toLowerCase();
    return /chapter|chapters|chuong|chương|danh[-_ ]?sach|list|toc|episode/.test(marker);
  }

  function isSameChapterLink(anchor, sample, samplePattern) {
    if (anchor === sample || !anchor.href) return true;
    const pattern = linkPattern(anchor);
    if (!pattern || !samplePattern) return false;
    if (pattern.origin !== samplePattern.origin) return false;

    // This handles both ?chuong=1 and /chuong-1/ URL styles.
    if (pattern.path === samplePattern.path && pattern.queryKeys === samplePattern.queryKeys) {
      return true;
    }

    const text = (anchor.textContent || "").trim();
    return (
      pattern.path === samplePattern.path &&
      /(?:chapter|chap|chuong|chương)\s*[-_.:#]*\d+/i.test(text)
    );
  }

  function refineChapterContainerSelector(candidate, sample, samplePattern) {
    const container = document.querySelector(candidate.selector);
    if (!container) return candidate.selector;

    // Many sites render the chapter list in two columns, with one <ul> per
    // column. Prefer the shared list selector so picking a link in either
    // column does not save only that column's chapters.
    const listGroups = Array.from(container.querySelectorAll("ul, ol")).filter(list => {
      return Array.from(list.querySelectorAll("a[href]"))
        .some(anchor => isSameChapterLink(anchor, sample, samplePattern));
    });
    if (listGroups.length < 2) return candidate.selector;

    const groupedMatches = listGroups.reduce((total, list) => {
      return total + Array.from(list.querySelectorAll("a[href]"))
        .filter(anchor => isSameChapterLink(anchor, sample, samplePattern)).length;
    }, 0);
    if (groupedMatches !== candidate.matches) return candidate.selector;

    const first = listGroups[0];
    const tag = first.tagName.toLowerCase();
    const classes = typeof first.className === "string"
      ? first.className.trim().split(/\s+/).filter(Boolean)
      : [];
    const classSelector = classes.length ? `${tag}.${classes.join(".")}` : tag;
    if (container.querySelectorAll(classSelector).length === listGroups.length) {
      return `${candidate.selector} ${classSelector}`;
    }
    return `${candidate.selector} ${tag}`;
  }

  function isLikelyChapterLink(anchor) {
    const text = (anchor.textContent || "").trim();
    return /(?:chapter|chap|chuong|chương)\s*[-_.:#]*\d+/i.test(text) ||
      /(?:\/|[-_])(?:chapter|chap|chuong|chương|c)[-_]?\d+(?:[-_]\d+)?(?:\/|$)|[?&](?:chapter|chap|chuong|chương)=\d+/i.test(anchor.href || "");
  }

  function isExtraChapterLink(anchor) {
    const text = (anchor.textContent || "").trim();
    return /^(?:pn|nt)\s*[-_.:#]*\d+/i.test(text) ||
      /(?:\/|[-_])(?:pn|nt)[-_]?\d+(?:[-_]\d+)?(?:\/|$)/i.test(anchor.href || "");
  }

  function isChapterListLink(anchor) {
    return isLikelyChapterLink(anchor) || isExtraChapterLink(anchor);
  }

  function findSampleChapterLink(container) {
    return Array.from(container.querySelectorAll("a[href]")).find(isChapterListLink) || null;
  }

  function chapterLinkSelectorForSample(sample) {
    try {
      const url = new URL(sample.href, window.location.href);
      const path = url.pathname.replace(/\/+$/, "");
      const slug = path.split("/").pop();
      const pathMatch = slug.match(
        /^(.*?(?:chapter|chap|chuong|chương|c)[-_]?)(\d+)(?:[-_]\d+)?$/i,
      );
      if (pathMatch) {
        const prefix = pathMatch[1].replace(/\\/g, "\\\\").replace(/"/g, '\\"');
        return `a[href*="${prefix}"]`;
      }
      const extraMatch = slug.match(/^(.*?[-_](?:pn|nt)[-_]?)(\d+)(?:[-_]\d+)?$/i);
      if (extraMatch) {
        const prefix = extraMatch[1].replace(/\\/g, "\\\\").replace(/"/g, '\\"');
        return `a[href*="${prefix}"]`;
      }
      for (const key of url.searchParams.keys()) {
        if (/^(chapter|chap|chuong|chương|c)$/i.test(key)) {
          return `a[href*="${key}="]`;
        }
      }
    } catch (error) {
      // Fall back to all links in the picked container.
    }
    return "a";
  }

  function chapterLinkSelector(samples) {
    const sampleList = Array.isArray(samples) ? samples : [samples];
    const selectors = sampleList.map(chapterLinkSelectorForSample);
    const specific = [...new Set(selectors.filter(selector => selector !== "a"))];
    if (!specific.length || selectors.includes("a")) return "a";
    if (specific.length === 1) return specific[0];
    return `:is(${specific.join(", ")})`;
  }

  function findListContainer(el) {
    const candidates = [];
    let current = el;
    let depth = 0;

    while (current && current !== document.body && current !== document.documentElement) {
      const chapterLinks = Array.from(current.querySelectorAll("a[href]")).filter(isChapterListLink);
      if (chapterLinks.length > 1) {
        const totalLinks = current.querySelectorAll("a[href]").length;
        candidates.push({
          element: current,
          links: chapterLinks.length,
          precision: chapterLinks.length / Math.max(totalLinks, 1),
          named: looksLikeChapterContainer(current),
          depth,
        });
      }
      current = current.parentElement;
      depth += 1;
    }

    candidates.sort((a, b) => {
      if (a.named !== b.named) return b.named - a.named;
      if (a.precision !== b.precision) return b.precision - a.precision;
      return a.depth - b.depth;
    });
    return candidates[0] ? candidates[0].element : el;
  }

  function selectorFromSampleLinks(samples) {
    const selectors = [...new Set(
      samples.map(sample => findChapterListSelector(sample)).filter(Boolean),
    )];
    return selectors.join(", ");
  }

  function findChapterListSelector(el) {
    const sample = el.closest ? el.closest("a[href]") : null;
    if (!sample) return buildSelector(el);

    const samplePattern = linkPattern(sample);
    const candidates = [];
    let current = sample.parentElement;
    let depth = 0;

    while (current && current !== document.body && current !== document.documentElement) {
      const anchors = Array.from(current.querySelectorAll("a[href]"));
      const matches = anchors.filter(anchor => isSameChapterLink(anchor, sample, samplePattern));

      if (matches.length > 1) {
        const selector = buildSelector(current);
        if (selector && selector !== "body") {
          candidates.push({
            selector,
            matches: matches.length,
            total: anchors.length,
            precision: matches.length / Math.max(anchors.length, 1),
            named: looksLikeChapterContainer(current),
            depth,
          });
        }
      }

      current = current.parentElement;
      depth += 1;
    }

    if (!candidates.length) return buildSelector(sample);

    // Prefer a named, precise container close to the clicked link. This picks
    // #result-danh-sach-chuong instead of a larger page wrapper containing
    // chapter links plus navigation links.
    candidates.sort((a, b) => {
      if (a.named !== b.named) return b.named - a.named;
      if (a.precision !== b.precision) return b.precision - a.precision;
      if (a.matches !== b.matches) return b.matches - a.matches;
      if (a.total !== b.total) return a.total - b.total;
      return a.depth - b.depth;
    });

    const refinedSelector = refineChapterContainerSelector(
      candidates[0],
      sample,
      samplePattern,
    );
    return `${refinedSelector} ${chapterLinkSelector([sample])}`;
  }

  function getSelector(el, mode) {
    if (!el || el === document.body || el === document.documentElement) return "body";

    if (mode === "list") {
      const link = el.closest && el.closest("a[href]");
      if (link) return findChapterListSelector(link);

      // Let users click the list container itself. Find one chapter link
      // inside it and infer the complete link group automatically.
      const sample = findSampleChapterLink(el);
      if (sample) return findChapterListSelector(sample);
    }

    return buildSelector(el);
  }

  function finishListPick() {
    if (!listContainer || !sampleLinks.length) return;
    const selector = selectorFromSampleLinks(sampleLinks);
    exitPicker();
    showPreview(selector, "list");
  }

  function updateListSampleBanner() {
    const instruction = document.querySelector("#wte-picker-banner span");
    if (!instruction) return;
    instruction.innerHTML = `Bước 2: Bấm vài chương mẫu. Đã chọn ${sampleLinks.length}.<br><small>Chọn cả chương thường và ngoại truyện nếu có, rồi bấm <b>Dùng các chương mẫu</b>.</small>`;
    let finish = document.querySelector("#wte-finish-list-pick");
    if (!finish) {
      finish = document.createElement("button");
      finish.id = "wte-finish-list-pick";
      finish.style.cssText = "background:#16a34a;color:white;border:none;padding:4px 12px;border-radius:4px;cursor:pointer;font-weight:600;pointer-events:auto;";
      instruction.parentElement.appendChild(finish);
      finish.addEventListener("click", finishListPick);
    }
    finish.textContent = sampleLinks.length ? "Dùng các chương mẫu" : "Hãy chọn một chương mẫu";
    finish.disabled = !sampleLinks.length;
    finish.style.opacity = sampleLinks.length ? "1" : "0.6";
  }

  function updateExcludeBanner() {
    const instruction = document.querySelector("#wte-picker-banner span");
    if (!instruction) return;
    instruction.innerHTML = `Bấm vào từng phần muốn bỏ. Đã chọn ${pickedExcludeSelectors.length}.<br><small>Có thể chọn nhiều quảng cáo, nút chia sẻ hoặc chuyển trang, rồi bấm <b>Xác nhận phần bỏ đi</b>.</small>`;
    let finish = document.querySelector("#wte-finish-exclude-pick");
    if (!finish) {
      finish = document.createElement("button");
      finish.id = "wte-finish-exclude-pick";
      finish.style.cssText = "background:#16a34a;color:white;border:none;padding:4px 12px;border-radius:4px;cursor:pointer;font-weight:600;pointer-events:auto;";
      instruction.parentElement.appendChild(finish);
      finish.addEventListener("click", finishExcludePick);
    }
    finish.textContent = pickedExcludeSelectors.length ? "Xác nhận phần bỏ đi" : "Hãy chọn phần muốn bỏ";
    finish.disabled = !pickedExcludeSelectors.length;
    finish.style.opacity = pickedExcludeSelectors.length ? "1" : "0.6";
  }

  function pickExcludeSelector(element) {
    const selector = getSelector(element, "exclude");
    if (!selector || pickedExcludeSelectors.includes(selector)) return;
    pickedExcludeSelectors.push(selector);
    document.querySelectorAll(selector).forEach(target => {
      if (!excludeElements.includes(target)) {
        target._wteExcludePrevOutline = target.style.outline;
        target._wteExcludePrevBg = target.style.backgroundColor;
        excludeElements.push(target);
      }
      target.style.outline = "3px solid #f59e0b";
      target.style.backgroundColor = "rgba(245,158,11,0.15)";
    });
    updateExcludeBanner();
  }

  function finishExcludePick() {
    if (!pickedExcludeSelectors.length) return;
    const selector = pickedExcludeSelectors.join("\n");
    exitPicker();
    chrome.storage.local.set({
      pickedElement: {
        selector,
        type: "exclude",
        url: window.location.href,
        timestamp: Date.now(),
      },
    });
    chrome.runtime.sendMessage({
      action: "elementPicked",
      selector,
      type: "exclude",
      url: window.location.href,
    });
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
    if (e.target.closest && e.target.closest("#wte-picker-banner")) return;
    if (e.target.closest && e.target.closest("#wte-widget")) return;
    e.preventDefault();
    e.stopPropagation();
    const el = e.target;
    const mode = pickingMode;

    if (mode === "list" && listPickStage === "container") {
      listContainer = findListContainer(el);
      listPickStage = "sample";
      listContainer._wteListPickOutline = listContainer.style.outline;
      listContainer.style.outline = "3px solid #16a34a";
      sampleLinks = [];
      updateListSampleBanner();
      return;
    }

    if (mode === "list" && listPickStage === "sample") {
      const sample = el.closest && el.closest("a[href]");
      if (!sample) return;
      if (!sampleLinks.includes(sample)) sampleLinks.push(sample);
      updateListSampleBanner();
      return;
    }

    if (mode === "exclude") {
      pickExcludeSelector(el);
      return;
    }

    const selector = getSelector(el, mode);
    exitPicker();
    showPreview(selector, mode);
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
    if (listContainer) {
      listContainer.style.outline = listContainer._wteListPickOutline || "";
      delete listContainer._wteListPickOutline;
      listContainer = null;
    }
    for (const element of excludeElements) {
      element.style.outline = element._wteExcludePrevOutline || "";
      element.style.backgroundColor = element._wteExcludePrevBg || "";
      delete element._wteExcludePrevOutline;
      delete element._wteExcludePrevBg;
    }
    excludeElements = [];
    listPickStage = null;
    sampleLinks = [];
    pickedExcludeSelectors = [];
    const banner = document.getElementById("wte-picker-banner");
    if (banner) banner.remove();
    document.body.style.cursor = "";
  }

  function showPreview(selector, mode = "content") {
    previewMode = mode;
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
    const countColor = count ? "#15803d" : "#b91c1c";
    const countText = count ? `Đã chọn ${count} vùng. Kiểm tra phần tô sáng rồi xác nhận.` : "Chưa tìm thấy vùng phù hợp. Hãy chọn lại.";
    const confirmDisabled = count === 0 ? "disabled" : "";
    banner.innerHTML = `
      <div style="background:#1f2937;color:white;padding:12px 16px;border-radius:8px;
                  font-family:sans-serif;font-size:13px;display:flex;align-items:center;gap:12px;
                  box-shadow:0 4px 12px rgba(0,0,0,0.3);max-width:600px;pointer-events:none;">
        <span style="background:${countColor};color:white;padding:2px 8px;border-radius:4px;font-weight:600;font-size:12px;">
          ${countText}
        </span>
        <button id="wte-confirm-pick"
                style="background:#16a34a;color:white;border:none;padding:6px 16px;
                       border-radius:4px;cursor:pointer;font-weight:600;font-size:12px;white-space:nowrap;pointer-events:auto;"
                ${confirmDisabled}>
          Dùng vùng này
        </button>
        <button id="wte-cancel-pick"
                style="background:#6b7280;color:white;border:none;padding:6px 12px;
                       border-radius:4px;cursor:pointer;font-size:12px;white-space:nowrap;pointer-events:auto;">
          Chọn lại
        </button>
      </div>
    `;
    banner.style.cssText = `position:fixed;top:12px;left:50%;transform:translateX(-50%);z-index:2147483647;pointer-events:none;`;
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
    exitPreview();
    exitPicker();
    pickingMode = type;
    listPickStage = type === "list" ? "container" : null;
    listContainer = null;
    sampleLinks = [];
    pickedExcludeSelectors = [];
    excludeElements = [];
    document.addEventListener("mouseover", onMouseOver, true);
    document.addEventListener("mouseout", onMouseOut, true);
    document.addEventListener("click", onClick, true);
    document.addEventListener("keydown", onKeydown, true);
    document.body.style.cursor = "crosshair";
    const banner = document.createElement("div");
    banner.id = "wte-picker-banner";
    const instruction = type === "list"
      ? "Bước 1: Bấm vào vùng chứa danh sách chương."
      : type === "exclude"
        ? "Bấm vào từng phần muốn bỏ: quảng cáo, chia sẻ hoặc nút chuyển trang."
      : type === "title"
        ? "Bấm vào tiêu đề của chương đang đọc."
      : "Bấm vào đoạn chữ trong truyện. Công cụ sẽ tô sáng vùng nội dung để bạn kiểm tra.";
    banner.innerHTML = `
      <div style="background:#2563eb;color:white;padding:8px 16px;border-radius:8px;
                  font-family:sans-serif;font-size:14px;display:flex;align-items:center;gap:12px;
                  box-shadow:0 4px 12px rgba(0,0,0,0.3);pointer-events:none;">
        <span>${instruction}<br><small>Nhấn <b>Esc</b> để huỷ.</small></span>
        <button id="wte-picker-cancel"
                style="background:white;color:#2563eb;border:none;padding:4px 12px;
                       border-radius:4px;cursor:pointer;font-weight:600;pointer-events:auto;">Huỷ</button>
      </div>
    `;
    banner.style.cssText = `position:fixed;top:12px;left:50%;transform:translateX(-50%);z-index:2147483647;pointer-events:none;`;
    document.body.appendChild(banner);
    document.getElementById("wte-picker-cancel").addEventListener("click", exitPicker);
    if (type === "exclude") updateExcludeBanner();
  }

  function createWidget() {
    const widget = document.createElement("div");
    widget.id = "wte-widget";
    widget.innerHTML = `
      <button type="button" id="wte-widget-toggle" aria-label="EpubCrawler" aria-expanded="false" style="
        width:48px;height:48px;border-radius:50%;background:white;color:#111;
        display:flex;align-items:center;justify-content:center;cursor:pointer;
        border:0;padding:0;
        box-shadow:0 4px 12px rgba(0,0,0,0.3);font-size:20px;font-weight:bold;
        transition:transform 0.2s;">
        <img src="${chrome.runtime.getURL('icon48.png')}" alt="" style="width:36px;height:36px;pointer-events:none">
      </button>
      <div id="wte-widget-panel" style="
        display:none;position:absolute;bottom:56px;right:0;width:200px;
        background:white;border-radius:8px;box-shadow:0 4px 12px rgba(0,0,0,0.2);
        padding:12px;font-family:sans-serif;">
        <div style="font-size:13px;font-weight:600;margin-bottom:8px;color:#1f2937;">
          EpubCrawler
        </div>
        <div class="wte-widget-actions">
          <button type="button" data-wte-section="crawl">Tải truyện — bắt đầu tại đây</button>
          <button type="button" data-wte-section="ai">Thiết lập bằng AI</button>
          <button type="button" data-wte-section="config">Chọn tay (hỗ trợ)</button>
          <div id="wte-open-status" role="status"></div>
        </div>
        <details class="wte-widget-pickers">
          <summary>Chọn nhanh bằng chuột</summary>
        <button id="wte-pick-content" style="
          width:100%;padding:8px;margin-bottom:6px;background:#2563eb;color:white;
          border:none;border-radius:4px;cursor:pointer;font-size:12px;font-weight:500;">
          Chọn nội dung truyện
        </button>
        <button id="wte-pick-title" style="
          width:100%;padding:8px;margin-bottom:6px;background:#7c3aed;color:white;
          border:none;border-radius:4px;cursor:pointer;font-size:12px;font-weight:500;">
          Chọn tiêu đề chương
        </button>
        <button id="wte-pick-list" style="
          width:100%;padding:8px;background:#16a34a;color:white;
          border:none;border-radius:4px;cursor:pointer;font-size:12px;font-weight:500;">
          Chọn danh sách chương
        </button>
        <button id="wte-pick-exclude" style="
          width:100%;padding:8px;margin-top:6px;background:#f59e0b;color:white;
          border:none;border-radius:4px;cursor:pointer;font-size:12px;font-weight:500;">
          Bỏ phần thừa
        </button>
        </details>
      </div>
    `;
    widget.style.cssText = `
      position:fixed;bottom:20px;right:20px;z-index:2147483647;
    `;
    document.body.appendChild(widget);

    const toggle = document.getElementById("wte-widget-toggle");
    const panel = document.getElementById("wte-widget-panel");
    const pickContent = document.getElementById("wte-pick-content");
    const pickTitle = document.getElementById("wte-pick-title");
    const pickList = document.getElementById("wte-pick-list");
    const pickExclude = document.getElementById("wte-pick-exclude");

    toggle.addEventListener("click", () => {
      widgetVisible = !widgetVisible;
      panel.style.display = widgetVisible ? "block" : "none";
      toggle.setAttribute("aria-expanded", String(widgetVisible));
    });

    widget.querySelectorAll("[data-wte-section]").forEach(button => {
      button.addEventListener("click", async event => {
        if (!event.isTrusted) return;
        const status = widget.querySelector("#wte-open-status");
        try {
          const result = await chrome.runtime.sendMessage({action: "wteOpenPanel", section: button.dataset.wteSection});
          if (!result?.ok) throw new Error("Cannot open panel");
          status.textContent = "";
          if (widgetVisible) toggle.click();
        } catch {
          status.textContent = "Chưa mở được bảng. Thử mở từ biểu tượng EpubCrawler trên thanh công cụ.";
        }
      });
    });

    pickContent.addEventListener("click", () => {
      startPicker("content");
    });

    pickTitle.addEventListener("click", () => {
      startPicker("title");
    });

    pickList.addEventListener("click", () => {
      startPicker("list");
    });

    pickExclude.addEventListener("click", () => {
      startPicker("exclude");
    });
  }

  chrome.runtime.onMessage.addListener((message, sender, reply) => {
    if (sender.id !== chrome.runtime.id || message.action !== "wteStartPicker") return;
    if (!["list", "content", "title", "exclude"].includes(message.type)) return;
    startPicker(message.type);
    reply({ok: true});
  });

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", createWidget);
  } else {
    createWidget();
  }
})();
