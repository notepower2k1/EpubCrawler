const API = "http://localhost:5000/api";
const DASHBOARD = API.replace(/\/api$/, "");
let reviewedPlan = null;
let samplePreview = null;
let crawlBusy = false;
function showBookCover() {
  const url = $("crawlCover").value;
  $("coverChoice").hidden = !url;
  if (url) $("bookCoverPreview").src = url;
  else $("bookCoverPreview").removeAttribute("src");
}
function setStoryAddress(url, previous = $("crawlUrl").value) {
  if (previous && previous !== url) {
    for (const key of ["crawlBookTitle","crawlAuthor","crawlCover"]) $(key).value = "";
    showBookCover();
  }
  $("crawlUrl").value = url;
  $("crawlUrl").dataset.story = url;
}
$("crawlUrl").addEventListener("input", event => setStoryAddress(event.target.value,event.target.dataset.story));
$("removeBookCover").onclick = () => {
  $("crawlCover").value = "";
  showBookCover();
  saveState();
};

function updateGuide() {
  const readyList = !!$("cfgChapterList").value.trim();
  const readyContent = !!$("cfgContent").value.trim();
  $("setupSummary").textContent = readyList && readyContent
    ? "Đã có cách lấy danh sách và nội dung. Bấm “Tìm và kiểm tra các chương” để kiểm tra truyện này."
    : "Website này chưa đủ thiết lập. Bấm “Thiết lập bằng AI” để AI tìm " + (!readyList && !readyContent ? "danh sách chương và nội dung." : !readyList ? "danh sách chương." : "nội dung chương.");
  $("btnSetupAi").textContent = readyList && readyContent ? "Nhờ AI kiểm tra lại thiết lập" : "Thiết lập bằng AI";
  $("btnSetupAi").className = readyList && readyContent ? "btn btn-outline" : "btn btn-primary";
  window.refreshAiWizard?.();
  for (const [field, target] of [["cfgChapterList", "pickedListState"], ["cfgContent", "pickedContentState"], ["cfgTitle", "pickedTitleState"]]) {
    $(target).textContent = $(field).value.trim() ? "Đã chọn. Có thể chọn lại nếu bản đọc thử chưa đúng." : "Chưa chọn.";
  }
  $("pickedExcludeState").textContent = excludeSelectors().length
    ? "Đã chọn " + excludeSelectors().length + " quy tắc bỏ phần thừa." : "Chưa bỏ phần nào (không bắt buộc).";
  if (reviewedPlan && JSON.stringify(reviewedPlan.settings) !== JSON.stringify(scanSettings())) clearReviewedPlan();
  if (samplePreview && samplePreview.settings !== JSON.stringify(scanSettings())) {
    samplePreview = null;
    $("sampleApproved").checked = false;
    if ($("sampleDialog").open) $("sampleDialog").close();
  }
  const hasSample = !!samplePreview;
  $("sampleApproved").disabled = !hasSample || crawlBusy;
  $("btnReadSample").hidden = !hasSample;
  $("btnTestCrawl").disabled = crawlBusy || !reviewedPlan;
  $("sampleStatus").textContent = hasSample ? "Bản đọc thử đã sẵn sàng. Xem xong, đánh dấu xác nhận bên dưới."
    : reviewedPlan && crawlBusy ? "Đang tạo bản đọc thử. Nội dung sẽ tự mở khi sẵn sàng."
    : reviewedPlan ? "Danh sách đã kiểm tra. Bấm “Tạo bản đọc thử đầy đủ” để xem một chương." : "Hãy kiểm tra danh sách ở bước 2 trước.";
  $("btnConfirmDownload").disabled = crawlBusy || !reviewedPlan || !hasSample || !$("sampleApproved").checked;
  $("downloadHint").textContent = $("sampleApproved").checked && reviewedPlan
    ? "Đã xác nhận nội dung. Bạn có thể bắt đầu tải các chương trong danh sách."
    : "Kiểm tra danh sách và xác nhận bản đọc thử để bắt đầu tải.";
}

function openSample() {
  if (!samplePreview) return;
  const dialog = $("sampleDialog");
  $("sampleTitle").textContent = samplePreview.chapter.title || samplePreview.chapter.name || "Bản đọc thử";
  if (!dialog.open) dialog.showModal();
  const frame = document.createElement("iframe");
  frame.id = "sampleFrame";
  frame.title = "Nội dung chương đọc thử";
  frame.setAttribute("sandbox", "");
  $("sampleFrame").replaceWith(frame);
  frame.srcdoc = '<!doctype html><html lang="vi"><meta charset="utf-8"><style>html,body{background:white;color:#1f2937}body{font:18px/1.8 Arial,"Noto Sans",sans-serif;max-width:50rem;margin:24px auto;padding:0 16px;overflow-wrap:anywhere}img{max-width:100%;height:auto}</style><body>' + samplePreview.content_html + '</body></html>';
}

async function showSampleJob(jobId, settings) {
  const response = await fetch(API + "/crawl/" + jobId + "/chapters/0");
  const data = await response.json();
  if (!response.ok || data.chapter?.status !== "success" || !data.content_html?.trim()) {
    throw new Error("Chưa có nội dung đọc thử. Hãy chọn lại vùng nội dung rồi thử lại.");
  }
  if (settings !== JSON.stringify(scanSettings())) return;
  samplePreview = {...data, settings};
  $("sampleApproved").checked = false;
  updateGuide();
  openSample();
}

function $(id) { return document.getElementById(id); }
$("btnLibrary").addEventListener("click", () => chrome.tabs.create({url: DASHBOARD + "/dashboard"}));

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
          showStatus($('crawlStatus'), "Đã yêu cầu dừng. Công cụ đang hoàn tất chương đang tải…", "warning");
        } catch (error) {
          button.disabled = false;
          showStatus($('crawlStatus'), `Chưa dừng được: ${error.message}`, "error");
        }
      }
    : null;
}

function completedCrawlMessage(jobId, skippedChapters = [], completed = 0, failed = 0) {
  const summary = `${completed} chương đã lưu${failed ? `, ${failed} lỗi` : ""}`;
  if (!skippedChapters.length) return `Đã xong: ${summary}. Bấm “Xem tiến trình / lấy file” để lấy sách.`;
  const urls = skippedChapters.map(chapter => `${chapter.name}: ${chapter.url}`).join('\n');
  return `Đã xong: ${summary}, ${skippedChapters.length} chương chưa lấy được. Có thể thử lại bên dưới.\n${urls}`;
}

async function retryQueuedChapters(jobId, urls = []) {
  const status = $("crawlStatus");
  try {
    showStatus(status, "Đang tải lại các chương chưa lấy được…", "info");
    const resp = await fetch(`${API}/crawl/${jobId}/retry`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ urls }),
    });
    const data = await resp.json();
    if (data.error) {
      showStatus(status, `Chưa thực hiện được: ${data.error}`, "error");
      return;
    }
    $("retryQueue").className = "result-box retry-queue";
    await chrome.storage.local.set({ currentJobId: jobId });
    setDashboardButton(jobId);
    pollJob(jobId);
  } catch (e) {
    showStatus(status, `Chưa thực hiện được: ${e.message}`, "error");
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
  heading.textContent = `Chương cần thử lại (${queue.length})`;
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
  retrySelected.textContent = "Tải lại chương đã chọn";
  retrySelected.addEventListener("click", () => {
    const urls = [...container.querySelectorAll("input:checked")].map(input => input.value);
    if (!urls.length) {
      showStatus($("crawlStatus"), "Hãy chọn ít nhất một chương để tải lại.", "error");
      return;
    }
    retryQueuedChapters(jobId, urls);
  });
  const retryAll = document.createElement("button");
  retryAll.className = "btn btn-success";
  retryAll.textContent = "Thử lại tất cả";
  retryAll.addEventListener("click", () => retryQueuedChapters(jobId));
  actions.append(retrySelected, retryAll);
  container.appendChild(actions);
  container.className = "result-box retry-queue show";
}

// State management
async function saveState() {
  updateGuide();
  try {
    const state = {
      activeTab: document.querySelector('.tab.active')?.dataset.tab || 'crawl',
      crawlUrl: $("crawlUrl").value,
      crawlSite: $("crawlSite").value,
      crawlBookTitle: $("crawlBookTitle").value,
      crawlAuthor: $("crawlAuthor").value,
      crawlCover: $("crawlCover").value,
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
      
      // Always open the guided flow; explicit widget routes can select another section.
      
      // Restore crawl form
      if (state.crawlUrl) setStoryAddress(state.crawlUrl);
      $("crawlAuthor").value = state.crawlAuthor || "";
      $("crawlCover").value = state.crawlCover || "";
      showBookCover();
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
    if (!resp.ok) throw new Error("Công cụ tải chưa sẵn sàng");
    if (resp.ok) {
      $("serverDot").classList.add("online");
      $("serverStatus").textContent = "Công cụ tải đã sẵn sàng";
      // Restore selected site from state
      const data = await chrome.storage.local.get('popupState');
      const selectedSite = data.popupState?.crawlSite || null;
      loadSiteList(selectedSite);
    }
  } catch {
    $("serverDot").classList.remove("online");
    $("serverStatus").textContent = "Chưa kết nối. Mở backend rồi bấm “Kiểm tra kết nối lại” trong mục Kết nối.";
  }
}

async function loadSiteList(selectedValue = null) {
  try {
    const resp = await fetch(`${API}/configs`);
    const data = await resp.json();
    const select = $("crawlSite");
    select.innerHTML = '<option value="">Tự nhận diện theo địa chỉ truyện</option>';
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
    document.querySelectorAll(".tab").forEach(item => item.setAttribute("aria-pressed", String(item === tab)));
    saveState(); // Save active tab
  });
});

function selectPanelSection(section) {
  const tab = [...document.querySelectorAll(".tab")].find(tab => tab.dataset.tab === section);
  tab?.click();
}

function openAiSetup() {
  window.dispatchEvent(new Event("wteAiWizardOpen"));
  selectPanelSection("ai");
}
$("btnSetupAi").addEventListener("click", openAiSetup);

document.querySelectorAll("[data-section]").forEach(button => {
  button.addEventListener("click", () => selectPanelSection(button.dataset.section));
});
document.querySelectorAll("[data-pick]").forEach(button => {
  button.addEventListener("click", async () => {
    try {
      const [tab] = await chrome.tabs.query({active: true, currentWindow: true});
      if (!tab?.id || !/^https?:/.test(tab.url || "")) throw new Error("Hãy mở trang truyện trước khi chọn vùng.");
      const domain = new URL(tab.url).hostname;
      if ($("cfgSite").value && $("cfgSite").value !== domain) throw new Error("Trang đang mở khác website truyện. Hãy quay lại đúng website rồi chọn vùng.");
      $("cfgSite").value = domain;
      if (button.dataset.pick === "list") setStoryAddress(tab.url);
      await saveState();
      const response = await chrome.tabs.sendMessage(tab.id, {action: "wteStartPicker", type: button.dataset.pick});
      if (!response?.ok) throw new Error("Chưa bật được chế độ chọn.");
      showStatus($("pickStatus"), "Bây giờ bấm vào vùng tương ứng trên trang truyện bên cạnh. Xác nhận trên trang khi vùng tô sáng đúng.", "info");
    } catch (error) {
      showStatus($("pickStatus"), error.message + " Nếu trang vừa mở từ trước, hãy tải lại trang truyện và thử lại.", "error");
    }
  });
});
$("btnCheckServer").addEventListener("click", checkServer);
$("btnReadSample").addEventListener("click", openSample);
$("closeSample").addEventListener("click", () => $("sampleDialog").close());
$("sampleApproved").addEventListener("change", updateGuide);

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
  const existingUrl = $("crawlUrl").value.trim();
  let existingHost = "";
  try { existingHost = existingUrl ? new URL(existingUrl).hostname : ""; } catch {}
  const shouldUpdateUrl = Boolean(route.updateUrl) || !existingUrl || existingHost !== url.hostname;
  if (route.section === "crawl" || route.section === "ai") {
    if (shouldUpdateUrl) {
      const storyUrl = new URL(url);
      if (!route.currentChapter && ["mongtruyen.com", "www.mongtruyen.com"].includes(storyUrl.hostname)) {
        storyUrl.searchParams.delete("chuong");
      }
      setStoryAddress(storyUrl.href);
      $("crawlSite").value = "";
    }
  }
  if (route.section === "ai") {
    $("aiDomPanel").open = false;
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
const inputFields = ['crawlUrl', 'crawlSite', 'crawlBookTitle', 'crawlAuthor', 'crawlPages', 'crawlFormat', 'crawlCdpUrl', 'crawlCdpTabs',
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
      showStatus($("configStatus"), "Đã chọn nội dung. Quay lại tải truyện để kiểm tra bản đọc thử.", "success");
    } else if (msg.type === "list") {
      $("cfgChapterList").value = msg.selector;
      showStatus($("configStatus"), "Đã chọn danh sách chương. Tiếp theo, mở một chương để chọn nội dung.", "success");
    } else if (msg.type === "title") {
      $("cfgTitle").value = msg.selector;
      showStatus($("configStatus"), "Đã chọn tiêu đề chương.", "success");
    } else if (msg.type === "exclude") {
      addExcludeSelector(msg.selector);
      showStatus($("configStatus"), "Đã thêm phần cần bỏ. Hãy tạo lại bản đọc thử để kiểm tra.", "success");
    }
    saveState();
  }
});

$("btnSaveConfig").addEventListener("click", async () => {
  const status = $("configStatus");
  const site = $("cfgSite").value.trim();
  if (!site) {
    showStatus(status, "Hãy lấy địa chỉ tab đang mở ở bước 1 để xác định website.", "error");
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
    showStatus(status, `Đã lưu cách chọn cho ${site}. Quay lại các bước tải truyện để kiểm tra.`, "success");
    loadSiteList(site); // Pass current site to restore selection
    await saveState(); // Save state after saving config
  } catch (e) {
    showStatus(status, `Chưa thực hiện được: ${e.message}`, "error");
  }
});

$("btnLoadConfig").addEventListener("click", async () => {
  const status = $("configStatus");
  const site = $("cfgSite").value.trim();
  if (!site) {
    showStatus(status, "Hãy nhập tên miền website để đọc lại thiết lập.", "error");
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
    showStatus(status, `Đã đọc thiết lập cho ${site}.`, "success");
    await saveState(); // Save state after loading config
  } catch (e) {
    showStatus(status, `Chưa thực hiện được: ${e.message}`, "error");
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
    throw new Error("Chưa đủ thiết lập. Bấm “Thiết lập bằng AI” ở bước 2 để tìm danh sách chương và nội dung.");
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
  showStatus(status, "Đang kiểm tra các chương mẫu…", "info");
  try {
    const data = await runPreflight();
    showStatus(
      status,
      data.valid
        ? (data.warnings?.length ? "Đã kiểm tra. Có lưu ý trong phần chi tiết." : "Thiết lập hoạt động trên các chương mẫu.")
        : "Chưa lấy đúng chương mẫu. Chọn lại vùng rồi thử lại.",
      data.valid ? (data.warnings?.length ? "warning" : "success") : "error",
    );
  } catch (error) {
    showStatus(status, "Chưa kiểm tra được: " + error.message, "error");
  }
});

async function startCurrentChapterJob(testOnly = false) {
  if (crawlBusy || (testOnly && !reviewedPlan)) return;
  if (testOnly) {
    samplePreview = null;
    $("sampleApproved").checked = false;
    updateGuide();
  }
  const sampleSettings = JSON.stringify(scanSettings());
  const status = $("crawlStatus");
  const url = $("crawlUrl").value.trim();
  if (!url) {
    showStatus(status, "Hãy nhập địa chỉ truyện hoặc lấy địa chỉ tab đang mở.", "error");
    return;
  }
  const site = crawlSiteFor(url);
  if (!site) {
    showStatus(status, "Hãy chọn trang truyện trước.", "error");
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

  showStatus(status, "Đang chuẩn bị tải…", "info");
  setCrawlButtonsDisabled(true);
  let started = false;
  try {
    const domain = new URL(url).hostname;
    const cookies = await chrome.cookies.getAll({ domain });
    const cookieHeader = cookies.map(c => `${c.name}=${c.value}`).join('; ');
    
    showStatus(status, testOnly ? "Đang tạo bản đọc thử đầy đủ…" : "Đang tải chương này…", "info");
    const resp = await fetch(`${API}/chapter`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        url,
        site,
        book_title: $("crawlBookTitle").value.trim(),
        author: $("crawlAuthor").value.trim(), cover_url: $("crawlCover").value,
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
    if (!resp.ok || !data.job_id) {
      showStatus(status, `Chưa thực hiện được: ${data.error}`, "error");
      return;
    }
    
    // Lưu job_id vào storage
    await chrome.storage.local.set({ currentJobId: data.job_id });
    setDashboardButton(data.job_id);
    renderRetryQueue(data.job_id, []);
    showStatus(
      status,
      testOnly ? "Đang tạo bản đọc thử. Nội dung sẽ tự mở khi sẵn sàng." : "Đang tải chương. Trang theo dõi tiến trình sẽ tự mở.",
      "success",
    );
    started = true;
    if (!testOnly) {
      chrome.tabs.create({url: DASHBOARD + "/dashboard/" + encodeURIComponent(data.job_id), active: true})
        .catch(() => showStatus(status, "Đã bắt đầu tải. Bấm Xem tiến trình / lấy file để mở trang quản lý.", "info"));
    }
    pollJob(data.job_id, testOnly ? sampleSettings : null);
  } catch (e) {
    showStatus(status, `Chưa thực hiện được: ${e.message}`, "error");
  } finally {
    if (!started) setCrawlButtonsDisabled(false);
  }
}

$("btnTestCrawl").addEventListener("click", () => startCurrentChapterJob(true));
$("btnCurrentChapter").addEventListener("click", () => startCurrentChapterJob(false));

function clearReviewedPlan() {
  reviewedPlan = null;
  $("btnConfirmDownload").disabled = true;
  $("scanReview").hidden = true;
  $("sampleApproved").checked = false;
  samplePreview = null;
  $("sampleApproved").disabled = true;
  $("btnReadSample").hidden = true;
  if ($("sampleDialog").open) $("sampleDialog").close();
  hideStatus($("scanFeedback"));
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
  if (!$("crawlBookTitle").value.trim() && data.story_title) $("crawlBookTitle").value = data.story_title;
  $("scanReview").hidden = false;
  $("scanSummary").textContent = [
    title, data.total_chapters + " chương", data.pages_scanned + " lượt danh sách",
    (data.samples?.length || 0) + " chương mẫu",
  ].filter(Boolean).join(" · ");
  $("scanStop").textContent = stops[pagination.reason] || "Đã quét xong.";
  $("scanNotices").textContent = [
    data.duplicate_link_count ? "Đã tự bỏ " + data.duplicate_link_count + " liên kết trùng." : "",
    data.possible_gaps?.length ? "Có khoảng số chương cần kiểm tra. Mở chi tiết bên dưới để xem." : "",
    data.warnings?.length ? "Có lưu ý trong chi tiết kiểm tra. Hãy xem cả chương chính và ngoại truyện có đủ chưa." : "",
  ].filter(Boolean).join(" ");
  const list = $("scanChapterList");
  list.replaceChildren();
  for (const chapter of data.chapters || []) {
    const li = document.createElement("li");
    li.textContent = chapter.name || chapter.title || chapter.url;
    list.appendChild(li);
  }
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
  download.textContent = (pagination.reason === "blocked" ? "Chỉ tải " : "Tải ") + data.total_chapters + " chương";
  updateGuide();
}

async function hasRunningCrawl() {
  const {currentJobId} = await chrome.storage.local.get("currentJobId");
  if (!currentJobId) return false;
  showStatus($("crawlStatus"), "Đang tải truyện khác. Hãy đợi hoặc bấm “Dừng tải” trước.", "error");
  return true;
}

async function saveNewSiteConfig(site) {
  const status = $('configSaveStatus');
  if (!$('autoSaveConfig').checked) {
    showStatus(status, "Bạn đã chọn không lưu cấu hình website.", "info");
    return;
  }
  try {
    const check = await fetch(`${API}/configs/${encodeURIComponent(site)}`);
    const existing = check.ok ? await check.json() : null;
    if (!check.ok && check.status !== 404) throw new Error(`HTTP ${check.status}`);
    const config = {
      site,
      name: $('cfgName').value.trim() || site,
      chapter_list_selector: $('cfgChapterList').value.trim(),
      content_selector: $('cfgContent').value.trim(),
      title_selector: $('cfgTitle').value.trim(),
      exclude_selectors: excludeSelectors(),
      pagination_pattern: $('cfgPagination').value.trim(),
      requires_js: $('crawlJs').checked || $('cfgJs').checked,
    };
    const hasExisting = !!existing && !existing.error;
    const keys = ["name", "chapter_list_selector", "content_selector", "title_selector",
      "exclude_selectors", "pagination_pattern", "requires_js"];
    const same = hasExisting && keys.every(key => JSON.stringify(
      existing[key] ?? (key === "exclude_selectors" ? [] : key === "requires_js" ? false : "")) ===
      JSON.stringify(config[key]));
    if (same) {
      showStatus(status, `Đã bắt đầu tải. Cấu hình hiện có của ${site} đã khớp và được giữ nguyên.`, "success");
      return;
    }
    const response = await fetch(`${API}/configs`, {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify(config),
    });
    const result = await response.json();
    if (!response.ok || result.error) throw new Error(result.error || `HTTP ${response.status}`);
    showStatus(status, `Đã bắt đầu tải và lưu cấu hình cho ${site}${hasExisting ? " (đã cập nhật)" : ""}.`, "success");
    await loadSiteList(site);
  } catch (error) {
    showStatus(status, `Tải đã bắt đầu, nhưng chưa lưu được cấu hình: ${error.message}`, "warning");
  }
}

async function startAllChapters() {
  const status = $("scanFeedback");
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
    if (!$("cfgChapterList").value.trim() || !$("cfgContent").value.trim()) {
      openAiSetup();
      showStatus(status, "Hãy thiết lập bằng AI trước, sau đó quay lại kiểm tra danh sách.", "info");
      return;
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
    if (reviewedPlan) $("btnTestCrawl").focus();
  }
}

async function downloadReviewedChapters() {
  const status = $("crawlStatus");
  const plan = reviewedPlan;
  if (!plan || $("btnConfirmDownload").disabled || !samplePreview || !$("sampleApproved").checked) return;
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
        author: $("crawlAuthor").value.trim(), cover_url: $("crawlCover").value,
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
    await saveNewSiteConfig(domain);
    started = true;
    setDashboardButton(data.job_id);
    renderRetryQueue(data.job_id, []);
    showStatus(status, "Đang tải " + plan.data.total_chapters + " chương đã quét…", "info");
    chrome.tabs.create({url: DASHBOARD + "/dashboard/" + encodeURIComponent(data.job_id), active: true})
      .catch(() => showStatus(status, "Đang tải. Bấm Xem tiến trình / lấy file nếu trang tiến trình chưa mở.", "info"));
    pollJob(data.job_id, null, true);
  } catch (error) {
    showStatus(status, error.message, "error");
  } finally {
    if (!started) setCrawlButtonsDisabled(false);
  }
}

async function useStoryTab() {
  const [tab] = await chrome.tabs.query({active: true, currentWindow: true});
  if (!tab?.url || !/^https?:/.test(tab.url)) throw new Error("Hãy mở trang danh sách chương trước.");
  await applyPanelRoute({section: "crawl", tabId: tab.id, updateUrl: true});
}

$("btnUseStoryTab").addEventListener("click", async () => {
  try {
    clearReviewedPlan();
    await useStoryTab();
  } catch (error) {
    showStatus($("crawlStatus"), error.message, "error");
  }
});
$("btnUseChapterTab").addEventListener("click", async () => {
  try {
    const [tab] = await chrome.tabs.query({active: true, currentWindow: true});
    if (!tab?.id || !/^https?:/.test(tab.url || "")) throw new Error("Hãy mở trang đang đọc một chương trước.");
    clearReviewedPlan();
    await applyPanelRoute({section: "crawl", tabId: tab.id, currentChapter: true, updateUrl: true});
    await saveState();
    showStatus($("crawlStatus"), "Đã lấy địa chỉ chương. Bấm “Chỉ tải chương ở địa chỉ trên” để tải chương này.", "info");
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
  crawlBusy = disabled;
  const testBtn = $("btnTestCrawl");
  const currentBtn = $("btnCurrentChapter");
  const crawlBtn = $("btnCrawl");
  if (testBtn) testBtn.disabled = disabled;
  if (currentBtn) currentBtn.disabled = disabled;
  if (crawlBtn) crawlBtn.disabled = disabled;
  $("btnCrawl").textContent = disabled && !reviewedPlan ? "Đang kiểm tra danh sách…" : "Tìm và kiểm tra các chương";
  updateGuide();
}

let trackedJob = null;
$("prepareNext").addEventListener("click", async () => {
  trackedJob = null;
  $("prepareNext").hidden = true;
  await chrome.storage.local.remove("currentJobId");
  clearReviewedPlan();
  setDashboardButton(null);
  setCrawlButtonsDisabled(false);
  showStatus($("crawlStatus"), "Lượt trước vẫn chạy trong thư viện. Mở mục lục truyện tiếp theo rồi lấy địa chỉ tab ở bước 1.", "info");
});

async function pollJob(jobId, sampleSettings = null, fullBook = false) {
  trackedJob = jobId;
  $("prepareNext").hidden = !fullBook;
  const status = $("crawlStatus");
  // Disable buttons when job starts
  setCrawlButtonsDisabled(true);
  
  const interval = setInterval(async () => {
    if (trackedJob !== jobId) return clearInterval(interval);
    try {
      const resp = await fetch(`${API}/crawl/${jobId}`);
      const data = await resp.json();
      
      if (trackedJob !== jobId) return clearInterval(interval);
      if (data.status === "queued") {
        showStatus(status, "Đang chờ đến lượt · Vị trí " + data.queue_position, "info");
        return;
      }
      if (!["running", "starting", "cancelling"].includes(data.status)) $("prepareNext").hidden = true;
      if (data.status === "done") {
        clearInterval(interval);
        await chrome.storage.local.remove('currentJobId');
        const skipped = data.skipped_chapters || [];
        showStatus(status, completedCrawlMessage(jobId, skipped, data.completed || 0, data.failed || 0), skipped.length || data.failed ? "warning" : "success");
        renderRetryQueue(jobId, data.retry_queue || []);
        setCancelButton(null);
        // Enable buttons when job completes
        setCrawlButtonsDisabled(false);
        if (data.test_only && sampleSettings) {
          try {
            await showSampleJob(jobId, sampleSettings);
            showStatus(status, "Đọc thử đã sẵn sàng. Xem nội dung và xác nhận ở bước 3.", "success");
          } catch (error) {
            showStatus(status, error.message, "error");
          }
        }
      } else if (["cancelled", "interrupted"].includes(data.status)) {
        clearInterval(interval);
        await chrome.storage.local.remove('currentJobId');
        setCancelButton(null);
        setCrawlButtonsDisabled(false);
        showStatus(status, `Đã dừng. Đã lưu ${data.completed || 0} chương.`, "warning");
      } else if (data.status && data.status.startsWith("error")) {
        clearInterval(interval);
        await chrome.storage.local.remove('currentJobId');
        setCancelButton(null);
        renderRetryQueue(jobId, data.retry_queue || []);
        
        // Detect Cloudflare error
        if (data.status.includes("Cloudflare")) {
          showStatus(status, "Website yêu cầu xác minh. Mở trang truyện trong trình duyệt, hoàn tất xác minh rồi thử lại.", "error");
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
          const outcomes = `${completed} đã lưu · ${skipped} bỏ qua · ${failed} lỗi`;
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
      setStoryAddress(tab.url);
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
        showStatus($("configStatus"), "Đã chọn nội dung truyện.", "success");
      } else if (type === "list") {
        $("cfgChapterList").value = selector;
        showStatus($("configStatus"), "Đã chọn danh sách chương.", "success");
      } else if (type === "title") {
        $("cfgTitle").value = selector;
        showStatus($("configStatus"), "Đã chọn tiêu đề chương.", "success");
      } else if (type === "exclude") {
        addExcludeSelector(selector);
        showStatus($("configStatus"), "Đã thêm phần cần bỏ.", "success");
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
      
      if (job.status === "queued" || job.status === "running" || job.status === "cancelling" || job.status === "starting") {
        showStatus($("crawlStatus"), `Job đang chạy: ${jobId}`, "info");
        // Disable buttons when job is running
        setCrawlButtonsDisabled(true);
        pollJob(jobId, null, !!job.operation);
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
          showStatus($("crawlStatus"), "Đã dừng tải.", "warning");
        }
      }
    }
  } catch (e) {
    console.error('Error checking job:', e);
  }
  
  updateGuide();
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
  $('autoSaveConfig').checked = false;
  try {
    const resp = await fetch(`${API}/configs/${site}`);
    if (resp.status === 404 && $("cfgSite").value === site) {
      $('autoSaveConfig').checked = true;
      return;
    }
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
      showStatus($("configStatus"), `Đã nhận diện thiết lập của ${site}.`, "success");
      await saveState(); // Save state after auto-loading config
    }
  } catch {}
}
