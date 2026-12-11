'use strict';
/* Design Fanxi 前端。
 * 约定：所有来自文件名、路径、模型输出、网络结果的文本一律经 esc() 再进 innerHTML，
 * URL 一律经 safeUrl()（只放行 http/https/站内路径）—— 原版直接拼接，文件名带 < 或
 * 搜索结果带 javascript: 链接都能注入脚本。
 */
const $ = id => document.getElementById(id);
const state = {
  items: [], filters: { type: '', lang: '', scene: '', tone: '', ratio: '', size: '', status: '', added: '', ctime: '' }, search: '', current: null,
  selected: new Set(), selecting: false, allIds: [], lastPick: null,
  folder: '', range: {}, rangeOpen: {}, openFolders: new Set(), sort: localStorage.getItem('dv.sort') || 'added_desc',
  lastSrc: null, webResults: [], webFilter: 'all', wasScanning: false, config: null,
  offset: 0, total: 0, seq: { web: 0, drawer: 0, lib: 0 },
};
// 桌面版（pywebview）注入的原生能力：选文件夹、在访达/资源管理器中显示
function desk() { return (window.pywebview && window.pywebview.api) || null; }
window.addEventListener('pywebviewready', () => { document.body.classList.add('is-desktop'); });
const DIM_KEY = { '类型': 'type', '设计语言': 'lang', '场景': 'scene' };

function esc(s) {
  return String(s == null ? '' : s).replace(/[<>&"']/g,
    c => ({ '<': '&lt;', '>': '&gt;', '&': '&amp;', '"': '&quot;', "'": '&#39;' }[c]));
}
function safeUrl(u) {
  u = String(u || '');
  if (u.startsWith('/') && !u.startsWith('//')) return u;
  try { const p = new URL(u); return (p.protocol === 'http:' || p.protocol === 'https:') ? p.href : ''; }
  catch (e) { return ''; }
}
function safeHex(h) { return /^#[0-9a-fA-F]{6}$/.test(h || '') ? h : '#000000'; }
function hostOf(u) { try { return new URL(u).hostname; } catch (e) { return ''; } }
function fmtTime(t, withTime) {
  if (!t) return '-';
  const d = new Date(t * 1000), z = n => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${z(d.getMonth() + 1)}-${z(d.getDate())}` + (withTime ? ` ${z(d.getHours())}:${z(d.getMinutes())}` : '');
}
function baseName(p) { return String(p || '').split(/[\\/]/).filter(Boolean).pop() || p; }
function thumbUrl(p) { return '/thumb?path=' + encodeURIComponent(p || ''); }

async function api(path, opts) {
  const r = await fetch(path, opts);
  return r.json();
}
function post(path, body) {
  return api(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body || {}) });
}
function toast(msg) {
  let t = $('toast');
  if (!t) {
    t = document.createElement('div'); t.id = 'toast';
    t.style.cssText = 'position:fixed;left:50%;bottom:28px;transform:translateX(-50%);z-index:200;background:#2b2f3a;color:#fff;padding:9px 16px;border-radius:8px;font-size:12.5px;border:1px solid #3a3f4c;max-width:70vw;transition:opacity .2s';
    document.body.appendChild(t);
  }
  t.textContent = msg; t.style.opacity = '1';
  clearTimeout(t._h); t._h = setTimeout(() => { t.style.opacity = '0'; }, 2600);
}
function copyText(t, tip) {
  const done = () => toast(tip || ('已复制 ' + t));
  const fallback = () => {
    // 部分 WebView 不开放 Clipboard API，退回老办法
    const ta = document.createElement('textarea');
    ta.value = t; ta.style.position = 'fixed'; ta.style.opacity = '0';
    document.body.appendChild(ta); ta.select();
    try { document.execCommand('copy') ? done() : toast('复制失败'); } catch (e) { toast('复制失败'); }
    ta.remove();
  };
  if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(t).then(done, fallback);
  else fallback();
}
/* 通用对话框：替代 confirm()（原生 confirm 的「确定/取消」表达不了三选一，部分 WebView 也不支持） */
function ask(title, text, buttons) {
  return new Promise(resolve => {
    $('dlg-title').textContent = title;
    $('dlg-text').textContent = text;
    $('dlg-btns').innerHTML = buttons.map((b, i) =>
      `<button class="btn ${b.primary ? 'primary' : ''}" data-i="${i}">${esc(b.label)}</button>`).join('');
    const close = v => { $('dlg').classList.remove('show'); resolve(v); };
    $('dlg-btns').onclick = e => { const b = e.target.closest('button'); if (b) close(buttons[+b.dataset.i].value); };
    $('dlg').onclick = e => { if (e.target === $('dlg')) close(null); };
    $('dlg').classList.add('show');
    state.dlgClose = () => close(null);
  });
}

/* ---------------- 素材库 ---------------- */
function chipCls(dim) { return dim === '类型' ? 'type' : dim === '场景' ? 'scene' : 'lang'; }
function chipHtml(a) {
  const cd = a.clip_dim || {};
  const mk = (dim, n) => (cd[dim] || []).slice(0, n).map(s =>
    `<span class="chip ${chipCls(dim)}">${esc(s[0])}</span>`).join('');
  let out = mk('类型', 1) + mk('设计语言', 2) + mk('场景', 1);
  (a.tags || []).slice(0, 2).forEach(t => { out += `<span class="chip">${esc(t)}</span>`; });
  return out;
}
function cardHtml(items) {
  return items.map(a => `
    <div class="card${state.selected.has(Number(a.id)) ? ' selected' : ''}" data-id="${Number(a.id)}">
      <span class="sel-dot" title="选择"></span>
      ${a.manual && Object.keys(a.manual).length ? '<span class="mtag" title="分类手动改过">手动</span>' : ''}
      <img src="${thumbUrl(a.thumb)}" loading="lazy" alt="">
      <div class="meta"><div class="chips">${chipHtml(a)}</div></div>
    </div>`).join('');
}
function renderGrid(items, append) {
  if (append) $('grid').insertAdjacentHTML('beforeend', cardHtml(items));
  else $('grid').innerHTML = cardHtml(items);
  const filtered = state.search || Object.values(state.filters).some(Boolean) || $('hide-low').checked
    || state.folder || Object.values(state.range).some(Boolean);
  $('empty').style.display = state.items.length ? 'none' : 'block';
  $('empty-title').textContent = filtered ? '没有符合条件的素材' : '素材库还是空的';
  $('empty-sub').textContent = filtered ? '换个关键词，或清除筛选' : '点击右上角「＋ 添加目录」导入本地图片开始解析';
  $('more').style.display = state.items.length < state.total ? 'block' : 'none';
  $('btn-more').textContent = `加载更多（已显示 ${state.items.length} / ${state.total}）`;
}
function renderLibbar() {
  const names = { type: '类型', lang: '设计语言', scene: '场景', tone: '色调', ratio: '版型', size: '尺寸', status: '整理状态', added: '添加时间', ctime: '创建时间' };
  const chips = Object.entries(state.filters).filter(([, v]) => v).map(([k, v]) =>
    `<span class="fchip" data-k="${k}" title="点击移除">${names[k]}：${esc(v)} ✕</span>`);
  if (state.search) chips.push(`<span class="fchip" data-k="search" title="点击移除">搜索：${esc(state.search)} ✕</span>`);
  if (state.folder) chips.push(`<span class="fchip" data-k="folder" title="${esc(state.folder)}（点击移除）">文件夹：${esc(baseName(state.folder))} ✕</span>`);
  for (const k of ['added', 'ctime']) {
    const f = state.range[k + '_from'], t = state.range[k + '_to'];
    if (f || t) chips.push(`<span class="fchip" data-k="range:${k}" title="点击移除">${names[k]}：${esc(f || '…')} ~ ${esc(t || '…')} ✕</span>`);
  }
  $('libbar').innerHTML = `<span>共 ${state.total} 张</span>` + chips.join('') +
    (chips.length > 1 ? '<span class="clear" data-k="all">清除全部</span>' : '');
}
$('libbar').addEventListener('click', e => {
  const c = e.target.closest('[data-k]'); if (!c) return;
  const k = c.dataset.k;
  if (k === 'all') { state.filters = { type: '', lang: '', scene: '', tone: '', ratio: '', size: '', status: '', added: '', ctime: '' }; state.folder = ''; state.range = {}; state.search = ''; $('search').value = ''; }
  else if (k === 'search') { state.search = ''; $('search').value = ''; }
  else if (k === 'folder') state.folder = '';
  else if (k.startsWith('range:')) { const r = k.slice(6); delete state.range[r + '_from']; delete state.range[r + '_to']; }
  else state.filters[k] = '';
  loadLibrary();
});
$('grid').addEventListener('click', e => {
  const c = e.target.closest('.card'); if (!c) return;
  const id = Number(c.dataset.id);
  // 多选：多选模式下点图、点左上角圆圈、或按住 ⌘/Ctrl 点 = 选/取消；Shift = 连选
  if (state.selecting || e.target.closest('.sel-dot') || e.metaKey || e.ctrlKey || e.shiftKey) {
    e.preventDefault();
    if (e.shiftKey && state.lastPick != null) pickRange(state.lastPick, id);
    else togglePick(id);
    state.lastPick = id;
    return;
  }
  openDrawer(id);
});

function folderRow(f, sub) {
  const open = state.openFolders.has(f.path), kids = (f.children || []).length;
  return `<div class="navitem folder ${sub ? 'sub' : ''} ${state.folder === f.path ? 'active' : ''} ${f.exists === false ? 'gone' : ''}"
      data-folder="${esc(f.path)}" title="${esc(f.path)}${f.exists === false ? '（文件夹已不存在）' : ''}">
    ${!sub ? `<span class="tw" data-tw="${esc(f.path)}">${kids ? (open ? '▾' : '▸') : ''}</span>` : ''}
    <span class="fname">${esc(f.name)}</span><span class="cnt">${f.count}</span>
    <span class="facts">${desk() ? `<span data-fopen="${esc(f.path)}" title="在访达中打开">📂</span>` : ''}${!sub && !f.loose ? `<span data-funwatch="${esc(f.path)}" title="不再监视这个目录">✕</span>` : ''}</span>
  </div>` + (open ? (f.children || []).map(c => folderRow(c, true)).join('') : '');
}
function renderNav(facets) {
  const html = [];
  if ((state.folders || []).length) {
    html.push(`<div class="navgroup"><div class="gtitle">文件夹</div>
      <div class="navitem all ${state.folder ? '' : 'active'}" data-folder=""><span>全部</span></div>
      ${state.folders.map(f => folderRow(f)).join('')}</div>`);
  }
  for (const [dim, key] of Object.entries(DIM_KEY)) {
    const m = (facets || {})[dim] || {};
    const items = Object.entries(m).sort((a, b) => b[1] - a[1]);
    const cur = state.filters[key];
    html.push(`<div class="navgroup"><div class="gtitle">${dim}</div>
      <div class="navitem all ${cur ? '' : 'active'}" data-k="${key}" data-v=""><span>全部</span></div>
      ${items.map(([k, v]) => `<div class="navitem ${cur === k ? 'active' : ''}" data-k="${key}" data-v="${esc(k)}">
        <span>${esc(k)}</span><span class="cnt">${v}</span></div>`).join('')}
    </div>`);
  }
  (state.extra || []).forEach((g, gi) => {
    const m = (facets || {})[g.title] || {};
    const cur = state.filters[g.key];
    const isTone = g.key === 'tone';
    const items = g.order.filter(k => m[k] || cur === k);
    if (!items.length) return;
    html.push(`<div class="navgroup ${isTone ? 'tones' : ''}"><div class="gtitle ${gi === 0 ? 'sep' : ''}">${esc(g.title)}</div>
      <div class="navitem all ${cur ? '' : 'active'}" data-k="${g.key}" data-v=""><span>全部</span></div>
      ${items.map(k => `<div class="navitem ${cur === k ? 'active' : ''}" data-k="${g.key}" data-v="${esc(k)}">
        <span>${isTone ? `<i class="tdot" style="background:${safeHex((state.toneColors || {})[k])}"></i>` : ''}${esc(k)}</span>
        <span class="cnt">${m[k] || 0}</span></div>`).join('')}
      ${(g.key === 'added' || g.key === 'ctime') ? dateRangeHtml(g.key) : ''}
    </div>`);
  });
  $('nav').innerHTML = html.join('');
}
function dateRangeHtml(k) {
  const f = state.range[k + '_from'] || '', t = state.range[k + '_to'] || '';
  const open = state.rangeOpen[k] || f || t;
  return `<div class="navitem custom" data-range="${k}"><span>自定义日期${open ? ' ▾' : ' ▸'}</span></div>
    <div class="daterange ${open ? 'show' : ''}" data-rk="${k}">
      <input type="date" data-r="${k}_from" value="${esc(f)}"> ~ <input type="date" data-r="${k}_to" value="${esc(t)}"></div>`;
}
$('nav').addEventListener('change', e => {
  const i = e.target.closest('input[data-r]'); if (!i) return;
  if (i.value) state.range[i.dataset.r] = i.value; else delete state.range[i.dataset.r];
  loadLibrary();
});
$('nav').addEventListener('click', async e => {
  if (e.target.closest('.daterange')) return;
  const fo = e.target.closest('[data-fopen]');
  if (fo) { e.stopPropagation(); const ok = await desk().open_folder(fo.dataset.fopen); if (!ok) toast('文件夹不存在或已被移动'); return; }
  const fu = e.target.closest('[data-funwatch]');
  if (fu) {
    e.stopPropagation();
    const ok = await ask('不再监视这个目录', `${fu.dataset.funwatch}\n\n之后不会再自动收录这个目录里的新图。库里已有的图会保留，想移除可以点开这个文件夹 → 全选 → 移出素材库。`, [
      { label: '取消', value: false }, { label: '不再监视', value: true, primary: true }]);
    if (!ok) return;
    await post('/api/roots/remove', { path: fu.dataset.funwatch });
    toast('已不再监视'); loadLibrary(); return;
  }
  const tw = e.target.closest('[data-tw]');
  if (tw && tw.textContent.trim()) {
    const p = tw.dataset.tw;
    state.openFolders.has(p) ? state.openFolders.delete(p) : state.openFolders.add(p);
    renderNav(state.facets); return;
  }
  const fr = e.target.closest('[data-folder]');
  if (fr) { const p = fr.dataset.folder; state.folder = (state.folder === p) ? '' : p; if (p) state.openFolders.add(p); loadLibrary(); return; }
  const rg = e.target.closest('[data-range]');
  if (rg) { const k = rg.dataset.range; state.rangeOpen[k] = !state.rangeOpen[k]; renderNav(state.facets); return; }
  const it = e.target.closest('.navitem'); if (!it) return;
  // 三个维度独立筛选：再点一次已选中的项 = 取消
  const k = it.dataset.k, v = it.dataset.v;
  state.filters[k] = (state.filters[k] === v) ? '' : v;
  loadLibrary();
});

async function loadLibrary(more) {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(state.filters)) if (v) q.set(k, v);
  if (state.search) q.set('search', state.search);
  if ($('hide-low').checked) q.set('hide_low', '1');
  if (state.folder) q.set('folder', state.folder);
  for (const [k, v] of Object.entries(state.range)) if (v) q.set(k, v);
  q.set('sort', state.sort);
  const offset = more ? state.items.length : 0;
  q.set('offset', offset);
  const my = ++state.seq.lib;
  const data = await api('/api/library?' + q.toString());
  if (my !== state.seq.lib) return;   // 期间又发起了新的查询，丢弃旧结果
  const items = data.items || [];
  state.items = more ? state.items.concat(items) : items;
  state.total = data.total || 0;
  state.allIds = data.ids || [];
  state.extra = data.extra || [];
  state.toneColors = data.tone_colors || {};
  state.excluded = data.excluded || 0;
  state.folders = data.folders || [];
  state.facets = data.facets;
  renderGrid(items, more);
  renderExcl();
  updateSelbar();
  renderNav(data.facets);
  renderLibbar();
}
$('btn-more').onclick = () => loadLibrary(true);
$('lib-sort').value = state.sort;
$('lib-sort').onchange = () => {
  state.sort = $('lib-sort').value;
  try { localStorage.setItem('dv.sort', state.sort); } catch (e) {}
  loadLibrary();
};

/* ---------------- 多选与批量操作 ---------------- */
function setSelecting(on) {
  state.selecting = on;
  $('btn-select').classList.toggle('on', on);
  $('btn-select').textContent = on ? '☑ 多选中' : '☑ 多选';
  document.querySelector('.content').classList.toggle('selecting', on);
  if (!on) clearPicks();
}
function markCard(id) {
  const el = $('grid').querySelector(`.card[data-id="${id}"]`);
  if (el) el.classList.toggle('selected', state.selected.has(id));
}
function togglePick(id) {
  state.selected.has(id) ? state.selected.delete(id) : state.selected.add(id);
  markCard(id); updateSelbar();
}
function pickRange(a, b) {
  const ids = state.items.map(x => Number(x.id));
  let i = ids.indexOf(a), j = ids.indexOf(b);
  if (i < 0 || j < 0) return togglePick(b);
  if (i > j) [i, j] = [j, i];
  ids.slice(i, j + 1).forEach(id => { state.selected.add(id); markCard(id); });
  updateSelbar();
}
function clearPicks() {
  state.selected.clear(); state.lastPick = null;
  $('grid').querySelectorAll('.card.selected').forEach(el => el.classList.remove('selected'));
  updateSelbar();
}
function updateSelbar() {
  const n = state.selected.size;
  $('selbar').classList.toggle('show', n > 0);
  $('sel-count').textContent = `已选 ${n} 张`;
  const all = state.allIds.length && state.allIds.every(id => state.selected.has(id));
  $('sel-all').textContent = all ? '' : `全选当前筛选结果（${state.allIds.length}）`;
}
$('btn-select').onclick = () => setSelecting(!state.selecting);
$('sel-all').onclick = () => {
  state.allIds.forEach(id => state.selected.add(Number(id)));
  $('grid').querySelectorAll('.card').forEach(el => el.classList.add('selected'));
  updateSelbar();
};
$('sel-cancel').onclick = () => setSelecting(false);
$('sel-rm').onclick = () => removeAssets([...state.selected]);
$('sel-cls').onclick = () => openClassify([...state.selected]);
$('sel-ai').onclick = () => analyzeAssets([...state.selected]);
$('sel-pr').onclick = () => batchPrompts([...state.selected]);
$('sel-studio').onclick = () => {
  const ids = [...state.selected].slice(0, 10);
  if (state.selected.size > 10) toast('参考图最多 10 张，已取前 10 张');
  openStudio(ids.map(id => { const a = state.items.find(x => Number(x.id) === Number(id)); return assetRef(a || { id }); }));
  setSelecting(false);
};

async function removeAssets(ids) {
  if (!ids.length) return;
  const ok = await ask('移出素材库', `把 ${ids.length} 张图移出素材库？\n原图文件不会删除；之后重新扫描目录也不会再加回来，可以随时在「已移出」里恢复。`, [
    { label: '取消', value: false }, { label: `移出 ${ids.length} 张`, value: true, primary: true }]);
  if (!ok) return;
  const r = await post('/api/assets/remove', { ids });
  if (!r.ok) { toast(r.error || '移出失败'); return; }
  ids.forEach(id => state.selected.delete(Number(id)));
  if (state.current && ids.includes(Number(state.current.id))) closeDrawer();
  toast(`已移出 ${r.removed} 张`);
  loadLibrary();
}
async function analyzeAssets(ids) {
  if (!ids.length) return;
  if (!state.config || !state.config.vision_ready) { toast('请先在「设置」里配置识图模型'); showSettings(); return; }
  const ok = await ask('AI 识图整理', `用识图模型重新整理选中的 ${ids.length} 张：分类、写画面描述和检索词（按张计费，约 0.2 分/张）。手动改过的分类会保留。`, [
    { label: '取消', value: false }, { label: '开始整理', value: true, primary: true }]);
  if (!ok) return;
  const r = await post('/api/assets/analyze', { ids });
  toast(r.ok ? '已开始识图整理，进度见右上角' : (r.error || '启动失败'));
  if (r.ok) setSelecting(false);
  pollStatus();
}
function renderExcl() {
  $('excl-link').innerHTML = state.excluded
    ? `已移出 ${state.excluded} 张 · <a id="excl-restore">恢复</a>` : '';
}
$('excl-link').addEventListener('click', async e => {
  if (!e.target.closest('#excl-restore')) return;
  const ok = await ask('恢复移出的图', `把移出的 ${state.excluded} 张图重新加回素材库？之前手动改的分类会一起恢复。`, [
    { label: '取消', value: false }, { label: '恢复', value: true, primary: true }]);
  if (!ok) return;
  const r = await post('/api/excluded/restore', {});
  toast(r.ok ? `已恢复 ${r.restored} 张` : (r.error || '恢复失败'));
  loadLibrary();
});

/* 改分类：三个维度各一个下拉；可选「不修改」「恢复自动分类」或自定义 */
async function openClassify(ids) {
  if (!ids.length) return;
  if (!state.taxonomy) state.taxonomy = (await api('/api/taxonomy')).taxonomy || {};
  state.clsIds = ids;
  let cur = {};
  if (ids.length === 1) {
    const a = state.current && Number(state.current.id) === Number(ids[0]) ? state.current
      : await api('/api/asset?id=' + ids[0]);
    Object.entries(a.clip_dim || {}).forEach(([dim, sc]) => { if (sc && sc[0]) cur[dim] = sc[0][0]; });
    state.clsManual = a.manual || {};
  } else state.clsManual = {};
  $('cls-title').textContent = ids.length > 1 ? `改分类 · ${ids.length} 张` : '改分类';
  $('cls-rows').innerHTML = Object.entries(state.taxonomy).map(([dim, labels]) => {
    const now = cur[dim];
    const opts = [`<option value="__keep">${ids.length > 1 ? '不修改' : '不修改（当前：' + esc(now || '无') + '）'}</option>`,
      `<option value="__auto">恢复自动分类</option>`]
      .concat(labels.map(l => `<option value="${esc(l)}">${esc(l)}</option>`))
      .concat(['<option value="__custom">自定义…</option>']);
    return `<div class="cls-row" data-dim="${esc(dim)}"><label>${esc(dim)}${state.clsManual[dim] ? ' ✎' : ''}</label>
      <select>${opts.join('')}</select><input placeholder="输入新分类名" maxlength="20"></div>`;
  }).join('');
  $('cls-rows').querySelectorAll('select').forEach(sel => {
    sel.onchange = () => sel.parentElement.classList.toggle('custom', sel.value === '__custom');
  });
  $('cls-overlay').classList.add('show');
}
function closeClassify() { $('cls-overlay').classList.remove('show'); }
$('cls-cancel').onclick = closeClassify;
$('cls-overlay').addEventListener('click', e => { if (e.target === $('cls-overlay')) closeClassify(); });
$('cls-save').onclick = async () => {
  const set = {};
  $('cls-rows').querySelectorAll('.cls-row').forEach(row => {
    const v = row.querySelector('select').value, dim = row.dataset.dim;
    if (v === '__keep') return;
    if (v === '__auto') set[dim] = null;
    else if (v === '__custom') { const t = row.querySelector('input').value.trim(); if (t) set[dim] = t; }
    else set[dim] = v;
  });
  if (!Object.keys(set).length) { closeClassify(); return; }
  const r = await post('/api/assets/classify', { ids: state.clsIds, set });
  if (!r.ok) { toast(r.error || '保存失败'); return; }
  closeClassify();
  toast(`已更新 ${r.updated} 张的分类`);
  if (state.current && state.clsIds.includes(Number(state.current.id))) openDrawer(state.current.id);
  loadLibrary();
};

/* 预览图大小：滑块改卡片列宽，记住选择 */
function applyCardSize(v) {
  document.documentElement.style.setProperty('--card-w', v + 'px');
  try { localStorage.setItem('dv.cardW', v); } catch (e) {}
}
(() => {
  const v = Number(localStorage.getItem('dv.cardW')) || 240;
  $('card-size').value = v; applyCardSize(v);
  $('card-size').oninput = () => applyCardSize($('card-size').value);
})();

/* ---------------- 详情抽屉 ---------------- */
async function openDrawer(id) {
  const my = ++state.seq.drawer;
  const a = await api('/api/asset?id=' + encodeURIComponent(id));
  if (my !== state.seq.drawer) return;   // 快速连点时只显示最后一次
  if (a.error) { toast('素材不存在'); return; }
  state.current = a;
  $('d-name').textContent = a.filename;
  const ai = a.ai || {};
  const engine = ai.engine === 'vlm'
    ? '<span class="engine vlm">识图模型</span>'
    : `<span class="engine clip">CLIP 估计${ai.error ? ' · 识图失败' : ''}</span>`;
  const pal = (a.palette || []).map(c => `
    <div class="pcolor" style="background:${safeHex(c.hex)}" data-copy="${esc(c.hex)}" title="点击复制">
      <div>${esc(c.hex)}</div><small>${esc(c.pct)}%</small></div>`).join('');
  const cl = a.color_language || {}, gr = a.gradient || {}, comp = a.composition || {};
  const dims = Object.entries(a.clip_dim || {}).map(([dim, scores]) => `
    <div class="dimname">${esc(dim)}</div>
    ${(scores || []).map(([label, sc]) => `
      <div class="dimrow" style="margin-left:118px">
        <div class="bar"><i style="width:${Math.max(4, Number(sc) || 0)}%"></i><span>${esc(label)}</span><em>${esc(sc)}%</em></div>
      </div>`).join('')}`).join('');
  const kw = (ai['关键词_cn'] || []).map(k => `<span class="kwtag" data-copy="${esc(k)}">${esc(k)}</span>`).join('')
    + (ai['关键词_en'] || []).map(k => `<span class="kwtag en" data-copy="${esc(k)}">${esc(k)}</span>`).join('');
  const aiBlock = ai.engine === 'vlm' ? `
    <div class="sect"><div class="stitle">画面描述 · 参考价值 ${esc(ai['设计参考价值'])}</div>
      <div class="ai-desc">${esc(ai['描述'] || '-')}</div>
      <div>${kw}</div></div>` : (ai.error ? `
    <div class="sect"><div class="stitle">识图模型</div>
      <div class="ai-desc" style="color:#ff9c9c">调用失败，已用 CLIP 兜底：${esc(ai.error)}</div></div>` : '');
  $('d-body').innerHTML = `
    <img class="preview" src="${thumbUrl(a.thumb)}" alt="">
    ${aiBlock}
    <div class="sect" id="d-prompt"><div class="stitle">生图提示词</div>${promptBlock(a.gen_prompt && a.gen_prompt.engine === 'vlm' ? Object.assign({ ratio: ratioOf(comp) }, a.gen_prompt) : null)}</div>
    <div class="sect"><div class="stitle">分类 ${engine}</div>
      <div class="dimlist">${dims || '<div style="color:var(--muted)">未分类（识图模型和 CLIP 都不可用）</div>'}</div></div>
    <div class="sect"><div class="stitle">色板（点击色块复制）</div><div class="palette">${pal}</div></div>
    <div class="sect"><div class="stitle">色彩语言</div>
      <div class="kv">
        <div class="k"><div class="label">饱和度</div><div class="val">${esc(cl.saturation || '-')}</div></div>
        <div class="k"><div class="label">明度</div><div class="val">${esc(cl.brightness || '-')}</div></div>
        <div class="k"><div class="label">对比</div><div class="val">${esc(cl.contrast || '-')}</div></div>
        <div class="k"><div class="label">冷暖</div><div class="val">${esc(cl.warm_cold || '-')}</div></div>
      </div>
      ${gr.vertical_gradient ? `<div style="margin-top:8px" class="k"><div class="label">渐变背景</div>
        <div class="val" style="display:flex;align-items:center;gap:8px">${esc(gr.from)}
        <span style="width:60px;height:12px;border-radius:3px;background:linear-gradient(90deg,${safeHex(gr.from)},${safeHex(gr.to)})"></span>
        ${esc(gr.to)}</div></div>` : ''}
    </div>
    <div class="sect"><div class="stitle">文件</div>
      <div class="pathrow"><div class="k" style="border-radius:8px;background:var(--bg3);border:1px solid var(--line);padding:8px 10px;font-size:11px;color:var(--muted);word-break:break-all">${esc(a.path)}</div>
      ${desk() ? `<button class="btn" data-reveal="${Number(a.id)}" title="在文件夹中显示">📂</button>` : ''}</div>
      <div class="kv" style="margin-top:6px">
        <div class="k"><div class="label">尺寸</div><div class="val">${esc(comp.width)}×${esc(comp.height)}</div></div>
        <div class="k"><div class="label">比例</div><div class="val">${esc(comp.aspect)}</div></div>
        <div class="k"><div class="label">文件创建</div><div class="val">${fmtTime(a.file_ctime, true)}</div></div>
        <div class="k"><div class="label">加入素材库</div><div class="val">${fmtTime(a.created, true)}</div></div>
      </div>
      <div class="pr-note">所在文件夹：<a href="#" data-gofolder="${esc(a.folder)}" style="color:var(--accent)">${esc(baseName(a.folder))}</a>（点击只看这个文件夹）</div></div>`;
  $('mask').classList.add('show');
  $('drawer').classList.add('show');
}
$('d-body').addEventListener('click', e => {
  const g = e.target.closest('[data-gofolder]');
  if (g) { e.preventDefault(); state.folder = g.dataset.gofolder; closeDrawer(); loadLibrary(); return; }
  const pt = e.target.closest('[data-pfmt]');
  if (pt) { state.prFmt = pt.dataset.pfmt; try { localStorage.setItem('dv.prFmt', state.prFmt); } catch (er) {} renderPrompt(); return; }
  if (e.target.closest('#pr-gen')) { genPrompt(false); return; }
  if (e.target.closest('#pr-regen')) { genPrompt(true); return; }
  if (e.target.closest('#pr-copy')) { copyText($('pr-text').value, '已复制提示词'); return; }
  const t = e.target.closest('[data-copy]'); if (t) copyText(t.dataset.copy);
  const r = e.target.closest('[data-reveal]');
  if (r && desk()) desk().reveal(Number(r.dataset.reveal)).then(ok => { if (!ok) toast('文件已不存在'); });
});
/* ---------------- 生图提示词 ---------------- */
const PR_FMTS = [
  ['cn', '中文 · 即梦/可灵/通义'],
  ['mj', 'Midjourney'],
  ['sd', 'SD / Flux'],
];
state.prFmt = localStorage.getItem('dv.prFmt') || 'cn';
function ratioOf(comp) {
  const w = comp && comp.width, h = comp && comp.height;
  if (!w || !h) return '1:1';
  const std = [[1,1],[4,5],[3,4],[2,3],[9,16],[1,2],[1,3],[5,4],[4,3],[3,2],[16,9],[2,1],[21,9],[3,1]];
  const r = Math.log(w / h);
  const [a, b] = std.reduce((best, x) => Math.abs(Math.log(x[0] / x[1]) - r) < Math.abs(Math.log(best[0] / best[1]) - r) ? x : best);
  return a + ':' + b;
}
function fmtPrompt(p, fmt) {
  if (!p) return '';
  const neg = (p['负面提示词'] || '').trim();
  if (fmt === 'mj') {
    const no = neg.split(/[,，]/).map(x => x.trim()).filter(Boolean).slice(0, 6).join(', ');
    return `${p['英文提示词'] || ''} --ar ${p.ratio || '1:1'} --style raw${no ? ' --no ' + no : ''}`;
  }
  if (fmt === 'sd') return `${p['英文提示词'] || ''}\n\nNegative prompt: ${neg}\n比例 ${p.ratio || '1:1'}`;
  return `${p['中文提示词'] || ''}${p.ratio ? `，画面比例 ${p.ratio}` : ''}`;
}
function promptBlock(p) {
  state.prCur = p || null;
  if (!p) return `<div class="pr-acts"><button class="btn primary" id="pr-gen">✦ 把这张图转成生图提示词</button>
    <span class="muted">${state.config && state.config.vision_ready ? '用识图模型分析画面，约 5~10 秒，约 0.3 分/张' : '未配置识图模型：会用已有分析数据拼一版，准确度有限'}</span></div>`;
  state.prCur = p;
  return `<div class="pr-tabs">${PR_FMTS.map(([k, n]) => `<span data-pfmt="${k}" class="${state.prFmt === k ? 'on' : ''}">${n}</span>`).join('')}</div>
    <div class="pr-box"><textarea id="pr-text" spellcheck="false">${esc(fmtPrompt(p, state.prFmt))}</textarea></div>
    ${(p['风格要点'] || []).length ? `<div>${p['风格要点'].map(x => `<span class="kwtag">${esc(x)}</span>`).join('')}</div>` : ''}
    ${p['画面文字'] ? `<div class="pr-note">画面文字（生图后建议用设计软件替换）：${esc(p['画面文字'])}</div>` : ''}
    <div class="pr-acts"><button class="btn primary" id="pr-copy">⧉ 复制</button><button class="btn" id="pr-regen">↻ 重新生成</button>
      <span class="muted">${p.engine === 'vlm' ? '识图模型生成 · 已保存，下次打开直接显示' : '根据已有分析数据拼出（未用识图模型），建议配置识图模型后重新生成'}</span></div>`;
}
function renderPrompt() { if ($('d-prompt')) $('d-prompt').innerHTML = '<div class="stitle">生图提示词</div>' + promptBlock(state.prCur); }
async function genPrompt(force) {
  const a = state.current; if (!a) return;
  const my = state.seq.drawer;
  $('d-prompt').innerHTML = '<div class="stitle">生图提示词</div><div class="pr-note">正在分析画面、撰写提示词…（约 5~10 秒）</div>';
  const r = await post('/api/assets/prompt', { id: a.id, force });
  if (my !== state.seq.drawer) return;
  if (r.error) { state.prCur = null; renderPrompt(); toast('生成失败：' + r.error); return; }
  state.prCur = r; renderPrompt();
}

/* 批量：多选后一次生成，可整体复制 */
async function batchPrompts(ids) {
  if (!ids.length) return;
  if (ids.length > 60) { toast('一次最多 60 张，请少选一些'); return; }
  state.prBatch = null;
  $('pr-title').textContent = `生图提示词 · ${ids.length} 张`;
  $('pr-list').innerHTML = `<div class="pr-note">正在生成…（已生成过的直接读取，新的约 5~10 秒一批，8 张并行）</div>`;
  $('pr-fmt').innerHTML = '';
  $('pr-overlay').classList.add('show');
  const r = await post('/api/assets/prompts', { ids });
  state.prBatch = r.items || [];
  renderBatch();
}
function renderBatch() {
  const items = state.prBatch || [];
  $('pr-fmt').innerHTML = PR_FMTS.map(([k, n]) => `<span data-bfmt="${k}" class="${state.prFmt === k ? 'on' : ''}">${n}</span>`).join('');
  const thumbOf = id => { const a = state.items.find(x => Number(x.id) === Number(id)); return a ? thumbUrl(a.thumb) : ''; };
  $('pr-list').innerHTML = items.map(p => `<div class="pr-item"><img src="${p.thumb ? thumbUrl(p.thumb) : thumbOf(p.id)}" alt="">
    ${p.error ? `<div class="err">${esc(p.error)}</div>` : `<div class="t"><b>${esc(p.filename || '')}</b><br>${esc(fmtPrompt(p, state.prFmt)).replace(/\n/g, '<br>')}
      <div class="pr-acts"><a href="#" data-bcopy="${Number(p.id)}" style="color:var(--accent);font-size:12px">复制这条</a></div></div>`}</div>`).join('');
}
$('pr-fmt').addEventListener('click', e => {
  const t = e.target.closest('[data-bfmt]'); if (!t) return;
  state.prFmt = t.dataset.bfmt; try { localStorage.setItem('dv.prFmt', state.prFmt); } catch (er) {}
  renderBatch();
});
$('pr-list').addEventListener('click', e => {
  const c = e.target.closest('[data-bcopy]'); if (!c) return;
  e.preventDefault();
  const p = (state.prBatch || []).find(x => Number(x.id) === Number(c.dataset.bcopy));
  if (p) copyText(fmtPrompt(p, state.prFmt), '已复制提示词');
});
$('pr-copyall').onclick = () => {
  const ok = (state.prBatch || []).filter(p => !p.error);
  if (!ok.length) return;
  copyText(ok.map(p => `【${p.filename}】\n${fmtPrompt(p, state.prFmt)}`).join('\n\n'), `已复制 ${ok.length} 条提示词`);
};
function closePr() { $('pr-overlay').classList.remove('show'); }
$('pr-close').onclick = closePr;
$('pr-overlay').addEventListener('click', e => { if (e.target === $('pr-overlay')) closePr(); });

function closeDrawer() {
  $('mask').classList.remove('show');
  $('drawer').classList.remove('show');
}
window.closeDrawer = closeDrawer;

$('btn-d-studio').onclick = () => { if (state.current) { const a = state.current; closeDrawer(); openStudio([assetRef(a)], a); } };
$('btn-d-cls').onclick = () => { if (state.current) openClassify([Number(state.current.id)]); };
$('btn-d-rm').onclick = () => { if (state.current) removeAssets([Number(state.current.id)]); };
$('btn-copy').onclick = () => {
  const a = state.current; if (!a) return;
  const cd = a.clip_dim || {}, cl = a.color_language || {}, ai = a.ai || {};
  const comp = a.composition || {}, gr = a.gradient || {};
  const lines = [
    `【设计语言档案】${a.filename}`,
    ai['描述'] ? `画面: ${ai['描述']}` : '',
    `类型: ${(cd['类型'] || []).map(s => s[0]).join(' / ') || '-'}  风格: ${(cd['设计语言'] || []).map(s => s[0] + ' ' + s[1] + '%').join(' / ') || '-'}`,
    `场景: ${(cd['场景'] || []).map(s => s[0]).join(' / ') || '-'}`,
    `色彩: ${[cl.saturation, cl.brightness, cl.contrast, cl.warm_cold].filter(Boolean).join(' · ') || '-'}`,
    `色板: ${(a.palette || []).map(c => c.hex + '(' + c.pct + '%)').join(' ')}`,
    `构图: ${comp.aspect || '-'} 比例` + (gr.vertical_gradient ? ' · 渐变背景' : ''),
    (ai['关键词_cn'] || []).length ? `关键词: ${ai['关键词_cn'].join('、')}` : '',
    (ai['关键词_en'] || []).length ? `Keywords: ${ai['关键词_en'].join(', ')}` : '',
  ].filter(Boolean);
  copyText(lines.join('\n'), '已复制设计语言摘要');
};

/* ---------------- 全网参考 ---------------- */
// ───── 全网找参考：逐步加载 ─────
// 服务端每搜完一路（Behance / 花瓣 / 站酷 …）、打完分就推一批；这里按分数插到合适位置，
// 不用等全部来源搜完（原来要 15 秒以上才一次性出结果）。
function stopWebStream() {
  if (state.webCtrl) { try { state.webCtrl.abort(); } catch (e) {} state.webCtrl = null; }
}
async function runFindWeb(opts) {
  opts = opts || {};
  const src = state.lastSrc;
  if (!src) return;
  const brief = (opts.brief !== undefined ? opts.brief : $('wp-brief').value).trim();
  const keywords = (opts.keywords !== undefined ? opts.keywords : $('wp-kw').value).trim();
  const my = ++state.seq.web;
  stopWebStream();
  $('webpanel').classList.remove('mode-similar');
  $('wp-title').textContent = '全网参考图';
  $('webpanel').classList.add('show');
  loadFavUrls(); updateGoStudio();
  $('wp-query').textContent = brief ? 'AI 拆解中…' : '准备检索词…';
  $('wp-meta').textContent = '';
  $('wp-pal').innerHTML = '';
  $('wp-dec').classList.remove('show');
  $('wp-filter').classList.remove('show');
  state.webResults = []; state.webFilter = 'all'; state.webMeta = null; state.webRoutes = null;
  setProgress(brief ? 'AI 拆解需求 → 组合检索词…' : (src.b64 ? '识图分析 → 组合检索词…' : '组合检索词…'));
  $('wp-grid').innerHTML = '<div class="loading-tip">' +
    (brief ? 'AI 拆解需求 → 组合检索词 → 搜全网…' : (src.b64 ? '识图分析 → 组合检索词 → 搜全网…' : '正在搜索全网参考图…'))
    + '<br>找到一批就先显示一批</div>';
  const payload = { count: 24, cn: $('wp-cn').checked, rerank: $('wp-rr').checked, brief, keywords, mode: $('wp-mode').value };
  if (payload.mode === 'style' && state.sources) { payload.sources = state.sources; payload.strict = state.srcStrict; }
  if (src.id != null) payload.id = src.id; else { payload.image_b64 = src.b64; payload.name = src.name; }

  const ctrl = new AbortController();
  state.webCtrl = ctrl;
  let finished = false;
  const fail = msg => {
    finished = true;
    $('wp-query').textContent = '搜索失败';
    setProgress('');
    if (state.webResults.length) toast(msg);
    else $('wp-grid').innerHTML = '<div class="loading-tip">' + esc(msg) + '（点「重新搜索」重试）</div>';
  };
  const handle = ev => {
    if (ev.type === 'meta') onWebMeta(ev, src.name);
    else if (ev.type === 'batch') onWebBatch(ev);
    else if (ev.type === 'done') { finished = true; onWebDone(ev); }
    else if (ev.type === 'error') fail(ev.error || '未知错误');
  };
  try {
    const resp = await fetch('/api/find-web/stream', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload), signal: ctrl.signal });
    if (!resp.ok || !resp.body) throw new Error('HTTP ' + resp.status);
    const reader = resp.body.getReader();
    const dec = new TextDecoder();
    let buf = '';
    for (;;) {
      const { value, done } = await reader.read();
      // 期间用户可能改了条件又搜了一次 / 已经关掉面板去看相似：旧结果不能混进新的
      if (my !== state.seq.web) { ctrl.abort(); return; }
      if (done) break;
      buf += dec.decode(value, { stream: true });
      let k;
      while ((k = buf.indexOf('\n')) >= 0) {
        const line = buf.slice(0, k); buf = buf.slice(k + 1);
        if (line.trim()) handle(JSON.parse(line));
      }
    }
    if (buf.trim() && my === state.seq.web) handle(JSON.parse(buf));
  } catch (e) {
    if (my !== state.seq.web || (e && e.name === 'AbortError')) return;
    fail('请求出错：' + e);
    return;
  }
  if (my === state.seq.web && !finished) fail('连接中断，已显示收到的部分');
}
async function openWeb() {
  if (!state.current) return;
  state.lastSrc = { id: state.current.id, name: state.current.filename };
  $('wp-brief').value = ''; $('wp-kw').value = '';
  await runFindWeb({ brief: '', keywords: '' });
}

function setProgress(text) {
  const el = $('wp-prog');
  el.textContent = text || '';
  el.classList.toggle('show', !!text);
}
function renderProgress() {
  const r = state.webRoutes;
  if (!r) return;
  const left = r.all.filter(n => !r.done.has(n));
  if (!left.length) { setProgress(''); return; }
  const names = [...new Set(left.map(n => n.split('·')[0]))];
  setProgress(`已找到 ${state.webResults.length} 张 · 还在搜：${names.join('、')}（${r.done.size}/${r.all.length}）`);
}
function webMetaText() {
  const res = state.webMeta || {};
  const meta = [];
  if (res._source) meta.push('来源：' + res._source);
  if (res.mode) meta.push(res.mode === 'style' ? '找灵感：风格相近的品牌作品，已过滤模板站和图库' : '找同类：内容相近');
  if (res.how) meta.push('检索词来自：' + res.how);
  const ai = res.ai || {};
  if (ai['描述']) meta.push('画面：' + ai['描述']);
  else if (res.clip_dim) {
    const typ = (res.clip_dim['类型'] || [])[0], lang = (res.clip_dim['设计语言'] || [])[0];
    if (typ) meta.push('类型：' + typ[0]);
    if (lang) meta.push('风格：' + lang[0]);
  }
  if (res.query_cn) meta.push('中文检索词：' + res.query_cn);
  if (res.keywords) meta.push('追加：' + res.keywords);
  if (ai.error) meta.push('识图失败已用 CLIP：' + ai.error);
  const rr = res.rerank || {};
  if (rr.enabled) meta.push(`已按视觉相似度排序：候选 ${rr.pool} 张，可比对 ${rr.scored} 张${rr.dups ? '，去掉重复 ' + rr.dups + ' 张' : ''}，用时 ${(rr.ms / 1000).toFixed(1)}s`);
  const pal = state.webResults.filter(r => r.from_palette).length;
  if (pal) meta.push('同类结果不足，已补 ' + pal + ' 张色彩参考（已标注）');
  const opn = state.webResults.filter(r => r.from_open).length;
  if (opn) meta.push('所选站点结果不够，已从全网补 ' + opn + ' 张（标「站外」）');
  if (res.errors && res.errors.length) meta.push('部分路线失败：' + res.errors.length);
  return meta.join(' · ');
}
function onWebMeta(res, sourceName) {
  state.webMeta = Object.assign({}, res, { _source: sourceName });
  state.webRoutes = { all: res.routes || [], done: new Set() };
  state.webRerank = !!res.rerank_on;
  $('wp-query').textContent = res.query || '';
  $('wp-meta').textContent = webMetaText();
  $('wp-pal').innerHTML = (res.palette || []).map(c =>
    `<span class="swatches"><span style="background:${safeHex(c.hex)}" title="${esc(c.hex)} ${esc(c.pct)}%"></span></span>`).join('');
  renderDec(res.decompose);
  renderProgress();
}
function scoreOf(r) { return r.score != null ? r.score : -9; }
function onWebBatch(ev) {
  if (state.webRoutes) state.webRoutes.done.add(ev.route);
  const g = $('wp-grid');
  const tip = g.querySelector('.loading-tip');
  for (const r of ev.results || []) {
    // 按分数插入（没开重排序就按到达顺序追加）
    let idx = state.webResults.length;
    if (state.webRerank) {
      idx = state.webResults.findIndex(x => scoreOf(x) < scoreOf(r));
      if (idx < 0) idx = state.webResults.length;
    }
    state.webResults.splice(idx, 0, r);
    if (!passFilter(r, state.webFilter)) continue;
    if (tip && tip.parentNode) tip.remove();
    const el = webCardEl(r);
    let before = null;
    for (let k = idx + 1; k < state.webResults.length; k++) {
      const nx = state.webResults[k]._el;
      if (nx && nx.parentNode === g) { before = nx; break; }
    }
    g.insertBefore(el, before);
  }
  updateFilterChips();
  renderProgress();
}
function onWebDone(ev) {
  Object.assign(state.webMeta || (state.webMeta = {}), { errors: ev.errors, rerank: ev.rerank });
  $('wp-meta').textContent = webMetaText();
  setProgress('');
  if (!state.webResults.length) {
    $('wp-grid').innerHTML = '<div class="loading-tip">没有搜到结果，试试换个说法或放宽筛选</div>';
  }
}

function webCardEl(r) {
  const s = r.source;
  let tag = '';
  if (s && s.name) {
    const cls = s.kind === '素材站' ? 'stock' : (s.cn ? 'cn' : '');
    tag = `<span class="src-tag ${cls}">${esc(s.name)}${s.kind && s.kind !== '其他' ? ' · ' + esc(s.kind) : ''}</span>`;
  }
  const link = safeUrl(r.page || r.url);
  const inner = r.asset_id != null
    ? `<a href="#" data-asset="${Number(r.asset_id)}">${esc(r.desc)}</a>`
    : `<a href="${esc(link)}" target="_blank" rel="noopener noreferrer">${esc(r.desc || hostOf(link))}</a>`;
  const el = document.createElement('div');
  el.className = 'wcard' + (r.from_palette ? ' pal' : '') + (r.from_open ? ' opn' : '');
  const isFav = state.favUrls && state.favUrls.has(r.url || r.thumb);
  const acts = r.asset_id != null ? '' : `<div class="wa">
      <span data-wzoom="1">🔍 放大</span>
      <span data-wfav="1" class="${isFav ? 'on' : ''}">${isFav ? '★ 已收藏' : '☆ 收藏'}</span>
      <span data-wref="1">🎨 作参考图</span>
      <span data-wlib="1">＋ 入素材库</span></div>`;
  el.innerHTML = `<div class="imgbox"><img src="${esc(safeUrl(r.thumb))}" loading="lazy" referrerpolicy="no-referrer" alt=""></div>
      ${isFav ? '<span class="fav-mark">★</span>' : ''}${acts}
      ${tag}
      ${r.vsim != null ? `<span class="vsim" title="与原图的视觉相似度（CLIP）">相似 ${Number(r.vsim)}%</span>` : ''}
      <div class="src">${inner}${r.w && r.h ? `<span>${Number(r.w)}×${Number(r.h)}</span>` : ''}</div>`;
  el.querySelector('img').onerror = () => { el.style.display = 'none'; };
  r._el = el;
  return el;
}
function renderWebGrid(results) {
  const g = $('wp-grid');
  if (!results || !results.length) {
    g.innerHTML = '<div class="loading-tip">没有搜到结果，试试换个说法或放宽筛选</div>';
    return;
  }
  g.innerHTML = '';
  const frag = document.createDocumentFragment();
  results.forEach(r => frag.appendChild(webCardEl(r)));
  g.appendChild(frag);
}
$('wp-grid').addEventListener('click', async e => {
  const a = e.target.closest('[data-asset]');
  if (a) { e.preventDefault(); closeWeb(); openDrawer(a.dataset.asset); return; }
  const card = e.target.closest('.wcard');
  const r = card && (state.webResults || []).find(x => x._el === card);
  if (!r) return;
  if (e.target.closest('[data-wzoom]') || (e.target.tagName === 'IMG' && e.target.closest('.imgbox'))) return zoomUrl(r.url, r.thumb);
  if (e.target.closest('[data-wfav]')) return toggleFav(r, e.target.closest('[data-wfav]'));
  if (e.target.closest('[data-wref]')) return webToRef(r, e.target.closest('[data-wref]'));
  if (e.target.closest('[data-wlib]')) return webToLib(r, e.target.closest('[data-wlib]'));
});
// 放大看：先显示缩略图，原图加载好再换上；原图打不开（防盗链等）就停在缩略图
function zoomUrl(url, thumb) {
  const img = $('lightbox-img');
  img.referrerPolicy = 'no-referrer';
  img.onerror = null;
  img.src = thumb || url;
  $('lightbox').classList.add('show');
  if (url && url !== thumb) {
    const big = new Image();
    big.referrerPolicy = 'no-referrer';
    big.onload = () => { if ($('lightbox').classList.contains('show') && img.src === (thumb || url)) img.src = url; };
    big.src = url;
  }
}
function webBody(r, purpose) {
  return { purpose, url: r.url, thumb: r.thumb, page: r.page || '', title: r.desc || '',
    source: (r.source && r.source.name) || '' };
}
async function withBusy(btn, label, fn) {
  const old = btn ? btn.textContent : '';
  if (btn) { btn.textContent = label; btn.style.pointerEvents = 'none'; }
  try { return await fn(); } finally { if (btn) { btn.textContent = old; btn.style.pointerEvents = ''; } }
}
async function loadFavUrls() {
  const d = await api('/api/favs/urls');
  state.favUrls = new Set(d.urls || []);
  $('st-tab-f').textContent = state.favUrls.size || '';
}
async function toggleFav(r, btn) {
  const key = r.url || r.thumb;
  if (state.favUrls && state.favUrls.has(key)) {
    await post('/api/favs/remove', { url: key, file: true });
    state.favUrls.delete(key); toast('已取消收藏');
  } else {
    const d = await withBusy(btn, '收藏中…', () => post('/api/web/save', webBody(r, 'fav')));
    if (!d.ok) { toast('收藏失败：' + (d.error || '')); return; }
    (state.favUrls = state.favUrls || new Set()).add(key); toast('已收藏，在「🎨 创作 · ⭐ 收藏的参考图」里');
  }
  $('st-tab-f').textContent = state.favUrls.size || '';
  const parent = btn.closest('.wcard');
  if (parent) parent.replaceWith(webCardEl(r));
}
async function webToRef(r, btn) {
  const d = await withBusy(btn, '下载中…', () => post('/api/web/save', webBody(r, 'ref')));
  if (!d.ok) { toast('没能下载这张图：' + (d.error || '')); return; }
  addRefs([{ kind: 'file', path: d.path, name: d.name }]);
  updateGoStudio();
  toast(`已加入创作参考图（共 ${state.st.refs.length} 张），点右上「🎨 去创作」开始`);
}
async function webToLib(r, btn) {
  const d = await withBusy(btn, '下载中…', () => post('/api/web/save', webBody(r, 'library')));
  if (!d.ok) { toast('没能下载这张图：' + (d.error || '')); return; }
  toast('已加入素材库（侧栏「文件夹 · 网络参考」），正在识图整理');
  setTimeout(loadLibrary, 3000);
}
function updateGoStudio() {
  const n = state.st.refs.length;
  $('wp-gostudio').classList.toggle('show', n > 0);
  $('wp-gostudio').textContent = `🎨 去创作（${n} 张参考图）`;
}
$('wp-gostudio').onclick = () => { closeWeb(); openStudio([]); setStTab('create'); };

/* ⭐ 收藏的参考图 */
state.favs = [];
async function loadFavs() {
  const d = await api('/api/favs');
  state.favs = d.items || [];
  state.favUrls = new Set(state.favs.map(f => f.url));
  $('st-tab-f').textContent = state.favs.length || '';
  $('f-count').textContent = state.favs.length ? `${state.favs.length} 张` : '';
  if (!state.favs.length) {
    $('f-grid').innerHTML = '<div class="st-empty" style="column-span:all">还没有收藏<br>在素材详情里点「🌐 全网找相似参考」，在结果图上点「☆ 收藏」</div>';
    return;
  }
  $('f-grid').innerHTML = state.favs.map(f => `<div class="g-tile" data-fid="${Number(f.id)}">
    <img src="${creationUrl(f.path)}" loading="lazy" alt="" style="aspect-ratio:${Number(f.w) || 1}/${Number(f.h) || 1}" data-fzoom="1">
    <div class="gc"><div class="gp">${esc(f.title || '未命名')}</div>
      <div class="gm">${esc(f.source || hostOf(f.page || f.url))} · ${fmtTime(f.created)}${f.w ? ` · ${Number(f.w)}×${Number(f.h)}` : ''}</div>
      <div style="display:flex;gap:5px;flex-wrap:wrap;margin-top:7px">
        <button class="btn" data-fref="1" style="height:24px;font-size:11px;padding:0 7px">🎨 作参考图</button>
        <button class="btn" data-flib="1" style="height:24px;font-size:11px;padding:0 7px">＋ 入素材库</button>
        ${f.page ? `<a class="btn" href="${esc(safeUrl(f.page))}" target="_blank" rel="noopener noreferrer" style="height:24px;font-size:11px;padding:0 7px;text-decoration:none;display:inline-flex;align-items:center">原网页</a>` : ''}
        <button class="btn danger" data-fdel="1" style="height:24px;font-size:11px;padding:0 7px">取消收藏</button></div></div></div>`).join('');
}
$('f-grid').addEventListener('click', async e => {
  const tile = e.target.closest('[data-fid]'); if (!tile) return;
  const f = state.favs.find(x => x.id === Number(tile.dataset.fid)); if (!f) return;
  if (e.target.closest('[data-fzoom]')) return showLightbox(f.path);
  if (e.target.closest('[data-fref]')) { addRefs([{ kind: 'file', path: f.path, name: baseName(f.path) }]); setStTab('create'); return toast('已加入参考图'); }
  if (e.target.closest('[data-flib]')) {
    const r = await post('/api/creations/to-library', { path: f.path });
    toast(r.ok ? '已加入素材库（侧栏「文件夹 · AI 创作」）' : (r.error || '失败')); return setTimeout(loadLibrary, 2500);
  }
  if (e.target.closest('[data-fdel]')) {
    const v = await ask('取消收藏', '把这张图从收藏里移除？本机保存的图片也会一起删掉。', [{ label: '取消', value: null }, { label: '移除', value: 1, primary: true }]);
    if (v) { await post('/api/favs/remove', { id: f.id, file: true }); loadFavs(); }
  }
});

function renderDec(dec) {
  const el = $('wp-dec');
  if (!dec || dec.engine === 'none') { el.classList.remove('show'); el.innerHTML = ''; return; }
  const grp = (label, arr, cls) => (arr && arr.length)
    ? `<span><b>${label}</b> ` + arr.map(x => `<span class="tag ${cls || ''}">${esc(x)}</span>`).join('') + '</span> ' : '';
  let html = grp('类型', dec['类型']) + grp('风格', dec['风格']) + grp('场景', dec['场景'])
    + grp('颜色', dec['颜色']) + grp('排除', dec['排除'], 'ex')
    + grp('英文检索词', dec.en, 'en') + grp('中文检索词', dec.cn, 'en');
  const engine = dec.engine === 'llm' ? 'AI 拆解' : '本地规则拆解';
  html = `<div style="margin-bottom:4px"><b>${engine}</b>${dec.note ? '：' + esc(dec.note) : ''}</div>` + html;
  if (dec.llm_error) html += `<div style="color:#ff9c9c">AI 接口报错：${esc(dec.llm_error)}</div>`;
  el.innerHTML = html;
  el.classList.add('show');
}
function siteOf(r) { return (r.source && r.source.name) || '其他'; }
function passFilter(r, f) {
  if (!f || f === 'all') return true;
  if (f === '其他') return !state.webTopSites || !state.webTopSites.has(siteOf(r));
  return siteOf(r) === f;
}
function updateFilterChips() {
  // 按来源站点分组计数：「全部 / Behance 23 / 花瓣 18 / … / 其他」
  const el = $('wp-filter');
  const results = state.webResults || [];
  if (!results.length) { el.classList.remove('show'); el.innerHTML = ''; return; }
  const cnt = {};
  results.forEach(r => { const k = siteOf(r); cnt[k] = (cnt[k] || 0) + 1; });
  const known = new Set((state.sourceList || []).map(x => x.name).concat(['站酷', '花瓣']));
  // 站点表里的站单独成组；其余散站数量 ≥3 的也单列，剩下归「其他」
  const top = Object.entries(cnt).filter(([k, n]) => k !== '其他' && (known.has(k) || n >= 3))
    .sort((a, b) => b[1] - a[1]).slice(0, 10).map(x => x[0]);
  state.webTopSites = new Set(top);
  const other = results.filter(r => !state.webTopSites.has(siteOf(r))).length;
  const cur = state.webFilter || 'all';
  const chips = [['all', '全部 ' + results.length]].concat(top.map(k => [k, k + ' ' + cnt[k]]));
  if (other) chips.push(['其他', '其他 ' + other]);
  if (cur !== 'all' && !chips.some(c => c[0] === cur)) chips.push([cur, cur + ' 0']);
  el.innerHTML = chips.map(c => `<span class="fchip${c[0] === cur ? ' on' : ''}" data-f="${esc(c[0])}">${esc(c[1])}</span>`).join('');
  el.classList.add('show');
}
$('wp-filter').addEventListener('click', e => {
  const c = e.target.closest('.fchip'); if (!c) return;
  state.webFilter = c.dataset.f;
  updateFilterChips();
  renderWebGrid(state.webResults.filter(r => passFilter(r, state.webFilter)));
});

async function openSimilar() {
  if (!state.current) return;
  const my = ++state.seq.web;
  stopWebStream(); setProgress('');
  closeDrawer();
  // 相似模式下没有「检索词」，隐藏补充说明/追加关键词，否则「重新搜索」会去搜上一张图
  $('webpanel').classList.add('show', 'mode-similar');
  $('wp-title').textContent = '库内相似';
  $('wp-query').textContent = '按 CLIP 视觉向量排序';
  $('wp-meta').textContent = '来源：' + state.current.filename;
  $('wp-pal').innerHTML = '';
  $('wp-dec').classList.remove('show');
  $('wp-filter').classList.remove('show');
  $('wp-grid').innerHTML = '<div class="loading-tip">计算相似度…</div>';
  let data;
  try {
    data = await post('/api/similar', { id: state.current.id });
    if (my !== state.seq.web) return;
  } catch (e) {
    $('wp-grid').innerHTML = '<div class="loading-tip">请求出错：' + esc(e) + '</div>';
    return;
  }
  if (!data || data.error) {
    $('wp-grid').innerHTML = '<div class="loading-tip">' + esc((data && data.error) || '未知错误') + '</div>';
    return;
  }
  // 点击结果打开对应素材的详情（原版链接到 /api/asset，打开的是一页原始 JSON）
  renderWebGrid((data.results || []).map(a => ({
    thumb: thumbUrl(a.thumb), asset_id: a.id, w: a.width, h: a.height,
    desc: a.filename + ' · 相似 ' + (a.sim || 0) + '%',
  })));
}
function closeWeb() { state.seq.web++; stopWebStream(); $('webpanel').classList.remove('show'); }
window.closeWeb = closeWeb;

$('btn-web').onclick = openWeb;
$('btn-similar').onclick = openSimilar;
// 「重新搜索」：同一张图 + 当前补充说明 + 追加关键词（作为必选条件），走同一条检索链路。
// 原版这里改走关键词接口：丢掉了中文检索词、补充说明和排除词，英文长查询还会被相关性过滤清零。
$('wp-go').onclick = () => runFindWeb();
$('wp-kw').addEventListener('keydown', e => { if (e.key === 'Enter') runFindWeb(); });
$('wp-brief-go').onclick = () => runFindWeb();
$('wp-brief').addEventListener('keydown', e => { if (e.key === 'Enter') runFindWeb(); });
$('wp-cn').onchange = () => runFindWeb();
$('wp-rr').onchange = () => runFindWeb();
// ───── 来源站点选择（找灵感）─────
state.sources = null;          // 选中的站点 id；null = 服务端默认组合
state.sourceList = null;       // /api/sources 返回的站点表
state.srcStrict = localStorage.getItem('dv.srcStrict') !== '0';
$('wp-src-strict').checked = state.srcStrict;
try { const v = JSON.parse(localStorage.getItem('dv.sources') || 'null'); if (Array.isArray(v) && v.length) state.sources = v; } catch (e) {}
async function loadSources() {
  if (state.sourceList) return;
  const d = await api('/api/sources');
  state.sourceList = d.sources || [];
  state.sourceDefault = d.default || [];
  const ids = new Set(state.sourceList.map(x => x.id));
  if (state.sources) state.sources = state.sources.filter(x => ids.has(x));   // 站点表更新后去掉已下线的
  if (!state.sources || !state.sources.length) state.sources = state.sourceDefault.slice();
  updateSrcBtn();
}
function updateSrcBtn() {
  const n = (state.sources || state.sourceDefault || []).length;
  $('wp-src-btn').textContent = n ? `来源站点 · ${n}` : '来源站点';
}
function renderSrcList(sel) {
  const groups = {};
  state.sourceList.forEach(x => (groups[x.group] = groups[x.group] || []).push(x));
  $('wp-src-list').innerHTML = Object.entries(groups).map(([g, arr]) =>
    `<div class="wp-src-grp">${esc(g)}</div>` + arr.map(x => `
      <label class="wp-src-item">
        <input type="checkbox" value="${esc(x.id)}" ${sel.has(x.id) ? 'checked' : ''}>
        <span>${esc(x.name)}</span><span class="h">命中 ${Number(x.hit)}%</span>
        <span class="d">${esc(x.desc)}</span>
      </label>`).join('')).join('');
}
$('wp-src-btn').onclick = async e => {
  e.stopPropagation();
  const pop = $('wp-src-pop');
  if (pop.classList.contains('show')) { pop.classList.remove('show'); return; }
  try { await loadSources(); } catch (err) { toast('读取站点列表失败：' + err); return; }
  renderSrcList(new Set(state.sources));
  pop.classList.add('show');
};
$('wp-src-pop').addEventListener('click', e => {
  e.stopPropagation();
  const a = e.target.closest('[data-act]');
  if (!a) return;
  e.preventDefault();
  const act = a.dataset.act;
  const sel = act === 'all' ? new Set(state.sourceList.map(x => x.id))
    : act === 'none' ? new Set() : new Set(state.sourceDefault);
  renderSrcList(sel);
});
$('wp-src-apply').onclick = () => {
  const ids = [...$('wp-src-list').querySelectorAll('input:checked')].map(i => i.value);
  if (!ids.length) { toast('至少选一个站点'); return; }
  state.sources = ids;
  state.srcStrict = $('wp-src-strict').checked;
  try { localStorage.setItem('dv.sources', JSON.stringify(ids)); localStorage.setItem('dv.srcStrict', state.srcStrict ? '1' : '0'); } catch (e) {}
  updateSrcBtn();
  $('wp-src-pop').classList.remove('show');
  if ($('wp-mode').value !== 'style') { $('wp-mode').value = 'style'; try { localStorage.setItem('dv.wpMode', 'style'); } catch (e) {} }
  runFindWeb();
};
document.addEventListener('click', e => {
  const pop = $('wp-src-pop');
  if (pop.classList.contains('show') && !e.target.closest('.wp-src-wrap')) pop.classList.remove('show');
});
loadSources().catch(() => {});
try { const m = localStorage.getItem('dv.wpMode'); if (m === 'style' || m === 'content') $('wp-mode').value = m; } catch (e) {}
function syncModeClass() { $('webpanel').classList.toggle('mode-content', $('wp-mode').value === 'content'); }
syncModeClass();
$('wp-mode').onchange = () => { try { localStorage.setItem('dv.wpMode', $('wp-mode').value); } catch (e) {} syncModeClass(); runFindWeb(); };

/* ---------------- 添加目录 / 识图整理 ---------------- */
$('btn-add').onclick = async () => {
  // 桌面版直接弹系统文件夹选择框，不用手敲路径
  if (desk()) {
    const dirs = await desk().pick_folders();
    if (dirs && dirs.length) startScan(dirs);
    return;
  }
  $('add-overlay').classList.add('show');
};
function hideAdd() { $('add-overlay').classList.remove('show'); }
window.hideAdd = hideAdd;
$('add-go').onclick = () => {
  const paths = $('add-paths').value.split('\n').map(s => s.trim()).filter(Boolean);
  if (!paths.length) { toast('请填写至少一个文件夹路径'); return; }
  hideAdd();
  startScan(paths);
};
async function startScan(paths) {
  const r = await post('/api/scan', { roots: paths });
  if (!r.ok) toast(r.error || '启动失败');
  else if (!state.config || !state.config.vision_ready)
    toast('开始解析。提示：未配置识图模型，分类由 CLIP 估计，准确率有限');
  else toast('开始解析，进度见右上角');
  pollStatus();
}
$('btn-ai').onclick = async () => {
  if (!state.config || !state.config.vision_ready) { toast('请先在「设置」里配置识图模型'); showSettings(); return; }
  const choice = await ask('识图整理', '用识图模型重新分类、写描述和检索词。按张计费，建议先只整理还没分析过的。', [
    { label: '取消', value: null },
    { label: '全部重新整理', value: 'all' },
    { label: '只整理未分析的', value: 'missing', primary: true },
  ]);
  if (!choice) return;
  const r = await post('/api/reclassify', { all: choice === 'all' });
  toast(r.ok ? '已开始识图整理，进度见右上角' : (r.error || '启动失败'));
  pollStatus();
};
$('hide-low').onchange = loadLibrary;

let searchTimer = null;
$('search').addEventListener('input', e => {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => { state.search = e.target.value.trim(); loadLibrary(); }, 300);
});

/* ---------------- 创作工作台 ---------------- */
// 参考图三种来源：素材库（asset）/ 本地上传（b64）/ 之前生成的作品（file）
state.st = { refs: [], mode: 'style', n: 1, jobs: [], timer: null };
const creationUrl = p => '/creation-file?path=' + encodeURIComponent(p || '');
function assetRef(a) { return { kind: 'asset', id: Number(a.id), thumb: a.thumb, name: a.filename || '' }; }
function refSrc(r) { return r.kind === 'asset' ? thumbUrl(r.thumb) : r.kind === 'file' ? creationUrl(r.path) : r.b64; }
function refKey(r) { return r.kind === 'asset' ? 'a' + r.id : r.kind === 'file' ? 'f' + r.path : 'b' + r.b64.length + r.name; }
function addRefs(refs) {
  const have = new Set(state.st.refs.map(refKey));
  for (const r of refs) {
    if (state.st.refs.length >= 10) { toast('参考图最多 10 张'); break; }
    if (!have.has(refKey(r))) { state.st.refs.push(r); have.add(refKey(r)); }
  }
  renderRefs();
}
function renderRefs() {
  $('st-refs').innerHTML = state.st.refs.map((r, i) => `<div class="st-ref" title="${esc(r.name || '')}">
      <img src="${esc(refSrc(r))}" alt=""><span class="no">图${i + 1}</span><span class="x" data-rm="${i}">✕</span></div>`).join('')
    + (state.st.refs.length < 10 ? `<div class="st-add" id="st-add"><b>＋</b>上传图片<br>或拖入</div>` : '');
  $('st-clear-refs').style.visibility = state.st.refs.length ? 'visible' : 'hidden';
}
$('st-refs').addEventListener('click', e => {
  const x = e.target.closest('[data-rm]');
  if (x) { state.st.refs.splice(Number(x.dataset.rm), 1); renderRefs(); updateGoStudio(); return; }
  if (e.target.tagName === 'IMG' && e.target.closest('.st-ref')) { zoomUrl(e.target.src); return; }
  if (e.target.closest('#st-add')) $('st-file').click();
});
$('st-clear-refs').onclick = () => { state.st.refs = []; renderRefs(); };
$('st-file').onchange = () => { studioAddFiles($('st-file').files); $('st-file').value = ''; };
function shrinkImage(file, max) {
  // 上传前在本地缩到长边 2048：原图动辄十几 MB，传给接口也会被缩
  return new Promise((resolve, reject) => {
    const img = new Image(), url = URL.createObjectURL(file);
    img.onload = () => {
      const k = Math.min(1, max / Math.max(img.width, img.height));
      const c = document.createElement('canvas');
      c.width = Math.round(img.width * k); c.height = Math.round(img.height * k);
      c.getContext('2d').drawImage(img, 0, 0, c.width, c.height);
      URL.revokeObjectURL(url);
      resolve(c.toDataURL('image/jpeg', 0.92));
    };
    img.onerror = () => { URL.revokeObjectURL(url); reject(new Error('读不了这张图')); };
    img.src = url;
  });
}
async function studioAddFiles(files) {
  const list = [...files].filter(f => f.type.startsWith('image/'));
  if (!list.length) { toast('请选择图片文件'); return; }
  const refs = [];
  for (const f of list) {
    try { refs.push({ kind: 'b64', b64: await shrinkImage(f, 2048), name: f.name }); }
    catch (e) { toast(f.name + '：' + e.message); }
  }
  addRefs(refs);
}
function segSet(id, v) { $(id).querySelectorAll('span').forEach(x => x.classList.toggle('on', x.dataset.v === String(v))); }
$('st-mode').onclick = e => { const t = e.target.closest('[data-v]'); if (t) { state.st.mode = t.dataset.v; segSet('st-mode', t.dataset.v); } };
$('st-n').onclick = e => { const t = e.target.closest('[data-v]'); if (t) { state.st.n = Number(t.dataset.v); segSet('st-n', t.dataset.v); updateTip(); } };

async function openStudio(refs, asset) {
  $('studio').classList.add('show');
  if (refs && refs.length) addRefs(refs);
  else renderRefs();
  // 从素材详情进来：已经生成过提示词就直接填上，省一次识图
  if (asset && asset.gen_prompt && asset.gen_prompt['中文提示词'] && !$('st-prompt').value.trim())
    $('st-prompt').value = asset.gen_prompt['中文提示词'];
  if (desk()) $('st-folder').style.display = '';
  if (!state.st.tab) setStTab('create');
  refreshPromptCount(); loadFavUrls();
  await loadJobs();
}
function closeStudio() { $('studio').classList.remove('show'); clearTimeout(state.st.timer); }
$('st-back').onclick = closeStudio;
$('btn-studio').onclick = () => openStudio([]);
$('st-folder').onclick = async () => { if (state.st.dir && desk()) { const ok = await desk().open_folder(state.st.dir); if (!ok) toast('作品文件夹还不存在'); } };
function updateTip() {
  const ready = state.st.ready;
  $('st-tip').innerHTML = ready
    ? `模型：${esc(state.st.model || '')} · 按张计费（以火山方舟账单为准），这次会生成 ${state.st.n} 张；1K 约 15 秒，2K 约 20~40 秒。<br>作品保存在本机：${esc(state.st.dir || '')}`
    : '还没配置生图模型：识图用的是火山方舟（豆包）就会自动复用；否则请到「设置 · 生图模型」填写。';
  $('st-go').textContent = ready ? '🎨 开始生成' : '⚙ 去配置生图模型';
}
$('st-autoprompt').onclick = async () => {
  const r = state.st.refs[0];
  if (!r) { toast('先添加一张参考图'); return; }
  const body = r.kind === 'asset' ? { id: r.id } : r.kind === 'file' ? { file: r.path } : { b64: r.b64 };
  $('st-autoprompt').textContent = '分析中…';
  try {
    const p = await post('/api/prompt-from-image', body);
    if (p.error) { toast('生成失败：' + p.error); return; }
    $('st-prompt').value = p['中文提示词'] || p['英文提示词'] || '';
    toast('已根据图1 写好提示词，可以在此基础上修改要画的内容');
  } finally { $('st-autoprompt').textContent = '✦ 根据参考图写提示词'; }
};
$('st-go').onclick = async () => {
  if (!state.st.ready) { closeStudio(); showSettings(); return; }
  const prompt = $('st-prompt').value.trim();
  if (!prompt) { toast('先写提示词，或点「根据参考图写提示词」'); $('st-prompt').focus(); return; }
  if (state.st.mode === 'edit' && !state.st.refs.length) { toast('局部修改需要一张参考图'); return; }
  const refs = stRefsBody();
  $('st-go').disabled = true;
  try {
    const r = await post('/api/create', { prompt, refs, mode: state.st.mode, n: state.st.n,
      ratio: $('st-ratio').value, quality: $('st-quality').value });
    if (!r.ok) { toast(r.error || '提交失败'); return; }
    toast('已提交，生成好会自动出现在右边');
    await loadJobs();
  } finally { $('st-go').disabled = false; }
};

async function loadJobs() {
  const d = await api('/api/creations');
  state.st.jobs = d.items || [];
  state.st.dir = d.create_dir; state.st.ready = d.image_ready; state.st.model = d.model;
  $('st-sub').textContent = '';
  $('st-tab-g').textContent = state.st.jobs.reduce((n, j) => n + (j.files || []).length, 0) || '';
  updateTip();
  renderJobs();
  clearTimeout(state.st.timer);
  if (studioOpen() && state.st.jobs.some(j => j.status === 'running')) state.st.timer = setTimeout(loadJobs, 2500);
}
const MODE_NAME = { style: '借鉴风格', subject: '保留主体', edit: '局部修改', free: '自由发挥' };
function renderJobs() {
  const jobs = state.st.jobs;
  if (!jobs.length) {
    $('st-jobs').innerHTML = `<div class="st-empty">还没有作品<br>在左边添加参考图、写好提示词，点「开始生成」<br>
      也可以在素材库里选图后点「🎨 去创作」，或在素材详情里点「🎨 用它创作」</div>`;
    return;
  }
  $('st-jobs').innerHTML = jobs.map(j => {
    const p = j.params || {};
    const refs = (j.refs || []).map(r => `<img src="${esc(r.kind === 'asset' ? thumbUrl(r.thumb) : creationUrl(r.path))}" title="${esc(r.name || '')}" alt="">`).join('');
    const done = (j.files || []).map(f => `<div class="st-img" data-view="${esc(f.path)}" style="aspect-ratio:${Number(f.w) || 1}/${Number(f.h) || 1}">
        <img src="${creationUrl(f.path)}" loading="lazy" alt="">
        <div class="ia"><span data-asref="${esc(f.path)}">作为参考图</span><span data-tolib="${esc(f.path)}">加入素材库</span>
          ${desk() ? `<span data-revealf="${esc(f.path)}">📂 显示文件</span>` : ''}</div></div>`).join('');
    const pend = j.status === 'running' ? Array.from({ length: Math.max(0, (p.n || 1) - (j.files || []).length) },
      () => `<div class="st-pending" style="aspect-ratio:${(p.ratio || '1:1').replace(':', '/')}"><i></i>生成中…</div>`).join('') : '';
    return `<div class="st-job" data-job="${Number(j.id)}">
      <div class="jh"><div class="jrefs">${refs}</div>
        <div style="flex:1;min-width:0"><div class="jp" title="${esc(j.prompt)}">${esc(j.prompt)}</div>
          <div class="jmeta">${fmtTime(j.created, true)} · ${esc(MODE_NAME[p.mode] || '')}${(j.refs || []).length ? '' : '（无参考图）'} · ${esc(p.ratio || '')} · ${esc(p.size || '')} · ${esc(p.model || '')}</div></div>
        <div class="jacts"><button class="btn" data-reuse="${Number(j.id)}" title="把这次的参考图、提示词和参数填回左边">复用</button>
          <button class="btn" data-copyp="${Number(j.id)}">复制提示词</button>
          <button class="btn" data-psavej="${Number(j.id)}" title="存进提示词库，下次一键复用">☆ 存提示词</button>
          <button class="btn danger" data-del="${Number(j.id)}">删除</button></div></div>
      <div class="st-imgs">${done}${pend}</div>
      ${j.error ? `<div class="st-err">${j.status === 'partial' ? '部分失败：' : '生成失败：'}${esc(j.error)}</div>` : ''}
    </div>`;
  }).join('');
}
$('st-jobs').addEventListener('click', async e => {
  const t = e.target;
  const job = id => state.st.jobs.find(j => j.id === Number(id));
  let el;
  if ((el = t.closest('[data-asref]'))) { addRefs([{ kind: 'file', path: el.dataset.asref, name: baseName(el.dataset.asref) }]); toast('已加入参考图'); return; }
  if ((el = t.closest('[data-tolib]'))) {
    const r = await post('/api/creations/to-library', { path: el.dataset.tolib });
    toast(r.ok ? '已加入素材库（在侧栏「文件夹 · AI 创作」里）' : (r.error || '失败'));
    setTimeout(loadLibrary, 2500); return;
  }
  if ((el = t.closest('[data-revealf]'))) { const ok = await desk().reveal_file(el.dataset.revealf); if (!ok) toast('文件不存在'); return; }
  if ((el = t.closest('[data-reuse]'))) { const j = job(el.dataset.reuse); if (j) reuseCreation(j); return; }
  if ((el = t.closest('[data-copyp]'))) { const j = job(el.dataset.copyp); if (j) copyText(j.prompt, '已复制提示词'); return; }
  if ((el = t.closest('[data-del]'))) { const j = job(el.dataset.del); if (j) await deleteCreation(j, loadJobs); return; }
  if ((el = t.closest('[data-psavej]'))) { const j = job(el.dataset.psavej); if (j) savePrompt(j.prompt, 'history'); return; }
  if ((el = t.closest('[data-view]'))) showLightbox(el.dataset.view);
  else if (t.tagName === 'IMG' && t.closest('.jrefs')) zoomUrl(t.src);
});
$('lightbox').onclick = () => $('lightbox').classList.remove('show');
function showLightbox(path) { zoomUrl(creationUrl(path)); }
function stRefsBody() {
  return state.st.refs.map(r => r.kind === 'asset' ? { id: r.id } : r.kind === 'file' ? { file: r.path } : { b64: r.b64, name: r.name });
}
// 把一次创作的参考图、提示词、参数填回「创作」页
function reuseCreation(j) {
  $('st-prompt').value = j.prompt || '';
  const p = j.params || {};
  state.st.mode = p.mode || 'style'; segSet('st-mode', state.st.mode);
  state.st.n = p.n || 1; segSet('st-n', state.st.n);
  $('st-ratio').value = [...$('st-ratio').options].some(o => o.value === p.ratio) ? p.ratio : 'auto';
  if (p.quality) $('st-quality').value = p.quality;
  state.st.refs = (j.refs || []).map(r => r.kind === 'asset' ? { kind: 'asset', id: r.id, thumb: r.thumb, name: r.name } : { kind: 'file', path: r.path, name: r.name });
  renderRefs(); updateTip(); setStTab('create');
  toast('已填回「创作」页，可以修改后再生成');
}

/* ---- 工作台分页 ---- */
function setStTab(tab) {
  state.st.tab = tab;
  $('studio').dataset.tab = tab;
  $('st-tabs').querySelectorAll('span').forEach(x => x.classList.toggle('on', x.dataset.tab === tab));
  if (tab === 'gallery') loadGallery();
  if (tab === 'plib') loadPrompts();
  if (tab === 'favs') loadFavs();
}
$('st-tabs').onclick = e => { const t = e.target.closest('[data-tab]'); if (t) setStTab(t.dataset.tab); };

/* ---- 历史图库：每次生图的图片、参数、提示词都留在这里 ---- */
state.g = { items: [], before: null, more: false };
const RATIO_NAME = r => r === 'auto' ? '同参考图' : (r || '');
async function loadGallery(more) {
  const qs = new URLSearchParams({ q: $('g-q').value.trim(), mode: $('g-mode').value, ratio: $('g-ratio').value,
    range: $('g-range').value, status: $('g-status').value });
  if (more && state.g.before) qs.set('before', state.g.before);
  const d = await api('/api/history?' + qs);
  const items = d.items || [];
  state.g.items = more ? state.g.items.concat(items) : items;
  state.g.more = items.length >= 120;
  state.g.before = items.length ? items[items.length - 1].id : null;
  $('st-tab-g').textContent = d.images ? d.images : '';
  renderGallery(d);
}
function renderGallery(d) {
  const fail = $('g-status').value === 'failed';
  const its = state.g.items.filter(j => fail ? j.status === 'failed' : (j.files || []).length);
  const nImg = its.reduce((n, j) => n + (j.files || []).length, 0);
  const filtered = $('g-q').value.trim() || $('g-mode').value || $('g-ratio').value || $('g-range').value;
  $('g-count').textContent = fail ? `${its.length} 条失败记录` :
    `${filtered ? '筛出' : '共'} ${nImg} 张图 · ${its.length} 次创作${d && d.total ? `（全部 ${d.total} 次）` : ''}`;
  if (!its.length) {
    $('g-grid').innerHTML = `<div class="st-empty" style="column-span:all">${filtered || fail ? '没有符合条件的记录' : '还没有生成过图<br>在「创作」页生成的每一张图都会自动收进这里，连同提示词和参数'}</div>`;
    return;
  }
  const tiles = [];
  for (const j of its) {
    const p = j.params || {};
    const meta = `${fmtTime(j.created, true)} · ${esc(MODE_NAME[p.mode] || '')} · ${esc(p.size || '')}`;
    if (fail) {
      tiles.push(`<div class="g-tile fail"><div class="gp">${esc(j.prompt)}</div><div class="gm">${meta}</div>
        <div class="ge">${esc(j.error || '生成失败')}</div>
        <div class="pa" style="display:flex;gap:6px;margin-top:8px"><button class="btn" data-greuse="${Number(j.id)}">复用</button>
        <button class="btn danger" data-gdel="${Number(j.id)}">删除</button></div></div>`);
      continue;
    }
    (j.files || []).forEach((f, i) => tiles.push(`<div class="g-tile" data-gopen="${Number(j.id)}" data-gi="${i}">
      <img src="${creationUrl(f.path)}" loading="lazy" alt="" style="aspect-ratio:${Number(f.w) || 1}/${Number(f.h) || 1}">
      <div class="gc"><div class="gp">${esc(j.prompt)}</div><div class="gm">${meta}${(j.files || []).length > 1 ? ` · ${i + 1}/${j.files.length}` : ''}</div></div></div>`));
  }
  $('g-grid').innerHTML = tiles.join('') + (state.g.more ? `<div class="g-more" style="column-span:all"><button class="btn" id="g-more">加载更早的</button></div>` : '');
}
let gTimer = null;
$('g-q').oninput = () => { clearTimeout(gTimer); gTimer = setTimeout(() => loadGallery(), 300); };
['g-mode', 'g-ratio', 'g-range', 'g-status'].forEach(id => { $(id).onchange = () => loadGallery(); });
$('g-grid').addEventListener('click', async e => {
  const t = e.target; let el;
  const job = id => state.g.items.find(j => j.id === Number(id));
  if (t.id === 'g-more') return loadGallery(true);
  if ((el = t.closest('[data-greuse]'))) { const j = job(el.dataset.greuse); if (j) reuseCreation(j); return; }
  if ((el = t.closest('[data-gdel]'))) { const j = job(el.dataset.gdel); if (j) await deleteCreation(j, () => loadGallery()); return; }
  if ((el = t.closest('[data-gopen]'))) openDetail(job(el.dataset.gopen), Number(el.dataset.gi));
});
async function deleteCreation(j, after) {
  const n = (j.files || []).length;
  const v = await ask('删除这次创作', n ? `这次生成了 ${n} 张图。只删记录的话，图片文件仍留在作品文件夹里。` : '删除这条记录？', n ? [
    { label: '取消', value: null }, { label: '只删记录', value: 'rec' }, { label: `连同 ${n} 张图片一起删除`, value: 'all', primary: true }]
    : [{ label: '取消', value: null }, { label: '删除', value: 'rec', primary: true }]);
  if (!v) return false;
  await post('/api/creations/delete', { id: j.id, files: v === 'all' });
  if (after) after();
  return true;
}

/* 作品详情：大图 + 提示词 + 参数 + 参考图 + 操作 */
function openDetail(j, i) {
  if (!j) return;
  state.g.cur = j; state.g.ci = i || 0;
  renderDetail();
  $('gd-overlay').classList.add('show');
}
function closeDetail() { $('gd-overlay').classList.remove('show'); }
function renderDetail() {
  const j = state.g.cur, i = state.g.ci, f = (j.files || [])[i] || {};
  const p = j.params || {};
  $('gd-img').src = creationUrl(f.path);
  $('gd-thumbs').innerHTML = (j.files || []).length > 1 ? j.files.map((x, k) =>
    `<img src="${creationUrl(x.path)}" data-gk="${k}" class="${k === i ? 'on' : ''}" alt="">`).join('') : '';
  const secs = j.done && j.created ? Math.round(j.done - j.created) : null;
  const refs = (j.refs || []).map((r, k) => `<img src="${esc(r.kind === 'asset' ? thumbUrl(r.thumb) : creationUrl(r.path))}" title="图${k + 1} ${esc(r.name || '')}" alt="">`).join('');
  $('gd-info').innerHTML = `
    <button class="btn gd-close" id="gd-close">✕ 关闭</button>
    <div><h4><span>提示词</span><a id="gd-copy">复制</a></h4><div class="gd-prompt">${esc(j.prompt)}</div></div>
    <div><h4><span>参数</span></h4><div class="gd-params">
      <span>参考方式</span><span>${esc(MODE_NAME[p.mode] || '')}</span>
      <span>比例</span><span>${esc(RATIO_NAME(p.ratio))}</span>
      <span>清晰度</span><span>${esc(p.quality || '')}（${esc(f.w && f.h ? f.w + '×' + f.h : p.size || '')}）</span>
      <span>一次生成</span><span>${Number(p.n) || 1} 张${(j.files || []).length < (p.n || 1) ? `，成功 ${(j.files || []).length} 张` : ''}</span>
      <span>模型</span><span>${esc(p.model || '')}</span>
      <span>时间</span><span>${fmtTime(j.created, true)}${secs ? `，用时 ${secs} 秒` : ''}</span>
      <span>文件</span><span style="word-break:break-all">${esc(baseName(f.path || ''))}</span>
    </div></div>
    <div><h4><span>参考图（${(j.refs || []).length} 张）</span></h4>${refs ? `<div class="gd-refs">${refs}</div>` : '<span style="color:var(--muted);font-size:12px">没有用参考图</span>'}</div>
    <div class="gd-acts">
      <button class="btn primary" id="gd-reuse" title="参考图、提示词、参数全部填回「创作」页">↺ 复用这次的设置</button>
      <button class="btn" id="gd-asref">作为参考图</button>
      <button class="btn" id="gd-psave">${j.saved ? '★ 已在提示词库' : '☆ 存入提示词库'}</button>
      <button class="btn" id="gd-tolib">加入素材库</button>
      ${desk() ? '<button class="btn" id="gd-reveal">📂 显示文件</button>' : ''}
      <button class="btn danger" id="gd-del">删除这次创作</button>
    </div>`;
}
$('gd-overlay').addEventListener('click', async e => {
  const t = e.target, j = state.g.cur, f = (j.files || [])[state.g.ci] || {};
  if (t === $('gd-overlay') || t.id === 'gd-close') return closeDetail();
  if (t.dataset.gk != null) { state.g.ci = Number(t.dataset.gk); return renderDetail(); }
  if (t.id === 'gd-img') return showLightbox(f.path);
  if (t.closest('.gd-refs') && t.tagName === 'IMG') return zoomUrl(t.src);
  if (t.id === 'gd-copy') return copyText(j.prompt, '已复制提示词');
  if (t.id === 'gd-reuse') { closeDetail(); return reuseCreation(j); }
  if (t.id === 'gd-asref') { addRefs([{ kind: 'file', path: f.path, name: baseName(f.path) }]); closeDetail(); setStTab('create'); return toast('已加入参考图'); }
  if (t.id === 'gd-psave') {
    const r = await savePrompt(j.prompt, 'history');
    if (r) { j.saved = true; renderDetail(); }
    return;
  }
  if (t.id === 'gd-tolib') {
    const r = await post('/api/creations/to-library', { path: f.path });
    toast(r.ok ? '已加入素材库（在侧栏「文件夹 · AI 创作」里）' : (r.error || '失败'));
    return setTimeout(loadLibrary, 2500);
  }
  if (t.id === 'gd-reveal') { const ok = await desk().reveal_file(f.path); if (!ok) toast('文件不存在'); return; }
  if (t.id === 'gd-del') { if (await deleteCreation(j, () => loadGallery())) closeDetail(); }
});

/* ---- 提示词库 ---- */
state.p = { items: [], tag: '', editing: null };
async function loadPrompts() {
  const qs = new URLSearchParams({ q: $('p-q').value.trim(), tag: state.p.tag, sort: $('p-sort').value });
  const d = await api('/api/prompts?' + qs);
  state.p.items = d.items || [];
  const tags = d.tags || [];
  $('p-tags').innerHTML = tags.length ? [`<span data-ptag="" class="${state.p.tag ? '' : 'on'}">全部</span>`]
    .concat(tags.map(([t, n]) => `<span data-ptag="${esc(t)}" class="${state.p.tag === t ? 'on' : ''}">${esc(t)} ${n}</span>`)).join('') : '';
  renderPrompts();
}
function renderPrompts() {
  const its = state.p.items;
  $('p-count').textContent = its.length ? `${its.length} 条` : '';
  $('st-tab-p').textContent = !$('p-q').value.trim() && !state.p.tag && its.length ? its.length : $('st-tab-p').textContent;
  if (!its.length) {
    $('p-list').innerHTML = `<div class="st-empty" style="grid-column:1/-1">${$('p-q').value.trim() || state.p.tag ? '没有匹配的提示词' :
      '提示词库还是空的<br>在「创作」页点「☆ 存入提示词库」，或在历史图库的作品详情里收藏提示词；也可以点右上「＋ 新建提示词」'}</div>`;
    return;
  }
  $('p-list').innerHTML = its.map(p => `<div class="p-card">
    <div class="ph"><span class="pf ${p.fav ? 'on' : ''}" data-pfav="${Number(p.id)}" title="${p.fav ? '取消置顶' : '置顶'}">${p.fav ? '★' : '☆'}</span>
      <span class="pt" title="${esc(p.title || '')}">${esc(p.title || '未命名')}</span></div>
    <div class="px" title="${esc(p.text)}">${esc(p.text)}</div>
    <div class="pm">${(p.tags || []).map(t => `<i>${esc(t)}</i>`).join('')}<span>用过 ${Number(p.uses) || 0} 次</span>
      ${p.last_used ? `<span>· 上次 ${fmtTime(p.last_used)}</span>` : ''}</div>
    <div class="pa"><button class="btn primary" data-puse="${Number(p.id)}">使用</button>
      <button class="btn" data-pcopy="${Number(p.id)}">复制</button>
      <button class="btn" data-pedit="${Number(p.id)}">编辑</button>
      <button class="btn danger" data-pdel="${Number(p.id)}">删除</button></div></div>`).join('');
}
let pTimer = null;
$('p-q').oninput = () => { clearTimeout(pTimer); pTimer = setTimeout(loadPrompts, 250); };
$('p-sort').onchange = loadPrompts;
$('p-tags').onclick = e => { const t = e.target.closest('[data-ptag]'); if (t) { state.p.tag = t.dataset.ptag; loadPrompts(); } };
$('p-new').onclick = () => openPromptEdit(null);
$('p-list').addEventListener('click', async e => {
  const t = e.target; let el;
  const item = id => state.p.items.find(p => p.id === Number(id));
  if ((el = t.closest('[data-puse]'))) {
    const p = item(el.dataset.puse); if (!p) return;
    $('st-prompt').value = p.text; post('/api/prompts/use', { id: p.id });
    setStTab('create'); $('st-prompt').focus(); toast('已填入提示词，可以接着改'); return;
  }
  if ((el = t.closest('[data-pcopy]'))) { const p = item(el.dataset.pcopy); if (p) copyText(p.text, '已复制'); return; }
  if ((el = t.closest('[data-pedit]'))) { openPromptEdit(item(el.dataset.pedit)); return; }
  if ((el = t.closest('[data-pfav]'))) { const p = item(el.dataset.pfav); await post('/api/prompts/fav', { id: p.id, fav: !p.fav }); loadPrompts(); return; }
  if ((el = t.closest('[data-pdel]'))) {
    const p = item(el.dataset.pdel);
    const v = await ask('删除提示词', `从提示词库删除「${p.title || '未命名'}」？`, [{ label: '取消', value: null }, { label: '删除', value: 1, primary: true }]);
    if (v) { await post('/api/prompts/delete', { id: p.id }); loadPrompts(); }
  }
});
function openPromptEdit(p, text) {
  state.p.editing = p;
  $('pe-title').textContent = p ? '编辑提示词' : '存入提示词库';
  $('pe-name').value = p ? (p.title || '') : '';
  $('pe-text').value = p ? p.text : (text || '');
  $('pe-tags').value = p ? (p.tags || []).join('，') : '';
  $('pe-overlay').classList.add('show');
  setTimeout(() => (p || text ? $('pe-name') : $('pe-text')).focus(), 50);
}
function closePromptEdit() { $('pe-overlay').classList.remove('show'); }
$('pe-cancel').onclick = closePromptEdit;
$('pe-overlay').onclick = e => { if (e.target === $('pe-overlay')) closePromptEdit(); };
$('pe-save').onclick = async () => {
  const text = $('pe-text').value.trim();
  if (!text) { toast('提示词不能为空'); return; }
  const p = state.p.editing;
  const r = await post('/api/prompts/save', { id: p ? p.id : null, text, title: $('pe-name').value.trim(),
    tags: $('pe-tags').value.split(/[,，、\s]+/).filter(Boolean), source: p ? p.source : 'manual' });
  if (!r.ok) { toast(r.error || '保存失败'); return; }
  closePromptEdit();
  toast(r.existed ? '这条提示词已经在库里了' : '已保存到提示词库');
  if (state.st.tab === 'plib') loadPrompts(); else refreshPromptCount();
};
// 快速收藏（历史详情用）：不弹窗，直接存，标题自动取
async function savePrompt(text, source) {
  if (!(text || '').trim()) { toast('提示词是空的'); return null; }
  const r = await post('/api/prompts/save', { text, source });
  if (!r.ok) { toast(r.error || '保存失败'); return null; }
  toast(r.existed ? '这条提示词已经在库里了' : '已存入提示词库（可在「📚 提示词库」里改标题、加标签）');
  refreshPromptCount();
  return r.item;
}
async function refreshPromptCount() {
  const d = await api('/api/prompts');
  $('st-tab-p').textContent = (d.items || []).length || '';
}
$('st-psave').onclick = () => {
  const t = $('st-prompt').value.trim();
  if (!t) { toast('先写提示词'); return; }
  openPromptEdit(null, t);
};
$('st-pick').onclick = () => setStTab('plib');

/* ---- 一键优化提示词 ---- */
$('st-optimize').onclick = async () => {
  const before = $('st-prompt').value.trim();
  if (!before) { toast('先写一句想画什么，再来优化'); $('st-prompt').focus(); return; }
  const btn = $('st-optimize');
  btn.disabled = true; btn.textContent = '✨ 优化中…';
  try {
    const r = await post('/api/prompt/optimize', { prompt: before, mode: state.st.mode, refs: stRefsBody().slice(0, 3) });
    if (r.error) { toast('优化失败：' + r.error); return; }
    state.st.optUndo = before;
    $('st-prompt').value = r['提示词'];
    const ch = (r['改动'] || []).map(x => `<li>${esc(x)}</li>`).join('');
    $('st-optbar').innerHTML = `<b>已优化</b>（${((r.ms || 0) / 1000).toFixed(1)} 秒）<a id="st-opt-undo">撤销，换回原来的</a><a id="st-opt-again">再优化一次</a>${ch ? `<ul>${ch}</ul>` : ''}`;
    $('st-optbar').classList.add('show');
  } finally { btn.disabled = false; btn.textContent = '✨ 一键优化'; }
};
$('st-optbar').onclick = e => {
  if (e.target.id === 'st-opt-undo') { $('st-prompt').value = state.st.optUndo || ''; $('st-optbar').classList.remove('show'); toast('已换回原来的提示词'); }
  if (e.target.id === 'st-opt-again') { $('st-prompt').value = state.st.optUndo || $('st-prompt').value; $('st-optimize').click(); }
};
$('st-prompt').addEventListener('input', () => $('st-optbar').classList.remove('show'));

/* ---------------- 设置 ---------------- */
async function loadConfig() {
  state.config = await api('/api/config');
  return state.config;
}
async function showSettings() {
  const c = await loadConfig();
  const sel = $('set-preset');
  sel.innerHTML = '<option value="">— 选择后自动填地址和模型 —</option>' +
    (c.presets || []).map((p, i) => `<option value="${i}">${esc(p.name)}</option>`).join('');
  $('set-v-base').value = c.vision.base_url || '';
  $('set-v-model').value = c.vision.model || '';
  $('set-v-key').value = '';
  $('set-v-key').placeholder = c.vision.has_key ? '已保存 ' + c.vision.api_key_masked + '（留空不修改）' : '粘贴 API 密钥';
  $('set-t-base').value = c.text.base_url || '';
  $('set-t-model').value = c.text.model || '';
  $('set-t-key').value = '';
  $('set-t-key').placeholder = c.text.has_key ? '已保存 ' + c.text.api_key_masked + '（留空不修改）' : '留空则复用识图模型';
  setState(c);
  $('set-i-base').value = (c.image || {}).base_url || '';
  $('set-i-model').value = (c.image || {}).model || '';
  $('set-i-key').value = '';
  $('set-i-key').placeholder = (c.image || {}).has_key ? '已保存 ' + c.image.api_key_masked + '（留空不修改）' : '留空则复用识图模型的密钥';
  const lib = c.library || {};
  $('set-auto-ai').checked = lib.auto_ai !== false;
  $('set-watch').checked = lib.watch !== false;
  $('set-roots').innerHTML = (lib.roots || []).length
    ? '监视中的素材目录：<br>' + lib.roots.map(esc).join('<br>') : '还没有添加素材目录';
  $('set-result').textContent = ''; $('set-result').className = 'result';
  $('set-overlay').classList.add('show');
}
function setState(c) {
  $('set-vstate').textContent = c.vision_ready ? '已就绪' : '未配置（当前用 CLIP：' + (c.clip_backend || 'none') + '）';
  $('set-vstate').className = 'engine ' + (c.vision_ready ? 'vlm' : 'clip');
  $('set-tstate').textContent = c.text_ready ? '已就绪' : '未配置（用本地规则）';
  $('set-tstate').className = 'engine ' + (c.text_ready ? 'vlm' : 'clip');
  const ie = c.image_effective || {};
  $('set-istate').textContent = c.image_ready ? ('已就绪 · ' + ie.model + (ie.shared ? '（复用识图密钥）' : '')) : '未配置';
  $('set-istate').className = 'engine ' + (c.image_ready ? 'vlm' : 'clip');
}
function hideSettings() { $('set-overlay').classList.remove('show'); }
window.hideSettings = hideSettings;
$('btn-settings').onclick = showSettings;
$('set-preset').onchange = () => {
  const p = (state.config.presets || [])[Number($('set-preset').value)];
  if (!p) return;
  $('set-v-base').value = p.model ? p.base_url : '';
  $('set-v-model').value = p.model || '';
  if (!p.model && !p.hint) { $('set-t-base').value = p.base_url; $('set-t-model').value = p.text_model; }
  if (p.hint) { $('set-v-base').value = p.base_url; $('set-v-model').placeholder = '如 doubao-seed-… 或 ep-xxxx'; }
  $('set-result').className = 'result'; $('set-result').textContent = p.hint || '';
};
async function saveSettings() {
  const body = {
    vision: { base_url: $('set-v-base').value, model: $('set-v-model').value, api_key: $('set-v-key').value },
    text: { base_url: $('set-t-base').value, model: $('set-t-model').value, api_key: $('set-t-key').value },
    library: { auto_ai: $('set-auto-ai').checked, watch: $('set-watch').checked },
    image: { base_url: $('set-i-base').value, model: $('set-i-model').value, api_key: $('set-i-key').value },
  };
  const c = await post('/api/config', body);
  state.config = c; setState(c);
  $('set-v-key').value = ''; $('set-t-key').value = ''; $('set-i-key').value = '';
  return c;
}
$('set-save').onclick = async () => {
  await saveSettings();
  $('set-result').className = 'result ok'; $('set-result').textContent = '已保存';
};
$('set-clear').onclick = async () => {
  const ok = await ask('清除密钥', '清除已保存的识图模型和文本模型 API 密钥？', [
    { label: '取消', value: false }, { label: '清除', value: true, primary: true }]);
  if (!ok) return;
  const c = await post('/api/config', { vision: { api_key: null }, text: { api_key: null } });
  state.config = c; setState(c);
  $('set-result').className = 'result'; $('set-result').textContent = '密钥已清除';
};
$('set-test').onclick = async () => {
  const c = await saveSettings();
  if (!c.vision_ready) { $('set-result').className = 'result bad'; $('set-result').textContent = '识图模型信息不完整：需要接口地址、模型名和密钥'; return; }
  $('set-result').className = 'result'; $('set-result').textContent = '测试中…（会发送一张纯红色测试图）';
  const r = await post('/api/config/test', {});
  if (r.ok) {
    $('set-result').className = 'result ok';
    $('set-result').textContent = '连接成功，模型返回：' + JSON.stringify(r.sample, null, 0).slice(0, 300);
  } else {
    $('set-result').className = 'result bad';
    $('set-result').textContent = '失败：' + r.error;
  }
};

/* ---------------- 以图搜参考（拖拽 / 选择上传） ---------------- */
const dz = $('dropzone');
const dzFile = $('dz-file');
function showDz(show) {
  dz.classList.toggle('show', show);
  if (!show) dz.classList.remove('dragging');
}
function closeDz() { if (!dz.dataset.busy) showDz(false); }
$('btn-upload').onclick = () => showDz(true);
$('dz-pick').onclick = () => dzFile.click();
$('dz-cancel').onclick = closeDz;
dz.addEventListener('click', e => { if (e.target === dz) closeDz(); });
window.addEventListener('keydown', e => {
  if (e.key !== 'Escape') return;
  // Esc 逐层关闭：上传层 → 设置 → 添加目录 → 详情 → 全网面板
  if ($('dlg').classList.contains('show')) return state.dlgClose && state.dlgClose();
  if ($('cls-overlay').classList.contains('show')) return closeClassify();
  if ($('pr-overlay').classList.contains('show')) return closePr();
  if ($('lightbox').classList.contains('show')) return $('lightbox').classList.remove('show');
  if ($('pe-overlay').classList.contains('show')) return closePromptEdit();
  if ($('gd-overlay').classList.contains('show')) return closeDetail();
  if (dz.classList.contains('show')) return closeDz();
  if ($('set-overlay').classList.contains('show')) return hideSettings();
  if ($('add-overlay').classList.contains('show')) return hideAdd();
  if ($('drawer').classList.contains('show')) return closeDrawer();
  if ($('webpanel').classList.contains('show')) return closeWeb();
  if (studioOpen()) return closeStudio();
  if (state.selected.size || state.selecting) return setSelecting(false);
});
dzFile.onchange = () => { if (dzFile.files[0]) handleUpload(dzFile.files[0]); };
let dragDepth = 0;
const hasFiles = e => e.dataTransfer && Array.from(e.dataTransfer.types).includes('Files');
const studioOpen = () => $('studio').classList.contains('show');
window.addEventListener('dragenter', e => {
  if (!hasFiles(e)) return;
  e.preventDefault(); dragDepth++;
  if (studioOpen()) { $('st-refs').classList.add('drag'); return; }   // 工作台里拖入 = 添加参考图
  showDz(true); dz.classList.add('dragging');
});
window.addEventListener('dragover', e => { if (hasFiles(e)) e.preventDefault(); });
window.addEventListener('dragleave', () => {
  dragDepth = Math.max(0, dragDepth - 1);
  if (dragDepth === 0) { $('st-refs').classList.remove('drag'); dz.classList.remove('dragging'); if (!dz.dataset.busy) showDz(false); }
});
window.addEventListener('drop', e => {
  if (e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files.length) {
    e.preventDefault(); dragDepth = 0;
    if (studioOpen()) { $('st-refs').classList.remove('drag'); studioAddFiles(e.dataTransfer.files); return; }
    handleUpload(e.dataTransfer.files[0]);
  }
});
async function handleUpload(file) {
  if (!file || !file.type.startsWith('image/')) { toast('请拖入一张图片文件'); showDz(false); return; }
  let b64 = null;
  try { b64 = await fileToB64(file); }
  catch (e) { toast('读取图片失败：' + e); }
  finally { dzFile.value = ''; showDz(false); }
  if (!b64) return;
  state.lastSrc = { b64, name: file.name };
  $('wp-brief').value = ''; $('wp-kw').value = '';
  await runFindWeb({ brief: '', keywords: '' });
}
function fileToB64(file) {
  return new Promise((resolve, reject) => {
    const fr = new FileReader();
    fr.onload = () => resolve(fr.result);
    fr.onerror = reject;
    fr.readAsDataURL(file);
  });
}

/* ---------------- 状态轮询 ---------------- */
let lastLibReload = 0;
async function pollStatus() {
  try {
    const s = await api('/api/status');
    const el = $('status'), txt = $('status-text');
    if (s.scanning) {
      el.querySelector('.dot').classList.remove('ok');
      txt.textContent = s.progress || '处理中…';
      txt.title = s.progress || '';
      if (Date.now() - lastLibReload > 6000) { lastLibReload = Date.now(); loadLibrary(); }
    } else {
      el.querySelector('.dot').classList.add('ok');
      txt.textContent = s.last || '就绪';
      txt.title = s.last || '';
      // 扫描刚结束时刷新一次，保证看到最终结果（原版结束后不再刷新，最后一批不显示）
      if (state.wasScanning) loadLibrary();
    }
    state.wasScanning = s.scanning;
  } catch (e) { /* 服务重启中，下次再试 */ }
}

loadConfig().catch(() => {});
loadLibrary();
setInterval(pollStatus, 3000);
pollStatus();
// 直达链接：#studio、#studio=gallery / plib / favs 直接打开创作工作台的对应页
(function deepLink() {
  const m = /^#studio(?:=(create|gallery|plib|favs))?$/.exec(location.hash || '');
  if (m) openStudio([]).then(() => setStTab(m[1] || 'create'));
})();
