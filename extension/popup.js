const API = "http://localhost:5000/api";

function $(id) { return document.getElementById(id); }

function showStatus(el, msg, type) {
  el.textContent = msg;
  el.className = `status show ${type}`;
}

function hideStatus(el) {
  el.className = "status";
}

// State management
async function saveState() {
  try {
    const state = {
      activeTab: document.querySelector('.tab.active')?.dataset.tab || 'config',
      crawlUrl: $("crawlUrl").value,
      crawlSite: $("crawlSite").value,
      crawlPages: $("crawlPages").value,
      crawlCdpUrl: $("crawlCdpUrl").value,
      crawlJs: $("crawlJs").checked,
      cfgSite: $("cfgSite").value,
      cfgName: $("cfgName").value,
      cfgChapterList: $("cfgChapterList").value,
      cfgContent: $("cfgContent").value,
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
      if (state.crawlPages) $("crawlPages").value = state.crawlPages;
      if (state.crawlCdpUrl) $("crawlCdpUrl").value = state.crawlCdpUrl;
      if (state.crawlJs !== undefined) $("crawlJs").checked = state.crawlJs;
      
      // Restore config form
      if (state.cfgSite) $("cfgSite").value = state.cfgSite;
      if (state.cfgName) $("cfgName").value = state.cfgName;
      if (state.cfgChapterList) $("cfgChapterList").value = state.cfgChapterList;
      if (state.cfgContent) $("cfgContent").value = state.cfgContent;
      if (state.cfgPagination) $("cfgPagination").value = state.cfgPagination;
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

// Auto-save state when inputs change
const inputFields = ['crawlUrl', 'crawlSite', 'crawlPages', 'crawlCdpUrl', 
                     'cfgSite', 'cfgName', 'cfgChapterList', 'cfgContent', 'cfgPagination'];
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
    }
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
        pagination_pattern: $("cfgPagination").value || "page={n}",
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
    $("cfgPagination").value = data.pagination_pattern || "";
    $("cfgJs").checked = data.requires_js || false;
    showStatus(status, `Loaded config for ${site}`, "success");
    await saveState(); // Save state after loading config
  } catch (e) {
    showStatus(status, `Error: ${e.message}`, "error");
  }
});

$("btnTestCrawl").addEventListener("click", async () => {
  const status = $("crawlStatus");
  const url = $("crawlUrl").value.trim();
  if (!url) {
    showStatus(status, "URL required", "error");
    return;
  }
  const site = $("crawlSite").value;
  if (!site) {
    showStatus(status, "Please select site config", "error");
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
    
    showStatus(status, "Testing 1 page...", "info");
    const resp = await fetch(`${API}/crawl`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        url,
        site,
        max_pages: 1,
        requires_js: $("crawlJs").checked,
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
    showStatus(status, `Test job started: ${data.job_id}`, "success");
    pollJob(data.job_id);
  } catch (e) {
    showStatus(status, `Error: ${e.message}`, "error");
  }
});

$("btnCrawl").addEventListener("click", async () => {
  const status = $("crawlStatus");
  const url = $("crawlUrl").value.trim();
  if (!url) {
    showStatus(status, "URL required", "error");
    return;
  }
  const site = $("crawlSite").value;
  if (!site) {
    showStatus(status, "Please select site config", "error");
    return;
  }
  const maxPages = parseInt($("crawlPages").value) || 0;
  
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
    
    showStatus(status, "Starting crawl...", "info");
    const resp = await fetch(`${API}/crawl`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        url,
        site,
        max_pages: maxPages,
        requires_js: $("crawlJs").checked,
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
    showStatus(status, `Job started: ${data.job_id}`, "success");
    pollJob(data.job_id);
  } catch (e) {
    showStatus(status, `Error: ${e.message}`, "error");
  }
});

// Disable/enable crawl buttons based on job status
function setCrawlButtonsDisabled(disabled) {
  const testBtn = $("btnTestCrawl");
  const crawlBtn = $("btnCrawl");
  if (testBtn) testBtn.disabled = disabled;
  if (crawlBtn) crawlBtn.disabled = disabled;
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
        showStatus(status, `Job ${jobId} hoàn thành!`, "success");
        // Enable buttons when job completes
        setCrawlButtonsDisabled(false);
      } else if (data.status && data.status.startsWith("error")) {
        clearInterval(interval);
        await chrome.storage.local.remove('currentJobId');
        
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
        
        if (total > 0) {
          const percent = Math.round((progress / total) * 100);
          showStatus(status, `[${progress}/${total}] ${current} (${percent}%)`, "info");
        } else {
          showStatus(status, `Đang chạy... ${jobId}`, "info");
        }
      }
    } catch (e) {
      console.error('Poll error:', e);
    }
  }, 2000);
}

(async () => {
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
  } else {
    // If we have saved state, still try to auto-load config for the saved site
    const savedSite = $("cfgSite").value;
    if (savedSite) {
      await autoLoadConfig(savedSite);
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
      const resp = await fetch(`${API}/crawl/${jobId}`);
      const job = await resp.json();
      
      if (job.status === "running" || job.status === "starting") {
        showStatus($("crawlStatus"), `Job đang chạy: ${jobId}`, "info");
        // Disable buttons when job is running
        setCrawlButtonsDisabled(true);
        pollJob(jobId);
      } else {
        // Job đã xong hoặc lỗi, xóa khỏi storage
        await chrome.storage.local.remove('currentJobId');
        if (job.status === "done") {
          showStatus($("crawlStatus"), `Job ${jobId} đã hoàn thành!`, "success");
        } else if (job.status && job.status.startsWith("error")) {
          showStatus($("crawlStatus"), `Job ${jobId} bị lỗi: ${job.status}`, "error");
        }
      }
    }
  } catch (e) {
    console.error('Error checking job:', e);
  }
  
  checkServer();
})();

async function autoLoadConfig(site) {
  try {
    const resp = await fetch(`${API}/configs/${site}`);
    const data = await resp.json();
    if (!data.error) {
      $("cfgName").value = data.name || "";
      $("cfgChapterList").value = data.chapter_list_selector || "";
      $("cfgContent").value = data.content_selector || "";
      $("cfgPagination").value = data.pagination_pattern || "";
      $("cfgJs").checked = data.requires_js || false;
      showStatus($("configStatus"), `Auto-loaded config for ${site}`, "success");
      await saveState(); // Save state after auto-loading config
    }
  } catch {}
}
