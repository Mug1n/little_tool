/* global pdfjsLib, marked, katex */

// ── Config ───────────────────────────────────────────────────────────────────
const API = 'http://127.0.0.1:8765';
pdfjsLib.GlobalWorkerOptions.workerSrc = 'https://cdnjs.cloudflare.com/ajax/libs/pdf.js/3.11.174/pdf.worker.min.js';

// ── State ────────────────────────────────────────────────────────────────────
const state = {
  pdfDoc: null,
  currentPage: 1,
  totalPages: 0,
  scale: 1.5,
  mode: 'qa',         // 'qa' | 'edit'
  pdfMode: 'select',   // 'select' | 'crop'
  citations: [],       // [{docId, filename, page, text, imagePath?}]
  currentDocId: null,
  currentDocFilename: '',
  group: 'default',
  notePath: 'note.md',
  chatMessages: [],
  cropStart: null,
  cropEnd: null,
  isCropping: false,
  screenshotCache: [],  // [{path, url, timestamp}]
  screenshotDropdown: null,
  noteDirty: false,
  autoSaveTimer: null,
};

// ── DOM refs ─────────────────────────────────────────────────────────────────
const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => document.querySelectorAll(sel);

const dom = {
  pdfCanvas: $('#pdf-canvas'),
  pdfContainer: $('#pdf-container'),
  pdfLoading: $('#pdf-loading'),
  pdfSelector: $('#pdf-selector'),
  pageInfo: $('#page-info'),
  pageNumInput: $('#page-num-input'),
  chatMessages: $('#chat-messages'),
  chatInput: $('#chat-input'),
  chatMode: $('#chat-mode'),
  useExams: $('#use-exams'),
  citationTags: $('#citation-tags'),
  mdEditor: $('#md-editor'),
  mdPreview: $('#md-preview-pane'),
  mdContent: $('#md-content'),
  mdViewMode: $('#md-view-mode'),
  noteSelector: $('#note-selector'),
  selectionPopup: $('#selection-popup'),
  navPrevZone: $('#nav-prev-zone'),
  navNextZone: $('#nav-next-zone'),
  diffModal: $('#diff-modal'),
  diffContent: $('#diff-content'),
  toast: $('#toast'),
};

// ── Toast ────────────────────────────────────────────────────────────────────
let toastTimer;
function toast(msg) {
  dom.toast.textContent = msg;
  dom.toast.classList.remove('hidden');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => dom.toast.classList.add('hidden'), 2500);
}

// ── Document list & selector ─────────────────────────────────────────────────
async function loadGroups() {
  try {
    const r = await fetch(`${API}/api/groups`);
    const data = await r.json();
    const sel = document.getElementById('group-selector');
    sel.innerHTML = data.groups.map(g => `<option value="${g}">${g}</option>`).join('');
    sel.value = state.group;
  } catch (e) {
    console.error('Failed to load groups', e);
  }
}

async function loadDocumentList() {
  try {
    const r = await fetch(`${API}/api/documents?group=${encodeURIComponent(state.group)}`);
    const data = await r.json();
    const sel = dom.pdfSelector;
    sel.innerHTML = '<option value="">— 选择文档 —</option>';
    data.documents.forEach(d => {
      const opt = document.createElement('option');
      opt.value = d.id;
      const typeLabels = { lecture: '讲义', material: '资料', homework: '作业题', exam: '试卷' };
      opt.textContent = `[${typeLabels[d.type] || d.type}] ${d.filename}`;
      opt.dataset.type = d.type;
      opt.dataset.filename = d.filename;
      sel.appendChild(opt);
    });
  } catch (e) {
    console.error('Failed to load document list', e);
  }
}

dom.pdfSelector.addEventListener('change', async () => {
  const docId = dom.pdfSelector.value;
  if (!docId) return;
  const opt = dom.pdfSelector.selectedOptions[0];
  state.currentDocId = docId;
  state.currentDocFilename = opt.dataset.filename;
  state.currentPage = 1;
  loadPdfPage(docId, 1);
});

// ── PDF rendering ────────────────────────────────────────────────────────────
async function loadPdfPage(docId, pageNum) {
  try {
    dom.pdfLoading.style.display = 'block';
    const pdfUrl = `${API}/api/pdf/${docId}?group=${encodeURIComponent(state.group)}`;
    if (!state.pdfDoc || state.pdfDoc._docId !== docId) {
      const loadingTask = pdfjsLib.getDocument(pdfUrl);
      state.pdfDoc = await loadingTask.promise;
      state.pdfDoc._docId = docId;
      state.totalPages = state.pdfDoc.numPages;
      dom.pageNumInput.max = state.totalPages;
      $('#btn-prev').disabled = false;
      $('#btn-next').disabled = false;
      dom.pageNumInput.disabled = false;
    }

    const page = await state.pdfDoc.getPage(pageNum);
    const viewport = page.getViewport({ scale: state.scale });

    const canvas = dom.pdfCanvas;
    canvas.height = viewport.height;
    canvas.width = viewport.width;
    canvas.style.height = viewport.height + 'px';
    canvas.style.width = viewport.width + 'px';

    const ctx = canvas.getContext('2d');
    await page.render({ canvasContext: ctx, viewport }).promise;

    state.currentPage = pageNum;
    dom.pageNumInput.value = pageNum;
    dom.pageInfo.textContent = `${pageNum} / ${state.totalPages}`;
    dom.pdfLoading.style.display = 'none';
    dom.pdfContainer.setAttribute('data-loaded', 'true');
    updateNavZones();
  } catch (e) {
    console.error('PDF render error', e);
    dom.pdfLoading.textContent = 'PDF 加载失败';
  }
}

$('#btn-prev').addEventListener('click', () => {
  if (state.currentPage > 1) {
    loadPdfPage(state.currentDocId, state.currentPage - 1);
  }
});
$('#btn-next').addEventListener('click', () => {
  if (state.currentPage < state.totalPages) {
    loadPdfPage(state.currentDocId, state.currentPage + 1);
  }
});
dom.pageNumInput.addEventListener('keydown', (e) => {
  if (e.key === 'Enter') {
    const p = parseInt(dom.pageNumInput.value);
    if (p >= 1 && p <= state.totalPages) {
      loadPdfPage(state.currentDocId, p);
    }
  }
});

// ── Page nav zones (click left/right) ────────────────────────────────────────
function updateNavZones() {
  dom.navPrevZone.classList.toggle('disabled', state.currentPage <= 1);
  dom.navNextZone.classList.toggle('disabled', state.currentPage >= state.totalPages);
}

dom.navPrevZone.addEventListener('click', (e) => {
  e.stopPropagation();
  if (state.currentPage > 1) {
    loadPdfPage(state.currentDocId, state.currentPage - 1);
  }
});
dom.navNextZone.addEventListener('click', (e) => {
  e.stopPropagation();
  if (state.currentPage < state.totalPages) {
    loadPdfPage(state.currentDocId, state.currentPage + 1);
  }
});

// ── Wheel page flip ─────────────────────────────────────────────────────────
let wheelTimer = null;
dom.pdfContainer.addEventListener('wheel', (e) => {
  if (!state.currentDocId || !state.totalPages) return;
  const c = dom.pdfContainer;
  const atTop = c.scrollTop <= 0;
  const atBottom = c.scrollTop + c.clientHeight >= c.scrollHeight - 2;

  // Only flip when at scroll boundary (or page not scrollable)
  const scrollable = c.scrollHeight > c.clientHeight + 4;
  if (scrollable && !atTop && !atBottom) return;

  if (wheelTimer) return;
  const delta = e.deltaY;
  if (delta > 0 && state.currentPage < state.totalPages) {
    e.preventDefault();
    loadPdfPage(state.currentDocId, state.currentPage + 1);
    c.scrollTop = 0;
    wheelTimer = setTimeout(() => { wheelTimer = null; }, 300);
  } else if (delta < 0 && state.currentPage > 1) {
    e.preventDefault();
    loadPdfPage(state.currentDocId, state.currentPage - 1);
    c.scrollTop = 0;
    wheelTimer = setTimeout(() => { wheelTimer = null; }, 300);
  }
}, { passive: false });

// ── Upload ───────────────────────────────────────────────────────────────────
$('#btn-upload').addEventListener('click', () => $('#file-input').click());

const STEP_LABELS = {
  uploading: '上传中…',
  extracting: '提取文本…',
  ocr: 'OCR 识别中…',
  indexing: '构建索引…',
  graph: '提取图谱…',
  done: '完成',
};

function showUploadPanel(files) {
  clearTimeout(_hideTimer);
  const panel = $('#upload-progress-panel');
  const list = $('#upload-progress-list');
  const count = $('#upload-progress-count');
  list.innerHTML = '';
  for (const f of files) {
    const li = document.createElement('li');
    li.dataset.name = f.name;
    li.innerHTML = `<span class="up-name">${f.name}</span><span class="up-status">等待</span>`;
    list.appendChild(li);
  }
  count.textContent = `(0/${files.length})`;
  panel.classList.remove('hidden');
}

function updateUploadItem(filename, step) {
  const li = document.querySelector(`#upload-progress-list li[data-name="${CSS.escape(filename)}"]`);
  if (!li) return;
  const statusEl = li.querySelector('.up-status');
  statusEl.textContent = STEP_LABELS[step] || step;
  statusEl.className = 'up-status' + (step === 'done' ? ' done' : '');
}

function markUploadFailed(filename) {
  const li = document.querySelector(`#upload-progress-list li[data-name="${CSS.escape(filename)}"]`);
  if (!li) return;
  const statusEl = li.querySelector('.up-status');
  statusEl.textContent = '失败';
  statusEl.className = 'up-status fail';
}

function updateUploadCount(done, total) {
  $('#upload-progress-count').textContent = `(${done}/${total})`;
}

let _hideTimer = null;

function hideUploadPanel() {
  clearTimeout(_hideTimer);
  _hideTimer = setTimeout(() => $('#upload-progress-panel').classList.add('hidden'), 3000);
}

$('#upload-progress-close').addEventListener('click', () => {
  clearTimeout(_hideTimer);
  $('#upload-progress-panel').classList.add('hidden');
});

async function uploadOneFile(file, type) {
  const fd = new FormData();
  fd.append('file', file);
  fd.append('doc_type', type);
  const r = await fetch(
    `${API}/api/upload?group=${encodeURIComponent(state.group)}`,
    { method: 'POST', body: fd }
  );
  const reader = r.body.getReader();
  const decoder = new TextDecoder();
  let buf = '';
  let result = null;
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buf += decoder.decode(value, { stream: true });
    const lines = buf.split('\n');
    buf = lines.pop();
    for (const line of lines) {
      if (!line.startsWith('data: ')) continue;
      const data = JSON.parse(line.slice(6));
      updateUploadItem(file.name, data.step);
      if (data.step === 'done') result = data;
    }
  }
  return result;
}

$('#file-input').addEventListener('change', async () => {
  const files = Array.from($('#file-input').files);
  if (!files.length) return;
  const type = $('#doc-type-select').value;
  showUploadPanel(files);
  let doneCount = 0;
  for (const file of files) {
    try {
      updateUploadItem(file.name, 'uploading');
      await uploadOneFile(file, type);
      doneCount++;
    } catch (e) {
      markUploadFailed(file.name);
    }
    updateUploadCount(doneCount, files.length);
  }
  $('#upload-status').textContent = `${doneCount}/${files.length} 文件处理完成`;
  await loadDocumentList();
  hideUploadPanel();
  $('#file-input').value = '';
});

// ── Text selection → citation ───────────────────────────────────────────────
dom.pdfContainer.addEventListener('mouseup', (e) => {
  if (state.pdfMode !== 'select') return;
  const sel = window.getSelection();
  const text = sel.toString().trim();
  if (!text || text.length < 3) {
    dom.selectionPopup.classList.add('hidden');
    return;
  }

  const rect = sel.getRangeAt(0).getBoundingClientRect();
  const popup = dom.selectionPopup;
  popup.style.left = (rect.left + rect.width / 2 - 60) + 'px';
  popup.style.top = (rect.top - 40) + 'px';
  popup.classList.remove('hidden');
  popup._selectedText = text;
});

document.addEventListener('click', (e) => {
  if (!dom.selectionPopup.contains(e.target)) {
    dom.selectionPopup.classList.add('hidden');
  }
});

dom.selectionPopup.querySelector('[data-action="cite"]').addEventListener('click', () => {
  const text = dom.selectionPopup._selectedText || window.getSelection().toString().trim();
  if (!text) return;
  addCitation({
    docId: state.currentDocId,
    filename: state.currentDocFilename,
    page: state.currentPage,
    text: text.substring(0, 500) + (text.length > 500 ? '...' : ''),
  });
  dom.selectionPopup.classList.add('hidden');
  window.getSelection().removeAllRanges();
});

dom.selectionPopup.querySelector('[data-action="insert"]').addEventListener('click', () => {
  const text = dom.selectionPopup._selectedText || window.getSelection().toString().trim();
  if (!text) return;
  insertIntoEditor(`\n> 引用自 ${state.currentDocFilename} p.${state.currentPage}\n> ${text}\n`);
  dom.selectionPopup.classList.add('hidden');
  window.getSelection().removeAllRanges();
  toast('已插入到笔记');
});

// ── Rectangle crop mode ──────────────────────────────────────────────────────
$('#btn-crop-mode').addEventListener('click', () => {
  state.pdfMode = 'crop';
  $('#btn-select-mode').classList.remove('active');
  $('#btn-crop-mode').classList.add('active');
  dom.pdfContainer.style.cursor = 'crosshair';
  ensureCropCanvas();
});
$('#btn-select-mode').addEventListener('click', () => {
  state.pdfMode = 'select';
  $('#btn-crop-mode').classList.remove('active');
  $('#btn-select-mode').classList.add('active');
  dom.pdfContainer.style.cursor = 'default';
});

function ensureCropCanvas() {
  let cc = document.getElementById('crop-canvas');
  if (!cc) {
    cc = document.createElement('canvas');
    cc.id = 'crop-canvas';
    dom.pdfContainer.appendChild(cc);
  }
  cc.width = dom.pdfContainer.clientWidth;
  cc.height = dom.pdfContainer.clientHeight;
  cc.style.width = cc.width + 'px';
  cc.style.height = cc.height + 'px';
  return cc;
}

dom.pdfContainer.addEventListener('mousedown', (e) => {
  if (state.pdfMode !== 'crop') return;
  const rect = dom.pdfContainer.getBoundingClientRect();
  state.cropStart = { x: e.clientX - rect.left + dom.pdfContainer.scrollLeft, y: e.clientY - rect.top + dom.pdfContainer.scrollTop };
  state.isCropping = true;
});

dom.pdfContainer.addEventListener('mousemove', (e) => {
  if (!state.isCropping) return;
  const rect = dom.pdfContainer.getBoundingClientRect();
  state.cropEnd = { x: e.clientX - rect.left + dom.pdfContainer.scrollLeft, y: e.clientY - rect.top + dom.pdfContainer.scrollTop };
  drawCropRect();
});

dom.pdfContainer.addEventListener('mouseup', async () => {
  if (!state.isCropping || !state.cropStart || !state.cropEnd) return;
  state.isCropping = false;

  const x = Math.min(state.cropStart.x, state.cropEnd.x);
  const y = Math.min(state.cropStart.y, state.cropEnd.y);
  const w = Math.abs(state.cropEnd.x - state.cropStart.x);
  const h = Math.abs(state.cropEnd.y - state.cropStart.y);

  if (w < 10 || h < 10) return;

  // Crop from PDF canvas
  const cropCanvas = document.createElement('canvas');
  cropCanvas.width = w;
  cropCanvas.height = h;
  cropCanvas.getContext('2d').drawImage(dom.pdfCanvas, x, y, w, h, 0, 0, w, h);

  cropCanvas.toBlob(async (blob) => {
    const fd = new FormData();
    fd.append('file', blob, 'crop.png');
    const r = await fetch(`${API}/api/assets?group=${encodeURIComponent(state.group)}`, { method: 'POST', body: fd });
    const result = await r.json();
    if (result.ok) {
      addCitation({
        docId: state.currentDocId,
        filename: state.currentDocFilename,
        page: state.currentPage,
        text: `[截图: ${result.path}]`,
        imagePath: result.path,
      });
      toast('截图已保存');
    }
  }, 'image/png');

  clearCropRect();
  state.cropStart = null;
  state.cropEnd = null;
});

function drawCropRect() {
  const cc = document.getElementById('crop-canvas');
  if (!cc || !state.cropStart || !state.cropEnd) return;
  const ctx = cc.getContext('2d');
  ctx.clearRect(0, 0, cc.width, cc.height);
  const x = Math.min(state.cropStart.x, state.cropEnd.x);
  const y = Math.min(state.cropStart.y, state.cropEnd.y);
  const w = Math.abs(state.cropEnd.x - state.cropStart.x);
  const h = Math.abs(state.cropEnd.y - state.cropStart.y);
  ctx.strokeStyle = '#7c8cf8';
  ctx.lineWidth = 2;
  ctx.setLineDash([6, 3]);
  ctx.strokeRect(x, y, w, h);
  ctx.fillStyle = 'rgba(124,140,248,0.1)';
  ctx.fillRect(x, y, w, h);
}

function clearCropRect() {
  const cc = document.getElementById('crop-canvas');
  if (cc) cc.getContext('2d').clearRect(0, 0, cc.width, cc.height);
}

// ── Citations ────────────────────────────────────────────────────────────────
function addCitation(cit) {
  state.citations.push(cit);
  renderCitationTags();
}

function renderCitationTags() {
  dom.citationTags.innerHTML = state.citations.map((c, i) =>
    `<span class="citation-tag" data-idx="${i}">
      ${c.imagePath ? '🖼 ' : '📄 '} ${c.filename} p.${c.page}
      <span class="remove" data-idx="${i}">&times;</span>
    </span>`
  ).join('');
  dom.citationTags.querySelectorAll('.remove').forEach(el => {
    el.addEventListener('click', () => {
      state.citations.splice(parseInt(el.dataset.idx), 1);
      renderCitationTags();
    });
  });
}

// ── Chat ─────────────────────────────────────────────────────────────────────
$('#btn-send').addEventListener('click', sendMessage);
dom.chatInput.addEventListener('keydown', (e) => {
  if (e.key === 'Enter' && e.shiftKey) {
    e.preventDefault();
    sendMessage();
  }
});

function buildCitationBlock() {
  if (state.citations.length === 0) return '';
  return state.citations.map(c => {
    if (c.imagePath) {
      return `[图片引用: ${c.filename} p.${c.page}, path: ${c.imagePath}]`;
    }
    return `[文字引用自 ${c.filename} p.${c.page}]:\n"${c.text}"`;
  }).join('\n\n');
}

async function sendMessage() {
  const text = dom.chatInput.value.trim();
  const citeBlock = buildCitationBlock();
  if (!text && !citeBlock) return;

  const userContent = citeBlock ? `${citeBlock}\n\n${text || '请解析以上引用内容'}` : text;

  addChatBubble('user', userContent);
  dom.chatInput.value = '';
  state.citations = [];
  renderCitationTags();

  const mode = dom.chatMode.value;
  const useExams = dom.useExams.checked;

  state.chatMessages.push({ role: 'user', content: userContent });

  const bubble = addChatBubble('assistant', '');
  bubble._content = '';

  try {
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), 300000); // 5min timeout
    const r = await fetch(`${API}/api/chat?group=${encodeURIComponent(state.group)}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        messages: state.chatMessages,
        mode,
        use_exams: useExams,
        note: dom.mdEditor.value,
        note_name: state.notePath,
        cursor_pos: dom.mdEditor.selectionStart,
      }),
      signal: ctrl.signal,
    });
    clearTimeout(timer);

    const reader = r.body.getReader();
    const decoder = new TextDecoder();
    let buffer = '';

    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });

      const lines = buffer.split('\n');
      buffer = lines.pop();

      for (const line of lines) {
        if (!line.startsWith('data: ')) continue;
        try {
          const data = JSON.parse(line.slice(6));
          if (data.type === 'reasoning') {
            bubble._reasoning = (bubble._reasoning || '') + data.content;
            renderChatBubbleContent(bubble, bubble._content, bubble._reasoning);
          } else if (data.type === 'text') {
            bubble._content += data.content;
            renderChatBubbleContent(bubble, bubble._content, bubble._reasoning);
            dom.chatMessages.parentElement?.scrollTo(0, dom.chatMessages.scrollHeight);
          } else if (data.type === 'tool_call') {
            console.log(`🔧 调用工具: ${data.name}(${JSON.stringify(data.args)})`);
          } else if (data.type === 'tool_result') {
            console.log(`${data.ok ? '✓' : '✗'} ${data.name}`);
          } else if (data.type === 'note_update') {
            dom.mdEditor.value = data.content;
            if (dom.mdViewMode.value !== 'edit') {
              renderMarkdownToPreview(data.content);
            }
          } else if (data.type === 'heartbeat') {
            // Server still working, do nothing
          } else if (data.type === 'done') {
            state.chatMessages.push({ role: 'assistant', content: bubble._content });
          }
        } catch (_) { /* ignore parse errors */ }
      }
    }
  } catch (e) {
    const msg = e.name === 'AbortError' ? '请求超时，请重试' : `请求失败: ${e.message}`;
    bubble.innerHTML = `<span style="color:var(--warn)">${msg}</span>`;
  }
}

function addChatBubble(role, content) {
  const div = document.createElement('div');
  div.className = `chat-bubble ${role}`;
  if (role === 'assistant' && !content) {
    div.innerHTML = '<em style="color:var(--text2)">思考中...</em>';
  } else {
    renderChatBubbleContent(div, content);
  }
  dom.chatMessages.appendChild(div);
  dom.chatMessages.scrollTo(0, dom.chatMessages.scrollHeight);
  return div;
}

function renderChatBubbleContent(div, content, reasoning) {
  // DeepSeek thinking: collapsible reasoning block
  let reasoningHtml = '';
  if (reasoning) {
    reasoningHtml = `<details class="reasoning-block"><summary>思考过程</summary><div class="reasoning-content">${renderMarkdownWithMath(reasoning)}</div></details>`;
  }

  // Parse markdown and citation links
  let html = reasoningHtml + renderMarkdownWithMath(content);

  // Make citation links clickable
  html = html.replace(/\[来源:\s*(.+?)\s*p\.(\d+)\]/g, (_, filename, page) => {
    const doc = findDocByFilename(filename.trim());
    if (doc) {
      return `<span class="cite-link" data-doc="${doc.id}" data-page="${page}">[来源: ${filename} p.${page}]</span>`;
    }
    return `[来源: ${filename} p.${page}]`;
  });

  // Add insert button
  html += '<div class="insert-btn" data-content="' + escAttr(content) + '">插入到笔记 (光标处)</div>';

  div.innerHTML = html;

  // Wire citation links
  div.querySelectorAll('.cite-link').forEach(link => {
    link.addEventListener('click', () => {
      const docId = link.dataset.doc;
      const page = parseInt(link.dataset.page);
      openPdfAt(docId, page);
    });
  });

  // Wire insert button
  div.querySelectorAll('.insert-btn').forEach(btn => {
    btn.addEventListener('click', () => {
      insertIntoEditor('\n' + btn.dataset.content + '\n');
      toast('已插入到笔记光标处');
    });
  });
}

function escAttr(s) {
  return s.replace(/&/g, '&amp;').replace(/"/g, '&quot;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
}

function rewriteAssetUrls(html) {
  return html.replace(
    /(<img\b[^>]*\bsrc=")(assets\/[^"]+)(")/gi,
    (_, prefix, path, suffix) => {
      const filename = path.replace(/^assets\//, '');
      return `${prefix}${API}/api/assets/${encodeURIComponent(filename)}?group=${encodeURIComponent(state.group)}${suffix}`;
    }
  );
}

// Parse markdown while protecting LaTeX math from markdown mangling.
// Math spans are stashed behind placeholders before marked runs, then
// rendered with KaTeX afterwards so marked can't eat `_`, `*`, `\\`, etc.
function renderMarkdownWithMath(mdText) {
  const math = [];
  const stash = (expr, display) => {
    math.push({ expr: expr.trim(), display });
    return `KXMATH${math.length - 1}MATHKX`;
  };
  let t = mdText;
  t = t.replace(/\$\$([\s\S]+?)\$\$/g, (_, e) => stash(e, true));
  t = t.replace(/\\\[([\s\S]+?)\\\]/g, (_, e) => stash(e, true));
  t = t.replace(/\\\(([\s\S]+?)\\\)/g, (_, e) => stash(e, false));
  t = t.replace(/(?<!\\)\$(?!\$)([^\n$]+?)(?<!\\)\$/g, (_, e) => stash(e, false));

  let html = marked.parse(t);
  html = html.replace(/KXMATH(\d+)MATHKX/g, (_, i) => {
    const m = math[+i];
    if (!m) return '';
    try {
      return katex.renderToString(m.expr, { displayMode: m.display, throwOnError: false });
    } catch (_) {
      return `<code>${escAttr(m.expr)}</code>`;
    }
  });
  return html;
}

function renderMarkdownToPreview(mdText) {
  dom.mdPreview.innerHTML = rewriteAssetUrls(renderMarkdownWithMath(mdText));
}

function findDocByFilename(filename) {
  const opts = dom.pdfSelector.options;
  for (const opt of opts) {
    if (opt.dataset.filename === filename) return { id: opt.value, filename };
  }
  return null;
}

async function openPdfAt(docId, page) {
  if (state.currentDocId !== docId) {
    dom.pdfSelector.value = docId;
    await loadPdfPage(docId, page);
  } else if (state.currentPage !== page) {
    await loadPdfPage(docId, page);
  }
}

$('#btn-clear-chat').addEventListener('click', () => {
  dom.chatMessages.innerHTML = '';
  state.chatMessages = [];
});

// ── Note loading ─────────────────────────────────────────────────────────────
async function loadNote() {
  try {
    const r = await fetch(`${API}/api/notes/${state.notePath}?group=${encodeURIComponent(state.group)}`);
    const data = await r.json();
    dom.mdEditor.value = data.exists ? data.content : '';
    state.noteDirty = false;
    clearTimeout(state.autoSaveTimer);
  } catch (e) {
    console.error('Load note failed', e);
  }
}

dom.noteSelector.addEventListener('change', async () => {
  await flushAutoSave();   // save current note before switching away
  state.notePath = dom.noteSelector.value;
  loadNote();
});

async function loadNoteList() {
  try {
    const r = await fetch(`${API}/api/notes?group=${encodeURIComponent(state.group)}`);
    const data = await r.json();
    const sel = dom.noteSelector;
    sel.innerHTML = '';
    data.notes.forEach(n => {
      const opt = document.createElement('option');
      opt.value = n;
      opt.textContent = n;
      sel.appendChild(opt);
    });
    if (data.notes.includes(state.notePath)) {
      sel.value = state.notePath;
    } else if (data.notes.length > 0) {
      state.notePath = data.notes[0];
      sel.value = state.notePath;
    }
  } catch (e) {
    console.error('Load note list failed', e);
  }
}

$('#btn-new-note').addEventListener('click', async () => {
  const name = prompt('笔记文件名:', 'note.md');
  if (!name) return;
  await flushAutoSave();   // save current note before creating a new one
  state.notePath = name.endsWith('.md') ? name : name + '.md';
  dom.mdEditor.value = '';
  await saveNote();
  await loadNoteList();
  dom.noteSelector.value = state.notePath;
});

$('#btn-rename-note').addEventListener('click', async () => {
  const newName = prompt('新文件名:', state.notePath);
  if (!newName || newName === state.notePath) return;
  const finalName = newName.endsWith('.md') ? newName : newName + '.md';
  await fetch(`${API}/api/notes/${state.notePath}?group=${encodeURIComponent(state.group)}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ new_name: finalName }),
  });
  state.notePath = finalName;
  await loadNoteList();
  dom.noteSelector.value = state.notePath;
});

$('#btn-delete-note').addEventListener('click', async () => {
  if (!confirm(`确定删除 ${state.notePath}？`)) return;
  state.noteDirty = false;          // don't let a pending auto-save re-create it
  clearTimeout(state.autoSaveTimer);
  await fetch(`${API}/api/notes/${state.notePath}?group=${encodeURIComponent(state.group)}`, { method: 'DELETE' });
  dom.mdEditor.value = '';
  await loadNoteList();
  loadNote();
});

$('#btn-save-note').addEventListener('click', () => saveNote());
async function saveNote(auto = false) {
  const content = dom.mdEditor.value;
  const status = $('#note-status');
  try {
    const r = await fetch(`${API}/api/notes/${state.notePath}?group=${encodeURIComponent(state.group)}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ content, mode: 'append' }),
    });
    await r.json();
    state.noteDirty = false;
    status.textContent = auto ? '✓ 已自动保存' : '✓ 已保存';
    setTimeout(() => status.textContent = '', 2000);
  } catch (e) {
    status.textContent = '× 保存失败';
  }
}

// ── Debounced auto-save ──────────────────────────────────────────────────────
const AUTOSAVE_DELAY = 1500;

function scheduleAutoSave() {
  state.noteDirty = true;
  clearTimeout(state.autoSaveTimer);
  state.autoSaveTimer = setTimeout(() => saveNote(true), AUTOSAVE_DELAY);
}

// Save any pending change immediately (before switching note/group)
async function flushAutoSave() {
  clearTimeout(state.autoSaveTimer);
  if (state.noteDirty) await saveNote(true);
}

// Best-effort save on page exit — fetch may be cut off, so use sendBeacon
function saveNoteOnExit() {
  clearTimeout(state.autoSaveTimer);
  if (!state.noteDirty) return;
  const url = `${API}/api/notes/${state.notePath}?group=${encodeURIComponent(state.group)}`;
  const blob = new Blob(
    [JSON.stringify({ content: dom.mdEditor.value, mode: 'append' })],
    { type: 'application/json' }
  );
  navigator.sendBeacon(url, blob);
}

window.addEventListener('beforeunload', saveNoteOnExit);

// ── MD view modes ────────────────────────────────────────────────────────────
dom.mdViewMode.addEventListener('change', () => {
  const mode = dom.mdViewMode.value;
  dom.mdContent.classList.remove('split');
  dom.mdPreview.classList.add('hidden');
  dom.mdEditor.closest('#md-editor-pane').style.flex = '1';

  if (mode === 'edit') {
    // default
  } else if (mode === 'preview') {
    dom.mdEditor.closest('#md-editor-pane').style.flex = '0';
    dom.mdEditor.closest('#md-editor-pane').style.display = 'none';
    dom.mdPreview.classList.remove('hidden');
    renderMarkdownToPreview(dom.mdEditor.value);
  } else if (mode === 'split') {
    dom.mdContent.classList.add('split');
    dom.mdEditor.closest('#md-editor-pane').style.display = '';
    dom.mdPreview.classList.remove('hidden');
    renderMarkdownToPreview(dom.mdEditor.value);
  }
});

// Live preview update in split mode
dom.mdEditor.addEventListener('input', () => {
  scheduleAutoSave();   // first, so a preview-render error can't block saving
  if (dom.mdViewMode.value !== 'edit') {
    renderMarkdownToPreview(dom.mdEditor.value);
  }
});

// ── Insert at cursor ─────────────────────────────────────────────────────────
function insertIntoEditor(text) {
  const ta = dom.mdEditor;
  const start = ta.selectionStart;
  const end = ta.selectionEnd;
  ta.value = ta.value.substring(0, start) + text + ta.value.substring(end);
  ta.selectionStart = ta.selectionEnd = start + text.length;
  ta.focus();
  if (dom.mdViewMode.value !== 'edit') {
    renderMarkdownToPreview(ta.value);
  }
}

// ── Screenshot cache & insert ────────────────────────────────────────────────
const MAX_SCREENSHOT_CACHE = 20;

async function uploadScreenshot(blob) {
  const fd = new FormData();
  fd.append('file', blob, 'screenshot.png');
  const r = await fetch(`${API}/api/assets?group=${encodeURIComponent(state.group)}`, { method: 'POST', body: fd });
  const result = await r.json();
  if (!result.ok) throw new Error('Upload failed');
  const url = `${API}/api/assets/${encodeURIComponent(result.path.replace('assets/', ''))}?group=${encodeURIComponent(state.group)}`;
  const entry = { path: result.path, url, timestamp: Date.now() };
  state.screenshotCache.unshift(entry);
  if (state.screenshotCache.length > MAX_SCREENSHOT_CACHE) state.screenshotCache.pop();
  return entry;
}

async function insertScreenshotFromBlob(blob) {
  try {
    const entry = await uploadScreenshot(blob);
    insertIntoEditor(`\n![](${entry.path})\n`);
    toast('截图已插入');
  } catch (e) {
    toast('截图上传失败');
  }
}

// Clipboard paste handler — intercept image pastes anywhere on the page
document.addEventListener('paste', (e) => {
  const items = e.clipboardData?.items;
  if (!items) return;
  for (const item of items) {
    if (item.type.startsWith('image/')) {
      e.preventDefault();
      insertScreenshotFromBlob(item.getAsFile());
      return;
    }
  }
});

// Click-outside handler for screenshot dropdown
document.addEventListener('click', (e) => {
  if (state.screenshotDropdown && !state.screenshotDropdown.contains(e.target) && e.target !== $('#btn-insert-screenshot')) {
    state.screenshotDropdown.remove();
    state.screenshotDropdown = null;
  }
});

function closeScreenshotDropdown() {
  if (state.screenshotDropdown) {
    state.screenshotDropdown.remove();
    state.screenshotDropdown = null;
  }
}

function buildScreenshotDropdown() {
  closeScreenshotDropdown();
  const dd = document.createElement('div');
  dd.className = 'screenshot-dropdown';

  // Option 1: Paste from clipboard
  const pasteBtn = document.createElement('button');
  pasteBtn.className = 'screenshot-dropdown-item screenshot-paste-btn';
  pasteBtn.textContent = '📋 从剪贴板粘贴';
  pasteBtn.addEventListener('click', async () => {
    closeScreenshotDropdown();
    try {
      const items = await navigator.clipboard.read();
      for (const item of items) {
        for (const type of item.types) {
          if (type.startsWith('image/')) {
            const blob = await item.getType(type);
            await insertScreenshotFromBlob(blob);
            return;
          }
        }
      }
      toast('剪贴板中无图片');
    } catch {
      toast('无法读取剪贴板，请直接在编辑器中 Ctrl+V 粘贴截图');
    }
  });
  dd.appendChild(pasteBtn);

  // Option 2: Recent screenshots from cache
  if (state.screenshotCache.length > 0) {
    const sep = document.createElement('div');
    sep.className = 'screenshot-dropdown-sep';
    sep.textContent = '最近截图';
    dd.appendChild(sep);

    const grid = document.createElement('div');
    grid.className = 'screenshot-cache-grid';
    state.screenshotCache.slice(0, 8).forEach((entry) => {
      const item = document.createElement('div');
      item.className = 'screenshot-cache-item';
      item.title = entry.path;
      const img = document.createElement('img');
      img.src = entry.url;
      img.alt = 'screenshot';
      item.appendChild(img);
      item.addEventListener('click', () => {
        closeScreenshotDropdown();
        insertIntoEditor(`\n![](${entry.path})\n`);
        toast('截图已插入');
      });
      grid.appendChild(item);
    });
    dd.appendChild(grid);
  }

  // Option 3: Choose file
  const fileBtn = document.createElement('button');
  fileBtn.className = 'screenshot-dropdown-item screenshot-file-btn';
  fileBtn.textContent = '📁 选择文件...';
  fileBtn.addEventListener('click', () => {
    closeScreenshotDropdown();
    const input = document.createElement('input');
    input.type = 'file';
    input.accept = 'image/*';
    input.addEventListener('change', async () => {
      const file = input.files[0];
      if (!file) return;
      try {
        const entry = await uploadScreenshot(file);
        insertIntoEditor(`\n![](${entry.path})\n`);
        toast('截图已插入');
      } catch {
        toast('截图上传失败');
      }
    });
    input.click();
  });
  dd.appendChild(fileBtn);

  return dd;
}

$('#btn-insert-screenshot').addEventListener('click', (e) => {
  e.stopPropagation();
  if (state.screenshotDropdown) {
    closeScreenshotDropdown();
    return;
  }
  const dd = buildScreenshotDropdown();
  state.screenshotDropdown = dd;
  document.body.appendChild(dd);

  // Position below the button
  const btnRect = $('#btn-insert-screenshot').getBoundingClientRect();
  dd.style.top = (btnRect.bottom + 4) + 'px';
  dd.style.left = btnRect.left + 'px';
});

// ── Diff ─────────────────────────────────────────────────────────────────────
$('#btn-diff').addEventListener('click', async () => {
  const current = dom.mdEditor.value;
  try {
    const r = await fetch(`${API}/api/notes/${state.notePath}?group=${encodeURIComponent(state.group)}`);
    const data = await r.json();
    const saved = data.exists ? data.content : '';
    if (saved === current) {
      toast('内容无变化');
      return;
    }
    const diff = generateDiff(saved, current);
    dom.diffContent.textContent = diff;
    dom.diffModal.classList.remove('hidden');
    dom.diffModal._pendingContent = current;
  } catch (e) {
    toast('无法获取原内容做 diff');
  }
});

function generateDiff(oldText, newText) {
  const oldLines = oldText.split('\n');
  const newLines = newText.split('\n');
  const maxLen = Math.max(oldLines.length, newLines.length);
  let result = '';
  for (let i = 0; i < maxLen; i++) {
    const oldLine = oldLines[i];
    const newLine = newLines[i];
    if (oldLine === undefined) {
      result += `+ ${newLine}\n`;
    } else if (newLine === undefined) {
      result += `- ${oldLine}\n`;
    } else if (oldLine !== newLine) {
      result += `- ${oldLine}\n+ ${newLine}\n`;
    } else {
      result += `  ${oldLine}\n`;
    }
  }
  return result;
}

$('#btn-diff-accept').addEventListener('click', async () => {
  const content = dom.diffModal._pendingContent;
  try {
    await fetch(`${API}/api/notes/${state.notePath}?group=${encodeURIComponent(state.group)}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ content, mode: 'append' }),
    });
    dom.diffModal.classList.add('hidden');
    toast('变更已确认并保存');
  } catch (e) {
    toast('保存失败');
  }
});

$('#btn-diff-reject').addEventListener('click', () => {
  dom.diffModal.classList.add('hidden');
  toast('已取消变更');
});

// ── Zoom ─────────────────────────────────────────────────────────────────────
$('#btn-zoom-in').addEventListener('click', () => {
  state.scale = Math.min(3, state.scale + 0.25);
  $('#zoom-level').textContent = Math.round(state.scale * 100) + '%';
  if (state.currentDocId) loadPdfPage(state.currentDocId, state.currentPage);
});
$('#btn-zoom-out').addEventListener('click', () => {
  state.scale = Math.max(0.5, state.scale - 0.25);
  $('#zoom-level').textContent = Math.round(state.scale * 100) + '%';
  if (state.currentDocId) loadPdfPage(state.currentDocId, state.currentPage);
});

// ── Group switching ──────────────────────────────────────────────────────────
document.getElementById('group-selector').addEventListener('change', async () => {
  await flushAutoSave();   // save current note before leaving the group
  state.group = document.getElementById('group-selector').value;
  state.chatMessages = [];
  dom.chatMessages.innerHTML = '';
  dom.mdEditor.value = '';
  dom.pdfSelector.value = '';
  state.currentDocId = null;
  state.pdfDoc = null;
  loadDocumentList();
  loadNoteList().then(() => loadNote());
  toast(`已切换到 ${state.group}`);
});

$('#btn-new-group').addEventListener('click', async () => {
  const name = prompt('输入新组名称（课程/科目名）：');
  if (!name || !name.trim()) return;
  try {
    await fetch(`${API}/api/groups?name=${encodeURIComponent(name.trim())}`, { method: 'POST' });
    await loadGroups();
    document.getElementById('group-selector').value = name.trim();
    state.group = name.trim();
    loadDocumentList();
    loadNoteList().then(() => loadNote());
    toast(`已创建并切换到 ${name.trim()}`);
  } catch (e) {
    toast('创建失败');
  }
});

// ── Doc management (move / delete / rename / retype) ─────────────────────────

const DOC_TYPE_LABELS = { lecture: '讲义', material: '资料', homework: '作业题', exam: '试卷' };

async function moveDoc(docId, target) {
  const r = await fetch(
    `${API}/api/documents/${docId}/move?group=${encodeURIComponent(state.group)}`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ target_group: target }),
    }
  );
  if (!r.ok) {
    const err = await r.json().catch(() => ({}));
    throw new Error(err.detail || r.status);
  }
  return r.json();
}

async function deleteDoc(docId) {
  const r = await fetch(
    `${API}/api/documents/${docId}?group=${encodeURIComponent(state.group)}`,
    { method: 'DELETE' }
  );
  if (!r.ok) {
    const err = await r.json().catch(() => ({}));
    throw new Error(err.detail || r.status);
  }
  return r.json();
}

async function updateDoc(docId, patch) {
  const r = await fetch(
    `${API}/api/documents/${docId}?group=${encodeURIComponent(state.group)}`,
    {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(patch),
    }
  );
  if (!r.ok) {
    const err = await r.json().catch(() => ({}));
    throw new Error(err.detail || r.status);
  }
  return r.json();
}

// Clear PDF view if the affected doc is the one currently open
function clearViewIfCurrent(docId) {
  if (state.currentDocId === docId) {
    state.currentDocId = null;
    state.pdfDoc = null;
    dom.pdfSelector.value = '';
    dom.pdfContainer.removeAttribute('data-loaded');
  }
}

// Re-extract one doc's graph via the existing SSE rebuild endpoint
async function rebuildDocGraph(docId, filename) {
  const progress = $('#doc-manage-progress');
  progress.classList.remove('hidden');
  const div = document.createElement('div');
  div.className = 'repair-item';
  div.innerHTML = `<span class="repair-name">${filename}</span> <span class="repair-step">重建图谱中...</span>`;
  progress.appendChild(div);

  try {
    const r = await fetch(`${API}/api/graph/rebuild?group=${encodeURIComponent(state.group)}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ doc_ids: [docId] }),
    });
    const reader = r.body.getReader();
    const decoder = new TextDecoder();
    let buf = '';
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buf += decoder.decode(value, { stream: true });
      const lines = buf.split('\n');
      buf = lines.pop();
      for (const line of lines) {
        if (!line.startsWith('data: ')) continue;
        try {
          const data = JSON.parse(line.slice(6));
          if (data.step === 'graph') {
            div.querySelector('.repair-step').textContent = 'LLM 提取图谱...';
          } else if (data.step === 'done') {
            div.querySelector('.repair-step').textContent = `✓ K:${data.knowledge_nodes} P:${data.problem_nodes} E:${data.edges}`;
            div.classList.add('done');
          } else if (data.step === 'error') {
            div.querySelector('.repair-step').textContent = `✗ ${data.error}`;
            div.classList.add('error');
          } else if (data.step === 'merge_done') {
            toast('图谱已重建');
          }
        } catch (_) { /* ignore */ }
      }
    }
  } catch (e) {
    div.querySelector('.repair-step').textContent = `✗ ${e.message}`;
    div.classList.add('error');
  }
}

$('#btn-manage-docs').addEventListener('click', async () => {
  $('#doc-manage-modal').classList.remove('hidden');
  await loadDocManageList();
});

$('#btn-doc-manage-close').addEventListener('click', () => {
  $('#doc-manage-modal').classList.add('hidden');
  $('#doc-manage-progress').classList.add('hidden');
  $('#doc-manage-progress').innerHTML = '';
});

$('#doc-manage-modal').addEventListener('click', (e) => {
  if (e.target === $('#doc-manage-modal')) {
    $('#doc-manage-modal').classList.add('hidden');
  }
});

async function loadDocManageList() {
  const list = $('#doc-manage-list');
  list.innerHTML = '<em>加载中...</em>';
  let docs = [], groups = [];
  try {
    const [dr, gr] = await Promise.all([
      fetch(`${API}/api/documents?group=${encodeURIComponent(state.group)}`),
      fetch(`${API}/api/groups`),
    ]);
    docs = (await dr.json()).documents || [];
    groups = ((await gr.json()).groups || []).filter(g => g !== state.group);
  } catch (e) {
    list.innerHTML = `<em style="color:var(--warn)">加载失败: ${e.message}</em>`;
    return;
  }

  if (!docs.length) {
    list.innerHTML = '<em>当前分组没有文档</em>';
    $('#doc-manage-summary').textContent = '';
    return;
  }

  $('#doc-manage-summary').textContent = `共 ${docs.length} 个文档（分组：${state.group}）`;
  list.innerHTML = '';
  docs.forEach(d => {
    const row = document.createElement('div');
    row.className = 'doc-manage-row';
    row.dataset.docId = d.id;

    const typeOpts = Object.entries(DOC_TYPE_LABELS)
      .map(([v, l]) => `<option value="${v}" ${d.type === v ? 'selected' : ''}>${l}</option>`)
      .join('');
    const moveOpts = groups.length
      ? `<option value="">移动到…</option>` + groups.map(g => `<option value="${g}">→ ${g}</option>`).join('')
      : `<option value="">（无其他分组）</option>`;

    row.innerHTML = `
      <span class="dm-name" title="点击重命名">${d.filename}</span>
      <select class="dm-type">${typeOpts}</select>
      <select class="dm-move">${moveOpts}</select>
      <button class="dm-delete" title="删除">🗑</button>
    `;
    list.appendChild(row);

    // Rename
    row.querySelector('.dm-name').addEventListener('click', async () => {
      const newName = prompt('新文件名：', d.filename);
      if (!newName || !newName.trim() || newName.trim() === d.filename) return;
      try {
        await updateDoc(d.id, { filename: newName.trim() });
        toast('已重命名');
        await loadDocManageList();
        await loadDocumentList();
      } catch (e) {
        toast(`重命名失败：${e.message}`);
      }
    });

    // Change type
    row.querySelector('.dm-type').addEventListener('change', async (ev) => {
      const newType = ev.target.value;
      try {
        const res = await updateDoc(d.id, { type: newType });
        toast(`类型已改为 ${DOC_TYPE_LABELS[newType]}`);
        if (res.need_reextract) {
          await rebuildDocGraph(d.id, d.filename);
        }
        await loadDocumentList();
      } catch (e) {
        toast(`改类型失败：${e.message}`);
        ev.target.value = d.type;
      }
    });

    // Move
    row.querySelector('.dm-move').addEventListener('change', async (ev) => {
      const target = ev.target.value;
      if (!target) return;
      if (!confirm(`把《${d.filename}》移动到「${target}」？`)) {
        ev.target.value = '';
        return;
      }
      try {
        await moveDoc(d.id, target);
        toast(`已移动到 ${target}`);
        clearViewIfCurrent(d.id);
        await loadDocManageList();
        await loadDocumentList();
      } catch (e) {
        toast(`移动失败：${e.message}`);
        ev.target.value = '';
      }
    });

    // Delete
    row.querySelector('.dm-delete').addEventListener('click', async () => {
      if (!confirm(`确认删除《${d.filename}》？\n将一并删除 PDF、索引与图谱缓存，且无法恢复。`)) return;
      try {
        await deleteDoc(d.id);
        toast(`已删除《${d.filename}》`);
        clearViewIfCurrent(d.id);
        await loadDocManageList();
        await loadDocumentList();
      } catch (e) {
        toast(`删除失败：${e.message}`);
      }
    });
  });
}


// ── Graph Repair ─────────────────────────────────────────────────────────────

const STATUS_LABELS = {
  ok: '正常', empty: '空图谱', missing: '缺失', error: '损坏',
};

$('#btn-graph-repair').addEventListener('click', async () => {
  $('#graph-repair-modal').classList.remove('hidden');
  await loadGraphStatus();
});

$('#btn-graph-close').addEventListener('click', () => {
  $('#graph-repair-modal').classList.add('hidden');
});

$('#graph-repair-modal').addEventListener('click', (e) => {
  if (e.target === $('#graph-repair-modal')) {
    $('#graph-repair-modal').classList.add('hidden');
  }
});

async function loadGraphStatus() {
  const list = $('#graph-repair-list');
  list.innerHTML = '<em>加载中...</em>';
  try {
    const r = await fetch(`${API}/api/graph/status?group=${encodeURIComponent(state.group)}`);
    const data = await r.json();
    if (!data.documents) {
      list.innerHTML = `<em style="color:var(--warn)">服务器返回异常: ${JSON.stringify(data)}</em>`;
      return;
    }
    let ok = 0, issues = 0;
    list.innerHTML = data.documents.map(d => {
      const isIssue = d.status !== 'ok';
      if (isIssue) issues++; else ok++;
      return `<label class="graph-doc-item ${isIssue ? 'has-issue' : ''}">
        <input type="checkbox" value="${d.doc_id}" ${isIssue ? 'checked' : ''}>
        <span class="graph-doc-status status-${d.status}">${STATUS_LABELS[d.status] || d.status}</span>
        <span class="graph-doc-type">[${({lecture:'讲义',material:'资料',homework:'作业题',exam:'试卷'})[d.type] || d.type}]</span>
        <span class="graph-doc-name">${d.filename}</span>
        <span class="graph-doc-stats">K:${d.knowledge_nodes} P:${d.problem_nodes} E:${d.edges}</span>
      </label>`;
    }).join('');
    $('#graph-repair-summary').textContent = `共 ${data.documents.length} 个文档，${ok} 正常，${issues} 异常`;
  } catch (e) {
    list.innerHTML = `<em style="color:var(--warn)">加载失败: ${e.message}</em>`;
  }
}

$('#btn-graph-select-all').addEventListener('click', () => {
  $('#graph-repair-list').querySelectorAll('input[type="checkbox"]').forEach(cb => cb.checked = true);
});
$('#btn-graph-deselect-all').addEventListener('click', () => {
  $('#graph-repair-list').querySelectorAll('input[type="checkbox"]').forEach(cb => cb.checked = false);
});
$('#btn-graph-select-issues').addEventListener('click', () => {
  $('#graph-repair-list').querySelectorAll('input[type="checkbox"]').forEach(cb => {
    cb.checked = cb.closest('.has-issue') !== null;
  });
});

$('#btn-graph-rebuild').addEventListener('click', async () => {
  const checked = $('#graph-repair-list').querySelectorAll('input[type="checkbox"]:checked');
  const docIds = Array.from(checked).map(cb => cb.value);
  if (!docIds.length) {
    toast('请至少选择一个文档');
    return;
  }

  const btn = $('#btn-graph-rebuild');
  btn.disabled = true;
  btn.textContent = '构建中...';

  const progress = $('#graph-repair-progress');
  progress.classList.remove('hidden');
  progress.innerHTML = '';

  try {
    const r = await fetch(`${API}/api/graph/rebuild?group=${encodeURIComponent(state.group)}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ doc_ids: docIds }),
    });
    const reader = r.body.getReader();
    const decoder = new TextDecoder();
    let buf = '';

    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buf += decoder.decode(value, { stream: true });
      const lines = buf.split('\n');
      buf = lines.pop();
      for (const line of lines) {
        if (!line.startsWith('data: ')) continue;
        try {
          const data = JSON.parse(line.slice(6));
          if (data.step === 'extracting') {
            const div = document.createElement('div');
            div.className = 'repair-item';
            div.innerHTML = `<span class="repair-name">${data.filename}</span> <span class="repair-step">提取文本...</span>`;
            div.dataset.docId = data.doc_id;
            progress.appendChild(div);
          } else if (data.step === 'graph') {
            const item = progress.querySelector(`[data-doc-id="${data.doc_id}"]`);
            if (item) {
              item.querySelector('.repair-step').textContent = 'LLM 提取图谱...';
            }
          } else if (data.step === 'done') {
            const item = progress.querySelector(`[data-doc-id="${data.doc_id}"]`);
            if (item) {
              item.querySelector('.repair-step').textContent = `✓ K:${data.knowledge_nodes} P:${data.problem_nodes} E:${data.edges}`;
              item.classList.add('done');
            }
          } else if (data.step === 'error') {
            const item = progress.querySelector(`[data-doc-id="${data.doc_id}"]`) || document.createElement('div');
            if (!item.parentNode) {
              item.className = 'repair-item';
              item.dataset.docId = data.doc_id;
              progress.appendChild(item);
            }
            item.classList.add('error');
            item.innerHTML = `<span class="repair-name">${data.doc_id}</span> <span class="repair-step">✗ ${data.error}</span>`;
          } else if (data.step === 'merging') {
            const div = document.createElement('div');
            div.className = 'repair-item';
            div.innerHTML = '<span class="repair-step">合并图谱...</span>';
            progress.appendChild(div);
          } else if (data.step === 'merge_done') {
            const div = document.createElement('div');
            div.className = 'repair-item done';
            div.innerHTML = `<span class="repair-step">✓ 合并完成 — K:${data.knowledge_nodes} P:${data.problem_nodes} E:${data.edges}</span>`;
            progress.appendChild(div);
            toast('图谱修复完成');
          }
        } catch (_) { /* ignore */ }
      }
    }
  } catch (e) {
    progress.innerHTML += `<div class="repair-item error"><span>请求失败: ${e.message}</span></div>`;
  }

  btn.disabled = false;
  btn.textContent = '重新构建选中图谱';
  await loadGraphStatus();
});

// ── Init ─────────────────────────────────────────────────────────────────────
document.addEventListener('DOMContentLoaded', () => {
  loadGroups();
  loadDocumentList();
  loadNoteList().then(() => loadNote());
});

// Ctrl+S to save
document.addEventListener('keydown', (e) => {
  if ((e.ctrlKey || e.metaKey) && e.key === 's') {
    e.preventDefault();
    saveNote();
  }
});

// ── Image light box ─────────────────────────────────────────────────────────
dom.mdPreview.addEventListener('click', (e) => {
  const img = e.target.closest('img');
  if (!img || !img.src) return;

  const overlay = document.createElement('div');
  overlay.className = 'md-image-lightbox';

  const fullImg = document.createElement('img');
  fullImg.src = img.src;
  fullImg.alt = img.alt || '';
  overlay.appendChild(fullImg);

  const close = () => overlay.remove();
  overlay.addEventListener('click', (ev) => {
    if (ev.target === overlay) close();
  });

  const onKey = (ev) => {
    if (ev.key === 'Escape') { close(); document.removeEventListener('keydown', onKey); }
  };
  document.addEventListener('keydown', onKey);

  document.body.appendChild(overlay);
});
