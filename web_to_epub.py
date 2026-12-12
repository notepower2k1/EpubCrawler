import argparse
import asyncio
import hashlib
import mimetypes
import html as html_lib
import os
import re
import statistics
import sys
import threading
import time
import unicodedata
import uuid
from functools import wraps
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from urllib.parse import urljoin, urlparse, parse_qs, urlencode, urldefrag, urlunparse

sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

import requests
from bs4 import BeautifulSoup, UnicodeDammit
from ebooklib import epub
from playwright_stealth import Stealth

BROWSER_PROFILE_DIR = os.path.join(os.environ.get("WEBTOEPUB_DATA_DIR", os.path.dirname(__file__)), "browser_profile")
TAB_SLOTS = threading.BoundedSemaphore(5)


def single_tab(function):
    @wraps(function)
    def limited(*args, **kwargs):
        with TAB_SLOTS:
            return function(*args, **kwargs)
    return limited


def browser_options():
    executable = os.environ.get("EPUBCRAWLER_BROWSER")
    return {"executable_path": executable} if executable else {}
INITIAL_CONTENT_MIN_CHARS = 500
CONTENT_LENGTH_RATIO = 0.25
CONTENT_WAIT_TIMEOUT_MS = 30_000
CHAPTER_FETCH_ATTEMPTS = 3
LOADING_TEXT_MARKERS = (
    "waiting for content to load",
    "đang tải",
    "bat javascript",
    "bật javascript",
)


def normalize_content_text(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


CHAPTER_NUMBER = re.compile(r"(?<!\w)(?:chương|chapter|chap\.?)\s*#?\s*(\d+)(?![\w]|[.,]\d)", re.IGNORECASE)
ACCESS_NOTICE = re.compile(
    r"^(?:(?:vui lòng|bạn cần|bạn phải|hãy)\s+(?:đăng nhập|mở khóa|mua chương|đăng ký)"
    r"|(?:please\s+)?(?:log in|sign in|subscribe|unlock)(?:\s+(?:to|this|the|for|required)\b)"
    r"|bạn chưa đăng nhập|chương (?:này )?(?:đã (?:bị|được) khóa|đang bị khóa|yêu cầu trả phí)"
    r"|access denied|you (?:must|need to) (?:log in|sign in|subscribe))",
    re.IGNORECASE,
)
LOADING_NOTICE = re.compile(
    r"^(?:đang tải\b|loading(?:\s+chapter|\s+content|[.!…]*$)|waiting for content to load"
    r"|no content found[.!]?$|(?:please\s+)?enable javascript|(?:vui lòng\s+)?bật javascript)",
    re.IGNORECASE,
)


def explicit_chapter_number(label):
    label = unicodedata.normalize("NFC", label or "")
    matches = list(CHAPTER_NUMBER.finditer(label))
    if len(matches) != 1:
        return None
    match = matches[0]
    if re.match(r"\s*(?:[-–—~]|đến\b|to\b)\s*\d", label[match.end():], re.IGNORECASE):
        return None
    return int(match.group(1))


class ChapterContentReview:
    """Check extracted content before publishing it to checkpoints or output."""

    def __init__(self, accepted=()):
        self.fingerprints = {}
        for name, content, url, _title in accepted:
            _, _, fingerprint = self.inspect(content)
            if fingerprint:
                self.fingerprints.setdefault(fingerprint, (url, name))

    @staticmethod
    def inspect(content):
        soup = BeautifulSoup(content, "lxml")
        text = normalize_content_text(unicodedata.normalize("NFC", soup.get_text(" ", strip=True)))
        images = [source for img in soup.find_all("img") if (source := image_source(img))]
        # Chapter headings may differ even when the underlying story body is identical.
        leading_heading = soup.find(["h1", "h2", "h3"])
        if leading_heading:
            heading = normalize_content_text(unicodedata.normalize("NFC", leading_heading.get_text(" ", strip=True)))
            if heading and text.startswith(heading) and explicit_chapter_number(heading) is not None:
                text = text[len(heading):].lstrip()
        fingerprint = None
        if len(text) >= 200 or images:
            data = "\0".join([text, *images]).encode("utf-8")
            fingerprint = hashlib.sha256(data).hexdigest()
        return text, images, fingerprint

    def check(self, index, expected_name, result):
        _name, content, url, title = result
        text, images, fingerprint = self.inspect(content)
        actual_number = explicit_chapter_number(title)
        expected_number = explicit_chapter_number(expected_name)
        duplicate = self.fingerprints.get(fingerprint)
        if len(text) <= 600 and ACCESS_NOTICE.match(text):
            reason = "Trang yêu cầu đăng nhập hoặc mở khóa chương"
        elif len(text) <= 600 and LOADING_NOTICE.match(text):
            reason = "Chỉ lấy được thông báo đang tải hoặc không tìm thấy nội dung"
        elif not text and not images:
            reason = "Không có văn bản hoặc ảnh nội dung"
        elif expected_number is not None and actual_number is not None and expected_number != actual_number:
            reason = f"Sai số chương trong tiêu đề: cần {expected_number}, trang trả về {actual_number}"
        elif duplicate and duplicate[0] != url:
            reason = f"Nội dung trùng với {duplicate[1]}"
        else:
            if fingerprint:
                self.fingerprints.setdefault(fingerprint, (url, expected_name))
            return None
        return {
            "index": index, "name": expected_name, "url": url, "reason": reason,
            "character_count": len(text), "required_minimum": 0, "attempts": 1,
        }


class OrderedChapterResults:
    """Review and checkpoint concurrent fetch results in chapter-list order."""

    def __init__(self, chapters, progress_callback=None, chapter_callback=None, skipped_callback=None):
        self.chapters = chapters
        self.progress_callback = progress_callback
        self.chapter_callback = chapter_callback
        self.skipped_callback = skipped_callback
        self.review = ChapterContentReview()
        self.results = [None] * len(chapters)
        self.skipped = []
        self.pending = {}
        self.next_index = 0
        self.processed = 0

    def record(self, index, result=None, failure=None):
        self.pending[index] = (result, failure)
        while self.next_index in self.pending:
            self.publish(self.next_index, *self.pending.pop(self.next_index))
            self.next_index += 1

    def flush(self):
        for index in sorted(self.pending):
            self.publish(index, *self.pending[index])
        self.pending.clear()

    def publish(self, index, result, failure):
        url, name = self.chapters[index]
        if result is not None:
            failure = self.review.check(index, name, result)
        if failure:
            failure = {"name": name, "url": url, **failure, "index": index}
            self.skipped.append(failure)
            if self.skipped_callback:
                self.skipped_callback(index, failure)
            outcome = "skipped"
        else:
            self.results[index] = result
            if self.chapter_callback:
                self.chapter_callback(index, result)
            outcome = "success"
        self.processed += 1
        if self.progress_callback:
            self.progress_callback(self.processed, len(self.chapters), name, outcome)
        elif failure:
            print(f"[{index + 1}/{len(self.chapters)}] Skipped {name}: {failure['reason']}", flush=True)


def content_minimum(validated_lengths: list[int]) -> int:
    """Return the site-agnostic minimum length for the next chapter."""
    if not validated_lengths:
        return INITIAL_CONTENT_MIN_CHARS
    return max(1, int(statistics.median(validated_lengths) * CONTENT_LENGTH_RATIO))


def validate_content_text(text: str, validated_lengths: list[int]) -> tuple[bool, str, int, int]:
    """Validate chapter text without relying on a site-specific loading selector."""
    normalized = normalize_content_text(text)
    character_count = len(normalized)
    required_minimum = content_minimum(validated_lengths)
    lower_text = normalized.casefold()

    if any(marker.casefold() in lower_text for marker in LOADING_TEXT_MARKERS):
        return False, "loading placeholder detected", character_count, required_minimum
    if character_count < required_minimum:
        return False, "content shorter than required minimum", character_count, required_minimum
    return True, "", character_count, required_minimum


def selected_content_text(html: str, selector: str) -> str:
    soup = BeautifulSoup(html, "lxml")
    return normalize_content_text(" ".join(element.get_text(" ", strip=True) for element in soup.select(selector)))


# Some sites, including mongtruyen.com, render the chapter inside a closed
# Shadow DOM. The page exposes a small bridge for its own reader, but the
# content is intentionally absent from page.content() and normal locators.
SHADOW_CONTENT_SCRIPT = """selector => {
    const host = document.querySelector(selector);
    if (!host || host.id !== "noi_dung_truyen") return null;

    const bridge = window.mtChapterShadow;
    if (!bridge || typeof bridge.querySelectorAll !== "function") {
        return {text: "", html: ""};
    }

    const nodes = Array.from(bridge.querySelectorAll("*"));
    const topLevelNodes = nodes.filter(node => {
        const parent = node.parentElement;
        return parent && parent.classList && parent.classList.contains("chapter-text");
    });

    return {
        text: topLevelNodes.map(node => node.innerText || node.textContent || "").join(" "),
        html: topLevelNodes.map(node => node.outerHTML).join(""),
    };
}"""


def page_selected_content_text(page, selector: str) -> str:
    """Read selected text from normal DOM or a site's exposed Shadow DOM bridge."""
    shadow_content = page.evaluate(SHADOW_CONTENT_SCRIPT, selector) if hasattr(page, "evaluate") else None
    if shadow_content is not None:
        return normalize_content_text(shadow_content.get("text", ""))
    if not hasattr(page, "locator"):
        return selected_content_text(page.content(), selector)

    texts = page.locator(selector).all_inner_texts()
    return normalize_content_text(" ".join(texts))


async def async_page_selected_content_text(page, selector: str) -> str:
    """Async counterpart of page_selected_content_text."""
    shadow_content = await page.evaluate(SHADOW_CONTENT_SCRIPT, selector) if hasattr(page, "evaluate") else None
    if shadow_content is not None:
        return normalize_content_text(shadow_content.get("text", ""))

    texts = await page.locator(selector).all_inner_texts()
    return normalize_content_text(" ".join(texts))


def extract_page_content(
    page,
    selector: str,
    base_url: str,
    title_selector: str = "",
    exclude_selectors=None,
) -> tuple[str, str]:
    """Extract normal DOM content or content rendered in a closed Shadow DOM."""
    html = page.content()
    shadow_content = page.evaluate(SHADOW_CONTENT_SCRIPT, selector) if hasattr(page, "evaluate") else None
    if shadow_content is None:
        return extract_content(
            html,
            selector,
            base_url,
            exclude_selectors=exclude_selectors,
            title_selector=title_selector,
        )

    title = extract_title(html, title_selector)
    wrapped_shadow_html = f"<div id='__wte_shadow_content'>{shadow_content.get('html', '')}</div>"
    _, content = extract_content(
        wrapped_shadow_html,
        "#__wte_shadow_content",
        base_url,
        exclude_selectors=exclude_selectors,
    )
    return title, content


async def async_extract_page_content(
    page,
    selector: str,
    base_url: str,
    title_selector: str = "",
    exclude_selectors=None,
) -> tuple[str, str]:
    """Async counterpart of extract_page_content."""
    html = await page.content()
    shadow_content = await page.evaluate(SHADOW_CONTENT_SCRIPT, selector) if hasattr(page, "evaluate") else None
    if shadow_content is None:
        return extract_content(
            html,
            selector,
            base_url,
            exclude_selectors=exclude_selectors,
            title_selector=title_selector,
        )

    title = extract_title(html, title_selector)
    wrapped_shadow_html = f"<div id='__wte_shadow_content'>{shadow_content.get('html', '')}</div>"
    _, content = extract_content(
        wrapped_shadow_html,
        "#__wte_shadow_content",
        base_url,
        exclude_selectors=exclude_selectors,
    )
    return title, content


def parse_cookies(cookie_str: str, url: str) -> list[dict]:
    if not cookie_str:
        return []
    from urllib.parse import urlparse
    parsed = urlparse(url)
    domain = parsed.hostname
    cookies = []
    for pair in cookie_str.split(";"):
        pair = pair.strip()
        if "=" in pair:
            name, value = pair.split("=", 1)
            cookies.append({
                "name": name.strip(),
                "value": value.strip(),
                "domain": domain,
                "path": "/",
            })
    return cookies


def decode_http_html(response) -> str:
    """Keep valid UTF-8 intact; inspect declared charset only when decoding legacy bytes."""
    try:
        return response.content.decode("utf-8-sig")
    except UnicodeDecodeError:
        declared = re.search(r"charset\s*=\s*[\"']?([^\s;\"']+)", response.headers.get("Content-Type", ""), re.I)
        hints = [declared.group(1)] if declared else []
        decoded = UnicodeDammit(response.content, known_definite_encodings=hints, is_html=True)
        return decoded.unicode_markup or ""


def fetch_page_html(url: str, delay: float = 0, use_js: bool = False, browser_context=None, headless: bool = True, cdp_url: str = None, cookies: str = "") -> str:
    if use_js:
        if cdp_url:
            from playwright.sync_api import sync_playwright
            with sync_playwright() as p:
                browser = p.chromium.connect_over_cdp(cdp_url)
                context = browser.contexts[0] if browser.contexts else browser.new_context()
                page = context.new_page()
                page.goto(url, wait_until="domcontentloaded", timeout=30000)
                try:
                    page.wait_for_load_state("networkidle", timeout=10000)
                except:
                    pass
                if delay > 0:
                    time.sleep(delay)
                html = page.content()
                page.close()
                return html
        else:
            from playwright.sync_api import sync_playwright
            os.makedirs(BROWSER_PROFILE_DIR, exist_ok=True)
            with sync_playwright() as p:
                context = p.chromium.launch_persistent_context(
                    BROWSER_PROFILE_DIR, **browser_options(),
                    headless=headless,
                    viewport={"width": 1920, "height": 1080},
                )
                if cookies:
                    parsed_cookies = parse_cookies(cookies, url)
                    if parsed_cookies:
                        context.add_cookies(parsed_cookies)
                page = context.new_page()
                page.goto(url, wait_until="domcontentloaded", timeout=30000)
                try:
                    page.wait_for_load_state("networkidle", timeout=10000)
                except:
                    pass
                if delay > 0:
                    print(f"Waiting {delay}s for JS content...")
                    time.sleep(delay)
                html = page.content()
                page.close()
                context.close()
            return html
    else:
        headers = {"User-Agent": "Mozilla/5.0"}
        if cookies:
            headers["Cookie"] = cookies
        resp = requests.get(url, headers=headers, timeout=30)
        resp.raise_for_status()
        if delay > 0:
            print(f"Waiting {delay}s...")
            time.sleep(delay)
            resp = requests.get(url, headers=headers, timeout=30)
            resp.raise_for_status()
        return decode_http_html(resp)


def normalize_exclude_selectors(exclude_selectors) -> list[str]:
    if not exclude_selectors:
        return []
    if isinstance(exclude_selectors, str):
        exclude_selectors = re.split(r"[\n,]+", exclude_selectors)
    return [str(selector).strip() for selector in exclude_selectors if str(selector).strip()]


def sanitize_content_html(html_content: str, exclude_selectors=None) -> str:
    selectors = normalize_exclude_selectors(exclude_selectors)
    if not selectors:
        return html_content

    soup = BeautifulSoup(f"<div id='__wte_clean_root'>{html_content}</div>", "lxml")
    root = soup.select_one("#__wte_clean_root")
    if not root:
        return html_content
    for selector in selectors:
        try:
            targets = root.select(selector)
        except Exception as exc:
            print(f"Warning: invalid exclude selector '{selector}': {exc}", file=sys.stderr)
            continue
        for target in targets:
            target.decompose()
    return "".join(str(child) for child in root.contents)


def extract_title(html: str, title_selector: str = "") -> str:
    soup = BeautifulSoup(html, "lxml")
    if title_selector:
        try:
            for element in soup.select(title_selector):
                title = normalize_content_text(element.get_text(" ", strip=True))
                if title:
                    return title
        except Exception as exc:
            print(f"Warning: invalid title selector '{title_selector}': {exc}", file=sys.stderr)
    title_tag = soup.find("title")
    return title_tag.get_text(strip=True) if title_tag else "Untitled"


def chapter_output_name(chapter_name: str, title: str, title_selector: str = "") -> str:
    return title.strip() if title_selector and title and title.strip() else chapter_name


def extract_content(
    html: str,
    selector: str,
    base_url: str,
    exclude_selectors=None,
    title_selector: str = "",
) -> tuple[str, str]:
    soup = BeautifulSoup(html, "lxml")
    title = extract_title(html, title_selector)
    elements = soup.select(selector)
    if not elements:
        print(f"Warning: selector '{selector}' matched 0 elements", file=sys.stderr)
        return title, "<p>No content found.</p>"
    exclude_list = normalize_exclude_selectors(exclude_selectors)
    parts = []
    for el in elements:
        for exclude_selector in exclude_list:
            try:
                for element in el.select(exclude_selector):
                    element.decompose()
            except Exception as exc:
                print(f"Warning: invalid exclude selector '{exclude_selector}': {exc}", file=sys.stderr)
        for img in el.find_all("img"):
            src = img.get("src")
            if src:
                img["src"] = urljoin(base_url, src)
        for a in el.find_all("a"):
            href = a.get("href")
            if href:
                a["href"] = urljoin(base_url, href)
        parts.append(str(el))
    return title, "\n".join(parts)


def download_image(url: str) -> bytes | None:
    try:
        resp = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
        resp.raise_for_status()
        return resp.content
    except Exception:
        return None


def download_image_asset(url: str, referer: str = "") -> tuple[bytes, str, str] | None:
    try:
        headers = {"User-Agent": "Mozilla/5.0"}
        if referer:
            headers["Referer"] = referer
        resp = requests.get(url, headers=headers, timeout=20)
        resp.raise_for_status()
        media_type = resp.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
        if not media_type.startswith("image/"):
            media_type = mimetypes.guess_type(url.split("?", 1)[0])[0] or "image/jpeg"
        extension = mimetypes.guess_extension(media_type) or os.path.splitext(url.split("?", 1)[0])[1] or ".jpg"
        if extension == ".jpe":
            extension = ".jpg"
        return resp.content, media_type, extension
    except Exception as exc:
        print(f"Warning: image download failed for {url}: {exc}", file=sys.stderr)
        return None


def image_source(img) -> str:
    for attr in ("data-src", "data-original", "data-lazy-src", "data-url"):
        value = (img.get(attr) or "").strip()
        if value and not value.startswith("data:"):
            return value
    for attr in ("data-srcset", "srcset"):
        value = (img.get(attr) or "").strip()
        if value:
            return value.split(",")[-1].strip().split(" ", 1)[0]
    picture = img.find_parent("picture")
    if picture:
        source = picture.find("source")
        if source and source.get("srcset"):
            return source["srcset"].split(",")[-1].strip().split(" ", 1)[0]
    value = (img.get("src") or "").strip()
    return value if value and not value.startswith("data:") else ""


def embed_images(book, soup: BeautifulSoup, base_url: str, image_cache: dict[str, str]) -> None:
    for img in soup.find_all("img"):
        source = image_source(img)
        if not source:
            continue
        image_url = urljoin(base_url, source)
        if not image_url.startswith(("http://", "https://")):
            continue
        file_name = image_cache.get(image_url)
        if not file_name:
            asset = download_image_asset(image_url, base_url)
            if not asset:
                img.decompose()
                continue
            data, media_type, extension = asset
            digest = hashlib.sha256(data).hexdigest()
            file_name = image_cache.get(digest)
            if not file_name:
                file_name = f"images/img_{digest[:20]}{extension}"
                book.add_item(epub.EpubItem(uid=f"image_{digest}", file_name=file_name,
                                           media_type=media_type, content=data))
                image_cache[digest] = file_name
            image_cache[image_url] = file_name
        img["src"] = file_name
        for attr in ("srcset", "data-src", "data-original", "data-lazy-src", "data-url", "data-srcset"):
            img.attrs.pop(attr, None)


def write_epub_atomically(output: str, book) -> None:
    """Write an EPUB completely before replacing the previous export file."""
    target = os.path.abspath(output)
    directory = os.path.dirname(target)
    temporary = os.path.join(directory, f".{uuid.uuid4().hex}.epub.tmp")
    try:
        epub.write_epub(temporary, book, {"raise_exceptions": True})
        os.replace(temporary, target)
    except OSError as exc:
        try:
            if os.path.exists(temporary):
                os.remove(temporary)
        except OSError:
            pass
        raise RuntimeError(
            f"Could not replace '{target}'. Close any app that has the EPUB open, then retry. ({exc})"
        ) from exc


def apply_book_info(book, info):
    info = info or {}
    book.add_author(info.get("author") or "WebNovelCrawler")
    url = info.get("cover_url") or ""
    if not url.startswith(("http://", "https://")):
        return
    asset = download_image_asset(url, info.get("source_url") or info.get("url", ""))
    if asset:
        data = asset[0]
        extension = next((ext for prefix, ext in [(b"\x89PNG\r\n\x1a\n","png"),(b"\xff\xd8\xff","jpg"),
                                                  (b"GIF87a","gif"),(b"GIF89a","gif")] if data.startswith(prefix)), None)
        if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
            extension = "webp"
        if extension and len(data) <= 10 * 1024 * 1024:
            book.set_cover("images/cover." + extension, data)
            book.guide.append({"type":"cover", "title":"Ảnh bìa", "href":"cover.xhtml"})
            return True
    print("Không lấy được bìa hợp lệ, tiếp tục xuất EPUB không bìa.", file=sys.stderr)


def create_epub_single(title: str, html_content: str, base_url: str, output: str, exclude_selectors=None, book_info=None):
    html_content = sanitize_content_html(html_content, exclude_selectors)
    book = epub.EpubBook()
    book.set_identifier(str(uuid.uuid4()))
    book.set_title(title)
    book.set_language("en")

    soup = BeautifulSoup(html_content, "lxml")
    embed_images(book, soup, base_url, {})

    style = epub.EpubItem(
        uid="style",
        file_name="style/default.css",
        media_type="text/css",
        content=b'body { font-family: Arial, "Noto Sans", sans-serif; line-height: 1.8; } img { max-width: 100%; }',
    )
    book.add_item(style)

    chapter = epub.EpubHtml(title=title, file_name="chapter_1.xhtml", lang="en")
    chapter.content = f"<html><head><link rel='stylesheet' href='style/default.css'/></head><body>{str(soup)}</body></html>"
    book.add_item(chapter)

    has_cover = apply_book_info(book, book_info)
    book.toc = [chapter]
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    book.spine = (["cover"] if has_cover else []) + ["nav", chapter]

    write_epub_atomically(output, book)
    print(f"Saved: {output}")


def is_cloudflare_challenge(html: str, required_selector: str = "") -> bool:
    """Detect an actual challenge page, not merely Cloudflare scripts in normal HTML."""
    if not html:
        return False

    soup = BeautifulSoup(html, "lxml")
    if required_selector:
        try:
            selected = soup.select(required_selector)
        except Exception:
            selected = []
        if selected and any(element.get_text(" ", strip=True) for element in selected):
            return False

    title = soup.title.get_text(" ", strip=True).casefold() if soup.title else ""
    body = soup.body.get_text(" ", strip=True) if soup.body else ""
    normalized_body = normalize_content_text(body).casefold()
    if "just a moment" in title or "performing security verification" in title:
        return True
    if "performing security verification" in normalized_body:
        return True
    return "challenges.cloudflare.com" in html and len(normalized_body) < 1000


def select_chapter_link_elements(soup, selector: str):
    """Return anchors selected directly or nested inside a picked container."""
    links = []
    seen = set()
    for element in soup.select(selector):
        candidates = [element] if element.name == "a" else element.select("a[href]")
        for link in candidates:
            if not link.get("href") or id(link) in seen:
                continue
            seen.add(id(link))
            links.append(link)
    return links


CHAPTER_PAGINATION_CONTROL = r"""selector => {
    const pagerSelector = 'nav[aria-label*="pag" i], nav[aria-label*="trang" i], .pagination, .pager, [class*="pagination"]';
    const controls = [...document.querySelectorAll('a, button, [role="button"]')];
    const selected = [...document.querySelectorAll(selector)];
    const lastChapter = selected.at(-1);
    const available = control => {
        if (!control.getClientRects().length || getComputedStyle(control).visibility !== 'visible'
            || control.closest('[disabled], [aria-disabled="true"], .disabled, [hidden], [aria-hidden="true"]')
            || control.closest('#wte-widget, header, footer, aside, [id*="comment" i], [class*="comment" i]')
            || control.matches('[target]:not([target="_self"]), [download], button[type="submit"]')
            || (control.closest('form') && control.matches('button:not([type="button"])'))) return false;
        const href = control.getAttribute('href');
        if (!href || href.startsWith('#') || /^javascript:\s*void\(\s*0\s*\)\s*;?\s*$/i.test(href)) return true;
        try { return new URL(href, location.href).origin === location.origin; }
        catch { return false; }
    };
    const rank = control => {
        if (!available(control)) return 0;
        const label = (control.getAttribute('aria-label') || control.getAttribute('title') || control.innerText || '')
            .replace(/\s+/g, ' ').trim();
        const pager = control.closest(pagerSelector);
        if (control.matches('[rel~="next"]')) return 5;
        if (/^(?:tải|xem|hiện)(?: thêm)?(?: \d+)? chương(?: tiếp theo)?$|^load (?:more|next) chapters$/i.test(label)) return 4;
        if (/^(?:next page|trang (?:tiếp(?: theo)?|sau))$/i.test(label)) return 4;
        if (!pager && lastChapter && /^(?:load more|tải thêm|xem thêm)$/i.test(label)
            && lastChapter.compareDocumentPosition(control) & Node.DOCUMENT_POSITION_FOLLOWING
            && Math.abs(control.getBoundingClientRect().top - lastChapter.getBoundingClientRect().bottom) < 350) return 2;
        if (!pager) return 0;
        if (/^(?:next|tiếp(?: theo)?|sau|load more|tải thêm|xem thêm|[›»→])$/i.test(label)) return 3;
        const current = pager.querySelector('[aria-current="page"], .active, .current');
        const number = current?.textContent.trim();
        return /^\d+$/.test(number || '') && /^\d+$/.test(label) && +label === +number + 1 ? 2 : 0;
    };
    return controls.map(control => ({control, rank: rank(control)}))
        .filter(candidate => candidate.rank > 0).sort((a, b) => b.rank - a.rank)[0]?.control || null;
}"""


CHAPTER_URL_PROBE = r"""([selector, seen]) => {
    const known = new Set(seen);
    return [...document.querySelectorAll(selector)].some(node => {
        const links = node.matches('a[href]') ? [node] : [...node.querySelectorAll('a[href]')];
        return links.some(link => {
            if (!link.textContent.trim() || !/^https?:/.test(link.href)) return false;
            const url = new URL(link.href);
            url.hash = '';
            return !known.has(url.href);
        });
    });
}"""


def scan_browser_pagination(context, start_url, selector, max_pages, report, cancel_event, status=None):
    """Follow actual browser controls and require a new chapter URL after each action."""
    from playwright.sync_api import TimeoutError as PlaywrightTimeout

    page = context.new_page()
    snapshots = []

    def finish(reason, detail=""):
        if status is not None:
            status.update(reason=reason, next_step=len(snapshots) + 1, detail=detail)
        return snapshots
    seen = set()
    start = urlparse(start_url)
    try:
        page.goto(start_url, wait_until="domcontentloaded", timeout=30000)
        try:
            page.wait_for_function(CHAPTER_URL_PROBE, arg=[selector, []], timeout=12000)
        except PlaywrightTimeout:
            pass
        while True:
            if cancel_event and cancel_event.is_set():
                raise RuntimeError("Crawl cancelled")
            current = urlparse(page.url)
            if (current.scheme, current.netloc) != (start.scheme, start.netloc):
                raise RuntimeError("Automatic pagination left the story website")
            html = page.content()
            if is_cloudflare_challenge(html, selector):
                raise RuntimeError("Cloudflare blocking the chapter list")
            soup = BeautifulSoup(html, "lxml")
            new_urls = set()
            for anchor in select_chapter_link_elements(soup, selector):
                url = urldefrag(urljoin(page.url, anchor.get("href", ""))).url
                if url in seen:
                    anchor.decompose()
                elif urlparse(url).scheme in {"http", "https"} and anchor.get_text(strip=True):
                    new_urls.add(url)
            if not new_urls:
                raise RuntimeError("Automatic pagination could not verify new chapter links")
            snapshots.append((page.url, str(soup)))
            seen.update(new_urls)
            report(f"Automatic pagination: step {len(snapshots)}, {len(new_urls)} new chapter links")
            if max_pages and len(snapshots) >= max_pages:
                return finish("limit")
            if len(snapshots) >= 500:
                raise RuntimeError("Automatic pagination exceeded 500 steps; set a page limit to export a subset")

            handle = page.evaluate_handle(CHAPTER_PAGINATION_CONTROL, arg=selector)
            try:
                control = handle.as_element()
                if control:
                    report("Automatic pagination: clicking next/load-more control")
                    try:
                        control.click(timeout=6000)
                    except PlaywrightTimeout:
                        if status is not None:
                            return finish("blocked", "Could not click the pagination control")
                        raise RuntimeError("Could not click the pagination control")
                else:
                    report("Automatic pagination: checking for infinite scroll")
                    page.evaluate("window.scrollBy(0, document.documentElement.scrollHeight)")
                try:
                    page.wait_for_function(CHAPTER_URL_PROBE, arg=[selector, list(seen)],
                                           timeout=10000 if control else 3500)
                except PlaywrightTimeout:
                    if control:
                        if status is not None:
                            return finish("blocked", "Pagination control did not produce new chapter links")
                        raise RuntimeError("Pagination control did not produce new chapter links")
                    report("Automatic pagination: no further chapter links detected")
                    return finish("no_next_detected")
            finally:
                handle.dispose()
    finally:
        page.close()


@single_tab
def get_all_pagination_pages(
    base_url: str,
    use_js: bool = False,
    max_pages: int = 0,
    browser_context=None,
    chapter_list_selector: str = 'a[href*="chuong="]',
    cookies: str = "",
    pagination_pattern: str = "",
    log_callback=None,
    cancel_event=None,
    pagination_status=None,
) -> list[tuple[str, str]]:
    """Load all chapter-list pages for query and path-based pagination schemes."""
    def report(message: str) -> None:
        if log_callback:
            log_callback(message)

    def scan_automatically(url: str):
        if browser_context:
            return scan_browser_pagination(
                browser_context, url, chapter_list_selector, max_pages, report, cancel_event, pagination_status
            )
        from playwright.sync_api import sync_playwright

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True, **browser_options())
            try:
                context = browser.new_context(user_agent="Mozilla/5.0")
                if cookies:
                    context.add_cookies(parse_cookies(cookies, url))
                return scan_browser_pagination(
                    context, url, chapter_list_selector, max_pages, report, cancel_event, pagination_status
                )
            finally:
                browser.close()

    parsed = urlparse(base_url)
    params = parse_qs(parsed.query)
    page_param = next((key for key in params if "page" in key.lower()), None)
    pattern = (pagination_pattern or "").strip()

    # A configured query pattern can be used even when the starting URL has no
    # ?page=... parameter. Path patterns such as trang-{n} are handled below.
    query_pattern_key = None
    if not page_param and "{n}" in pattern:
        pattern_query = pattern.lstrip("?")
        if "=" in pattern_query and "/" not in pattern_query.split("=", 1)[0]:
            query_pattern_key = pattern_query.split("=", 1)[0].strip()
            page_param = query_pattern_key

    req_headers = {"User-Agent": "Mozilla/5.0"}
    if cookies:
        req_headers["Cookie"] = cookies

    stealth = Stealth() if use_js else None

    def page_url(page_num: int) -> str:
        if page_param:
            page_params = dict(params)
            page_params[page_param] = [str(page_num)]
            return urlunparse(
                (
                    parsed.scheme,
                    parsed.netloc,
                    parsed.path,
                    parsed.params,
                    urlencode(page_params, doseq=True),
                    "",
                )
            )

        if not pattern or "{n}" not in pattern:
            return base_url

        formatted = pattern.format(n=page_num)
        if pattern.startswith("?") or ("=" in pattern and "/" not in pattern.split("=", 1)[0]):
            query_params = dict(params)
            key = pattern.lstrip("?").split("=", 1)[0].strip()
            query_params[key] = [str(page_num)]
            return urlunparse(
                (
                    parsed.scheme,
                    parsed.netloc,
                    parsed.path,
                    parsed.params,
                    urlencode(query_params, doseq=True),
                    "",
                )
            )

        # Strip an existing /trang-N/ (or equivalent) from the starting URL
        # so Crawl All can be started while the browser is on any list page.
        clean_pattern = pattern.strip("/")
        pattern_regex = re.escape(clean_pattern).replace(r"\{n\}", r"\d+")
        path_without_slashes = parsed.path.strip("/")
        match = re.match(rf"^(.*?)/?{pattern_regex}$", path_without_slashes)
        if match:
            parent = match.group(1).strip("/")
            root_path = f"/{parent}/" if parent else "/"
        else:
            root_path = parsed.path or "/"
            if not root_path.endswith("/"):
                root_path += "/"

        page_path = formatted.strip("/")
        if page_num == 1:
            target_path = root_path
        else:
            target_path = f"{root_path}{page_path}/"
        return urlunparse(
            (parsed.scheme, parsed.netloc, target_path, parsed.params, parsed.query, "")
        )

    def load_html(url: str) -> str:
        if not use_js:
            response = requests.get(url, headers=req_headers, timeout=30)
            if response.status_code != 200:
                return ""
            html = decode_http_html(response)
        elif browser_context:
            page = browser_context.new_page()
            try:
                stealth.apply_stealth_sync(page)
                page.goto(url, wait_until="domcontentloaded", timeout=60000)
                try:
                    page.wait_for_load_state("networkidle", timeout=10000)
                except Exception:
                    pass
                try:
                    page.wait_for_selector(chapter_list_selector, timeout=15000)
                except Exception:
                    pass
                html = page.content()
            finally:
                page.close()
        else:
            from playwright.sync_api import sync_playwright

            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(headless=True, **browser_options())
                context = browser.new_context()
                page = context.new_page()
                try:
                    stealth.apply_stealth_sync(page)
                    page.goto(url, wait_until="domcontentloaded", timeout=60000)
                    try:
                        page.wait_for_load_state("networkidle", timeout=10000)
                    except Exception:
                        pass
                    try:
                        page.wait_for_selector(chapter_list_selector, timeout=15000)
                    except Exception:
                        pass
                    html = page.content()
                finally:
                    browser.close()

        if is_cloudflare_challenge(html, chapter_list_selector):
            raise RuntimeError(
                f"Cloudflare blocking at {url}; open the page in the connected browser first"
            )
        return html

    is_mongtruyen = parsed.hostname in {"mongtruyen.com", "www.mongtruyen.com"}
    has_pagination = bool(is_mongtruyen or page_param or (pattern and "{n}" in pattern))
    if not has_pagination:
        return scan_automatically(base_url)

    pages = []
    page_num = 1
    empty_pages = 0
    seen_page_signatures = set()
    seen_chapter_urls = set()
    ajax_story_id = None
    ajax_total_pages = None
    stop_reason = "no_next_detected"
    while True:
        if cancel_event and cancel_event.is_set():
            raise RuntimeError("Crawl cancelled")
        if ajax_total_pages is not None and page_num > ajax_total_pages:
            stop_reason = "complete"
            break
        if max_pages > 0 and len(pages) >= max_pages:
            print(f"  Reached max pages limit ({max_pages})", flush=True)
            report(f"Stopped at max pages limit: {max_pages}")
            stop_reason = "limit"
            break

        new_url = page_url(page_num)
        print(f"  Checking page {page_num}: {new_url}", flush=True)
        report(f"Checking list page {page_num}: {new_url}")
        if cancel_event and cancel_event.is_set():
            raise RuntimeError("Crawl cancelled")
        if ajax_story_id:
            endpoint = urljoin(base_url, "/sources/ajax/load-chapters.php")
            fields = {"page": str(page_num), "id_truyen": ajax_story_id}
            report(f"Loading list page {page_num} via Mộng Truyện AJAX")
            if browser_context:
                response = browser_context.request.post(endpoint, multipart=fields, timeout=30000)
                try:
                    if not response.ok:
                        raise RuntimeError(f"Mộng Truyện AJAX page {page_num}: HTTP {response.status}")
                    fragment = response.text()
                finally:
                    response.dispose()
            else:
                response = requests.post(
                    endpoint,
                    headers={**req_headers, "Referer": new_url},
                    files={name: (None, value) for name, value in fields.items()},
                    timeout=30,
                )
                response.raise_for_status()
                fragment = decode_http_html(response)
            html = f'<div id="result-danh-sach-chuong">{fragment}</div>'
        else:
            html = load_html(new_url)
        soup = BeautifulSoup(html, "lxml")
        if is_mongtruyen and page_num == 1:
            for script in soup.find_all("script"):
                source = script.get_text()
                if "/sources/ajax/load-chapters.php" not in source:
                    continue
                story_id = re.search(r"""\.append\(\s*['"]id_truyen['"]\s*,\s*['"]?(\d+)['"]?\s*\)""", source)
                total_pages = re.search(r"\bconst\s+totalPages\s*=\s*(\d+)\s*;", source)
                if not story_id or not total_pages:
                    raise RuntimeError("Could not read Mộng Truyện AJAX pagination metadata")
                ajax_story_id = story_id.group(1)
                ajax_total_pages = int(total_pages.group(1))
                break
        chapter_links = select_chapter_link_elements(soup, chapter_list_selector)
        page_signature = tuple(
            urljoin(new_url, link.get("href", ""))
            for link in chapter_links
            if link.get("href")
        )
        if ajax_story_id and page_num > 1 and not (set(page_signature) - seen_chapter_urls):
            if pagination_status is not None:
                pagination_status.update(reason="blocked", next_step=page_num, detail="Expected AJAX page had no new links")
                return pages
            raise RuntimeError(f"Mộng Truyện AJAX page {page_num} returned no new chapter links")
        if page_signature and page_signature in seen_page_signatures:
            if page_num == 2:
                report("Page URL repeated the first list; trying browser pagination")
                return scan_automatically(page_url(1))
            print(f"    Repeated chapter page detected; stopping at page {page_num}", flush=True)
            report(f"Repeated chapter page; stopped at page {page_num}")
            break
        new_chapter_urls = set(page_signature) - seen_chapter_urls
        if page_signature and not new_chapter_urls:
            if page_num == 2:
                report("Page URL added no chapters; trying browser pagination")
                return scan_automatically(page_url(1))
            print(f"    No new chapter links detected; stopping at page {page_num}", flush=True)
            report(f"No new chapter links; stopped at page {page_num}")
            break
        if page_signature:
            seen_page_signatures.add(page_signature)
            seen_chapter_urls.update(page_signature)
        chapter_count = len(chapter_links)
        if chapter_count == 0:
            if page_num == 2 and pages:
                report("Page URL returned an empty list; trying browser pagination")
                return scan_automatically(page_url(1))
            empty_pages += 1
            if empty_pages >= 2:
                report(f"Two consecutive empty list pages; stopped at page {page_num}")
                break
        else:
            empty_pages = 0
            pages.append((new_url, html))
            print(f"    Found {chapter_count} chapters", flush=True)
            report(f"List page {page_num}: {chapter_count} selected links")
        page_num += 1
        if is_mongtruyen and not ajax_story_id and not (page_param or (pattern and "{n}" in pattern)):
            break

    if pagination_status is not None:
        pagination_status.update(reason=stop_reason, next_step=len(pages) + 1, detail="")
    return pages


def extract_chapter_links(html: str, base_url: str, chapter_list_selector: str = 'a[href*="chuong="]') -> list[tuple[str, str]]:
    soup = BeautifulSoup(html, "lxml")
    links = select_chapter_link_elements(soup, chapter_list_selector)
    result = []
    seen = {}
    for a in links:
        href = a.get("href", "")
        if not href:
            continue
        full_url = urljoin(base_url, href)
        text = a.get_text(strip=True)
        if not text:
            continue
        if not re.search(r"chương|chapter|\d+", text, re.IGNORECASE):
            continue
        name = text or f"Chapter {len(result)+1}"
        if full_url in seen:
            index = seen[full_url]
            old_name = result[index][1]
            if name != old_name and name not in old_name.split(" / "):
                # ponytail: combined source posts stay one EPUB item; split only with explicit source markers.
                result[index] = (full_url, f"{old_name} / {name}")
            continue
        seen[full_url] = len(result)
        result.append((full_url, name))
    return result


def create_epub_multi(book_title: str, chapters: list[tuple[str, str, str]], output: str, exclude_selectors=None, book_info=None):
    book = epub.EpubBook()
    book.set_identifier(str(uuid.uuid4()))
    book.set_title(book_title)
    book.set_language("vi")

    style = epub.EpubItem(
        uid="style",
        file_name="style/default.css",
        media_type="text/css",
        content=b'body { font-family: Arial, "Noto Sans", sans-serif; line-height: 1.8; } img { max-width: 100%; }',
    )
    book.add_item(style)

    epub_chapters = []
    image_cache = {}
    for i, (ch_title, ch_html, chapter_url) in enumerate(chapters):
        ch_html = sanitize_content_html(ch_html, exclude_selectors)
        soup = BeautifulSoup(ch_html, "lxml")
        embed_images(book, soup, chapter_url, image_cache)
        ch = epub.EpubHtml(title=ch_title, file_name=f"chapter_{i+1}.xhtml", lang="vi")
        ch.content = f"<html><head><link rel='stylesheet' href='style/default.css'/></head><body>{str(soup)}</body></html>"
        book.add_item(ch)
        epub_chapters.append(ch)

    has_cover = apply_book_info(book, book_info)
    book.toc = epub_chapters
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    book.spine = (["cover"] if has_cover else []) + ["nav"] + epub_chapters

    write_epub_atomically(output, book)
    print(f"Saved: {output} ({len(chapters)} chapters)")


def create_output_multi(book_title: str, chapters: list[tuple[str, str, str]], output: str, output_format: str = "epub", exclude_selectors=None, book_info=None):
    """Write a completed crawl in the selected export format."""
    chapters = [
        (title, sanitize_content_html(content, exclude_selectors), url)
        for title, content, url in chapters
    ]
    if output_format == "epub":
        create_epub_multi(book_title, chapters, output, book_info=book_info)
        return

    if output_format == "html":
        chapter_html = "\n".join(
            f"<article id='chapter-{index}'><h2>{html_lib.escape(title)}</h2>{content}</article>"
            for index, (title, content, _) in enumerate(chapters, start=1)
        )
        document = (
            "<!doctype html><html><head><meta charset='utf-8'>"
            f"<title>{html_lib.escape(book_title)}</title>"
            '<style>body{font-family:Arial,"Noto Sans",sans-serif;line-height:1.8;max-width:52rem;margin:2rem auto;padding:0 1rem}article{margin:3rem 0}img{max-width:100%}</style>'
            f"</head><body><h1>{html_lib.escape(book_title)}</h1>{chapter_html}</body></html>"
        )
    else:
        separator = "\n\n" if output_format == "md" else "\n\n"
        chapters_text = []
        for title, content, _ in chapters:
            text = BeautifulSoup(content, "lxml").get_text("\n", strip=True)
            heading = f"## {title}" if output_format == "md" else title
            chapters_text.append(f"{heading}\n\n{text}")
        heading = f"# {book_title}\n\n" if output_format == "md" else f"{book_title}\n{'=' * len(book_title)}\n\n"
        document = heading + separator.join(chapters_text)

    with open(output, "w", encoding="utf-8") as file:
        file.write(document)
    print(f"Saved: {output} ({len(chapters)} chapters)")


def fetch_chapter(
    ch_url: str,
    ch_name: str,
    content_selector: str,
    delay: float,
    use_js: bool,
    browser_context=None,
    cookies: str = "",
    title_selector: str = "",
    exclude_selectors=None,
) -> tuple[str, str, str]:
    html = fetch_page_html(ch_url, delay=delay, use_js=use_js, browser_context=browser_context, cookies=cookies)
    title, content = extract_content(
        html,
        content_selector,
        ch_url,
        exclude_selectors=exclude_selectors,
        title_selector=title_selector,
    )
    return (chapter_output_name(ch_name, title, title_selector), content, ch_url, title)


def wait_for_valid_page_content(page, content_selector: str, validated_lengths: list[int], timeout_ms: int = CONTENT_WAIT_TIMEOUT_MS):
    """Poll the selected content until it passes the generic chapter validator."""
    deadline = time.monotonic() + (timeout_ms / 1000)
    last_reason = "content selector not found"
    last_count = 0
    required_minimum = content_minimum(validated_lengths)

    while time.monotonic() < deadline:
        try:
            text = page_selected_content_text(page, content_selector)
            valid, reason, count, required_minimum = validate_content_text(text, validated_lengths)
            last_reason, last_count = reason, count
            if valid:
                return True, "", count, required_minimum
        except Exception:
            last_reason = "content selector not found"

        page.wait_for_timeout(500)

    return False, last_reason, last_count, required_minimum


async def wait_for_minimum_content_length_async(page, content_selector: str, validated_lengths: list[int], timeout_ms: int = CONTENT_WAIT_TIMEOUT_MS):
    """Wait only for enough selected chapter text; do not inspect loading phrases."""
    deadline = time.monotonic() + (timeout_ms / 1000)
    last_reason = "content selector not found"
    last_count = 0
    required_minimum = content_minimum(validated_lengths)

    while time.monotonic() < deadline:
        try:
            text = await async_page_selected_content_text(page, content_selector)
            last_count = len(text)
            required_minimum = content_minimum(validated_lengths)
            if last_count >= required_minimum:
                return True, "", last_count, required_minimum
            last_reason = "content shorter than required minimum"
        except Exception:
            last_reason = "content selector not found"

        await page.wait_for_timeout(500)

    return False, last_reason, last_count, required_minimum


def fetch_js_chapter_with_retry(
    page,
    ch_url: str,
    ch_name: str,
    content_selector: str,
    delay: float,
    validated_lengths: list[int],
    max_attempts: int = CHAPTER_FETCH_ATTEMPTS,
    title_selector: str = "",
    exclude_selectors=None,
):
    """Load a chapter until its content is valid, retrying pages stuck in loading state."""
    last_reason = "unknown error"
    last_count = 0
    required_minimum = content_minimum(validated_lengths)

    for attempt in range(1, max_attempts + 1):
        try:
            page.goto(ch_url, wait_until="domcontentloaded", timeout=60000)
            html_check = page.content()
            if is_cloudflare_challenge(html_check, content_selector):
                print("  ⚠️  Cloudflare detected, waiting for network idle...", flush=True)
                page.goto(ch_url, wait_until="networkidle", timeout=60000)

            if delay > 0:
                page.wait_for_timeout(delay * 1000)

            valid, reason, count, required_minimum = wait_for_valid_page_content(
                page, content_selector, validated_lengths
            )
            last_reason, last_count = reason, count
            if valid:
                extracted_text = page_selected_content_text(page, content_selector)
                valid, reason, count, required_minimum = validate_content_text(extracted_text, validated_lengths)
                last_reason, last_count = reason, count
                if valid:
                    title, content = extract_page_content(
                        page,
                        content_selector,
                        ch_url,
                        title_selector,
                        exclude_selectors,
                    )
                    validated_lengths.append(count)
                    return (chapter_output_name(ch_name, title, title_selector), content, ch_url, title), None
        except Exception as exc:
            last_reason = str(exc)

        if attempt < max_attempts:
            print(f"  Retry {attempt}/{max_attempts - 1}: {last_reason}", flush=True)

    return None, {
        "name": ch_name,
        "url": ch_url,
        "reason": last_reason,
        "character_count": last_count,
        "required_minimum": required_minimum,
        "attempts": max_attempts,
    }


def find_open_chapter_page(browser, chapter_url: str):
    """Return the CDP page already displaying *chapter_url*, if one exists."""
    target_url = urldefrag(chapter_url)[0]
    for context in browser.contexts:
        for page in context.pages:
            if urldefrag(page.url)[0] == target_url:
                return page
    return None


def extract_open_js_chapter(
    page,
    ch_url: str,
    ch_name: str,
    content_selector: str,
    delay: float,
    title_selector: str = "",
    exclude_selectors=None,
):
    """Extract a chapter from its already-loaded reader tab without navigating it."""
    if delay > 0:
        page.wait_for_timeout(delay * 1000)

    valid, reason, count, required_minimum = wait_for_valid_page_content(
        page, content_selector, []
    )
    if not valid:
        return None, {
            "name": ch_name,
            "url": ch_url,
            "reason": reason,
            "character_count": count,
            "required_minimum": required_minimum,
            "attempts": 1,
        }

    title, content = extract_page_content(
        page,
        content_selector,
        ch_url,
        title_selector,
        exclude_selectors,
    )
    return (chapter_output_name(ch_name, title, title_selector), content, ch_url, title), None


@single_tab
def crawl_current_chapter(
    url: str,
    content_selector: str,
    output: str,
    delay: float = 0,
    use_js: bool = False,
    headless: bool = True,
    cdp_url: str = None,
    cookies: str = "",
    output_format: str = "epub",
    exclude_selectors=None,
    title_selector: str = "",
    write_output: bool = True,
    cancel_event=None,
    book_title: str = "",
    book_info=None,
):
    """Create a one-chapter export from a chapter URL without discovering chapter links."""
    def verify(result):
        failure = ChapterContentReview().check(0, "", result)
        if failure:
            raise RuntimeError(failure["reason"])

    if not use_js:
        if cancel_event and cancel_event.is_set():
            raise RuntimeError("Crawl cancelled")
        html = fetch_page_html(url, delay=delay, use_js=False, cookies=cookies)
        title, content = extract_content(
            html,
            content_selector,
            url,
            exclude_selectors=exclude_selectors,
            title_selector=title_selector,
        )
        if cancel_event and cancel_event.is_set():
            raise RuntimeError("Crawl cancelled")
        result = (title, content, url, title)
        verify(result)
        if write_output:
            output_title = str(book_title or "").strip() or title
            if output_format == "epub":
                create_epub_single(output_title, content, url, output, exclude_selectors, book_info)
            else:
                create_output_multi(output_title, [(title, content, url)], output, output_format, exclude_selectors)
        return result

    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = None
        context = None
        page = None
        owns_page = False
        try:
            if cancel_event and cancel_event.is_set():
                raise RuntimeError("Crawl cancelled")
            if cdp_url:
                browser = p.chromium.connect_over_cdp(cdp_url)
                context = browser.contexts[0] if browser.contexts else browser.new_context()
            else:
                os.makedirs(BROWSER_PROFILE_DIR, exist_ok=True)
                context = p.chromium.launch_persistent_context(
                    BROWSER_PROFILE_DIR, **browser_options(),
                    headless=headless,
                    user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
                    viewport={"width": 1920, "height": 1080},
                )

            if cookies:
                parsed_cookies = parse_cookies(cookies, url)
                if parsed_cookies:
                    context.add_cookies(parsed_cookies)

            if cdp_url:
                page = find_open_chapter_page(browser, url)
                if page:
                    result, skipped = extract_open_js_chapter(
                        page,
                        url,
                        "Current chapter",
                        content_selector,
                        delay,
                        title_selector,
                        exclude_selectors,
                    )
                else:
                    # A manually entered URL may not be open in the connected browser.
                    page = context.new_page()
                    owns_page = True
                    Stealth().apply_stealth_sync(page)
                    page.route("**/*.{png,jpg,jpeg,gif,svg,webp,ico,woff,woff2,ttf,eot}", lambda route: route.abort())
                    result, skipped = fetch_js_chapter_with_retry(
                        page, url, "Current chapter", content_selector, delay, [],
                        title_selector=title_selector,
                        exclude_selectors=exclude_selectors,
                    )
            else:
                page = context.new_page()
                owns_page = True
                Stealth().apply_stealth_sync(page)
                page.route("**/*.{png,jpg,jpeg,gif,svg,webp,ico,woff,woff2,ttf,eot}", lambda route: route.abort())
                result, skipped = fetch_js_chapter_with_retry(
                    page, url, "Current chapter", content_selector, delay, [],
                    title_selector=title_selector,
                    exclude_selectors=exclude_selectors,
                )
            if skipped:
                raise RuntimeError(
                    f"Current chapter was not ready after {skipped['attempts']} attempts: {skipped['reason']}"
                )

            if cancel_event and cancel_event.is_set():
                raise RuntimeError("Crawl cancelled")
            verify(result)
            _, content, _, title = result
            if write_output:
                output_title = str(book_title or "").strip() or title
                if output_format == "epub":
                    create_epub_single(output_title, content, url, output, exclude_selectors, book_info)
                else:
                    create_output_multi(output_title, [(title, content, url)], output, output_format, exclude_selectors)
            return result
        finally:
            if page and owns_page:
                page.close()
            if cdp_url and browser:
                # This browser belongs to the user. Leaving the Playwright context
                # detaches the CDP client without closing Chrome or its tabs.
                pass
            elif context:
                context.close()


@single_tab
def retry_queued_chapters(
    chapters: list[dict],
    content_selector: str,
    delay: float,
    use_js: bool,
    headless: bool = True,
    cdp_url: str = None,
    cookies: str = "",
    title_selector: str = "",
    exclude_selectors=None,
    cancel_event=None,
    accepted_chapters=(),
):
    """Retry queued chapter URLs and return recovered results keyed by their original order."""
    recovered = {}
    still_failed = []
    review = ChapterContentReview(accepted_chapters)

    def check_recovery(chapter, result, failure=None):
        index = chapter["index"]
        if result is not None:
            failure = review.check(index, chapter["name"], result)
        if failure:
            still_failed.append({**chapter, **failure, "index": index})
        else:
            recovered[index] = result

    chapters = sorted(chapters, key=lambda chapter: chapter["index"])

    if not use_js:
        for chapter in chapters:
            if cancel_event and cancel_event.is_set():
                break
            try:
                html = fetch_page_html(chapter["url"], delay=delay, use_js=False, cookies=cookies)
                title, content = extract_content(
                    html,
                    content_selector,
                    chapter["url"],
                    exclude_selectors=exclude_selectors,
                    title_selector=title_selector,
                )
                result = (
                    chapter_output_name(chapter["name"], title, title_selector),
                    content,
                    chapter["url"],
                    title,
                )
                check_recovery(chapter, result)
            except Exception as exc:
                failed = dict(chapter)
                failed.update({"reason": str(exc), "attempts": 1})
                still_failed.append(failed)
        return recovered, still_failed

    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = None
        context = None
        page = None
        try:
            if cdp_url:
                browser = p.chromium.connect_over_cdp(cdp_url)
                context = browser.contexts[0] if browser.contexts else browser.new_context()
            else:
                os.makedirs(BROWSER_PROFILE_DIR, exist_ok=True)
                context = p.chromium.launch_persistent_context(
                    BROWSER_PROFILE_DIR, **browser_options(),
                    headless=headless,
                    user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
                    viewport={"width": 1920, "height": 1080},
                )
            if cookies:
                parsed_cookies = parse_cookies(cookies, chapters[0]["url"])
                if parsed_cookies:
                    context.add_cookies(parsed_cookies)

            page = context.new_page()
            Stealth().apply_stealth_sync(page)
            page.route("**/*.{png,jpg,jpeg,gif,svg,webp,ico,woff,woff2,ttf,eot}", lambda route: route.abort())
            validated_lengths = []
            for chapter in chapters:
                if cancel_event and cancel_event.is_set():
                    break
                result, failed = fetch_js_chapter_with_retry(
                    page, chapter["url"], chapter["name"], content_selector, delay, validated_lengths,
                    title_selector=title_selector,
                    exclude_selectors=exclude_selectors,
                )
                check_recovery(chapter, result, failed)
            return recovered, still_failed
        finally:
            if page:
                page.close()
            if cdp_url and browser:
                # Do not close the user-owned Chrome instance connected through CDP.
                pass
            elif context:
                context.close()


async def fetch_async_js_chapter(
    page,
    ch_url: str,
    ch_name: str,
    content_selector: str,
    delay: float,
    validated_lengths: list[int],
    title_selector: str = "",
    exclude_selectors=None,
):
    """Load one CDP chapter and reject loading placeholders or short content."""
    try:
        await page.goto(ch_url, wait_until="domcontentloaded", timeout=60000)
        html_check = await page.content()
        if is_cloudflare_challenge(html_check, content_selector):
            print("  ⚠️  Cloudflare detected, using networkidle...", flush=True)
            await page.goto(ch_url, wait_until="networkidle", timeout=60000)
        if delay > 0:
            await page.wait_for_timeout(delay * 1000)

        valid, reason, count, required_minimum = await wait_for_minimum_content_length_async(
            page, content_selector, validated_lengths
        )
        if not valid:
            return None, {
                "name": ch_name, "url": ch_url, "reason": reason,
                "character_count": count, "required_minimum": required_minimum,
                "attempts": 1,
            }

        extracted_text = await async_page_selected_content_text(page, content_selector)
        count = len(normalize_content_text(extracted_text))
        required_minimum = content_minimum(validated_lengths)
        if count < required_minimum:
            return None, {
                "name": ch_name, "url": ch_url, "reason": "content shorter than required minimum",
                "character_count": count, "required_minimum": required_minimum,
                "attempts": 1,
            }

        title, content = await async_extract_page_content(
            page,
            content_selector,
            ch_url,
            title_selector,
            exclude_selectors,
        )
        validated_lengths.append(count)
        return (chapter_output_name(ch_name, title, title_selector), content, ch_url, title), None
    except Exception as exc:
        return None, {
            "name": ch_name, "url": ch_url, "reason": str(exc),
            "character_count": 0, "required_minimum": content_minimum(validated_lengths),
            "attempts": 1,
        }


async def fetch_cdp_chapter_pool(
    cdp_url: str,
    chapters: list[tuple[str, str]],
    content_selector: str,
    delay: float,
    max_workers: int,
    progress_callback=None,
    chapter_callback=None,
    skipped_callback=None,
    title_selector: str = "",
    exclude_selectors=None,
    cancel_event=None,
    saved=None,
):
    """Fetch chapters concurrently through one CDP connection and a small tab pool."""
    from playwright.async_api import async_playwright

    pool_size = min(5, max_workers, len(chapters))
    queue = asyncio.Queue()
    reviewed = OrderedChapterResults(chapters, progress_callback, chapter_callback, skipped_callback)
    for index, chapter in enumerate(chapters):
        if saved and chapter[0] in saved:
            reviewed.record(index, saved[chapter[0]])
        else:
            queue.put_nowait((index, *chapter))
    if queue.empty():
        return reviewed.results, reviewed.skipped
    validated_lengths = []
    async def abort_assets(route):
        await route.abort()

    async def worker(context):
        while not TAB_SLOTS.acquire(blocking=False):
            if queue.empty() or (cancel_event and cancel_event.is_set()):
                return
            await asyncio.sleep(.1)
        try:
            await consume(context)
        finally:
            TAB_SLOTS.release()

    async def consume(context):
        page = await context.new_page()
        try:
            await Stealth().apply_stealth_async(page)
            await page.route("**/*.{png,jpg,jpeg,gif,svg,webp,ico,woff,woff2,ttf,eot}", abort_assets)
            while True:
                if cancel_event and cancel_event.is_set():
                    break
                try:
                    index, ch_url, ch_name = queue.get_nowait()
                except asyncio.QueueEmpty:
                    break

                result, skipped = await fetch_async_js_chapter(
                    page, ch_url, ch_name, content_selector, delay, validated_lengths,
                    title_selector=title_selector,
                    exclude_selectors=exclude_selectors,
                )
                reviewed.record(index, result, skipped)
                queue.task_done()
        finally:
            await page.close()

    async with async_playwright() as playwright:
        browser = await playwright.chromium.connect_over_cdp(cdp_url)
        try:
            context = browser.contexts[0] if browser.contexts else await browser.new_context()
            print(f"Fetching concurrently with {pool_size} shared CDP tabs...", flush=True)
            await asyncio.gather(*(worker(context) for _ in range(pool_size)))
        finally:
            # async_playwright() tears down the CDP client. Do not close Chrome.
            pass

    reviewed.flush()
    return reviewed.results, reviewed.skipped


def run_async_in_dedicated_thread(coroutine_factory):
    """Run async Playwright outside the event loop owned by sync Playwright."""
    outcome = {}

    def run():
        try:
            outcome["result"] = asyncio.run(coroutine_factory())
        except BaseException as exc:
            outcome["error"] = exc

    thread = threading.Thread(target=run, name="cdp-chapter-loader")
    thread.start()
    thread.join()
    if "error" in outcome:
        raise outcome["error"]
    return outcome["result"]


def crawl_mode(
    index_url: str,
    content_selector: str,
    output: str,
    delay: float,
    use_js: bool,
    max_pages: int = 0,
    max_workers: int = 5,
    chapter_list_selector: str = 'a[href*="chuong="]',
    headless: bool = True,
    cdp_url: str = None,
    cookies: str = "",
    progress_callback=None,
    chapter_callback=None,
    skipped_callback=None,
    output_format: str = "epub",
    cdp_tabs: int = 3,
    pagination_pattern: str = "",
    exclude_selectors=None,
    log_callback=None,
    title_selector: str = "",
    cancel_event=None,
    book_title: str = "",
    planned_chapters=None,
    book_info=None,
    prepare_plan=None,
    export_book=None,
):
    def report(message: str) -> None:
        if log_callback:
            log_callback(message)

    print(f"Crawling from: {index_url}", flush=True)
    saved = {}
    def discover_chapters(browser_context=None):
        chapters = scan(browser_context)
        if prepare_plan:
            chapters, cached = prepare_plan(chapters)
            saved.update(cached)
        return chapters

    def scan(browser_context=None):
        if cancel_event and cancel_event.is_set():
            raise RuntimeError("Crawl cancelled")
        if planned_chapters is not None:
            report(f"Using reviewed chapter list: {len(planned_chapters)} chapters")
            return planned_chapters
        pagination = {}
        pages = get_all_pagination_pages(
            index_url, use_js=use_js, max_pages=max_pages, browser_context=browser_context,
            chapter_list_selector=chapter_list_selector, cookies=cookies,
            pagination_pattern=pagination_pattern, log_callback=log_callback, cancel_event=cancel_event,
            pagination_status=pagination,
        )
        if prepare_plan and pagination.get("reason") == "blocked":
            raise RuntimeError("Chưa quét hết mục lục. Kiểm tra phân trang trên website rồi bấm Tiếp tục tải.")
        report(f"List pages discovered: {len(pages)}")
        chapters = {}
        for page_url, html in pages:
            if is_cloudflare_challenge(html, chapter_list_selector):
                raise RuntimeError("Cloudflare blocking - please visit the page in browser first")
            for chapter_url, name in extract_chapter_links(html, page_url, chapter_list_selector):
                chapters.setdefault(chapter_url, name)
        return list(chapters.items())
    
    book_title = str(book_title or "").strip()
    chapters_data = []
    skipped_chapters = []
    
    if use_js:
        from playwright.sync_api import sync_playwright
        stealth = Stealth()
        with sync_playwright() as p:
            if cdp_url:
                browser = p.chromium.connect_over_cdp(cdp_url)
                context = browser.contexts[0] if browser.contexts else browser.new_context()
            else:
                os.makedirs(BROWSER_PROFILE_DIR, exist_ok=True)
                context = p.chromium.launch_persistent_context(
                    BROWSER_PROFILE_DIR, **browser_options(),
                    headless=headless,
                    user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
                    viewport={"width": 1920, "height": 1080},
                )
            
            if cookies:
                parsed_cookies = parse_cookies(cookies, index_url)
                if parsed_cookies:
                    context.add_cookies(parsed_cookies)
                    print(f"Injected {len(parsed_cookies)} cookies", flush=True)
            
            all_chapters = discover_chapters(context)
            
            print(f"\nTotal chapters to download: {len(all_chapters)}", flush=True)
            report(f"Total unique chapters to download: {len(all_chapters)}")
            if not all_chapters:
                raise RuntimeError("No chapter links found")

            if cdp_url:
                # The synchronous connection above was only used to discover links.
                # Disconnect before the one shared async CDP session loads chapters.
                # Do not call Browser.close(): the connected Chrome is user-owned.
                browser = None
                results, cdp_skipped = run_async_in_dedicated_thread(
                    lambda: fetch_cdp_chapter_pool(
                        cdp_url, all_chapters, content_selector, delay, cdp_tabs, saved=saved,
                        progress_callback=progress_callback, chapter_callback=chapter_callback,
                        skipped_callback=skipped_callback,
                        title_selector=title_selector,
                        exclude_selectors=exclude_selectors,
                        cancel_event=cancel_event,
                    )
                )
                skipped_chapters.extend(cdp_skipped)
                if cancel_event and cancel_event.is_set():
                    raise RuntimeError("Crawl cancelled")
            else:
                pool_size = min(max_workers, cdp_tabs, len(all_chapters), 5)
                print(f"Fetching with pool of {pool_size} pages...", flush=True)
                pool = []
                reviewed = OrderedChapterResults(all_chapters, progress_callback, chapter_callback, skipped_callback)
                try:
                    for _ in range(pool_size):
                        if not TAB_SLOTS.acquire(blocking=not pool):
                            break
                        try:
                            page = context.new_page()
                        except Exception:
                            TAB_SLOTS.release()
                            raise
                        pool.append(page)
                        stealth.apply_stealth_sync(page)
                        page.route("**/*.{png,jpg,jpeg,gif,svg,webp,ico,woff,woff2,ttf,eot}", lambda route: route.abort())
                    pool_size = len(pool)
                    for batch_start in range(0, len(all_chapters), pool_size):
                        if cancel_event and cancel_event.is_set():
                            raise RuntimeError("Crawl cancelled")
                        batch = all_chapters[batch_start:batch_start + pool_size]
                        for offset, (page, (ch_url, ch_name)) in enumerate(zip(pool, batch)):
                            index = batch_start + offset
                            if ch_url in saved:
                                reviewed.record(index, saved[ch_url])
                                continue
                            try:
                                page.goto(ch_url, wait_until="domcontentloaded", timeout=60000)
                                html_check = page.content()
                                if is_cloudflare_challenge(html_check, content_selector):
                                    print("  ⚠️  Cloudflare detected, using networkidle...", flush=True)
                                    page.goto(ch_url, wait_until="networkidle", timeout=60000)
                                else:
                                    try:
                                        page.wait_for_selector(content_selector, state="attached", timeout=10000)
                                        page.wait_for_function(
                                            """selector => {
                                                if (selector === '#noi_dung_truyen' && window.mtChapterShadow) {
                                                    const shadowText = (window.mtChapterShadow.textContent || '').trim();
                                                    return shadowText.length > 100;
                                                }
                                                const el = document.querySelector(selector);
                                                if (!el) return false;
                                                const text = el.innerText.trim();
                                                return text.length > 100 && !text.includes('Đang tải') && !text.includes('bật JavaScript');
                                            }""",
                                            arg=content_selector,
                                            timeout=15000,
                                        )
                                    except Exception:
                                        page.wait_for_timeout(2000)
                                if delay > 0:
                                    page.wait_for_timeout(delay * 1000)

                                title, content = extract_page_content(
                                    page,
                                    content_selector,
                                    ch_url,
                                    title_selector,
                                    exclude_selectors,
                                )
                                result = (
                                    chapter_output_name(ch_name, title, title_selector),
                                    content,
                                    ch_url,
                                    title,
                                )
                            except Exception as exc:
                                reviewed.record(index, failure={
                                    "reason": str(exc),
                                    "character_count": 0, "required_minimum": 0,
                                    "attempts": 1,
                                })
                            else:
                                reviewed.record(index, result)
                finally:
                    try:
                        context.close()
                    finally:
                        for _ in pool:
                            TAB_SLOTS.release()
                results = reviewed.results
                skipped_chapters.extend(reviewed.skipped)
            
            for result in results:
                if result is None:
                    continue
                ch_name, content, ch_url, title = result
                chapters_data.append((ch_name, content, ch_url))
                if len(chapters_data) == 1 and not book_title:
                    book_title = title
    else:
        all_chapters = discover_chapters()
        if not all_chapters:
            raise RuntimeError("No chapter links found")
        
        print(f"\nTotal chapters to download: {len(all_chapters)}", flush=True)
        report(f"Total unique chapters to download: {len(all_chapters)}")
        print(f"Fetching with {max_workers} threads...", flush=True)
        
        executor = ThreadPoolExecutor(max_workers=max_workers)
        futures = {}
        next_index = 0
        reviewed = OrderedChapterResults(all_chapters, progress_callback, chapter_callback, skipped_callback)

        def submit_next():
            nonlocal next_index
            while next_index < len(all_chapters) and all_chapters[next_index][0] in saved:
                reviewed.record(next_index, saved[all_chapters[next_index][0]])
                next_index += 1
            if next_index >= len(all_chapters):
                return
            i, (ch_url, ch_name) = next_index, all_chapters[next_index]
            futures[executor.submit(
                fetch_chapter,
                ch_url,
                ch_name,
                content_selector,
                delay,
                False,
                cookies=cookies,
                title_selector=title_selector,
                exclude_selectors=exclude_selectors,
            )] = (i, ch_url, ch_name)
            next_index += 1

        # ponytail: keep only max_workers requests in flight so cancel never queues thousands.
        try:
            for _ in range(min(max_workers, len(all_chapters))):
                submit_next()
            while futures:
                if cancel_event and cancel_event.is_set():
                    break
                done, _ = wait(tuple(futures), return_when=FIRST_COMPLETED)
                for future in done:
                    i, ch_url, ch_name = futures.pop(future)
                    try:
                        result = future.result()
                    except Exception as e:
                        reviewed.record(i, failure={
                            "reason": str(e),
                            "character_count": 0,
                            "required_minimum": 0,
                            "attempts": 1,
                        })
                    else:
                        reviewed.record(i, result)
                    if cancel_event and cancel_event.is_set():
                        break
                    submit_next()
        finally:
            cancelled = bool(cancel_event and cancel_event.is_set())
            executor.shutdown(wait=not cancelled, cancel_futures=cancelled)

        reviewed.flush()
        skipped_chapters.extend(reviewed.skipped)
        if cancel_event and cancel_event.is_set():
            raise RuntimeError("Crawl cancelled")

        for result in reviewed.results:
            if result is None:
                continue
            ch_name, content, ch_url, title = result
            chapters_data.append((ch_name, content, ch_url))
            if len(chapters_data) == 1 and not book_title:
                book_title = title
    
    if not chapters_data:
        raise RuntimeError("No chapters contained valid content; no EPUB was created")
    if cancel_event and cancel_event.is_set():
        raise RuntimeError("Crawl cancelled")

    skipped_chapters.sort(key=lambda chapter: chapter.get("index", -1))
    output = output or f"{book_title.replace(' ', '_')[:50]}.epub"
    if not export_book or not export_book(chapters_data):
        create_output_multi(book_title, chapters_data, output, output_format, exclude_selectors, book_info)
    return skipped_chapters


def main():
    parser = argparse.ArgumentParser(description="Convert web page(s) to EPUB")
    parser.add_argument("url", help="URL of the web page or index page")
    parser.add_argument("selector", help="CSS selector for content element")
    parser.add_argument("-o", "--output", default=None, help="Output EPUB file path")
    parser.add_argument("-d", "--delay", type=float, default=0, help="Delay in seconds before extracting content")
    parser.add_argument("--js", action="store_true", help="Use Playwright browser for JS-rendered pages")
    parser.add_argument("--crawl", action="store_true", help="Crawl mode: download all chapters from index page")
    parser.add_argument("--pages", type=int, default=0, help="Max pages to crawl (0 = all, default: 0)")
    parser.add_argument("--no-headless", action="store_true", help="Show browser window (useful for solving Cloudflare)")
    parser.add_argument("--cdp-url", type=str, default=None, help="Connect to Chrome via CDP (e.g. http://localhost:9222)")
    args = parser.parse_args()

    headless = not args.no_headless

    if args.crawl:
        crawl_mode(args.url, args.selector, args.output, args.delay, args.js, max_pages=args.pages, headless=headless, cdp_url=args.cdp_url)
    else:
        print(f"Fetching: {args.url}")
        html = fetch_page_html(args.url, args.delay, args.js, headless=headless, cdp_url=args.cdp_url)
        print(f"Extracting with selector: {args.selector}")
        title, content = extract_content(html, args.selector, args.url)
        print(f"Title: {title}")
        output = args.output or f"{title.replace(' ', '_')[:50]}.epub"
        create_epub_single(title, content, args.url, output)


if __name__ == "__main__":
    main()
