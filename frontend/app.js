/* global pdfjsLib, marked */

// ── Config ───────────────────────────────────────────────────────────────────
const API = 'http://127.0.0.1:8765';
pdfjsLib.GlobalWorkerOptions.workerSrc = 'https://cdnjs.cloudflare.com/ajax/libs/pdf.js/3.11.174/pdf.worker.min.js';

// ── State ────────────────────────────────────────────────────────────────────
const state = {
  pdfDoc: null,
  currentPage: 1,
  totalPages: 0,
  scale: 1.5,
  mode: 'qa',         // 'qa' | 'summarize' | 'analyze'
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
  noteName: $('#note-name'),
  selectionPopup: $('#selection-popup'),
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
      opt.textContent = `[${d.type === 'exam' ? '试卷' : '讲义'}] ${d.filename}`;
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
    const r = await fetch(`${API}/api/chat?group=${encodeURIComponent(state.group)}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        messages: state.chatMessages,
        mode,
        use_exams: useExams,
      }),
    });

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
            addChatBubble('system', `🔧 调用工具: ${data.name}(${JSON.stringify(data.args)})`);
          } else if (data.type === 'done') {
            state.chatMessages.push({ role: 'assistant', content: bubble._content });
          }
        } catch (_) { /* ignore parse errors */ }
      }
    }
  } catch (e) {
    bubble.innerHTML = `<span style="color:var(--warn)">请求失败: ${e.message}</span>`;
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
    reasoningHtml = `<details class="reasoning-block"><summary>思考过程</summary><div class="reasoning-content">${marked.parse(reasoning)}</div></details>`;
  }

  // Parse markdown and citation links
  let html = reasoningHtml + marked.parse(content);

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
    if (data.exists) {
      dom.mdEditor.value = data.content;
    }
  } catch (e) {
    console.error('Load note failed', e);
  }
}

$('#note-name').addEventListener('change', () => {
  state.notePath = $('#note-name').value;
  loadNote();
});

$('#btn-save-note').addEventListener('click', saveNote);
async function saveNote() {
  const content = dom.mdEditor.value;
  const status = $('#note-status');
  try {
    const r = await fetch(`${API}/api/notes/${state.notePath}?group=${encodeURIComponent(state.group)}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ content, mode: 'append' }),
    });
    await r.json();
    status.textContent = '✓ 已保存';
    setTimeout(() => status.textContent = '', 2000);
  } catch (e) {
    status.textContent = '× 保存失败';
  }
}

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
    dom.mdPreview.innerHTML = marked.parse(dom.mdEditor.value);
  } else if (mode === 'split') {
    dom.mdContent.classList.add('split');
    dom.mdEditor.closest('#md-editor-pane').style.display = '';
    dom.mdPreview.classList.remove('hidden');
    dom.mdPreview.innerHTML = marked.parse(dom.mdEditor.value);
  }
});

// Live preview update in split mode
dom.mdEditor.addEventListener('input', () => {
  if (dom.mdViewMode.value !== 'edit') {
    dom.mdPreview.innerHTML = marked.parse(dom.mdEditor.value);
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
    dom.mdPreview.innerHTML = marked.parse(ta.value);
  }
}

// ── Screenshot insert ────────────────────────────────────────────────────────
$('#btn-insert-screenshot').addEventListener('click', async () => {
  // Create a hidden file input for pasting screenshots
  const input = document.createElement('input');
  input.type = 'file';
  input.accept = 'image/*';
  input.addEventListener('change', async () => {
    const file = input.files[0];
    if (!file) return;
    const fd = new FormData();
    fd.append('file', file);
    const r = await fetch(`${API}/api/assets?group=${encodeURIComponent(state.group)}`, { method: 'POST', body: fd });
    const result = await r.json();
    if (result.ok) {
      insertIntoEditor(`\n![](${result.path})\n`);
      toast('截图已插入');
    }
  });
  input.click();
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
document.getElementById('group-selector').addEventListener('change', () => {
  state.group = document.getElementById('group-selector').value;
  state.chatMessages = [];
  dom.chatMessages.innerHTML = '';
  dom.mdEditor.value = '';
  dom.pdfSelector.value = '';
  state.currentDocId = null;
  state.pdfDoc = null;
  loadDocumentList();
  loadNote();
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
    loadNote();
    toast(`已创建并切换到 ${name.trim()}`);
  } catch (e) {
    toast('创建失败');
  }
});

// ── Init ─────────────────────────────────────────────────────────────────────
document.addEventListener('DOMContentLoaded', () => {
  loadGroups();
  loadDocumentList();
  loadNote();
});

// Ctrl+S to save
document.addEventListener('keydown', (e) => {
  if ((e.ctrlKey || e.metaKey) && e.key === 's') {
    e.preventDefault();
    saveNote();
  }
});
