const $ = id => document.getElementById(id);
const id = location.pathname.split('/').pop();
const api = '/api/crawl/' + encodeURIComponent(id) + '/epub';
const key = 'webtoepub-reader:' + id;
const imagePath = api + '/images/';
const exportTags = new Set(
  'a abbr b blockquote br caption cite code dd div dl dt em figcaption figure h1 h2 h3 h4 h5 h6 hr i img li mark ol p pre q s small span strong sub sup table tbody td tfoot th thead tr u ul'.split(' ')
);
const textBlocks = new Set(
  'blockquote br caption dd div dl dt figcaption figure h1 h2 h3 h4 h5 h6 hr li ol p pre table tr ul'.split(' ')
);
let chapters = [];
let bookTitle = '';
let index = 0;
let size = 18;
let token = 0;
let bookmark = {};
let theme = 'light';
let bookRevision = null;
let initialized = false;

window.addEventListener('focus', async () => {
  if (!initialized) return;
  try {
    const data = await fetchEpub('', 'Chưa cập nhật được sách.');
    if (data.revision && data.revision !== bookRevision) location.reload();
  } catch (error) {
    showUnavailable(error.message);
  }
});

try {
  bookmark = JSON.parse(localStorage.getItem(key) || '{}') || {};
  size = Math.max(14, Math.min(32, Number(bookmark.size) || 18));
} catch {}
try {
  if (localStorage.getItem('epubTheme') === 'dark') theme = 'dark';
} catch {}

$('jobLink').href = '/dashboard/' + encodeURIComponent(id);
$('editLink').href = '/editor/' + encodeURIComponent(id);

function applyTheme() {
  document.documentElement.dataset.theme = theme;
  $('theme').setAttribute('aria-pressed', String(theme === 'dark'));
  const root = $('frame').contentDocument?.documentElement;
  if (root) root.dataset.theme = theme;
}

function save(y = 0) {
  try {
    localStorage.setItem(key, JSON.stringify({index, size, y}));
  } catch {}
}

async function fetchEpub(path, fallback) {
  const response = await fetch(api + path, {cache: 'no-store'});
  const data = await response.json().catch(() => null);
  if (!response.ok || !data) {
    const error = new Error(data?.error || fallback);
    error.status = response.status;
    throw error;
  }
  return data;
}

function showUnavailable(message) {
  bookRevision = null;
  chapters = [];
  const frame = document.createElement('iframe');
  frame.id = 'frame';
  frame.title = 'Nội dung EPUB';
  frame.setAttribute('sandbox', 'allow-same-origin');
  $('frame').replaceWith(frame);
  $('previous').disabled = $('next').disabled = $('chapters').disabled = true;
  $('exportTxt').disabled = $('exportPdf').disabled = true;
  $('title').textContent = 'EPUB chưa sẵn sàng';
  $('status').textContent = message;
}

function fetchChapter(chapterIndex) {
  return fetchEpub('/chapters/' + chapterIndex, 'Không đọc được mục này.');
}

async function read(target, restore = 0) {
  const request = ++token;
  index = Math.max(0, Math.min(chapters.length - 1, target));
  $('chapters').value = index;
  $('previous').disabled = index === 0;
  $('next').disabled = index >= chapters.length - 1;
  $('status').textContent = 'Đang mở mục ' + (index + 1) + ' / ' + chapters.length + '…';

  try {
    const data = await fetchChapter(index);
    if (request !== token) return;
    const frame = document.createElement('iframe');
    frame.id = 'frame';
    frame.title = data.title;
    frame.setAttribute('sandbox', 'allow-same-origin');
    frame.addEventListener('load', () => {
      if (request !== token) return;
      applyTheme();
      frame.contentDocument.body.style.fontSize = size + 'px';
      frame.contentWindow.scrollTo(0, restore);
      save(restore);
      let timer;
      frame.contentDocument.addEventListener('scroll', () => {
        clearTimeout(timer);
        timer = setTimeout(() => {
          if (request === token) save(frame.contentWindow.scrollY);
        }, 150);
      });
    }, {once: true});

    frame.srcdoc = '<!doctype html><html lang="vi" class="chapter" data-theme="' + theme +
      '"><head><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" ' +
      'content="default-src &#39;none&#39;; img-src ' + location.origin +
      '; style-src ' + location.origin + ' &#39;unsafe-inline&#39;">' +
      '<link rel="stylesheet" href="/reader.css"></head><body style="font-size:' +
      size + 'px">' + data.content_html + '</body></html>';
    $('frame').replaceWith(frame);
    $('status').textContent = 'Mục ' + (index + 1) + ' / ' + chapters.length + ' · ' + data.title;
  } catch (error) {
    if (request === token) {
      if (error.status === 400 || error.status === 404) showUnavailable(error.message);
      else $('status').textContent = error.message;
    }
  }
}

function font(delta) {
  size = Math.max(14, Math.min(32, size + delta));
  const frame = $('frame');
  if (frame.contentDocument?.body) frame.contentDocument.body.style.fontSize = size + 'px';
  save(frame.contentWindow?.scrollY || 0);
}

// Build fresh nodes for the print page from the API's sanitized chapter HTML.
function exportContent(html) {
  const template = document.createElement('template');
  template.innerHTML = html;
  const result = document.createDocumentFragment();

  function copyChildren(source, target) {
    for (const node of source.childNodes) {
      if (node.nodeType === Node.TEXT_NODE) {
        target.append(node.data);
        continue;
      }
      if (node.nodeType !== Node.ELEMENT_NODE || node.namespaceURI !== 'http://www.w3.org/1999/xhtml') continue;
      const tag = node.localName;
      if (['script', 'style', 'iframe', 'object', 'embed', 'template'].includes(tag)) continue;
      if (!exportTags.has(tag)) {
        copyChildren(node, target);
        continue;
      }
      const element = document.createElement(tag);
      if (tag === 'img') {
        const src = node.getAttribute('src');
        if (!src?.startsWith(imagePath)) continue;
        const url = new URL(src, location.origin);
        if (url.origin !== location.origin || !url.pathname.startsWith(imagePath)) continue;
        element.src = url.href;
        element.alt = node.getAttribute('alt') || '';
      }
      for (const name of ['colspan', 'rowspan', 'start', 'value']) {
        const value = node.getAttribute(name);
        if (/^-?\d+$/.test(value || '')) element.setAttribute(name, value);
      }
      copyChildren(node, element);
      target.append(element);
    }
  }

  copyChildren(template.content, result);
  return result;
}

function plainText(node) {
  if (node.nodeType === Node.TEXT_NODE) return node.data.replace(/\s+/g, ' ');
  const tag = node.localName;
  if (tag === 'img') return node.alt;
  if (tag === 'pre') return '\n' + node.textContent + '\n';
  const content = Array.from(node.childNodes, plainText).join('');
  if (tag === 'td' || tag === 'th') return content + '\t';
  return textBlocks.has(tag) ? '\n' + content + '\n' : content;
}

function downloadText(parts) {
  const link = document.createElement('a');
  const blob = new Blob(['\uFEFF', parts.join('\n\n'), '\n'], {type: 'text/plain;charset=utf-8'});
  const url = URL.createObjectURL(blob);
  link.href = url;
  link.download = (bookTitle.replace(/[<>:"/\\|?*\u0000-\u001f]/g, '_').trim() || 'sach') + '.txt';
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

async function exportBook(format) {
  const status = $('exportStatus');
  const printBook = $('printBook');
  const pdf = format === 'PDF';
  const parts = [bookTitle];
  const output = document.createDocumentFragment();
  $('exportTxt').disabled = $('exportPdf').disabled = true;

  if (pdf) {
    const heading = document.createElement('h1');
    heading.textContent = bookTitle;
    output.append(heading);
  }

  try {
    for (const chapter of chapters) {
      status.textContent = 'Đang chuẩn bị ' + format + ' · Mục ' + (chapter.index + 1) + ' / ' + chapters.length + '…';
      const data = await fetchChapter(chapter.index);
      const content = exportContent(data.content_html);
      if (pdf) {
        const section = document.createElement('section');
        const heading = document.createElement('h2');
        heading.textContent = data.title;
        section.append(heading, content);
        output.append(section);
      } else {
        const text = plainText(content).replace(/[ \t]+\n/g, '\n').replace(/\n{3,}/g, '\n\n').trim();
        parts.push([data.title, text].filter(Boolean).join('\n\n'));
      }
    }

    if (pdf) {
      status.textContent = 'Đang tải ảnh cho bản in…';
      printBook.replaceChildren(output);
      const images = await Promise.allSettled(Array.from(printBook.querySelectorAll('img'), img => img.decode()));
      const missingImages = images.filter(result => result.status === 'rejected').length;
      status.textContent = (missingImages ? 'Không tải được ' + missingImages + ' ảnh. ' : '') +
        'Chọn “Lưu dưới dạng PDF” trong hộp thoại in.';
      document.body.dataset.printBook = '';
      window.print();
    } else {
      downloadText(parts);
      status.textContent = 'Đã tạo tệp TXT.';
    }
  } catch (error) {
    status.textContent = 'Không xuất được ' + format + '. ' + error.message;
    clearPrintBook();
  } finally {
    $('exportTxt').disabled = $('exportPdf').disabled = false;
  }
}

function clearPrintBook() {
  delete document.body.dataset.printBook;
  $('printBook').replaceChildren();
}

window.addEventListener('afterprint', clearPrintBook);
$('previous').onclick = () => read(index - 1);
$('next').onclick = () => read(index + 1);
$('chapters').onchange = () => read(Number($('chapters').value));
$('smaller').onclick = () => font(-2);
$('larger').onclick = () => font(2);
$('theme').onclick = () => {
  theme = theme === 'dark' ? 'light' : 'dark';
  applyTheme();
  try {
    localStorage.setItem('epubTheme', theme);
  } catch {}
};
$('exportTxt').onclick = () => exportBook('TXT');
$('exportPdf').onclick = () => exportBook('PDF');
applyTheme();

(async () => {
  try {
    const data = await fetchEpub('', 'Không mở được EPUB.');
    bookRevision = data.revision;
    chapters = data.chapters;
    if (!chapters.length) throw new Error('EPUB chưa có mục để đọc.');
    bookTitle = data.title || 'Sách EPUB';
    $('title').textContent = bookTitle;
    document.title = bookTitle + ' — EpubCrawler';
    for (const chapter of chapters) {
      const option = document.createElement('option');
      option.value = chapter.index;
      option.textContent = chapter.title;
      $('chapters').append(option);
    }
    $('chapters').disabled = $('exportTxt').disabled = $('exportPdf').disabled = false;
    await read(Math.trunc(Number(bookmark.index) || 0), Math.max(0, Number(bookmark.y) || 0));
  } catch (error) {
    showUnavailable(error.message);
  } finally {
    initialized = true;
  }
})();
