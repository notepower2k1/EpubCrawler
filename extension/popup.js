const API = "http://localhost:5000/api";
const DASHBOARD = API.replace(/\/api$/, "");

function $(id) { return document.getElementById(id); }

function crawlSiteFor(url) {
  const selected = $("crawlSite").value.trim();
  if (selected) return selected;
  const manualSite = $("cfgSite").value.trim();
  if (manualSite) return manualSite;
  try { return new URL(url).hostname; } catch { return ""; }
}

function excludeSelectors() {
  return $("cfgExclude").value.split(/[\n,]+/).map(value => value.trim()).filter(Boolean);
}

function addExcludeSelector(selector) {
  const current = excludeSelectors();
  for (const value of String(selector || "").split(/\n+/).map(value => value.trim()).filter(Boolean)) {
    if (!current.includes(value)) current.push(value);
  }
  $("cfgExclude").value = current.join("\n");
}

function showStatus(el, msg, type) {
  el.textContent = msg;
  el.className = `status show ${type}`;
}

function hideStatus(el) {
  el.className = "status";
}

function setDashboardButton(jobId) {
  const button = $("btnDashboard");
  if (!button) return;
  button.disabled = !jobId;
  button.onclick = jobId
    ? () => chrome.tabs.create({ url: `${DASHBOARD}/dashboard/${encodeURIComponent(jobId)}` })
    : null;
  setCancelButton(jobId);
}

function setCancelButton(jobId) {
  const button = $("btnCancel");
  if (!button) return;
  button.disabled = !jobId;
  button.onclick = jobId
    ? async () => {
        button.disabled = true;
        try {
          const response = await fetch(`${API}/crawl/${encodeURIComponent(jobId)}/cancel`, { method: "POST" });
          const data = await response.json();
          if (!response.ok || data.error) throw new Error(data.error || `HTTP ${response.status}`);
          showStatus($('crawlStatus'), "Cancel requested. Finishing active request...", "warning");
        } catch (error) {
          button.disabled = false;
          showStatus($('crawlStatus'), `Cancel error: ${error.message}`, "error");
        }
      }
    : null;
}

function completedCrawlMessage(jobId, skippedChapters = [], completed = 0, failed = 0) {
  const summary = `${completed} saved${failed ? `, ${failed} failed` : ""}`;
  if (!skippedChapters.length) return `Job ${jobId} completed! ${summary}.`;
  const urls = skippedChapters.map(chapter => `${chapter.name}: ${chapter.url}`).join('\n');
  return `Job ${jobId} completed! ${summary}, ${skippedChapters.length} skipped:\n${urls}`;
}

async function retryQueuedChapters(jobId, urls = []) {
  const status = $("crawlStatus");
  try {
    showStatus(status, "Retrying queued chapters...", "info");
    const resp = await fetch(`${API}/crawl/${jobId}/retry`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ urls }),
    });
    const data = await resp.json();
    if (data.error) {
      showStatus(status, `Error: ${data.error}`, "error");
      return;
    }
    $("retryQueue").className = "result-box retry-queue";
    await chrome.storage.local.set({ currentJobId: jobId });
    setDashboardButton(jobId);
    pollJob(jobId);
  } catch (e) {
    showStatus(status, `Error: ${e.message}`, "error");
  }
}

function renderRetryQueue(jobId, queue = []) {
  const container = $("retryQueue");
  container.replaceChildren();
  if (!queue.length) {
    container.className = "result-box retry-queue";
    return;
  }

  const heading = document.createElement("strong");
  heading.textContent = `Retry queue (${queue.length})`;
  container.appendChild(heading);

  for (const chapter of queue) {
    const row = document.createElement("label");
    row.className = "retry-item";
    const checkbox = document.createElement("input");
    checkbox.type = "checkbox";
    checkbox.value = chapter.url;
    const description = document.createElement("span");
    description.textContent = `${chapter.name} — ${chapter.reason}`;
    row.append(checkbox, description);
    container.appendChild(row);
  }

  const actions = document.createElement("div");
  actions.className = "retry-actions";
  const retrySelected = document.createElement("button");
  retrySelected.className = "btn btn-outline";
  retrySelected.textContent = "Retry Selected";
  retrySelected.addEventListener("click", () => {
    const urls = [...container.querySelectorAll("input:checked")].map(input => input.value);
    if (!urls.length) {
      showStatus($("crawlStatus"), "Select one or more chapters to retry.", "error");
      return;
    }
    retryQueuedChapters(jobId, urls);
  });
  const retryAll = document.createElement("button");
  retryAll.className = "btn btn-success";
  retryAll.textContent = "Retry All";
  retryAll.addEventListener("click", () => retryQueuedChapters(jobId));
  actions.append(retrySelected, retryAll);
  container.appendChild(actions);
  container.className = "result-box retry-queue show";
}

// State management
async function saveState() {
  try {
    const state = {
      activeTab: document.querySelector('.tab.active')?.dataset.tab || 'config',
      crawlUrl: $("crawlUrl").value,
      crawlSite: $("crawlSite").value,
      crawlBookTitle: $("crawlBookTitle").value,
      crawlPages: $("crawlPages").value,
      crawlFormat: $("crawlFormat").value,
      crawlCdpUrl: $("crawlCdpUrl").value,
      crawlCdpTabs: $("crawlCdpTabs").value,
      crawlJs: $("crawlJs").checked,
      cfgSite: $("cfgSite").value,
      cfgName: $("cfgName").value,
      cfgChapterList: $("cfgChapterList").value,
      cfgContent: $("cfgContent").value,
      cfgTitle: $("cfgTitle").value,
      cfgExclude: $("cfgExclude").value,
      cfgPagination: $("cfgPagination").value,
      cfgJs: $("cfgJs").checked,
    };
    await chrome.storage.local.set({ popupState: state });
  } catch (e) {
    console.error('Error saving state:', e);
  }
}

async function restoreState() {
  try {
    const data = await chrome.storage.local.get('popupState');
    if (data.popupState) {
      const state = data.popupState;
      
      // Restore active tab
      if (state.activeTab) {
        document.querySelectorAll('.tab').forEach(t => t.classList.remove('active'));
        document.querySelectorAll('.tab-content').forEach(c => c.classList.remove('active'));
        const tab = document.querySelector(`.tab[data-tab="${state.activeTab}"]`);
        const content = $(`tab-${state.activeTab}`);
        if (tab) tab.classList.add('active');
        if (content) content.classList.add('active');
      }
      
      // Restore crawl form
      if (state.crawlUrl) $("crawlUrl").value = state.crawlUrl;
      if (state.crawlSite) $("crawlSite").value = state.crawlSite;
      if (state.crawlBookTitle !== undefined) $("crawlBookTitle").value = state.crawlBookTitle;
      if (state.crawlPages) $("crawlPages").value = state.crawlPages;
      if (state.crawlFormat) $("crawlFormat").value = state.crawlFormat;
      if (state.crawlCdpUrl) $("crawlCdpUrl").value = state.crawlCdpUrl;
      if (state.crawlCdpTabs) $("crawlCdpTabs").value = state.crawlCdpTabs;
      if (state.crawlJs !== undefined) $("crawlJs").checked = state.crawlJs;
      
      // Restore config form
      if (state.cfgSite) $("cfgSite").value = state.cfgSite;
      if (state.cfgName) $("cfgName").value = state.cfgName;
      if (state.cfgChapterList) $("cfgChapterList").value = state.cfgChapterList;
      if (state.cfgContent) $("cfgContent").value = state.cfgContent;
      if (state.cfgTitle !== undefined) $("cfgTitle").value = state.cfgTitle;
      if (state.cfgExclude) $("cfgExclude").value = state.cfgExclude;
      if (state.cfgPagination !== undefined) $("cfgPagination").value = state.cfgPagination;
      if (state.cfgJs !== undefined) $("cfgJs").checked = state.cfgJs;
    }
  } catch (e) {
    console.error('Error restoring state:', e);
  }
}

async function checkServer() {
  try {
    const resp = await fetch(`${API}/health`, { signal: AbortSignal.timeout(3000) });
    if (resp.ok) {
      $("serverDot").classList.add("online");
      $("serverStatus").textContent = "Server online";
      // Restore selected site from state
      const data = await chrome.storage.local.get('popupState');
      const selectedSite = data.popupState?.crawlSite || null;
      loadSiteList(selectedSite);
    }
  } catch {
    $("serverDot").classList.remove("online");
    $("serverStatus").textContent = "Server offline (run: python server.py)";
  }
}

async function loadSiteList(selectedValue = null) {
  try {
    const resp = await fetch(`${API}/configs`);
    const data = await resp.json();
    const select = $("crawlSite");
    select.innerHTML = '<option value="">-- None (use manual) --</option>';
    for (const site of data.sites) {
      const opt = document.createElement("option");
      opt.value = site;
      opt.textContent = site;
      select.appendChild(opt);
    }
    // Restore selected value if provided
    if (selectedValue) {
      select.value = selectedValue;
    }
  } catch {}
}

document.querySelectorAll(".tab").forEach(tab => {
  tab.addEventListener("click", () => {
    document.querySelectorAll(".tab").forEach(t => t.classList.remove("active"));
    document.querySelectorAll(".tab-content").forEach(c => c.classList.remove("active"));
    tab.classList.add("active");
    $(`tab-${tab.dataset.tab}`).classList.add("active");
    saveState(); // Save active tab
  });
});

function selectPanelSection(section) {
  const tab = [...document.querySelectorAll(".tab")].find(tab => tab.dataset.tab === section);
  tab?.click();
}

async function applyPanelRoute(route) {
  if (!route || !["ai", "crawl", "config"].includes(route.section)) return;
  const [tab] = await chrome.tabs.query({active: true, currentWindow: true});
  if (tab?.id !== route.tabId || !/^https?:/.test(tab.url || "")) return;
  const url = new URL(tab.url);
  if ($("cfgSite").value !== url.hostname) {
    $("cfgSite").value = url.hostname;
    for (const id of ["cfgName", "cfgContent", "cfgChapterList", "cfgTitle", "cfgExclude", "cfgPagination", "crawlSite"]) {
      $(id).value = "";
    }
    $("cfgJs").checked = false;
    $("crawlJs").checked = false;
    await autoLoadConfig(url.hostname);
  }
  if (route.section === "crawl" || route.section === "ai") {
    const storyUrl = new URL(url);
    if (["mongtruyen.com", "www.mongtruyen.com"].includes(storyUrl.hostname)) {
      storyUrl.searchParams.delete("chuong");
    }
    if ($("crawlUrl").value !== storyUrl.href) $("crawlBookTitle").value = "";
    $("crawlUrl").value = storyUrl.href;
    $("crawlSite").value = "";
  }
  if (route.section === "ai") {
    $("aiDomPanel").open = true;
    if (url.hostname === "mongtruyen.com" || url.hostname === "www.mongtruyen.com") {
      const role = url.searchParams.has("chuong") ? "chapter" : "list";
      if ($("aiDomRole").value !== role) {
        $("aiDomRole").value = role;
        $("aiDomRole").dispatchEvent(new Event("change"));
      }
    }
  }
  selectPanelSection(route.section);
}

// Auto-save state when inputs change
const inputFields = ['crawlUrl', 'crawlSite', 'crawlBookTitle', 'crawlPages', 'crawlFormat', 'crawlCdpUrl', 'crawlCdpTabs',
                     'cfgSite', 'cfgName', 'cfgChapterList', 'cfgContent', 'cfgTitle', 'cfgExclude', 'cfgPagination'];
inputFields.forEach(id => {
  const el = $(id);
  if (el) {
    el.addEventListener('input', saveState);
    el.addEventListener('change', saveState);
  }
});

// Auto-save checkboxes
['crawlJs', 'cfgJs'].forEach(id => {
  const el = $(id);
  if (el) {
    el.addEventListener('change', saveState);
  }
});

chrome.runtime.onMessage.addListener((msg) => {
  if (msg.action === "elementPicked") {
    if (msg.type === "content") {
      $("cfgContent").value = msg.selector;
      showStatus($("configStatus"), `Content: ${msg.selector}`, "success");
    } else if (msg.type === "list") {
      $("cfgChapterList").value = msg.selector;
      showStatus($("configStatus"), `Chapter list: ${msg.selector}`, "success");
    } else if (msg.type === "title") {
      $("cfgTitle").value = msg.selector;
      showStatus($("configStatus"), `Title: ${msg.selector}`, "success");
    } else if (msg.type === "exclude") {
      addExcludeSelector(msg.selector);
      showStatus($("configStatus"), `Exclude: ${msg.selector}`, "success");
    }
    saveState();
  }
});

$("btnSaveConfig").addEventListener("click", async () => {
  const status = $("configStatus");
  const site = $("cfgSite").value.trim();
  if (!site) {
    showStatus(status, "Site name required", "error");
    return;
  }
  try {
    const resp = await fetch(`${API}/configs`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        site,
        name: $("cfgName").value || site,
        chapter_list_selector: $("cfgChapterList").value,
        content_selector: $("cfgContent").value,
        title_selector: $("cfgTitle").value.trim(),
        exclude_selectors: excludeSelectors(),
        pagination_pattern: $("cfgPagination").value.trim(),
        requires_js: $("cfgJs").checked,
      }),
    });
    const data = await resp.json();
    showStatus(status, `Saved config for ${site}`, "success");
    loadSiteList(site); // Pass current site to restore selection
    await saveState(); // Save state after saving config
  } catch (e) {
    showStatus(status, `Error: ${e.message}`, "error");
  }
});

$("btnLoadConfig").addEventListener("click", async () => {
  const status = $("configStatus");
  const site = $("cfgSite").value.trim();
  if (!site) {
    showStatus(status, "Enter site name to load", "error");
    return;
  }
  try {
    const resp = await fetch(`${API}/configs/${site}`);
    const data = await resp.json();
    if (data.error) {
      showStatus(status, data.error, "error");
      return;
    }
    $("cfgName").value = data.name || "";
    $("cfgChapterList").value = data.chapter_list_selector || "";
    $("cfgContent").value = data.content_selector || "";
    $("cfgTitle").value = data.title_selector || "";
    $("cfgExclude").value = (data.exclude_selectors || []).join("\n");
    $("cfgPagination").value = data.pagination_pattern || "";
    $("cfgJs").checked = data.requires_js || false;
    $("crawlJs").checked = data.requires_js || $("crawlJs").checked;
    showStatus(status, `Loaded config for ${site}`, "success");
    await saveState(); // Save state after loading config
  } catch (e) {
    showStatus(status, `Error: ${e.message}`, "error");
  }
});

function scanSettings() {
  return {
    url: $("crawlUrl").value.trim(),
    chapter_list_selector: $("cfgChapterList").value.trim(),
    content_selector: $("cfgContent").value.trim(),
    title_selector: $("cfgTitle").value.trim(),
    exclude_selectors: excludeSelectors(),
    pagination_pattern: $("cfgPagination").value.trim(),
    max_pages: parseInt($("crawlPages").value, 10) || 0,
    requires_js: $("crawlJs").checked || $("cfgJs").checked,
    cdp_url: $("crawlCdpUrl").value.trim(),
  };
}

async function runPreflight(settings = scanSettings()) {
  const {url, chapter_list_selector, content_selector} = settings;
  if (!url || !chapter_list_selector || !content_selector) {
    throw new Error("Cần URL trang truyện và vùng danh sách/nội dung. Với site mới, dùng Phân tích AI hoặc chọn DOM.");
  }

  const domain = new URL(url).hostname;
  const cookies = (await chrome.cookies.getAll({ domain }))
    .map(cookie => `${cookie.name}=${cookie.value}`).join('; ');
  const response = await fetch(`${API}/preview`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({...settings, cookies}),
  });
  const data = await response.json();
  if (!response.ok || data.error) throw new Error(data.error || "HTTP " + response.status);

  const lines = [
    "Preflight: " + (data.valid ? "PASS" : "FAIL"),
    "Links: " + (data.raw_link_count || 0) + " valid, " + (data.selected_dom_link_count || 0) + " DOM matches",
    "Unique URLs: " + (data.unique_url_count || 0) + "; duplicates: " + (data.duplicate_link_count || 0),
    "URL patterns: " + (data.pattern_count || 0),
    "Content matches: " + (data.content_sample_matches || 0) + "/" + (data.samples || []).length + " samples",
    "Title matches: " + (data.title_match_count == null ? "not configured" : (data.title_sample_matches || 0) + "/" + (data.samples || []).length),
    "Exclude DOM matches: " + (data.exclude_match_count || 0),
    "Images in samples: " + (data.image_count || 0),
    "List pages scanned: " + (data.pages_scanned || 0),
  ];
  if ((data.patterns || []).length) lines.push("Patterns: " + data.patterns.join(" | "));
  for (const error of data.errors || []) lines.push("ERROR: " + error);
  for (const warning of data.warnings || []) lines.push("WARNING: " + warning);
  for (const sample of data.samples || []) {
    const title = $("cfgTitle").value.trim() && sample.title ? " -> " + sample.title : "";
    lines.push(sample.name + title + ": " + sample.content_length + " chars, " + sample.image_count + " images");
    lines.push("  " + sample.preview);
  }
  $("configPreview").textContent = lines.join("\n");
  return data;
}

$("btnPreviewConfig").addEventListener("click", async () => {
  const status = $("configStatus");
  showStatus(status, "Running preflight on sample chapters...", "info");
  try {
    const data = await runPreflight();
    showStatus(
      status,
      data.valid
        ? (data.warnings?.length ? "Preflight passed with warnings." : "Preflight passed.")
        : "Preflight failed. Fix the errors before crawling.",
      data.valid ? (data.warnings?.length ? "warning" : "success") : "error",
    );
  } catch (error) {
    showStatus(status, "Preflight error: " + error.message, "error");
  }
});

async function startCurrentChapterJob(testOnly = false) {
  const status = $("crawlStatus");
  const url = $("crawlUrl").value.trim();
  if (!url) {
    showStatus(status, "URL required", "error");
    return;
  }
  const site = crawlSiteFor(url);
  if (!site) {
    showStatus(status, "Enter a site or URL first", "error");
    return;
  }
  
  // Check job đang chạy
  try {
    const data = await chrome.storage.local.get('currentJobId');
    if (data.currentJobId) {
      showStatus(status, `Job ${data.currentJobId} đang chạy, không thể bắt đầu job mới`, "error");
      return;
    }
  } catch (e) {
    console.error('Error checking job:', e);
  }

  showStatus(status, "Getting cookies...", "info");
  
  try {
    const domain = new URL(url).hostname;
    const cookies = await chrome.cookies.getAll({ domain });
    const cookieHeader = cookies.map(c => `${c.name}=${c.value}`).join('; ');
    
    showStatus(status, testOnly ? "Running Test Crawl..." : "Crawling current chapter...", "info");
    const resp = await fetch(`${API}/chapter`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        url,
        site,
        book_title: $("crawlBookTitle").value.trim(),
        chapter_list_selector: $("cfgChapterList").value.trim(),
        content_selector: $("cfgContent").value.trim(),
        title_selector: $("cfgTitle").value.trim(),
        exclude_selectors: excludeSelectors(),
        pagination_pattern: $("cfgPagination").value.trim(),
        output_format: $("crawlFormat").value,
        test_only: testOnly,
        // Preserve a site profile's JavaScript requirement for a current-chapter job.
        requires_js: $("crawlJs").checked || $("cfgJs").checked || undefined,
        delay: 2,
        cookies: cookieHeader,
        cdp_url: $("crawlCdpUrl").value.trim() || undefined,
      }),
    });
    const data = await resp.json();
    if (data.error) {
      showStatus(status, `Error: ${data.error}`, "error");
      return;
    }
    
    // Lưu job_id vào storage
    await chrome.storage.local.set({ currentJobId: data.job_id });
    setDashboardButton(data.job_id);
    renderRetryQueue(data.job_id, []);
    showStatus(
      status,
      `${testOnly ? "Test Crawl" : "Current chapter"} job started: ${data.job_id}`,
      "success",
    );
    if (testOnly) {
      chrome.tabs.create({ url: `${DASHBOARD}/dashboard/${encodeURIComponent(data.job_id)}` });
    }
    pollJob(data.job_id);
  } catch (e) {
    showStatus(status, `Error: ${e.message}`, "error");
  }
}

$("btnTestCrawl").addEventListener("click", () => startCurrentChapterJob(true));
$("btnCurrentChapter").addEventListener("click", () => startCurrentChapterJob(false));

let reviewedPlan = null;

function clearReviewedPlan() {
  reviewedPlan = null;
  $("btnConfirmDownload").hidden = true;
  $("btnConfirmDownload").disabled = true;
  $("scanReview").hidden = true;
}

function showScanReview(data, settings) {
  const pagination = data.pagination || {};
  const stops = {
    complete: "Đã quét đến trang cuối.",
    limit: "Đã đạt giới hạn trang bạn đặt.",
    blocked: "Chưa lấy thêm được chương ở bước " + pagination.next_step + ".",
    no_next_detected: "Không phát hiện trang tiếp theo.",
  };
  const title = $("crawlBookTitle").value.trim() || data.story_title;
  $("scanReview").hidden = false;
  $("scanSummary").textContent = [
    title, data.total_chapters + " chương", data.pages_scanned + " lượt danh sách",
    (data.samples?.length || 0) + " chương mẫu",
  ].filter(Boolean).join(" · ");
  $("scanStop").textContent = stops[pagination.reason] || "Đã quét xong.";
  const details = [];
  if (data.first_chapter) details.push("Đầu: " + data.first_chapter + "\nCuối: " + data.last_chapter);
  if (data.duplicate_link_count) details.push("Link trùng: " + data.duplicate_link_count);
  if (pagination.detail) details.push(pagination.detail);
  if (data.possible_gaps?.length) {
    details.push("Khoảng số chương cần kiểm tra: " + data.possible_gaps
      .map(([first, last]) => first === last ? String(first) : first + "–" + last).join(", "));
  }
  for (const note of [...(data.errors || []), ...(data.warnings || [])]) details.push(note);
  for (const sample of data.samples || []) {
    const page = sample.list_step ? "Trang danh sách " + sample.list_step + " · " : "";
    const title = sample.title && sample.title !== sample.name ? " — " + sample.title : "";
    details.push(page + sample.name + title + " · " + sample.content_length + " ký tự"
      + "\nĐoạn đầu: " + sample.preview + (sample.end_preview ? "\nĐoạn cuối: " + sample.end_preview : ""));
  }
  $("scanSamples").textContent = details.join("\n\n");
  $("scanSamples").closest("details").open = !data.valid || pagination.reason === "blocked" || !!data.possible_gaps?.length;
  if (!data.valid || !data.scan_token) return;
  reviewedPlan = {data, settings};
  const download = $("btnConfirmDownload");
  download.hidden = false;
  download.textContent = (pagination.reason === "blocked" ? "Chỉ tải " : "Tải ") + data.total_chapters + " chương";
}

async function hasRunningCrawl() {
  const {currentJobId} = await chrome.storage.local.get("currentJobId");
  if (!currentJobId) return false;
  showStatus($("crawlStatus"), "Đang có tác vụ crawl: " + currentJobId, "error");
  return true;
}

async function startAllChapters() {
  const status = $("crawlStatus");
  if ($("btnCrawl").disabled) return;
  clearReviewedPlan();
  setCrawlButtonsDisabled(true);
  showStatus(status, "Đang quét danh sách và kiểm tra các chương mẫu…", "info");
  try {
    if (await hasRunningCrawl()) return;
    if (!$("crawlUrl").value.trim()) await useStoryTab();
    const domain = new URL($("crawlUrl").value.trim()).hostname;
    if (!$("cfgChapterList").value.trim() && !$("cfgContent").value.trim()) {
      $("cfgSite").value = domain;
      await autoLoadConfig(domain);
    }
    if ($("cfgSite").value.trim() && $("cfgSite").value.trim().toLowerCase() !== domain) {
      throw new Error("Cấu hình đang thuộc domain khác. Bấm Dùng tab đang mở hoặc chọn cấu hình cho đúng trang.");
    }
    const settings = scanSettings();
    const data = await runPreflight(settings);
    if (JSON.stringify(settings) !== JSON.stringify(scanSettings())) {
      throw new Error("Cấu hình đã thay đổi trong lúc quét. Hãy quét lại.");
    }
    showScanReview(data, settings);
    if (!data.valid) {
      showStatus(status, data.errors?.join(" ") || "Chưa xác nhận được nội dung chương mẫu.", "error");
    } else if (data.pagination?.reason === "blocked") {
      showStatus(status, "Danh sách có thể chưa đủ. Quét lại hoặc chỉ tải phần đã tìm được.", "warning");
    } else if (reviewedPlan) {
      showStatus(status, "Đã kiểm tra xong. Có thể xem mẫu trước khi xác nhận tải.", "success");
    }
  } catch (error) {
    showStatus(status, error.message, "error");
  } finally {
    setCrawlButtonsDisabled(false);
  }
}

async function downloadReviewedChapters() {
  const status = $("crawlStatus");
  const plan = reviewedPlan;
  if (!plan || $("btnCrawl").disabled) return;
  if (JSON.stringify(plan.settings) !== JSON.stringify(scanSettings())) {
    clearReviewedPlan();
    showStatus(status, "URL hoặc cấu hình đã đổi. Hãy quét lại.", "warning");
    return;
  }
  setCrawlButtonsDisabled(true);
  let started = false;
  try {
    if (await hasRunningCrawl()) return;
    const domain = new URL(plan.settings.url).hostname;
    const cookies = await chrome.cookies.getAll({domain});
    const response = await fetch(API + "/crawl", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({
        ...plan.settings,
        site: domain,
        scan_token: plan.data.scan_token,
        accept_partial: plan.data.pagination?.reason === "blocked",
        book_title: $("crawlBookTitle").value.trim() || plan.data.story_title,
        output_format: $("crawlFormat").value,
        delay: 2,
        cookies: cookies.map(cookie => cookie.name + "=" + cookie.value).join("; "),
        cdp_tabs: Math.max(1, Math.min(5, Number.parseInt($("crawlCdpTabs").value, 10) || 3)),
      }),
    });
    const data = await response.json();
    if (!response.ok || !data.job_id) {
      if (response.status === 409) clearReviewedPlan();
      throw new Error(data.error || "Chưa bắt đầu được tác vụ tải.");
    }
    await chrome.storage.local.set({currentJobId: data.job_id});
    started = true;
    setDashboardButton(data.job_id);
    renderRetryQueue(data.job_id, []);
    showStatus(status, "Đang tải " + plan.data.total_chapters + " chương đã quét…", "info");
    pollJob(data.job_id);
  } catch (error) {
    showStatus(status, error.message, "error");
  } finally {
    if (!started) setCrawlButtonsDisabled(false);
  }
}

async function useStoryTab() {
  const [tab] = await chrome.tabs.query({active: true, currentWindow: true});
  if (!tab?.url || !/^https?:/.test(tab.url)) throw new Error("Hãy mở trang danh sách chương trước.");
  await applyPanelRoute({section: "crawl", tabId: tab.id});
}

$("btnUseStoryTab").addEventListener("click", async () => {
  try {
    clearReviewedPlan();
    await useStoryTab();
  } catch (error) {
    showStatus($("crawlStatus"), error.message, "error");
  }
});
$("btnCrawl").addEventListener("click", () => startAllChapters());
$("btnConfirmDownload").addEventListener("click", () => downloadReviewedChapters());
for (const id of ["crawlUrl", "cfgChapterList", "cfgContent", "cfgTitle", "cfgExclude", "cfgPagination",
                  "crawlPages", "crawlJs", "cfgJs", "crawlCdpUrl"]) {
  $(id).addEventListener("input", clearReviewedPlan);
  $(id).addEventListener("change", clearReviewedPlan);
}

// Disable/enable crawl buttons based on job status
function setCrawlButtonsDisabled(disabled) {
  const testBtn = $("btnTestCrawl");
  const currentBtn = $("btnCurrentChapter");
  const crawlBtn = $("btnCrawl");
  if (testBtn) testBtn.disabled = disabled;
  if (currentBtn) currentBtn.disabled = disabled;
  if (crawlBtn) crawlBtn.disabled = disabled;
  $("btnConfirmDownload").disabled = disabled || !reviewedPlan;
}

async function pollJob(jobId) {
  const status = $("crawlStatus");
  // Disable buttons when job starts
  setCrawlButtonsDisabled(true);
  
  const interval = setInterval(async () => {
    try {
      const resp = await fetch(`${API}/crawl/${jobId}`);
      const data = await resp.json();
      
      if (data.status === "done") {
        clearInterval(interval);
        await chrome.storage.local.remove('currentJobId');
        const skipped = data.skipped_chapters || [];
        showStatus(status, completedCrawlMessage(jobId, skipped, data.completed || 0, data.failed || 0), skipped.length || data.failed ? "warning" : "success");
        renderRetryQueue(jobId, data.retry_queue || []);
        setCancelButton(null);
        // Enable buttons when job completes
        setCrawlButtonsDisabled(false);
      } else if (data.status === "cancelled") {
        clearInterval(interval);
        await chrome.storage.local.remove('currentJobId');
        setCancelButton(null);
        setCrawlButtonsDisabled(false);
        showStatus(status, `Job ${jobId} cancelled. ${data.completed || 0} chapters were saved.`, "warning");
      } else if (data.status && data.status.startsWith("error")) {
        clearInterval(interval);
        await chrome.storage.local.remove('currentJobId');
        setCancelButton(null);
        renderRetryQueue(jobId, data.retry_queue || []);
        
        // Detect Cloudflare error
        if (data.status.includes("Cloudflare")) {
          showStatus(status, `Cloudflare blocked! Visit page in browser first.`, "error");
        } else {
          showStatus(status, `Lỗi: ${data.status}`, "error");
        }
        // Enable buttons when job fails
        setCrawlButtonsDisabled(false);
      } else {
        // Job đang chạy, hiển thị progress
        const progress = data.progress || 0;
        const total = data.total || 0;
        const current = data.current || "";
        const completed = data.completed || 0;
        const skipped = data.skipped || 0;
        const failed = data.failed || 0;
        
        if (total > 0) {
          const percent = Math.round((progress / total) * 100);
          const outcomes = `${completed} saved · ${skipped} skipped · ${failed} failed`;
          showStatus(status, `[${progress}/${total}] ${current} (${percent}%)\n${outcomes}`, "info");
        } else {
          showStatus(status, `Đang chạy... ${jobId}`, "info");
        }
      }
    } catch (e) {
      console.error('Poll error:', e);
    }
  }, 2000);
}

const panelReady = (async () => {
  // Restore state first
  await restoreState();
  
  // Check if we have saved state
  const data = await chrome.storage.local.get('popupState');
  const hasSavedState = data.popupState && data.popupState.crawlUrl;
  
  // Only auto-detect from current tab if no saved state
  if (!hasSavedState) {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    if (tab && tab.url) {
      $("crawlUrl").value = tab.url;
      try {
        const hostname = new URL(tab.url).hostname;
        $("cfgSite").value = hostname;
        await autoLoadConfig(hostname);
      } catch {}
    }
  }
  
  // Check picked element từ storage
  try {
    const pickedData = await chrome.storage.local.get('pickedElement');
    if (pickedData.pickedElement) {
      const { selector, type } = pickedData.pickedElement;
      if (type === "content") {
        $("cfgContent").value = selector;
        showStatus($("configStatus"), `Picked content: ${selector}`, "success");
      } else if (type === "list") {
        $("cfgChapterList").value = selector;
        showStatus($("configStatus"), `Picked chapter list: ${selector}`, "success");
      } else if (type === "title") {
        $("cfgTitle").value = selector;
        showStatus($("configStatus"), `Picked title: ${selector}`, "success");
      } else if (type === "exclude") {
        addExcludeSelector(selector);
        showStatus($("configStatus"), `Picked exclude: ${selector}`, "success");
      }
      // Xóa sau khi đã đọc
      await chrome.storage.local.remove('pickedElement');
      await saveState(); // Save the picked element
    }
  } catch (e) {
    console.error('Error reading storage:', e);
  }
  
  // Check job đang chạy
  try {
    const jobData = await chrome.storage.local.get('currentJobId');
    if (jobData.currentJobId) {
      const jobId = jobData.currentJobId;
      setDashboardButton(jobId);
      const resp = await fetch(`${API}/crawl/${jobId}`);
      const job = await resp.json();
      
      if (job.status === "running" || job.status === "cancelling" || job.status === "starting") {
        showStatus($("crawlStatus"), `Job đang chạy: ${jobId}`, "info");
        // Disable buttons when job is running
        setCrawlButtonsDisabled(true);
        pollJob(jobId);
      } else {
        // Job đã xong hoặc lỗi, xóa khỏi storage
        await chrome.storage.local.remove('currentJobId');
        setDashboardButton(jobId);
        setCancelButton(null);
        if (job.status === "done") {
          const skipped = job.skipped_chapters || [];
          showStatus($("crawlStatus"), completedCrawlMessage(jobId, skipped, job.completed || 0, job.failed || 0), skipped.length || job.failed ? "warning" : "success");
          renderRetryQueue(jobId, job.retry_queue || []);
        } else if (job.status && job.status.startsWith("error")) {
          renderRetryQueue(jobId, job.retry_queue || []);
          showStatus($("crawlStatus"), `Job ${jobId} bị lỗi: ${job.status}`, "error");
        } else if (job.status === "cancelled") {
          showStatus($("crawlStatus"), `Job ${jobId} cancelled.`, "warning");
        }
      }
    }
  } catch (e) {
    console.error('Error checking job:', e);
  }
  
  checkServer();
})();

async function watchPanelRoutes() {
  const {id} = await chrome.windows.getCurrent();
  const key = "wtePanelRoute:" + id;
  let lastRoute;
  const apply = async (route) => {
    if (!route || route === lastRoute) return;
    lastRoute = route;
    await panelReady;
    await applyPanelRoute(route);
  };
  chrome.storage.onChanged.addListener((changes, area) => {
    if (area === "session" && changes[key]) apply(changes[key].newValue).catch(console.error);
  });
  const { [key]: route } = await chrome.storage.session.get(key);
  await apply(route);
}
watchPanelRoutes().catch(console.error);

async function autoLoadConfig(site) {
  try {
    const resp = await fetch(`${API}/configs/${site}`);
    const data = await resp.json();
    if (!data.error) {
      $("cfgName").value = data.name || "";
      $("cfgChapterList").value = data.chapter_list_selector || "";
      $("cfgContent").value = data.content_selector || "";
      $("cfgTitle").value = data.title_selector || "";
      $("cfgExclude").value = (data.exclude_selectors || []).join("\n");
      $("cfgPagination").value = data.pagination_pattern || "";
      $("cfgJs").checked = data.requires_js || false;
      $("crawlJs").checked = data.requires_js || $("crawlJs").checked;
      showStatus($("configStatus"), `Auto-loaded config for ${site}`, "success");
      await saveState(); // Save state after auto-loading config
    }
  } catch {}
}
