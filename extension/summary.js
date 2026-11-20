const pageHost = document.getElementById("pageHost");
const serverInfo = document.getElementById("serverInfo");
const jobInfo = document.getElementById("jobInfo");
let windowId = null;

chrome.tabs.query({active: true, currentWindow: true}).then(([tab]) => {
  windowId = tab?.windowId ?? null;
  const url = tab?.url && new URL(tab.url);
  pageHost.textContent = url && ["https:", "http:"].includes(url.protocol)
    ? url.hostname : "Chưa mở trang truyện.";
}).catch(() => { pageHost.textContent = "Không đọc được tab hiện tại."; });

fetch("http://localhost:5000/api/health", {signal: AbortSignal.timeout(2500)})
  .then(response => { serverInfo.textContent = response.ok ? "Server đang chạy." : "Server chưa sẵn sàng."; })
  .catch(() => { serverInfo.textContent = "Chưa kết nối được server."; });

chrome.storage.local.get("currentJobId").then(({currentJobId}) => {
  jobInfo.textContent = currentJobId ? "Tác vụ crawl: " + currentJobId : "Chưa có tác vụ crawl đang theo dõi.";
});

document.getElementById("openPanel").addEventListener("click", async () => {
  try {
    if (windowId === null) throw new Error("Window unavailable");
    await chrome.sidePanel.open({windowId});
    window.close();
  } catch {
    document.getElementById("openStatus").textContent = "Chưa mở được bảng thao tác.";
  }
});
