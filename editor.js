/* EPUB editor. All revision-changing requests share one queue. */
(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const jobId = decodeURIComponent(location.pathname.split('/').filter(Boolean).pop() || '');
  const base = '/api/crawl/' + encodeURIComponent(jobId) + '/editor';
  const fields = {title:'bookTitle', author:'bookAuthor', translator:'bookTranslator', language:'bookLanguage', description:'bookDescription'};
  const state = {ready:false, conflict:false, revision:null, overview:null, metadata:{}, metadataDirty:false,
    metadataGeneration:0, chapter:null, chapterDirty:false, chapterGeneration:0, items:[], page:0, total:0,
    selected:new Set(), busy:0, saving:false, error:null, preview:null, chapterToken:0, listToken:0};
  let queue = Promise.resolve(), saveTimer, searchTimer, savedRange = null, selectedImage = null;
  let coverFile = null, coverBitmap = null, coverObjectURL = null, imageAction = 'insert', confirmCallback = null, leaving = false;

  async function request(path = '', options = {}) {
    const config = {...options, headers:{...options.headers}};
    if (config.body && !(config.body instanceof FormData)) {
      config.headers['Content-Type'] = 'application/json';
      config.body = JSON.stringify(config.body);
    }
    const response = await fetch(base + path, {...config, cache:'no-store'});
    let data;
    try { data = await response.json(); } catch { data = {error:'Máy chủ trả về dữ liệu không đọc được.'}; }
    if (!response.ok) {
      const error = new Error(data.error || 'Không thực hiện được thao tác. Vui lòng thử lại.');
      error.status = response.status;
      if (response.status === 409 && state.ready) state.conflict = true;
      throw error;
    }
    return data;
  }
  function dirty() { return state.metadataDirty || state.chapterDirty; }
  function notify(text) { $('feedback').textContent = text; }
  function fail(error) {
    state.error = error;
    if (error.status === 409 && state.ready) { state.conflict = true; invalidatePreview(); }
    $('errorPanel').hidden = false;
    $('errorMessage').textContent = state.conflict
      ? 'Bản trên máy chủ đã thay đổi. Đã dừng lưu để tránh ghi đè. Nội dung bạn đang sửa vẫn được giữ ở đây. ' + error.message
      : error.message;
    $('retryButton').hidden = state.conflict;
    $('reloadButton').hidden = !state.conflict;
    $('downloadDraftButton').hidden = !dirty();
    controls();
  }
  function clearError() { state.error = null; $('errorPanel').hidden = true; }
  function overview(data) {
    state.overview = data;
    state.revision = data.revision;
    $('bookHeading').textContent = data.metadata?.title || 'Chỉnh sửa EPUB';
    document.title = ($('bookHeading').textContent) + ' — Chỉnh sửa EPUB';
    $('bookSummary').textContent = (data.included_count ?? 0) + ' / ' + (data.chapter_count ?? 0) + ' chương được đưa vào EPUB. Sau khi lưu, Đọc EPUB, Đọc chương và tải file sẽ dùng bản đã sửa. Xuất EPUB mới tạo thêm một phiên bản trong lịch sử.';
    $('warningsList').replaceChildren();
    const warnings = Array.isArray(data.warnings) ? data.warnings : [];
    for (const warning of warnings) { const item = document.createElement('li'); item.textContent = String(warning); $('warningsList').append(item); }
    $('warningsPanel').hidden = warnings.length === 0;
  }
  function controls() {
    const locked = !state.ready || state.conflict || state.busy > 0;
    for (const panel of ['metadataPanel','chaptersPanel','cleanerPanel']) {
      $(panel).querySelectorAll('input,textarea,select,button').forEach(node => { node.disabled = locked; });
    }
    for (const id of ['saveButton','undoButton','redoButton','exportButton']) $(id).disabled = locked;
    $('undoButton').disabled = locked || !state.overview?.can_undo;
    $('redoButton').disabled = locked || !state.overview?.can_redo;
    $('previousPage').disabled = locked || state.page === 0;
    $('nextPage').disabled = locked || (state.page + 1) * 100 >= state.total;
    $('selectPageButton').disabled = locked || !state.items.length;
    $('clearSelectionButton').disabled = locked || !state.selected.size;
    $('removeCoverButton').disabled = locked || !state.metadata.cover;
    for (const id of ['chapterTitle','chapterIncluded','moveUpButton','moveDownButton','boldButton','italicButton','paragraphButton','headingButton','insertImageButton','previewChapterButton']) {
      $(id).disabled = locked || !state.chapter;
    }
    $('moveUpButton').disabled ||= !state.chapter || state.chapter.position <= 0;
    $('moveDownButton').disabled ||= !state.chapter || state.chapter.position >= (state.overview?.chapter_count ?? 0) - 1;
    $('cleanSelectionButton').disabled = locked || !selectionText();
    for (const id of ['deleteImageButton','replaceImageButton','imageAsCoverButton']) $(id).disabled = locked || !selectedImage?.isConnected;
    $('applyReplaceButton').disabled = locked || !validPreview();
    $('previewReplaceButton').disabled = locked || !$('findText').value || !scopeIdsValid();
    const doc = $('editorFrame').contentDocument;
    if (doc?.body) doc.body.contentEditable = String(!locked && !!state.chapter);
    $('editorFrame').classList.toggle('locked', locked);
    let label = !state.ready ? 'Đang tải…' : state.conflict ? 'Xung đột — chưa lưu' : state.error ? 'Lưu chưa hoàn tất' : state.saving ? 'Đang lưu…' : dirty() ? 'Có thay đổi chưa lưu' : 'Đã lưu';
    $('saveStatus').textContent = label;
    $('saveStatus').dataset.state = state.conflict ? 'conflict' : state.error ? 'error' : dirty() ? 'dirty' : 'saved';
    $('selectionCount').textContent = 'Đã chọn ' + state.selected.size + ' chương để dọn chữ.';
    $('scopeSummary').textContent = $('replaceScope').value === 'selected' ? 'Đã chọn ' + state.selected.size + ' chương. Chọn hoặc bỏ chọn trong mục lục ở tab Nội dung chương.'
      : $('replaceScope').value === 'current' ? (state.chapter ? 'Chương đang mở: ' + state.chapter.title : 'Chưa chọn chương. Mở một chương ở tab Nội dung chương.') : 'Áp dụng cho tất cả chương trong sách.';
  }
  function serial(task) {
    const result = queue.then(task);
    queue = result.catch(() => {});
    return result;
  }
  async function action(task, flush = true) {
    clearTimeout(saveTimer);
    state.busy++;
    controls();
    try {
      return await serial(async () => {
        if (!state.ready || state.conflict) return;
        if (flush) await flushPending();
        return await task();
      });
    } catch (error) { fail(error); return null; }
    finally { state.busy--; controls(); }
  }
  function changed(kind) {
    if (kind === 'metadata') { state.metadataDirty = true; state.metadataGeneration++; }
    else { state.chapterDirty = true; state.chapterGeneration++; }
    invalidatePreview();
    clearTimeout(saveTimer);
    if (!state.conflict) saveTimer = setTimeout(save, 900);
    controls();
  }
  async function save() {
    clearTimeout(saveTimer);
    if (!state.ready || state.conflict) return;
    try { await serial(flushPending); } catch (error) { fail(error); }
  }
  async function flushPending() {
    if (state.conflict) throw new Error('Đã dừng lưu vì có xung đột.');
    state.saving = true; controls();
    try {
      while (dirty()) {
        if (state.metadataDirty) {
          const version = state.metadataGeneration;
          const data = await request('/metadata', {method:'PUT',body:{revision:state.revision,metadata:{...state.metadata}}});
          overview(data);
          if (version === state.metadataGeneration) {
            state.metadataDirty = false;
            if (data.metadata) { state.metadata = {...data.metadata}; renderMetadata(); }
          }
        }
        if (state.chapterDirty && state.chapter) {
          const version = state.chapterGeneration, chapterId = state.chapter.id;
          const snapshot = {title:state.chapter.title,content_html:state.chapter.content_html,excluded:state.chapter.excluded};
          const data = await request('/chapters/' + encodeURIComponent(chapterId), {method:'PUT',body:{revision:state.revision,...snapshot}});
          overview(data);
          if (version === state.chapterGeneration && chapterId === state.chapter?.id) {
            const canonical = data.chapter || await request('/chapters/' + encodeURIComponent(chapterId));
            if (version === state.chapterGeneration && chapterId === state.chapter?.id) {
              state.chapterDirty = false;
              state.chapter = {...state.chapter,...canonical};
              $('chapterTitle').value = state.chapter.title || '';
              $('chapterIncluded').checked = !state.chapter.excluded;
              // Avoid moving the caret when the server did not normalize anything.
              if (sanitize(state.chapter.content_html) !== sanitize(snapshot.content_html)) mountEditor(state.chapter.content_html);
              updateChapterItem(state.chapter);
            }
          }
        }
      }
      clearError();
    } finally { state.saving = false; controls(); }
  }
  function renderMetadata() {
    for (const [key,id] of Object.entries(fields)) {
      const input = $(id), value = state.metadata[key] || '';
      if (input.tagName === 'SELECT' && ![...input.options].some(option => option.value === value)) {
        const option = new Option(value || 'Chưa xác định',value); input.add(option);
      }
      input.value = value;
    }
    $('coverImage').hidden = !state.metadata.cover;
    $('coverEmpty').hidden = !!state.metadata.cover;
    if (state.metadata.cover) $('coverImage').src = base + '/assets/' + encodeURIComponent(state.metadata.cover);
    else $('coverImage').removeAttribute('src');
  }
  function setTab(id) {
    const tabs = ['tabMetadata','tabChapters','tabCleaner'];
    tabs.forEach(tab => {
      const active = tab === id; $(tab).setAttribute('aria-selected',String(active)); $(tab).tabIndex = active ? 0 : -1;
      $($(tab).getAttribute('aria-controls')).hidden = !active;
    });
    controls();
  }
  async function loadList() {
    const token = ++state.listToken;
    $('listStatus').textContent = 'Đang tải mục lục…';
    const data = await request('/chapters?' + new URLSearchParams({page:state.page,q:$('chapterSearch').value}));
    if (token !== state.listToken) return;
    state.items = data.items || []; state.total = data.total || 0; state.page = data.page ?? state.page;
    if (state.page > 0 && !state.items.length) { state.page--; return loadList(); }
    renderList();
  }
  function renderList() {
    $('chapterList').replaceChildren();
    for (const item of state.items) {
      const li = document.createElement('li'); li.className = 'chapter-item'; li.dataset.chapterId = item.id;
      li.classList.toggle('current', item.id === state.chapter?.id);
      const label = document.createElement('label'); label.className = 'check';
      const check = document.createElement('input'); check.type = 'checkbox'; check.dataset.chapterId = item.id; check.dataset.role = 'scope';
      check.setAttribute('aria-label','Chọn để dọn chữ: ' + item.title); check.checked = state.selected.has(item.id);
      check.addEventListener('change',() => { check.checked ? state.selected.add(item.id) : state.selected.delete(item.id); invalidatePreview(); controls(); });
      label.append(check);
      const button = document.createElement('button'); button.className = 'chapter-open'; button.dataset.chapterId = item.id;
      button.setAttribute('aria-current',String(item.id === state.chapter?.id));
      const title = document.createElement('span'); title.textContent = ((item.position ?? 0) + 1) + '. ' + item.title;
      const info = document.createElement('small'); info.textContent = (item.excluded ? 'Không đưa vào EPUB · ' : '') + (item.character_count || 0) + ' ký tự · ' + (item.image_count || 0) + ' ảnh';
      button.append(title,info); button.addEventListener('click',() => switchChapter(item.id)); li.append(label,button); $('chapterList').append(li);
    }
    $('listStatus').textContent = state.total ? state.total + ' chương' : ($('chapterSearch').value ? 'Không có chương khớp với từ tìm kiếm.' : 'Sách chưa có chương. Bấm “Thêm chương” để bắt đầu.');
    $('pageInfo').textContent = 'Trang ' + (state.page + 1) + ' / ' + Math.max(1,Math.ceil(state.total / 100)); controls();
  }
  function updateChapterItem(chapter) {
    const item = state.items.find(item => item.id === chapter.id);
    if (item) Object.assign(item,chapter);
    $('chapterInfo').textContent = (chapter.character_count ?? '') + ' ký tự · ' + (chapter.image_count ?? 0) + ' ảnh';
    renderList();
  }
  function switchChapter(id) {
    const token = ++state.chapterToken;
    return action(async () => {
      if (token !== state.chapterToken) return;
      await loadChapter(id,token);
    });
  }
  async function loadChapter(id, token = ++state.chapterToken) {
    const chapter = await request('/chapters/' + encodeURIComponent(id));
    if (token !== state.chapterToken) return;
    state.chapter = {...chapter,content_html:sanitize(chapter.content_html || '')}; state.chapterDirty = false;
    state.chapterGeneration++; savedRange = null; selectedImage = null;
    $('chapterEmpty').hidden = true; $('chapterEditor').hidden = false;
    $('chapterTitle').value = chapter.title || ''; $('chapterIncluded').checked = !chapter.excluded;
    mountEditor(state.chapter.content_html); updateChapterItem(chapter); invalidatePreview(); controls();
  }
  async function refreshBook() {
    state.metadata = {...state.overview.metadata}; state.metadataDirty = false; renderMetadata();
    await loadList();
    if (state.chapter) {
      try { await loadChapter(state.chapter.id); }
      catch (error) { if (error.status !== 404) throw error; state.chapter = null; }
    }
    if (!state.chapter && state.items.length) await loadChapter(state.items[0].id);
    if (!state.chapter) { $('chapterEditor').hidden = true; $('chapterEmpty').hidden = false; state.chapterDirty = false; }
  }

  // Rebuild a small allowlist of inert book markup; never retain event handlers or active embeds.
  function safeURL(value, image = false) {
    try {
      if (image && /^data:image\/(png|jpeg|gif|webp);base64,[a-z0-9+/=\s]+$/i.test(value)) return value;
      const url = new URL(value, location.origin);
      if (!['http:','https:'].includes(url.protocol)) return '';
      if (url.origin === location.origin && url.pathname.startsWith(base + '/assets/')) return url.pathname;
      return url.href;
    } catch { return ''; }
  }
  function sanitize(html) {
    const parsed = new DOMParser().parseFromString(String(html || ''),'text/html');
    const target = document.implementation.createHTMLDocument('');
    const allowed = new Set(['P','BR','H1','H2','H3','H4','H5','H6','STRONG','B','EM','I','U','S','BLOCKQUOTE','UL','OL','LI','PRE','CODE','HR','IMG','A','TABLE','THEAD','TBODY','TFOOT','TR','TD','TH','CAPTION','SUB','SUP']);
    const banned = new Set(['SCRIPT','STYLE','IFRAME','OBJECT','EMBED','SVG','MATH','FORM','INPUT','BUTTON','SELECT','TEXTAREA','META','LINK','BASE','TEMPLATE','VIDEO','AUDIO','SOURCE','NOSCRIPT']);
    function copy(node,parent) {
      if (node.nodeType === 3) { parent.append(target.createTextNode(node.textContent)); return; }
      if (node.nodeType !== 1 || banned.has(node.tagName)) return;
      if (!allowed.has(node.tagName)) {
        const wrapper = ['DIV','SECTION','ARTICLE'].includes(node.tagName) ? target.createElement('div') : parent;
        for (const child of node.childNodes) copy(child,wrapper);
        if (wrapper !== parent) parent.append(wrapper);
        return;
      }
      const out = target.createElement(node.tagName.toLowerCase());
      if (node.tagName === 'IMG') {
        const src = safeURL(node.getAttribute('src') || '',true); if (!src) return;
        out.setAttribute('src',src); out.setAttribute('alt',node.getAttribute('alt') || '');
      }
      if (node.tagName === 'A') { const href = safeURL(node.getAttribute('href') || ''); if (href) out.setAttribute('href',href); }
      if (node.getAttribute('title')) out.setAttribute('title',node.getAttribute('title'));
      if (['TD','TH'].includes(node.tagName)) for (const attr of ['colspan','rowspan']) {
        const value = Number(node.getAttribute(attr)); if (value > 0 && value < 100) out.setAttribute(attr,String(value));
      }
      for (const child of node.childNodes) copy(child,out);
      parent.append(out);
    }
    for (const node of parsed.body.childNodes) copy(node,target.body);
    return target.body.innerHTML;
  }
  function escapeHTML(value) { return String(value).replace(/[&<>"']/g,c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])); }
  function frameHTML(html, editable = false) {
    return '<!doctype html><html lang="vi"><head><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="default-src &#39;none&#39;; img-src http: https: data:; style-src &#39;unsafe-inline&#39;; base-uri &#39;none&#39;; form-action &#39;none&#39;"><style>body{font:18px/1.85 Arial,sans-serif;color:#252a33;background:white;max-width:48rem;padding:20px;margin:0 auto;overflow-wrap:anywhere;min-height:250px;outline:none}img{max-width:100%;height:auto}img[data-selected]{outline:3px solid #2563eb}pre{white-space:pre-wrap}table{max-width:100%;border-collapse:collapse}td,th{border:1px solid #ddd;padding:4px}a{color:#1d4ed8}</style></head><body id="chapterContent" role="textbox" aria-label="Nội dung chương" aria-multiline="true" contenteditable="' + editable + '">' + sanitize(html) + '</body></html>';
  }
  function mountEditor(html) {
    const frame = document.createElement('iframe'); frame.id = 'editorFrame'; frame.title = 'Soạn nội dung chương'; frame.setAttribute('sandbox','allow-same-origin');
    frame.addEventListener('load',() => {
      if (frame !== $('editorFrame')) return;
      const doc = frame.contentDocument;
      doc.addEventListener('click',event => {
        if (event.target.closest('a')) event.preventDefault();
        selectImage(event.target.tagName === 'IMG' ? event.target : null);
      });
      doc.addEventListener('input',() => {
        if (!state.ready || state.conflict || state.busy || !state.chapter) return;
        state.chapter.content_html = sanitize(doc.body.innerHTML); changed('chapter');
      });
      doc.addEventListener('selectionchange',rememberSelection);
      doc.addEventListener('paste',event => {
        event.preventDefault();
        if (state.conflict || state.busy) return;
        const text = (event.clipboardData?.getData('text/plain') || '').replace(/\r\n?/g,'\n');
        const html = text.split(/\n\n+/).map(p => '<p>' + escapeHTML(p).replace(/\n/g,'<br>') + '</p>').join('');
        doc.execCommand('insertHTML',false,html); captureBody();
      });
      doc.addEventListener('drop',event => event.preventDefault());
      doc.addEventListener('keydown',event => {
        if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 's') { event.preventDefault(); save(); }
      });
      try { doc.execCommand('defaultParagraphSeparator',false,'p'); } catch { /* browser default is usable */ }
      controls();
    },{once:true});
    $('editorFrame').replaceWith(frame); frame.srcdoc = frameHTML(html,true);
    savedRange = null; selectedImage = null; $('imageTools').hidden = true;
  }
  function captureBody() {
    if (!state.chapter || state.conflict) return;
    state.chapter.content_html = sanitize($('editorFrame').contentDocument.body.innerHTML); changed('chapter');
  }
  function rememberSelection() {
    const selection = $('editorFrame').contentWindow?.getSelection();
    if (selection?.rangeCount && $('editorFrame').contentDocument.body.contains(selection.anchorNode)) savedRange = selection.getRangeAt(0).cloneRange();
    $('cleanSelectionButton').disabled = !state.ready || state.conflict || !!state.busy || !selectionText();
  }
  function selectionText() { try { return savedRange?.toString().trim() || ''; } catch { return ''; } }
  function restoreSelection() {
    const doc = $('editorFrame').contentDocument, selection = $('editorFrame').contentWindow.getSelection();
    doc.body.focus();
    if (savedRange && doc.body.contains(savedRange.commonAncestorContainer)) { selection.removeAllRanges(); selection.addRange(savedRange); }
  }
  function selectImage(image) {
    selectedImage?.removeAttribute('data-selected'); selectedImage = image;
    image?.setAttribute('data-selected','true'); $('imageTools').hidden = !image; controls();
  }
  function previewChapter() {
    if (!state.chapter) return;
    $('previewTitle').textContent = state.chapter.title || 'Xem trước chương';
    const frame = document.createElement('iframe'); frame.id = 'previewFrame'; frame.title = 'Xem trước nội dung đã làm sạch'; frame.setAttribute('sandbox','');
    $('previewFrame').replaceWith(frame); frame.srcdoc = frameHTML(state.chapter.content_html,false);
    $('previewDialog').showModal();
  }
  function invalidatePreview() { state.preview = null; $('applyReplaceButton').disabled = true; $('replaceResults').hidden = true; }
  function scopeIdsValid() { return $('replaceScope').value === 'all' || ($('replaceScope').value === 'selected' ? state.selected.size > 0 : !!state.chapter); }
  function replaceParams() {
    return {revision:state.revision,find:$('findText').value,replace:$('replaceText').value,mode:$('replaceMode').value,
      case_sensitive:$('caseSensitive').checked,chapter_ids:$('replaceScope').value === 'all' ? null : $('replaceScope').value === 'selected' ? [...state.selected].sort() : (state.chapter ? [state.chapter.id] : [])};
  }
  function validPreview() { return !!state.preview && state.preview.match_count > 0 && JSON.stringify(replaceParams()) === state.preview.signature; }
  function renderSamples(data) {
    $('replaceResults').hidden = false; $('replaceSummary').textContent = data.match_count + ' lần trùng khớp trong ' + data.chapter_count + ' chương';
    $('replaceSamples').replaceChildren();
    for (const sample of data.samples || []) {
      const article = document.createElement('article'); article.className = 'sample';
      const title = document.createElement('h4'); title.textContent = sample.title + ' · ' + sample.count + ' lần'; article.append(title);
      const columns = document.createElement('div'); columns.className = 'two-columns';
      for (const [key,label] of [['before','Trước'],['after','Sau']]) {
        const column = document.createElement('div'), heading = document.createElement('strong'), text = document.createElement('pre');
        heading.textContent = label; text.textContent = sample[key] || ''; if (key === 'after') text.className = 'after'; column.append(heading,text); columns.append(column);
      }
      article.append(columns); $('replaceSamples').append(article);
    }
  }
  function confirmAction(title,message,callback) {
    $('confirmTitle').textContent = title; $('confirmMessage').textContent = message; confirmCallback = callback; $('confirmDialog').showModal();
  }
  async function upload(file) {
    if (!file || !['image/png','image/jpeg','image/gif','image/webp'].includes(file.type)) throw new Error('Hãy chọn ảnh PNG, JPEG, GIF hoặc WebP.');
    if (file.size > 10 * 1024 * 1024) throw new Error('Ảnh vượt quá 10 MB. Hãy chọn ảnh nhỏ hơn.');
    const form = new FormData(); form.append('file',file); return request('/assets',{method:'POST',body:form});
  }
  function drawCover() {
    if (!coverBitmap) return;
    const w = coverBitmap.naturalWidth, h = coverBitmap.naturalHeight;
    let sx = 0, sy = 0, sw = w, sh = h;
    if ($('coverMode').value === 'crop') { if (w / h > 2 / 3) { sw = h * 2 / 3; sx = (w - sw) / 2; } else { sh = w * 3 / 2; sy = (h - sh) / 2; } }
    const scale = Math.min(1,1600 / Math.max(sw,sh)), canvas = $('coverCanvas');
    canvas.width = Math.max(1,Math.round(sw * scale)); canvas.height = Math.max(1,Math.round(sh * scale));
    canvas.getContext('2d').drawImage(coverBitmap,sx,sy,sw,sh,0,0,canvas.width,canvas.height);
    $('cropHint').textContent = $('coverMode').value === 'crop' ? 'Cắt phần giữa ảnh thành bìa dọc 2:3. Ảnh gốc không bị sửa.' : 'Giữ toàn bộ ảnh gốc, kể cả ảnh động.';
  }
  async function chooseCover(file) {
    try {
      if (!file) return;
      if (!['image/png','image/jpeg','image/gif','image/webp'].includes(file.type) || file.size > 10 * 1024 * 1024) throw new Error('Chọn ảnh PNG, JPEG, GIF hoặc WebP tối đa 10 MB.');
      if (coverObjectURL) URL.revokeObjectURL(coverObjectURL);
      coverFile = file; coverObjectURL = URL.createObjectURL(file); coverBitmap = new Image();
      await new Promise((resolve,reject) => { coverBitmap.onload = resolve; coverBitmap.onerror = () => reject(new Error('Không mở được ảnh này.')); coverBitmap.src = coverObjectURL; });
      $('coverMode').value = 'full'; drawCover(); $('coverDialog').showModal();
    } catch (error) { fail(error); }
    finally { $('coverFile').value = ''; }
  }
  async function imageFileChanged(event) {
    const file = event.target.files[0]; event.target.value = ''; if (!file) return;
    const target = selectedImage, targetChapter = state.chapter?.id;
    await action(async () => {
      if (!state.chapter || state.chapter.id !== targetChapter) return;
      const asset = await upload(file), doc = $('editorFrame').contentDocument;
      const image = doc.createElement('img'); image.src = safeURL(asset.url || base + '/assets/' + encodeURIComponent(asset.id),true); image.alt = '';
      if (imageAction === 'replace' && target?.isConnected) target.replaceWith(image);
      else { restoreSelection(); const selection = $('editorFrame').contentWindow.getSelection();
        if (selection.rangeCount && doc.body.contains(selection.getRangeAt(0).commonAncestorContainer)) { const range = selection.getRangeAt(0); range.deleteContents(); range.insertNode(image); range.setStartAfter(image); range.collapse(true); }
        else doc.body.append(image);
      }
      selectImage(image); captureBody(); await flushPending();
    });
    imageAction = 'insert';
  }
  function downloadDraft() {
    const blob = new Blob([JSON.stringify({job_id:jobId,revision:state.revision,metadata:state.metadata,chapter:state.chapter},null,2)],{type:'application/json'});
    const url = URL.createObjectURL(blob), a = document.createElement('a'); a.href = url; a.download = 'ban-sua-chua-luu.json'; a.click(); setTimeout(() => URL.revokeObjectURL(url),1000);
  }
  async function initialize() {
    state.ready = false; state.busy++; clearError(); controls();
    try {
      overview(await request()); state.metadata = {...state.overview.metadata}; state.ready = true; renderMetadata();
      await loadList(); if (state.items.length) await loadChapter(state.items[0].id);
      notify('Chỉnh sửa thông tin và nội dung tại đây. Bản EPUB gốc được giữ lại khi xuất sách mới.');
    } catch (error) { fail(error); }
    finally { state.busy--; controls(); }
  }

  $('originalLink').href = '/dashboard/' + encodeURIComponent(jobId);
  Object.entries(fields).forEach(([key,id]) => $(id).addEventListener('input',() => { state.metadata[key] = $(id).value; changed('metadata'); }));
  $('metadataForm').addEventListener('submit',event => { event.preventDefault(); save(); });
  const tabs = ['tabMetadata','tabChapters','tabCleaner'];
  tabs.forEach((id,index) => {
    $(id).addEventListener('click',() => setTab(id));
    $(id).addEventListener('keydown',event => {
      if (!['ArrowLeft','ArrowRight','Home','End'].includes(event.key)) return; event.preventDefault();
      const next = event.key === 'Home' ? 0 : event.key === 'End' ? 2 : (index + (event.key === 'ArrowRight' ? 1 : 2)) % 3;
      setTab(tabs[next]); $(tabs[next]).focus();
    });
  });
  $('saveButton').addEventListener('click',save);
  $('retryButton').addEventListener('click',() => state.ready ? action(async () => { await loadList(); if (!state.chapter && state.items.length) await loadChapter(state.items[0].id); notify('Đã thử lại thành công.'); }) : initialize());
  $('downloadDraftButton').addEventListener('click',downloadDraft);
  $('reloadButton').addEventListener('click',() => confirmAction('Tải lại bản trên máy chủ?','Các thay đổi chưa lưu sẽ bị bỏ. Bạn có thể hủy và tải bản sửa chưa lưu về trước.',() => { leaving = true; location.reload(); }));
  $('chapterTitle').addEventListener('input',() => { if (state.chapter) { state.chapter.title = $('chapterTitle').value; changed('chapter'); } });
  $('chapterIncluded').addEventListener('change',() => { if (state.chapter) { state.chapter.excluded = !$('chapterIncluded').checked; changed('chapter'); } });
  $('chapterSearch').addEventListener('input',() => {
    clearTimeout(searchTimer); const token = ++state.listToken;
    searchTimer = setTimeout(() => action(async () => { if (token !== state.listToken) return; state.page = 0; await loadList(); }),250);
  });
  $('previousPage').addEventListener('click',() => action(async () => { state.page--; await loadList(); }));
  $('nextPage').addEventListener('click',() => action(async () => { state.page++; await loadList(); }));
  $('selectPageButton').addEventListener('click',() => { state.items.forEach(item => state.selected.add(item.id)); invalidatePreview(); renderList(); });
  $('clearSelectionButton').addEventListener('click',() => { state.selected.clear(); invalidatePreview(); renderList(); });
  for (const [id,direction] of [['moveUpButton','up'],['moveDownButton','down']]) $(id).addEventListener('click',() => action(async () => {
    overview(await request('/chapters/' + encodeURIComponent(state.chapter.id) + '/move',{method:'POST',body:{revision:state.revision,direction}})); await refreshBook();
  }));
  for (const [id,path] of [['undoButton','/undo'],['redoButton','/redo']]) $(id).addEventListener('click',() => action(async () => {
    overview(await request(path,{method:'POST',body:{revision:state.revision}})); invalidatePreview(); await refreshBook(); notify(id === 'undoButton' ? 'Đã hoàn tác thay đổi vừa rồi.' : 'Đã làm lại thay đổi.');
  }));
  $('addChapterButton').addEventListener('click',() => { $('newChapterTitle').value = ''; $('addChapterDialog').showModal(); $('newChapterTitle').focus(); });
  $('cancelAddChapterButton').addEventListener('click',() => $('addChapterDialog').close());
  $('addChapterForm').addEventListener('submit',event => { event.preventDefault(); const title = $('newChapterTitle').value.trim(); if (!title) return;
    $('addChapterDialog').close(); action(async () => {
      const body = {revision:state.revision,title,content_html:'<p><br></p>'}; if (state.chapter) body.after_id = state.chapter.id;
      const data = await request('/chapters',{method:'POST',body}); overview(data); $('chapterSearch').value = ''; state.page = 0; await loadList(); await loadChapter(data.chapter_id);
    });
  });
  document.querySelectorAll('[data-command]').forEach(button => {
    button.addEventListener('mousedown',event => event.preventDefault());
    button.addEventListener('click',() => { if (state.conflict || state.busy || !state.chapter) return; restoreSelection();
      const command = button.dataset.command; $('editorFrame').contentDocument.execCommand(['p','h2'].includes(command) ? 'formatBlock' : command,false,['p','h2'].includes(command) ? command : null); captureBody();
    });
  });
  $('previewChapterButton').addEventListener('click',previewChapter);
  $('closePreviewButton').addEventListener('click',() => $('previewDialog').close());
  $('previewDialog').addEventListener('close',() => { $('previewFrame').removeAttribute('srcdoc'); $('previewFrame').src = 'about:blank'; });
  $('cleanSelectionButton').addEventListener('click',() => {
    const text = selectionText(); if (!text) return; $('findText').value = text; $('replaceText').value = ''; $('replaceMode').value = 'line'; $('replaceScope').value = 'all'; invalidatePreview(); setTab('tabCleaner'); $('findText').focus();
  });
  for (const id of ['findText','replaceText','replaceMode','replaceScope','caseSensitive']) $(id).addEventListener('input',() => { invalidatePreview(); controls(); });
  $('cleanerForm').addEventListener('submit',event => { event.preventDefault(); if (!$('findText').value || !scopeIdsValid()) return;
    action(async () => { const params = replaceParams(), data = await request('/replace/preview',{method:'POST',body:params});
      if (JSON.stringify(params) !== JSON.stringify(replaceParams())) return;
      state.preview = {...data,signature:JSON.stringify(params),params}; renderSamples(data); controls();
    });
  });
  $('applyReplaceButton').addEventListener('click',() => {
    if (!validPreview()) return; const preview = state.preview;
    confirmAction('Áp dụng dọn chữ?', 'Thay đổi ' + preview.match_count + ' lần trùng khớp trong ' + preview.chapter_count + ' chương? Bạn có thể hoàn tác sau khi áp dụng.',() => action(async () => {
      if (!validPreview() || state.preview !== preview) { notify('Nội dung đã thay đổi. Hãy xem trước lại.'); return; }
      const data = await request('/replace/apply',{method:'POST',body:{...preview.params,preview_token:preview.preview_token}});
      overview(data); invalidatePreview(); await refreshBook(); notify('Đã dọn ' + data.match_count + ' lần trùng khớp trong ' + data.chapter_count + ' chương.');
    }));
  });
  $('confirmActionButton').addEventListener('click',() => { const callback = confirmCallback; confirmCallback = null; $('confirmDialog').close(); callback?.(); });
  $('cancelActionButton').addEventListener('click',() => { confirmCallback = null; $('confirmDialog').close(); });
  $('confirmDialog').addEventListener('cancel',() => { confirmCallback = null; });
  $('exportButton').textContent = 'Xuất EPUB mới';
  $('exportButton').addEventListener('click',() => confirmAction('Xuất EPUB mới?', 'Lưu các thay đổi và tạo một lượt xuất EPUB mới trong tab mới. Lượt tải và file EPUB gốc được giữ lại.',async () => {
    // Open during the confirmation click so popup blockers do not interrupt an async save.
    const target = window.open('about:blank','_blank');
    if (target) { target.opener = null; target.document.title = 'Đang xuất EPUB mới…'; target.document.body.textContent = 'Đang lưu và chuẩn bị EPUB mới…'; }
    const result = await action(async () => {
      const data = await request('/export',{method:'POST',body:{revision:state.revision}});
      const url = '/dashboard/' + encodeURIComponent(data.job_id);
      notify('Đã tạo lượt xuất EPUB mới. Theo dõi tiến trình trong tab mới.');
      if (target && !target.closed) target.location.replace(url);
      else { leaving = true; location.assign(url); }
      return true;
    });
    if (!result && target && !target.closed) target.close();
  }));
  $('coverFile').addEventListener('change',event => chooseCover(event.target.files[0]));
  $('coverMode').addEventListener('change',drawCover);
  $('cancelCoverButton').addEventListener('click',() => $('coverDialog').close());
  $('coverDialog').addEventListener('close',() => { if (coverObjectURL) URL.revokeObjectURL(coverObjectURL); coverObjectURL = null; coverBitmap = null; });
  $('confirmCoverButton').addEventListener('click',async () => {
    let file = coverFile; if (!file) return;
    if ($('coverMode').value === 'crop') {
      const blob = await new Promise(resolve => $('coverCanvas').toBlob(resolve,'image/jpeg',0.93));
      if (!blob) { fail(new Error('Không cắt được ảnh. Hãy thử giữ toàn bộ ảnh.')); return; } file = new File([blob],'cover.jpg',{type:'image/jpeg'});
    }
    $('coverDialog').close(); action(async () => { const asset = await upload(file); state.metadata.cover = asset.id; renderMetadata(); changed('metadata'); await flushPending(); });
  });
  $('removeCoverButton').addEventListener('click',() => { state.metadata.cover = null; renderMetadata(); changed('metadata'); });
  $('insertImageButton').addEventListener('click',() => { imageAction = 'insert'; $('chapterImageFile').click(); });
  $('replaceImageButton').addEventListener('click',() => { imageAction = 'replace'; $('chapterImageFile').click(); });
  $('chapterImageFile').addEventListener('change',imageFileChanged);
  $('deleteImageButton').addEventListener('click',() => { if (!selectedImage?.isConnected) return; selectedImage.remove(); selectImage(null); captureBody(); });
  $('imageAsCoverButton').addEventListener('click',() => {
    const src = selectedImage?.getAttribute('src'); if (!src) return;
    action(async () => {
      const url = new URL(src,location.origin);
      if (url.pathname.startsWith(base + '/assets/')) state.metadata.cover = decodeURIComponent(url.pathname.slice((base + '/assets/').length));
      else {
        try { const response = await fetch(url.href); if (!response.ok) throw new Error(); const blob = await response.blob(); const asset = await upload(new File([blob],'cover-image',{type:blob.type})); state.metadata.cover = asset.id; }
        catch { throw new Error('Không lấy được ảnh này để làm bìa. Hãy tải ảnh về máy rồi dùng “Chọn ảnh bìa” ở tab Thông tin sách.'); }
      }
      renderMetadata(); changed('metadata'); await flushPending();
    });
  });
  window.addEventListener('beforeunload',event => { if (!leaving && (dirty() || state.saving || state.busy)) { event.preventDefault(); event.returnValue = ''; } });
  document.addEventListener('keydown',event => { if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 's') { event.preventDefault(); save(); } });
  initialize();
})();
