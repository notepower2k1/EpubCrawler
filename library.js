const $=id=>document.getElementById(id);
let page=0, requestId=0, debounce, renderedItems;
const labels={queued:'Đang chờ đến lượt',running:'Đang tải',cancelling:'Đang dừng',done:'Hoàn thành',cancelled:'Đã dừng',interrupted:'Bị gián đoạn',exporting:'Đang xuất sách'};
function actionButton(id, action, label) {
 const button=document.createElement('button');
 button.textContent=label;
 button.onclick=async()=>{
  if(action==='cancel'&&!confirm('Hủy lượt tải đang chờ?'))return;
  button.disabled=true;
  try{
   const response=await fetch('/api/crawl/'+encodeURIComponent(id)+'/'+action,{method:'POST'});
   const data=await response.json();
   if(!response.ok)throw new Error(data.error||'Không thực hiện được yêu cầu.');
   if(action==='cancel')await refresh();
   else location.href='/dashboard/'+encodeURIComponent(data.job_id);
  }catch(error){alert(error.message);button.disabled=false}
 };
 return button;
}
function link(text,url,primary=false){const a=document.createElement('a');a.className='button'+(primary?' primary':'');a.textContent=text;a.href=url;return a}
async function refresh(){
 const token=++requestId;
 try{
  const response=await fetch('/api/books?'+new URLSearchParams({q:$('search').value,status:$('filter').value,page}),{cache:'no-store'});
  if(!response.ok)throw new Error('Không tải được lịch sử.');
  const data=await response.json();if(token!==requestId)return;
  $('feedback').textContent=data.total ? data.total + ' truyện trong thư viện.' : ($('search').value || $('filter').value) ? 'Không tìm thấy truyện phù hợp.' : 'Thư viện chưa có truyện. Hãy nhập EPUB hoặc tải truyện bằng tiện ích.';
  $('page').textContent='Trang '+(page+1)+' / '+Math.max(1,Math.ceil(data.total/50));
  $('previous').disabled=page===0;$('next').disabled=(page+1)*50>=data.total;
  const snapshot = JSON.stringify(data.items);
  if (snapshot === renderedItems) return;
  const fragment=document.createDocumentFragment();
  const expanded=new Set([...document.querySelectorAll('details[data-book][open]')].map(node=>node.dataset.book));
  for(const book of data.items){
   const card=document.createElement('article');card.className='job';
   const name=document.createElement('h2');name.textContent=book.title;
   const meta=document.createElement('div');meta.className='meta';
   const date=book.created_at?new Date(book.created_at).toLocaleString('vi-VN'):'';
   meta.textContent=[book.site,date?'Cập nhật '+date:''].filter(Boolean).join(' · ');
   const active=['queued','running','cancelling','exporting'].includes(book.status);
   const state=document.createElement('span');state.className='state';
   state.textContent=book.test_only?'Mới đọc thử':labels[book.status]||(book.status?.startsWith('error')?'Có lỗi':book.status);
   const counts=document.createElement('span');
   counts.textContent=book.test_only?'Chưa tải toàn bộ truyện':book.completed
    ? book.completed+' / '+(book.total||book.completed)+' chương đã lưu'+(book.skipped?' · '+book.skipped+' cần tải lại':'')
    :book.output_job_id?'Đã có file sách':'Chưa có chương đã lưu';
   const row=document.createElement('div');row.className='row';row.append(state,counts);if(book.status==='queued'&&Number.isInteger(book.queue_position)){const pos=document.createElement('span');pos.className='state';pos.textContent='Vị trí trong hàng đợi: '+book.queue_position;row.append(pos)}
   const actions=document.createElement('div');actions.className='row';
   const draftError = book.draft_error || '';
   const editTarget = book.draft_job_id || (book.completed > 0 ? book.job_id : book.epub_job_id);
   if(active)actions.append(link('Xem tiến trình','/dashboard/'+encodeURIComponent(book.job_id),true));
   if(book.status==='queued')actions.append(actionButton(book.job_id,'cancel','Hủy lượt chờ'));
   if(book.can_resume)actions.append(actionButton(book.job_id,'resume','Tiếp tục tải'));
   if(book.can_update)actions.append(actionButton(book.job_id,'update','Cập nhật chương mới'));
   if(book.epub_job_id&&!draftError)actions.append(link('Đọc EPUB','/reader/'+encodeURIComponent(book.epub_job_id),!active));
   if(book.output_job_id&&!draftError)actions.append(link('Tải file '+(book.output_format||'').toUpperCase(),'/api/download/'+encodeURIComponent(book.output_job_id),!active&&!book.epub_job_id));
   if(!active&&(book.completed>0||book.epub_job_id||book.has_draft))actions.append(link('Chỉnh sửa sách','/editor/'+encodeURIComponent(editTarget),Boolean(draftError)));
   if(!active&&!book.output_job_id)actions.append(link(book.test_only?'Xem bản đọc thử':'Xem chương đã lưu','/dashboard/'+encodeURIComponent(book.job_id),true));
   if (!active && book.output_job_id) {
    actions.append(link('Kiểm tra chất lượng', '/dashboard/' + encodeURIComponent(book.job_id)));
   }
   const history=document.createElement('details');history.dataset.book=book.id;history.open=expanded.has(book.id);
   const summary=document.createElement('summary');summary.textContent='Lịch sử xử lý ('+book.attempts.length+' lượt)';history.append(summary);
   for(const attempt of book.attempts){
    const item=document.createElement('div');item.className='attempt';
    const description=document.createElement('span');
    const status=attempt.test_only?'Đọc thử': 'Tải truyện';
    const date=attempt.created_at?new Date(attempt.created_at).toLocaleString('vi-VN'):'';
    description.textContent=[status,labels[attempt.status]||(attempt.status?.startsWith('error')?'Có lỗi':attempt.status),date].filter(Boolean).join(' · ');
    item.append(description,link('Chi tiết','/dashboard/'+encodeURIComponent(attempt.id)));history.append(item);
   }
   const body = document.createElement('div');
   body.className = 'book-body';
   card.append(makeCover(book), body);
   body.append(name, meta, row);
   if(active){const progress=document.createElement('progress');progress.max=Math.max(1,book.total||1);progress.value=book.progress||0;progress.setAttribute('aria-label','Tiến trình '+book.title);body.append(progress)}
   body.append(actions);
   if (draftError) {
    const note=document.createElement('div');note.className='meta';note.style.color='var(--error)';note.textContent='EPUB chưa được xuất lại từ bản chỉnh sửa: '+draftError+' Mở Chỉnh sửa sách để sửa.';body.append(note);
   } else if(book.output_job_id&&book.output_job_id!==book.job_id){
    const note=document.createElement('div');note.className='meta';note.textContent='Bạn vẫn có thể đọc hoặc tải file đã xuất ở lần trước.';body.append(note);
   }
   body.append(history);fragment.append(card);
  }
  $('jobs').replaceChildren(fragment);
  renderedItems = snapshot;
 }catch(error){if(token===requestId)$('feedback').textContent=error.message+' Kiểm tra backend còn chạy rồi thử lại.'}
}
$('search').addEventListener('input',()=>{page=0;clearTimeout(debounce);debounce=setTimeout(refresh,250)});
$('filter').addEventListener('change',()=>{page=0;refresh()});
$('refresh').onclick=refresh;$('previous').onclick=()=>{page--;refresh()};$('next').onclick=()=>{page++;refresh()};
function makeCover(book) {
 const cover = document.createElement('div');
 cover.className = 'cover';
 cover.dataset.tone = String([...String(book.id)].reduce((sum, char) => sum + char.codePointAt(0), 0) % 4);
 cover.setAttribute('aria-hidden', 'true');

 const fallback = document.createElement('div');
 fallback.className = 'cover-fallback';
 const title = document.createElement('span');
 title.textContent = book.title;
 fallback.append(title);
 cover.append(fallback);

 if (book.epub_job_id) {
  const image = document.createElement('img');
  image.alt = '';
  image.loading = 'lazy';
  image.decoding = 'async';
  image.addEventListener('load', () => { image.classList.add('loaded'); }, { once: true });
  image.addEventListener('error', () => { image.remove(); }, { once: true });
  image.src = '/api/crawl/' + encodeURIComponent(book.epub_job_id) + '/cover' + (book.cover_version ? '?v=' + encodeURIComponent(book.cover_version) : '');
  cover.append(image);
 }
 return cover;
}

const themeButton = $('theme');
function applyTheme(theme) {
 const dark = theme === 'dark';
 document.documentElement.dataset.theme = dark ? 'dark' : 'light';
 themeButton.setAttribute('aria-pressed', String(dark));
}
try {
 applyTheme(localStorage.getItem('epubTheme'));
} catch {
 applyTheme('light');
}
themeButton.addEventListener('click', () => {
 const theme = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
 applyTheme(theme);
 try { localStorage.setItem('epubTheme', theme); } catch { /* The current page still uses the chosen theme. */ }
});
window.addEventListener('storage', event => {
 if (event.key === 'epubTheme' || event.key === null) applyTheme(event.newValue);
});

const importForm = $('import-form');
const importFile = $('import-file');
const importButton = $('import-button');
const importFeedback = $('import-feedback');
importButton.addEventListener('click', () => importFile.click());
importFile.addEventListener('change', () => {
 if (importFile.files.length) importForm.requestSubmit();
});
importForm.addEventListener('submit', async event => {
 event.preventDefault();
 if (importButton.disabled || !importFile.files.length) return;

 importButton.disabled = true;
 importFeedback.hidden = false;
 importFeedback.classList.remove('error');
 importFeedback.textContent = 'Đang nhập EPUB…';
 try {
  const response = await fetch(importForm.action, { method: 'POST', body: new FormData(importForm) });
  const data = await response.json().catch(() => ({}));
  if (!response.ok || !data.job_id) throw new Error(data.error || 'Không nhập được EPUB. Vui lòng thử lại.');
  location.assign('/dashboard/' + encodeURIComponent(data.job_id));
 } catch (error) {
  importFeedback.classList.add('error');
  importFeedback.textContent = error.message;
  importFile.value = '';
  importButton.disabled = false;
 }
});

window.addEventListener('focus', () => refresh());
refresh();setInterval(()=>{if(!document.hidden)refresh()},4000);
