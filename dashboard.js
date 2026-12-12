
    const API = `${location.origin}/api`;
    const pathParts = location.pathname.split('/').filter(Boolean);
    const jobId = decodeURIComponent(pathParts[pathParts.length - 1] || '');
    const pageSize = 100;
    let job = null;
    let chapters = [];
    let page = 0;
    let loading = false;
    let previewRequest = 0;
    let eventSource = null;
    let pollTimer = null;
    let refreshPending = false;
    let chapterDraftError = '';

    const $ = id => document.getElementById(id);
    const escapeText = value => String(value ?? '');
    const fetchJson = async (url, options = {}) => {
      const response = await fetch(url, {cache: 'no-store', ...options});
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
      return data;
    };

    function labelFlag(flag) {
      return ({
        'has-images': 'Có ảnh',
        'missing-image': 'Thiếu ảnh trong EPUB',
        'duplicate-content': 'Nội dung trùng',
        'missing': 'Thiếu tệp nội dung',
        'short-content': 'Nội dung ngắn',
        'missing-title': 'Thiếu tiêu đề',
        'exclude-remains': 'Có thể còn phần thừa',
        'invalid-exclude-selector': 'Quy tắc bỏ phần thừa bị lỗi',
        skipped: 'Chưa lấy được',
      })[flag] || flag;
    }

    function badge(text, error = false) {
      const span = document.createElement('span');
      span.className = `badge ${error ? 'error' : 'warn'}`;
      span.textContent = text;
      return span;
    }

    function filteredChapters() {
      const filter = $('filterSelect').value;
      if (filter === 'review') return chapters.filter(item => item.needs_review);
      if (filter === 'success') return chapters.filter(item => item.status === 'success');
      if (filter === 'skipped') return chapters.filter(item => item.status === 'skipped');
      if (filter === 'short') return chapters.filter(isShort);
      if (filter === 'duplicates') return duplicateChapters();
      if (filter === 'images') return chapters.filter(item => item.flags?.includes('missing-image'));
      if (filter === 'missing') return chapters.filter(item => item.status !== 'success' || item.flags?.some(flag => ['missing', 'failed', 'skipped'].includes(flag)));
      return chapters;
    }

    function isShort(item) {
      return item.flags?.includes('short-content') || (item.status === 'success' && !item.image_count && Number(item.character_count || 0) < 200);
    }

    function duplicateChapters() {
      const seen = new Set();
      const duplicateIndexes = new Set();
      for (const item of [...chapters].sort((a, b) => a.index - b.index)) {
        const url = String(item.url || '').trim().replace(/#.*$/, '');
        if (url && seen.has(url)) duplicateIndexes.add(item.index);
        else if (url) seen.add(url);
      }
      return chapters.filter(item => duplicateIndexes.has(item.index) || item.flags?.includes('duplicate-content'));
    }

    function setFilter(filter) {
      $('filterSelect').value = filter;
      page = 0;
      renderRows();
      document.querySelector('.table-wrap').scrollIntoView({behavior: 'smooth', block: 'start'});
    }

    function renderQuality() {
      $('logButton').hidden = !!job.imported;
      const fileBacked = Boolean(job.imported || job.source_job_id || job.has_draft);
      const total = fileBacked ? chapters.length : Number(job?.total || chapters.length || 0);
      const existing = new Set(chapters.map(item => Number(item.index)));
      let gaps = 0;
      for (let i = 0; i < total; i += 1) if (!existing.has(i)) gaps += 1;
      const short = chapters.filter(isShort).length;
      const duplicates = duplicateChapters().length;
      const failed = chapters.filter(item => item.status !== 'success' || item.flags?.some(flag => ['missing', 'failed', 'skipped'].includes(flag))).length;
      const items = [
        ['Chưa lưu', gaps, 'Chương chưa có dữ liệu trên máy', 'missing'],
        ['Nội dung ngắn', short, 'Dưới 200 ký tự', 'short'],
        ['Chương trùng lặp', duplicates, 'Trùng liên kết hoặc nội dung trong EPUB', 'duplicates'],
        ['Thiếu / tải lỗi', failed, 'Chương bị bỏ qua hoặc tải lỗi', 'missing'],
      ];
      if (fileBacked) {
        items.push(['Thiếu ảnh', chapters.filter(item => item.flags?.includes('missing-image')).length,
          'Chương có ảnh không được nhúng trong sách', 'images']);
      }
      const report = $('qualityReport');
      report.replaceChildren();
      for (const [label, count, detail, filter] of items) {
        const card = document.createElement('div');
        card.className = 'quality-item';
        const heading = document.createElement('strong');
        heading.textContent = `${label}: ${count}`;
        const note = document.createElement('span');
        note.textContent = detail;
        card.append(heading, note);
        if (count && label !== 'Chưa lưu') {
          const link = document.createElement('a');
          link.href = '#chapterRows';
          link.textContent = 'Xem chương';
          link.addEventListener('click', event => { event.preventDefault(); setFilter(filter); });
          card.append(link);
        }
        report.append(card);
      }
      $('qualitySummary').textContent = `Đã kiểm tra ${chapters.length}/${total} chương`;
    }

    function renderRows() {
      const rows = $('chapterRows');
      rows.replaceChildren();
      const filtered = filteredChapters();
      const pageCount = Math.max(1, Math.ceil(filtered.length / pageSize));
      page = Math.min(page, pageCount - 1);
      const visible = filtered.slice(page * pageSize, (page + 1) * pageSize);
      $('emptyText').hidden = visible.length !== 0;
      for (const item of visible) {
        const row = document.createElement('tr');
        row.id = `chapter-${item.index}`;
        if (item.needs_review) row.classList.add('review');
        if (item.status === 'skipped') row.classList.add('skipped');

        const number = document.createElement('td');
        number.textContent = String((item.index ?? 0) + 1);
        const name = document.createElement('td');
        const nameText = document.createElement('div');
        nameText.className = 'chapter-name';
        nameText.textContent = item.name || '(chưa có tên)';
        name.appendChild(nameText);
        if (item.title && item.title !== item.name) {
          const title = document.createElement('div');
          title.className = 'chapter-title';
          title.textContent = item.title;
          name.appendChild(title);
        }
        const status = document.createElement('td');
        const statusText = document.createElement('div');
        statusText.textContent = item.status === 'success' ? 'Đã lưu' : 'Chưa lấy được';
        status.appendChild(statusText);
        const flags = document.createElement('div');
        flags.className = 'badges';
        for (const flag of item.flags || []) flags.appendChild(badge(labelFlag(flag), item.status === 'skipped'));
        status.appendChild(flags);
        const content = document.createElement('td');
        content.textContent = item.status === 'success'
          ? `${item.character_count || 0} ký tự, ${item.image_count || 0} ảnh`
          : (item.error || 'Chưa có nội dung');
        const action = document.createElement('td');
        if (item.status === 'success') {
          const button = document.createElement('button');
          button.textContent = 'Đọc chương';
          button.addEventListener('click', () => previewChapter(item));
          action.appendChild(button);
        } else if (item.url) {
          const link = document.createElement('a');
          link.className = 'button';
          link.href = item.url;
          link.target = '_blank';
          link.rel = 'noopener';
          link.textContent = 'Mở trang gốc';
          action.appendChild(link);
        }
        row.append(number, name, status, content, action);
        rows.appendChild(row);
      }
      $('pageText').textContent = `Trang ${page + 1} / ${pageCount}`;
      $('previousButton').disabled = page === 0;
      $('nextButton').disabled = page >= pageCount - 1;
    }

    function renderJob() {
      if (!job) return;
      if (job.imported) {
        document.querySelector('h1').textContent = 'Đã nhập EPUB';
        $('configText').closest('section').hidden = true;
        document.querySelector('.stats').hidden = true;
      }
      const total = job.total || chapters.length || 0;
      const progress = Math.min(total, job.progress || 0);
      const percent = total ? Math.round(progress * 100 / total) : 0;
      const draftError = job.draft_error || chapterDraftError;
      const format = job.reading_format || job.format;
      const title = job.draft_title?.trim() || job.config?.book_title || "Truyện đang tải";
      const done = !draftError && (job.has_output ?? (job.status === 'done' && !job.test_only));
      $('jobLabel').textContent = `${title} · ${job.config?.site || ""}`;
      $('statusLine').textContent = ({queued: 'Đang chờ đến lượt · Vị trí ' + job.queue_position, running: 'Đang tải', cancelling: 'Đang dừng…', cancelled: 'Đã dừng', interrupted: 'Bị gián đoạn — chương đã lưu vẫn đọc và xuất được', exporting: 'Đang xuất sách…', done: job.test_only ? 'Bản đọc thử đã sẵn sàng' : 'Hoàn tất — bấm Tải file về máy'})[job.status] || job.status || 'Chưa rõ trạng thái';
      $('progressBar').style.width = `${percent}%`;
      $('progressText').textContent = `${progress} / ${total} (${percent}%)`;
      $('currentChapter').textContent = job.current ? `Đang xử lý: ${job.current}` : '';
      if (job.reused != null && job.operation !== 'download') {
        $('statusLine').textContent += ' · Dùng lại ' + job.reused + ' chương · Cần tải ' + job.to_fetch;
      }
      if (draftError) {
        $('statusLine').textContent = 'EPUB chưa được xuất lại từ bản chỉnh sửa: ' + draftError;
      } else if (job.has_draft && done) {
        $('statusLine').textContent += ' · Đang dùng bản chỉnh sửa mới nhất';
      }
      $('totalStat').textContent = String(total);
      $('savedStat').textContent = String(job.completed || chapters.filter(item => item.status === 'success').length);
      $('skippedStat').textContent = String(job.skipped || chapters.filter(item => item.status === 'skipped').length);
      $('reviewStat').textContent = String(chapters.filter(item => item.needs_review).length);
      $('imageStat').textContent = String(chapters.filter(item => (item.image_count || 0) > 0).length);
      $('configText').textContent = JSON.stringify(job.config || {}, null, 2);
      $('logButton').href = `${API}/crawl/${jobId}/log`;
      $('downloadButton').href = `${API}/download/${jobId}`;
      $('downloadButton').classList.toggle('disabled', !done);
      $('readEpubButton').hidden = !done || format !== 'epub';
      $('readEpubButton').href = '/reader/' + encodeURIComponent(jobId);
      $('editBookButton').href = '/editor/' + encodeURIComponent(jobId);
      $('editBookButton').hidden = ['queued', 'running', 'cancelling', 'exporting'].includes(job.status)
        || !(job.has_draft || chapters.some(item => item.status === 'success') || (done && format === 'epub'));
      $('emptyText').textContent = draftError
        ? 'Chưa tạo được EPUB từ bản chỉnh sửa: ' + draftError + ' Hãy mở Chỉnh sửa sách để sửa rồi đọc lại.'
        : (job.source_job_id && done
          ? 'Bản chỉnh sửa đã xuất xong. Bấm Đọc EPUB để xem nội dung sách.'
          : 'Chưa lưu được chương nào. Nội dung sẽ xuất hiện ngay khi mỗi chương tải xong.');
      $('exportButton').hidden = job.imported || job.source_job_id || job.merged_draft || job.has_draft || !chapters.some(item => item.status === 'success')
        || ['queued', 'running', 'cancelling', 'exporting'].includes(job.status);
      const cancellable = ['queued','running','cancelling'].includes(job.status);
      $('resumeButton').hidden=!job.can_resume; $('updateButton').hidden=!job.can_update;
      $('cancelButton').hidden = !cancellable;
      $('cancelButton').disabled = job.status === 'cancelling';
      const retryable = (job.retry_queue || []).length > 0 && !['queued', 'running', 'cancelling', 'exporting'].includes(job.status);
      $('retryButton').hidden = job.merged_draft || !retryable;
    }

    async function previewChapter(item) {
      const requestId = ++previewRequest;
      try {
        const data = await fetchJson(`${API}/crawl/${jobId}/chapters/${item.index}`);
        if (requestId !== previewRequest) return;
        const chapter = data.chapter || item;
        const dialog = $('previewDialog');
        $('previewTitle').textContent = chapter.title || chapter.name || 'Nội dung chương';
        $('previewInfo').textContent = `${chapter.url || ''} · ${chapter.character_count || 0} ký tự · ${chapter.image_count || 0} ảnh`;
        if (!dialog.open) dialog.showModal();
        const frame = document.createElement('iframe');
        frame.id = 'previewFrame';
        frame.title = 'Nội dung chương';
        frame.setAttribute('sandbox', '');
        $('previewFrame').replaceWith(frame);
        frame.srcdoc = `<!doctype html><html lang="vi"><head><meta charset="utf-8"><style>html,body{background:#fff;color:#111827}body{font:18px/1.8 Arial,"Noto Sans",sans-serif;max-width:50rem;margin:2rem auto;padding:0 1rem;overflow-wrap:anywhere}img{max-width:100%;height:auto}</style></head><body>${data.content_html || '<p>Chưa có nội dung đã lưu.</p>'}</body></html>`;
      } catch (error) {
        if (requestId !== previewRequest) return;
        alert(`Chưa mở được nội dung: ${error.message}`);
      }
    }

    async function refresh(update) {
      if (loading) return;
      loading = true;
      try {
        const after = update?.status === 'running' && update.operation && chapters.length
          && update.completed >= chapters.length ? '?after=' + chapters.at(-1).index : '';
        const [status, checkpointData] = await Promise.all([
          update?.status ? update : fetchJson(`${API}/crawl/${jobId}`),
          fetchJson(`${API}/crawl/${jobId}/chapters` + after),
        ]);
        job = status;
        chapterDraftError = checkpointData.draft_error || '';
        if ((status.draft_error || chapterDraftError) && $('previewDialog').open) closePreview();
        if (!['queued','running','cancelling','exporting'].includes(job.status)) {
          eventSource?.close();
          eventSource = null;
          clearInterval(pollTimer);
          pollTimer = null;
        } else if (!eventSource && !pollTimer) connectEvents();
        chapters = checkpointData.incremental ? chapters.concat(checkpointData.items) : checkpointData.items || [];
        renderJob();
        renderRows();
        renderQuality();
      } catch (error) {
        $('statusLine').textContent = `Lỗi: ${error.message}`;
      } finally {
        loading = false;
        if (refreshPending) {
          refreshPending = false;
          refresh();
        }
      }
    }

    $('refreshButton').addEventListener('click', refresh);
    for (const action of ['resume', 'update']) {
      const button = $(action + 'Button');
      button.addEventListener('click', async () => {
        button.disabled = true;
        try {
          const data = await fetchJson(API + '/crawl/' + jobId + '/' + action, {method: 'POST'});
          location.href = '/dashboard/' + encodeURIComponent(data.job_id);
        } catch (error) {
          alert(error.message);
          button.disabled = false;
        }
      });
    }
    $('exportButton').addEventListener('click', async () => {
      if (!confirm('Tạo sách từ các chương đã lưu? Những chương chưa tải được sẽ không có trong sách.')) return;
      $('exportButton').disabled = true;
      try {
        await fetchJson(API + '/crawl/' + jobId + '/export', {method: 'POST'});
        await refresh();
      } catch (error) { alert(error.message); }
      finally { $('exportButton').disabled = false; }
    });
    $('cancelButton').addEventListener('click', async () => {
      if (!confirm('Dừng tải truyện này? Các chương đã lưu vẫn được giữ lại.')) return;
      $('cancelButton').disabled = true;
      try {
        await fetchJson(`${API}/crawl/${jobId}/cancel`, { method: 'POST' });
        await refresh();
      } catch (error) {
        alert(`Chưa dừng được: ${error.message}`);
        $('cancelButton').disabled = false;
      }
    });
    $('filterSelect').addEventListener('change', () => { page = 0; renderRows(); });
    $('themeButton').addEventListener('click', () => applyTheme(localStorage.getItem('epubTheme') === 'dark' ? 'light' : 'dark'));
    $('previousButton').addEventListener('click', () => { page -= 1; renderRows(); });
    $('nextButton').addEventListener('click', () => { page += 1; renderRows(); });
    function closePreview() {
      previewRequest += 1;
      if ($('previewDialog').open) $('previewDialog').close();
    }

    $('closePreview').addEventListener('click', closePreview);
    $('retryButton').addEventListener('click', async () => {
      $('retryButton').disabled = true;
      try {
        await fetchJson(`${API}/crawl/${jobId}/retry`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: '{}'
        });
        await refresh();
      } catch (error) {
        alert(`Chưa tải lại được: ${error.message}`);
      } finally {
        $('retryButton').disabled = false;
      }
    });

    function applyTheme(theme) {
      const value = theme === 'dark' ? 'dark' : 'light';
      document.documentElement.dataset.theme = value;
      document.documentElement.style.colorScheme = value;
      localStorage.setItem('epubTheme', value);
      $('themeButton').textContent = value === 'dark' ? 'Giao diện sáng' : 'Giao diện tối';
      $('themeButton').setAttribute('aria-pressed', String(value === 'dark'));
    }

    function startPolling() {
      if (!pollTimer) pollTimer = setInterval(refresh, 2000);
    }

    function connectEvents() {
      if (!window.EventSource) { startPolling(); return; }
      try {
        eventSource = new EventSource(`${API}/crawl/${jobId}/events`);
        eventSource.onmessage = event => {
          try {
            const update = JSON.parse(event.data);
            if (update.job) job = update.job;
            else if (update.status) job = update;
          } catch (_) { /* A full refresh below recovers from malformed events. */ }
          if (loading) refreshPending = true;
          else refresh(job);
        };
        eventSource.onerror = () => {
          eventSource?.close();
          eventSource = null;
          startPolling();
        };
      } catch (_) { startPolling(); }
    }

    applyTheme(localStorage.getItem('epubTheme') || 'light');
    window.addEventListener('focus', () => refresh());
    refresh();
