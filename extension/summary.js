const pageHost = document.getElementById("pageHost");
document.getElementById("openLibrary").addEventListener("click", () => chrome.tabs.create({url: "http://localhost:5000/dashboard"}));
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
  .then(response => { serverInfo.textContent = response.ok ? "Công cụ tải đã sẵn sàng." : "Công cụ tải chưa sẵn sàng."; })
  .catch(() => { serverInfo.textContent = "Hãy mở backend trên máy rồi thử lại."; });

chrome.storage.local.get("currentJobId").then(({currentJobId}) => {
  jobInfo.textContent = currentJobId ? "Đang theo dõi lượt tải: " + currentJobId : "Chưa có truyện đang tải.";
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
