"""Offline browser regression: .venv/Scripts/python.exe test_guided_ui.py"""
import functools
import json
import tempfile
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from playwright.sync_api import sync_playwright, expect


ROOT = Path(__file__).resolve().parent
CHROME_STUB = """
window.testStorage = {};
window.testListeners = [];
window.sentPick = null;
window.createdTabs = [];
window.removedTabs = [];
window.chrome = {
  runtime: {id: 'test', onMessage: {addListener: fn => testListeners.push(fn)},
    sendMessage: async () => ({ok: true})},
  tabs: {query: async () => [{id: 1, windowId: 1, url: 'https://story.test/book/'}],
    create: async options => {createdTabs.push(options); return {id: createdTabs.length + 10};},
    remove: async id => {removedTabs.push(id);},
    sendMessage: async (id, message) => {window.sentPick = message; return {ok: true};}},
  cookies: {getAll: async () => []},
  windows: {getCurrent: async () => ({id: 1})},
  storage: {
    local: {
      get: async key => ({[key]: structuredClone(testStorage[key])}),
      set: async data => Object.assign(testStorage, structuredClone(data)),
      remove: async key => {delete testStorage[key];}
    },
    session: {get: async () => ({}), set: async () => {}, remove: async () => {}},
    onChanged: {addListener: () => {}}
  }
};
"""


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, *_args):
        pass


def main():
    server = ThreadingHTTPServer(
        ("127.0.0.1", 0), functools.partial(QuietHandler, directory=str(ROOT))
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 390, "height": 844})
            page.add_init_script(CHROME_STUB)
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            downloads = []
            saved_configs = []
            fail_sample = False
            configured_site = True

            def api(route):
                url = route.request.url
                if url.endswith("/health"):
                    data = {"status": "ok"}
                elif url.endswith("/configs"):
                    if route.request.method == "POST":
                        saved_configs.append(route.request.post_data_json)
                        data = {"ok": True}
                    else:
                        data = {"sites": ["story.test"]}
                elif "/configs/" in url:
                    if not configured_site:
                        route.fulfill(status=404, json={"error": "Unknown site"})
                        return
                    data = {"name": "Story", "chapter_list_selector": "#chapters",
                            "content_selector": ".content", "exclude_selectors": []}
                elif url.endswith("/preview"):
                    data = {
                        "valid": True, "scan_token": "reviewed-token",
                        "story_title": "Truyện mẫu", "total_chapters": 2, "pages_scanned": 1,
                        "chapters": [{"name": "Chương 1", "url": "https://story.test/1"},
                                     {"name": "Ngoại truyện 1", "url": "https://story.test/extra"}],
                        "samples": [{"name": "Chương 1", "content_length": 500,
                                     "preview": "Mở đầu", "end_preview": "Kết thúc"}],
                        "pagination": {"reason": "complete"}, "warnings": [], "errors": [],
                    }
                elif url.endswith("/chapter"):
                    data = {"job_id": "sample-job" if route.request.post_data_json["test_only"] else "current-job"}
                elif url.endswith("/current-job"):
                    data = {"status": "done", "completed": 1}
                elif url.endswith("/sample-job/chapters/0"):
                    if fail_sample:
                        route.fulfill(status=500, json={"error": "Read failed"})
                        return
                    data = {"chapter": {"status": "success", "title": "Chương 1"},
                            "content_html": "<p>Nội dung truyện đã bỏ phần thừa.</p>"}
                elif url.endswith("/sample-job"):
                    data = {"status": "done", "test_only": True, "completed": 1}
                elif url.endswith("/crawl") and route.request.method == "POST":
                    downloads.append(route.request.post_data_json)
                    data = {"job_id": "all-job"}
                elif url.endswith("/all-job"):
                    data = {"status": "done", "completed": 2}
                else:
                    raise AssertionError("Unexpected API: " + url)
                route.fulfill(json=data)

            page.route("http://localhost:5000/api/**", api)
            page.goto(f"http://127.0.0.1:{server.server_port}/extension/popup.html")
            expect(page.locator("#setupSummary")).to_contain_text("Đã có cách lấy")
            expect(page.locator("#tab-crawl")).to_be_visible()
            expect(page.locator("#cfgChapterList")).not_to_be_visible()
            expect(page.locator("#btnTestCrawl")).to_be_disabled()
            expect(page.locator("#btnConfirmDownload")).to_be_disabled()
            expect(page.locator("#autoSaveConfig")).not_to_be_checked()
            page.locator("#crawlBookTitle").fill("Tên do người dùng đặt")
            page.locator("#btnCrawl").click()
            expect(page.locator("#scanSummary")).to_contain_text("2 chương")
            expect(page.locator("#scanChapterList li")).to_have_count(2)
            expect(page.locator("#btnConfirmDownload")).to_be_disabled()
            page.locator("#btnTestCrawl").click()
            expect(page.locator("#sampleDialog")).to_be_visible(timeout=10000)
            expect(page.frame_locator("#sampleFrame").locator("body")).to_contain_text("đã bỏ phần thừa")
            sample_body = page.frame_locator("#sampleFrame").locator("body")
            expect(sample_body).to_have_text("Nội dung truyện đã bỏ phần thừa.")
            assert sample_body.evaluate("node => getComputedStyle(node).fontFamily").startswith("Arial")
            assert page.evaluate("createdTabs") == [], "Sample preview must stay in the panel"
            page.locator("#closeSample").click()
            page.locator("#btnReadSample").click()
            expect(page.frame_locator("#sampleFrame").locator("body")).to_contain_text("đã bỏ phần thừa")
            page.locator("#closeSample").click()
            page.locator("#sampleApproved").check()
            expect(page.locator("#btnConfirmDownload")).to_be_enabled()

            # A new picker result must invalidate both the scan and the approved sample.
            page.evaluate("""() => {
                for (const fn of testListeners) fn({
                  action: 'elementPicked', type: 'exclude', selector: '.advert',
                  url: 'https://story.test/book/'
                });
            }""")
            expect(page.locator("#btnConfirmDownload")).to_be_disabled()
            expect(page.locator("#sampleApproved")).not_to_be_checked()
            page.locator("#btnCrawl").click()
            page.locator("#btnTestCrawl").click()
            expect(page.locator("#sampleDialog")).to_be_visible(timeout=10000)
            page.locator("#closeSample").click()
            page.locator("#sampleApproved").check()
            page.locator("#btnConfirmDownload").click()
            page.wait_for_function("testStorage.currentJobId === 'all-job'")
            assert downloads[0]["scan_token"] == "reviewed-token"
            assert downloads[0]["book_title"] == "Tên do người dùng đặt"
            assert downloads[0]["exclude_selectors"] == [".advert"]
            assert saved_configs == [], "An existing site profile must never be overwritten"
            expect(page.locator("#configSaveStatus")).to_contain_text("chọn không lưu")
            page.wait_for_function("createdTabs.some(tab => tab.url.endsWith('/dashboard/all-job') && tab.active)")
            expect(page.locator("#prepareNext")).to_be_visible()
            page.locator("#prepareNext").click()
            page.wait_for_function("!testStorage.currentJobId")
            expect(page.locator("#btnCrawl")).to_be_enabled()
            configured_site = False
            page.locator("#btnCrawl").click()
            page.locator("#btnTestCrawl").click()
            expect(page.locator("#sampleDialog")).to_be_visible(timeout=10000)
            page.locator("#closeSample").click()
            page.locator("#sampleApproved").check()
            page.locator("#autoSaveConfig").check()
            page.locator("#btnConfirmDownload").click()
            page.wait_for_function("testStorage.currentJobId === 'all-job'")
            expect(page.locator("#configSaveStatus")).to_contain_text("lưu cấu hình cho story.test")
            assert len(saved_configs) == 1
            assert saved_configs[0]["chapter_list_selector"] == "#chapters"
            assert saved_configs[0]["content_selector"] == ".content"
            assert "cookies" not in saved_configs[0]
            # Explicit opt-in may update a previously saved profile.
            configured_site = True
            page.locator("#cfgChapterList").evaluate("el => { el.value = '#updated'; }")
            page.evaluate("saveNewSiteConfig('story.test')")
            expect(page.locator("#configSaveStatus")).to_contain_text("đã cập nhật")
            assert len(saved_configs) == 2
            assert saved_configs[1]["chapter_list_selector"] == "#updated"
            assert "cookies" not in saved_configs[1]
            page.locator("#cfgChapterList").evaluate("el => { el.value = '#chapters'; }")
            page.evaluate("chrome.storage.local.remove('currentJobId')")
            fail_sample = True
            page.locator("#btnTestCrawl").click()
            expect(page.locator("#crawlStatus")).to_contain_text("Chưa có nội dung đọc thử", timeout=10000)
            expect(page.locator("#sampleApproved")).to_be_disabled()
            expect(page.locator("#btnConfirmDownload")).to_be_disabled()
            page.locator("#btnCurrentChapter").evaluate("button => button.click()")
            page.wait_for_function("createdTabs.some(tab => tab.url.endsWith('/dashboard/current-job') && tab.active)")
            page.wait_for_function("!testStorage.currentJobId")

            # A first-time user can start selection directly from the panel.
            page.locator(".tab[data-tab=config]").click()
            page.locator("[data-pick=list]").click()
            page.wait_for_function("sentPick?.type === 'list'")
            expect(page.locator("#pickStatus")).to_contain_text("trang truyện bên cạnh")
            page.locator(".tab[data-tab=crawl]").click()
            for width in (320, 390, 768):
                page.set_viewport_size({"width": width, "height": 844})
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), width
            screenshot = Path(tempfile.gettempdir()) / "webtoepub-guided-ui.png"
            page.set_viewport_size({"width": 390, "height": 844})
            page.screenshot(path=str(screenshot), full_page=True)
            assert not errors, errors

            # Exercise the actual content script and its extension message entry point.
            picker = browser.new_page(viewport={"width": 900, "height": 700})
            picker.add_init_script(CHROME_STUB)
            picker.goto(f"http://127.0.0.1:{server.server_port}/extension/summary.html")
            picker.set_content('<h1>Chương 1</h1><div class="content"><p>Nội dung truyện</p></div>')
            picker.add_script_tag(path=str(ROOT / "extension/content.js"))
            picker.evaluate("""() => {
                for (const fn of testListeners)
                  fn({action:'wteStartPicker', type:'content'}, {id:'test'}, () => {});
            }""")
            expect(picker.locator("#wte-picker-banner")).to_contain_text("đoạn chữ")
            picker.locator(".content p").click()
            expect(picker.locator("#wte-confirm-pick")).to_have_text("Dùng vùng này")
            picker.locator("#wte-confirm-pick").click()
            assert picker.evaluate("testStorage.pickedElement.type") == "content"
            # The dashboard still loads, previews chapters, and exposes the final file.
            dashboard = browser.new_page(viewport={"width": 1024, "height": 768})
            dashboard.route("**/dashboard/ui-test", lambda route: route.fulfill(
                path=str(ROOT / "dashboard.html"), content_type="text/html"))
            def dashboard_api(route):
                url = route.request.url
                chapter = {"index": 0, "status": "success", "name": "Chương 1",
                           "title": "Chương 1", "character_count": 500, "image_count": 0}
                if url.endswith("/chapters/0"):
                    data = {"chapter": chapter, "content_html": "<p>Chương đã lưu</p>"}
                elif url.endswith("/chapters"):
                    data = {"items": [chapter]}
                else:
                    data = {"status": "done", "completed": 1, "total": 1, "progress": 1,
                            "config": {"book_title": "Truyện mẫu", "site": "story.test"}}
                route.fulfill(json=data)
            dashboard.route("**/api/**", dashboard_api)
            dashboard.goto(f"http://127.0.0.1:{server.server_port}/dashboard/ui-test")
            dashboard.get_by_role("button", name="Đọc chương", exact=True).click()
            expect(dashboard.frame_locator("#previewFrame").locator("body")).to_contain_text("Chương đã lưu")
            assert dashboard.frame_locator("#previewFrame").locator("body").evaluate(
                "node => getComputedStyle(node).fontFamily").startswith("Arial")
            dashboard.locator("#closePreview").click()
            dashboard.get_by_role("button", name="Đọc chương", exact=True).click()
            expect(dashboard.frame_locator("#previewFrame").locator("body")).to_have_text("Chương đã lưu")
            dashboard.locator("#closePreview").click()
            expect(dashboard.locator("#downloadButton")).not_to_have_class("button primary disabled")
            configured_site = False
            beginner = browser.new_page(viewport={"width": 320, "height": 844})
            beginner.add_init_script(CHROME_STUB)
            beginner.route("http://localhost:5000/api/**", api)
            beginner.goto(f"http://127.0.0.1:{server.server_port}/extension/popup.html")
            expect(beginner.locator("#setupSummary")).to_contain_text("Thiết lập bằng AI")
            expect(beginner.locator("#btnSetupAi")).to_have_class("btn btn-primary")
            beginner.locator("#btnCrawl").click()
            expect(beginner.locator("#tab-ai")).to_be_visible()
            expect(beginner.locator("#aiDomRole")).to_have_value("list")
            expect(beginner.locator("#aiDomPrompt")).not_to_be_visible()
            expect(beginner.locator("#btnAiAnalyzeList")).to_be_disabled()
            expect(beginner.locator("#btnAiAnalyzeChapter")).to_be_disabled()
            expect(beginner.locator("#btnAiContinue")).to_be_disabled()
            beginner.route("https://story.test/cover.png", lambda route: route.abort())
            beginner.evaluate("""() => {
                window.aiCheckState = 'login_required';
                window.aiActions = [];
                window.captures = 0;
                window.storyUrl = 'https://story.test/book/';
                window.aiActive = false;
                chrome.tabs.query = async () => [aiActive
                  ? {id:9, windowId:1, url:'https://chatgpt.com/'}
                  : {id:1, windowId:1, url:storyUrl}];
                chrome.tabs.get = async id => ({id, windowId:1, url:id===1?storyUrl:'https://chatgpt.com/'});
                chrome.tabs.update = async id => { if(id===1) aiActive=false; return {id}; };
                chrome.runtime.sendMessage = async request => {
                  aiActions.push(request.action);
                  if (request.action === 'wteAiCheck') return {ok:true, state:aiCheckState};
                  if (request.action === 'wteAiSubmit') {
                    const chapter = request.prompt.includes('content_selector');
                    window.aiReply = JSON.stringify(chapter
                      ? {request_id:request.requestId, content_selector:'.content', title_selector:'h1'}
                      : {request_id:request.requestId, chapter_list_selector:'#chapters a',
                         book_title:'Truyện mẫu', author:'Tác giả Việt', cover_id:'img0'});
                    aiActive=true;
                    return {ok:true,tabId:9};
                  }
                  if (request.action === 'wteAiRead') return {ok:true,text:aiReply,matchedPrompt:true};
                  return {ok:true};
                };
                chrome.scripting = {executeScript: async request => {
                  if(request.target.tabId!==1) throw new Error('Wrong source tab');
                  if(request.args?.[1]) return [{result:[]}];
                  captures++;
                  if(request.args?.[0]==='chapter') return [{result:{blocks:[{selector_hint:'.content',text_length:600}]}}];
                  const fixture=document.createElement('section');
                  fixture.innerHTML='<meta property="og:image" content="https://story.test/cover.png"><h1>Truyện mẫu</h1><span itemprop="author">Tác giả Việt</span><div id="chapters"><a href="/1">Chương 1</a><a href="/2">Chương 2</a></div>';
                  document.body.append(fixture);
                  try {return [{result:request.func('list')}];} finally {fixture.remove();}
                }};
            }""")
            beginner.locator("#btnAiCheck").click()
            expect(beginner.locator("#aiServiceStatus")).to_contain_text("Cần đăng nhập")
            expect(beginner.locator("#btnAiAnalyzeList")).to_be_disabled()
            assert beginner.evaluate("captures") == 0
            beginner.locator("#btnAiOpen").click()
            expect(beginner.locator("#aiServiceStatus")).to_contain_text("Đã mở ChatGPT")
            beginner.evaluate("aiCheckState = 'unknown'")
            beginner.locator("#btnAiCheck").click()
            expect(beginner.locator("#aiServiceStatus")).to_contain_text("Chưa xác định")
            expect(beginner.locator("#btnAiAnalyzeList")).to_be_disabled()
            beginner.evaluate("aiCheckState = 'ready'")
            beginner.locator("#btnAiCheck").click()
            expect(beginner.locator("#btnAiAnalyzeList")).to_be_enabled()
            # A saved content selector must not count as completing this AI walkthrough.
            beginner.evaluate("document.getElementById('cfgContent').value='.old'; saveState()")
            beginner.locator("#btnAiAnalyzeList").click()
            expect(beginner.locator("#aiListState")).to_contain_text("Đã kiểm tra", timeout=12000)
            expect(beginner.locator("#btnAiAnalyzeChapter")).to_be_enabled()
            expect(beginner.locator("#btnAiContinue")).to_be_disabled()
            assert beginner.evaluate("aiActive") is False
            assert beginner.evaluate("removedTabs") == [9], "Validated list analysis must close its AI tab"
            assert beginner.locator("#cfgContent").input_value() == ".old"
            expect(beginner.locator("#crawlBookTitle")).to_have_value("Truyện mẫu")
            expect(beginner.locator("#crawlAuthor")).to_have_value("Tác giả Việt")
            expect(beginner.locator("#crawlCover")).to_have_value("https://story.test/cover.png")
            beginner.locator("#btnAiAnalyzeChapter").click()
            expect(beginner.locator("#aiDomStatus")).to_contain_text("Bạn vẫn đang ở mục lục")
            expect(beginner.locator("#btnAiContinue")).to_be_disabled()
            assert beginner.evaluate("removedTabs") == [9], "Invalid source must not close any tab"
            beginner.evaluate("storyUrl='https://story.test/book/chapter-1'")
            beginner.locator("#btnAiAnalyzeChapter").click()
            expect(beginner.locator("#aiChapterState")).to_contain_text("Đã kiểm tra", timeout=12000)
            expect(beginner.locator("#btnAiContinue")).to_be_enabled()
            beginner.evaluate("applyPanelRoute({section: 'ai', tabId: 1})")
            expect(beginner.locator("#crawlUrl")).to_have_value("https://story.test/book/")
            expect(beginner.locator("#btnAiContinue")).to_be_enabled()
            assert beginner.evaluate("aiActive") is False
            assert beginner.evaluate("removedTabs") == [9, 9], "Validated chapter analysis must close its AI tab"
            expect(beginner.locator("#aiDomPrompt")).not_to_be_visible()
            beginner.screenshot(path=str(Path(tempfile.gettempdir()) / "webtoepub-ai-wizard.png"), full_page=True)
            beginner.locator("#btnAiContinue").click()
            expect(beginner.locator("#tab-crawl")).to_be_visible()
            expect(beginner.locator("#scanSummary")).to_contain_text("2 chương")
            beginner.locator("#btnSetupAi").click()
            beginner.locator("#aiService").select_option("gemini")
            expect(beginner.locator("#btnAiAnalyzeList")).to_be_disabled()
            expect(beginner.locator("#aiServiceStatus")).to_contain_text("Chưa kiểm tra Gemini")
            beginner.get_by_text("Cần chỉnh lại vùng hoặc bỏ quảng cáo?", exact=True).click()
            beginner.get_by_role("button", name="Hỗ trợ: chọn hoặc sửa vùng bằng chuột", exact=True).click()
            expect(beginner.locator("[data-pick=list]")).to_be_visible()
            expect(beginner.locator("#cfgChapterList")).not_to_be_visible()
            # Test the background's real DOM readiness detector with provider fixtures.
            service = browser.new_page()
            service.add_init_script(CHROME_STUB)
            service.route("https://chatgpt.com/**", lambda route: route.fulfill(body="<html><body></body></html>", content_type="text/html"))
            service.route("https://gemini.google.com/**", lambda route: route.fulfill(body="<html><body></body></html>", content_type="text/html"))
            service.goto("https://chatgpt.com/?temporary-chat=true")
            service.add_script_tag(path=str(ROOT / "extension/background.js"))
            def inspect(markup, provider="chatgpt"):
                service.set_content(markup)
                return service.evaluate("""provider => inspectAiService(
                    new URL(aiProviders[provider].url).origin, aiProviders[provider].composers
                ).state""", provider)
            assert inspect('<button>Log in</button><textarea id="prompt-textarea"></textarea>') == "login_required"
            assert inspect('<textarea id="prompt-textarea"></textarea>') == "unknown"
            assert inspect('<button data-testid="profile-button">Profile</button><textarea id="prompt-textarea"></textarea>') == "ready"
            assert inspect('<button data-testid="profile-button">Profile</button><textarea id="prompt-textarea" disabled></textarea>') == "unknown"
            assert inspect('<button data-testid="profile-button" hidden>Profile</button><textarea id="prompt-textarea"></textarea>') == "unknown"
            service.set_content('<button>Log in</button><textarea id="prompt-textarea"></textarea>')
            service.evaluate("""() => {
                window.serviceCalls = [];
                window.serviceSession = {};
                chrome.tabs.get = async id => ({id, url:location.href, windowId:7, status:'complete'});
                chrome.tabs.create = async options => {serviceCalls.push(options); return {id:2};};
                chrome.storage.session = {
                  get: async key => ({[key]: serviceSession[key]}),
                  set: async values => Object.assign(serviceSession, values),
                  remove: async key => {delete serviceSession[key];}
                };
                chrome.scripting = {executeScript: async ({func, args}) => {
                  serviceCalls.push(func.name);
                  return [{result:func(...args)}];
                }};
            }""")
            checked = service.evaluate("checkAiService({provider:'chatgpt', sourceTabId:1})")
            assert checked["state"] == "login_required"
            # Health checks never fill or submit a message; submission checks auth again.
            assert service.locator("#prompt-textarea").input_value() == ""
            assert service.evaluate("removedTabs") == [], "Login tabs must remain available"
            result = service.evaluate("""submitAiPrompt({
                provider:'chatgpt', sourceTabId:1, requestId:crypto.randomUUID(), prompt:'Private chapter'
            })""")
            assert result["reason"] == "login_required"
            calls = service.evaluate("serviceCalls")
            assert "fillAiComposer" not in calls and "clickAiSend" not in calls
            assert all(call["windowId"] == 7 for call in calls if isinstance(call, dict))
            assert [call["active"] for call in calls if isinstance(call, dict)] == [False, True]
            assert service.locator("#prompt-textarea").input_value() == ""
            service.set_content('<button data-testid="profile-button">Profile</button><textarea id="prompt-textarea"></textarea>')
            checked = service.evaluate("checkAiService({provider:'chatgpt', sourceTabId:1})")
            assert checked["state"] == "ready"
            assert service.evaluate("removedTabs") == [2], "Ready check must close its service tab"
            assert service.evaluate("serviceSession['wteAiService:chatgpt:7']") is None
            service.goto("https://gemini.google.com/app")
            service.add_script_tag(path=str(ROOT / "extension/background.js"))
            assert inspect('<button>Đăng nhập</button>', "gemini") == "login_required"
            assert inspect('<a aria-label="Google Account: Test" href="https://accounts.google.com/SignOutOptions">Account</a><rich-textarea><div contenteditable="true"> </div></rich-textarea>', "gemini") == "ready"
            assert inspect('<rich-textarea><div contenteditable="true"> </div></rich-textarea>', "gemini") == "unknown"
            browser.close()
            print("PASS: guided flow, preview, download, AI readiness/login/unknown, expiry blocking, no-send health check, responsive layout.")
            print("Screenshot:", screenshot)
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
