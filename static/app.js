'use strict';
const $ = s => document.querySelector(s);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
let horses = [], selected = null, importFile = null, importBusy = false;
let gameCatalog = {horses:[]};
const FACTOR_LABELS = ['短距離','速力','パワー','底力','長距離','ダート','丈夫さ','早熟型','晩成型','堅実さ','気性難'];
const byId = id => horses.find(h => h.id === id);
const STATUS_OPTIONS = ['未設定','現役','繁殖','種牡馬','引退','祖先'];
function openBulkEdit() {
  let dialog = $('#bulk-dialog');
  if (!dialog) {
    dialog = document.createElement('dialog'); dialog.id = 'bulk-dialog'; dialog.className = 'wide-dialog';
    dialog.innerHTML = `<div class="dialog-heading"><div><p class="eyebrow">BULK EDIT</p><h2>馬の状態を一括編集</h2></div><button type="button" class="quiet close">✕</button></div><p class="muted">状態をクリックすると、その場で選択できます。最後にまとめて保存します。</p><div class="bulk-controls"><label>並び順<select id="bulk-sort"><option value="registered">登録順</option><option value="name">あいうえお順</option></select></label><button type="button" class="secondary" id="bulk-current-filter" aria-pressed="false">現役の繁殖牝馬だけ</button></div><div id="bulk-list"></div><p id="bulk-error" class="error"></p><div class="dialog-actions"><button type="button" class="secondary close">キャンセル</button><button type="button" id="bulk-save" class="primary">変更を保存</button></div>`;
    document.body.append(dialog);
    dialog.querySelectorAll('.close').forEach(b => b.onclick = () => dialog.close());
  }
  const baseRows = horses.filter(h => h.featured && h.sex === '牝');
  const draftStatuses = new Map();
  let currentOnly = false;
  let rows = baseRows;
  const renderBulkRows = () => {
    const filtered = currentOnly ? baseRows.filter(h => h.status === '繁殖') : baseRows;
    rows = $('#bulk-sort').value === 'name' ? [...filtered].sort((a,b) => a.name.localeCompare(b.name,'ja')) : filtered;
    $('#bulk-list').innerHTML = `<div class="bulk-table"><div class="bulk-head"><span>牝馬</span><span>状態</span></div>${rows.map(h => `<div class="bulk-row"><strong>${esc(h.name)}</strong><div class="status-choices" data-id="${esc(h.id)}">${STATUS_OPTIONS.map(s => `<label><input type="radio" name="bulk-${esc(h.id)}" value="${esc(s)}" ${ (draftStatuses.get(h.id) ?? h.status) === s ? 'checked' : ''}><span>${esc(s)}</span></label>`).join('')}</div></div>`).join('')}</div>`;
    $('#bulk-list').scrollTop = 0;
  };
  renderBulkRows();
  $('#bulk-list').onchange = e => { if (e.target.matches('.status-choices input')) draftStatuses.set(e.target.closest('.status-choices').dataset.id, e.target.value); };
  $('#bulk-sort').onchange = renderBulkRows;
  $('#bulk-current-filter').onclick = () => { currentOnly = !currentOnly; $('#bulk-current-filter').ariaPressed = String(currentOnly); renderBulkRows(); };
  $('#bulk-save').onclick = async () => {
    const updates = baseRows.filter(h => draftStatuses.has(h.id) && draftStatuses.get(h.id) !== h.status).map(h => ({id:h.id, status:draftStatuses.get(h.id), version:h.version}));
    if (!updates.length) { dialog.close(); return; }
    $('#bulk-save').disabled = true; $('#bulk-error').textContent = '';
    try { const r = await api('horses/bulk-status', {updates}); await load(); dialog.close(); toast(`${r.count}頭の状態を更新しました。`); }
    catch (err) { $('#bulk-error').textContent = err.message; } finally { $('#bulk-save').disabled = false; }
  };
  dialog.showModal();
}
async function api(path, body, raw = false) {
  const options = body === undefined ? {} : {method:'POST', headers:{'X-Blood-Request':'1', 'Content-Type':raw ? 'application/octet-stream' : 'application/json'}, body:raw ? body : JSON.stringify(body)};
  const response = await fetch('/api/' + path, options);
  const result = await response.json();
  if (!response.ok) {
    if (response.status === 401 && path !== 'login') { $('#app').hidden = true; $('#login').hidden = false; document.querySelectorAll('dialog[open]').forEach(d => d.close()); }
    throw new Error(result.error || '通信に失敗しました。');
  }
  return result;
}
function toast(message) { $('#toast').textContent = message; $('#toast').hidden = false; clearTimeout(toast.timer); toast.timer = setTimeout(() => $('#toast').hidden = true, 4500); }
async function load() {
  horses = await api('horses');
  gameCatalog = await api('catalog');
  $('#catalog-state').textContent = gameCatalog.available ? `ローカルデータ日時：${new Date(gameCatalog.fetched_at).toLocaleString('ja-JP')} / 種牡馬${gameCatalog.horses.filter(h => h.kind === 'stallion').length}頭` : 'ローカルデータなし（外部取得機能なし）';
  $('#mcp-check').disabled = !gameCatalog.mcp_enabled;
  $('#mcp-state').textContent = gameCatalog.mcp_enabled ? '有効：手動で1組のみ照会。結果は24時間キャッシュします。' : '無効：利用する場合は BLOOD_MCP_ENABLED=1 を設定してサーバーを起動してください。';
  $('#login').hidden = true; $('#app').hidden = false;
  if (!byId(selected)) selected = horses.find(h => h.featured)?.id ?? horses[0]?.id ?? null;
  render();
}
function render() {
  $('#count-featured').textContent = horses.filter(h => h.featured).length;
  $('#count-all').textContent = horses.length;
  $('#count-breeding').textContent = horses.filter(h => h.status === '繁殖').length;
  renderList(); renderDetail();
}
function renderList() {
  const query = $('#search').value.trim().toLocaleLowerCase();
  const visible = horses.filter(h => ($('#scope').value === 'all' || ($('#scope').value === 'stallions' ? h.status === '種牡馬' : h.featured)) && (!$('#status').value || h.status === $('#status').value) && h.name.toLocaleLowerCase().includes(query));
  $('#list-count').textContent = `${visible.length}頭を表示`;
  $('#horse-list').innerHTML = visible.map(h => `<button class="horse-row ${h.id === selected ? 'active' : ''}" data-horse="${esc(h.id)}"><span class="horse-initial ${h.sex === '牝' ? 'mare' : ''}">${esc(h.name.slice(0,1))}</span><span><strong>${esc(h.name)}</strong><small>${esc(h.sex)} · ${esc(h.status)}${h.birth_year !== null ? ' · ' + esc(h.birth_year) + '年生' : ''}</small></span><span class="arrow">›</span></button>`).join('') || '<div class="empty-small">該当する馬がいません。</div>';
}
function horseLink(id, fallback = '不明') { const h = byId(id); return h ? `<button class="text-link" data-horse="${esc(id)}">${esc(h.name)}</button>` : `<span class="muted">${fallback}</span>`; }
function branch(id, depth, label) {
  const h = byId(id);
  if (!h) return `<div class="unknown-node"><span>${label}</span> 未登録</div>`;
  const node = `<button class="pedigree-node ${label === '母' ? 'dam' : ''}" data-horse="${esc(id)}"><small>${label}</small><strong>${esc(h.name)}</strong><span>${esc(h.sex)}</span></button>`;
  if (depth <= 1 || (!h.sire_id && !h.dam_id)) return `<div class="branch leaf">${node}</div>`;
  return `<details class="branch" open><summary>${node}<span class="fold">血統を開閉</span></summary><div class="parents">${branch(h.sire_id, depth - 1, '父')}${branch(h.dam_id, depth - 1, '母')}</div></details>`;
}
function fullBranch(h, depth, label) {
  if (!h) return `<div class="unknown-node"><span>${label}</span> 未登録</div>`;
  const tag = h.id ? 'button' : 'div';
  const node = `<${tag} class="pedigree-node ${label === '母' ? 'dam' : ''}" ${h.id ? `data-horse="${esc(h.id)}"` : ''}><small>${label}</small><strong>${esc(h.name)}</strong><span>${esc(h.sex)}</span></${tag}>`;
  if (depth <= 1 || (!h.father && !h.mother)) return `<div class="branch leaf">${node}</div>`;
  return `<details class="branch" open><summary>${node}<span class="fold">血統を開閉</span></summary><div class="parents">${fullBranch(h.father, depth - 1, '父')}${fullBranch(h.mother, depth - 1, '母')}</div></details>`;
}
function renderDetail() {
  const h = byId(selected);
  if (!h) { $('#detail').innerHTML = '<div class="empty"><div class="brand-mark">B</div><p class="eyebrow">YOUR FIRST GENERATION</p><h2>牧場の記録を始めましょう。</h2><p class="muted">今のExcelを取り込むか、最初の一頭を登録してください。</p><button class="primary" id="empty-import">Excelを取り込む</button></div>'; $('#empty-import').onclick = () => $('#data-dialog').showModal(); return; }
  const children = horses.filter(c => c.sire_id === h.id || c.dam_id === h.id);
  $('#detail').innerHTML = `<div class="detail-heading"><div><p class="eyebrow">HORSE PROFILE</p><h2>${esc(h.name)}</h2><div class="tags"><span>${esc(h.sex)}</span><span>${esc(h.status)}</span>${h.birth_year !== null ? `<span>${esc(h.birth_year)}年生</span>` : ''}${h.featured ? '<span>管理馬</span>' : ''}</div></div><button id="edit" class="secondary">編集</button></div><div class="parent-strip"><div><span>父</span>${horseLink(h.sire_id)}</div><div><span>母</span>${horseLink(h.dam_id)}</div></div><div class="section-heading"><h3>血統</h3><label class="depth-label">表示<select id="depth"><option value="3">3世代</option><option value="4">4世代</option><option value="5">5世代</option></select></label></div><p class="hint">馬名を選ぶと詳細へ移動します。枝ごとに折りたためます。</p><div class="tree-scroll"><div id="tree" class="tree"></div></div><section class="offspring"><div class="section-heading"><h3>産駒 <span class="count-badge">${children.length}</span></h3><button id="add-child" class="secondary">＋ 産駒を登録</button></div>${children.length ? `<div class="offspring-list">${children.map(c => `<div>${horseLink(c.id)}<small>${esc(c.sex)} · ${esc(c.status)}</small></div>`).join('')}</div>` : '<p class="muted">登録された産駒はまだいません。</p>'}</section><section class="notes"><h3>メモ</h3><p>${h.notes ? esc(h.notes) : '<span class="muted">メモは未記入です。</span>'}</p></section>`;
  const drawTree = () => $('#tree').innerHTML = `<div class="tree-root"><strong>${esc(h.name)}</strong><small>本馬</small></div><div class="parents">${branch(h.sire_id, Number($('#depth').value), '父')}${branch(h.dam_id, Number($('#depth').value), '母')}</div>`;
  drawTree(); $('#depth').onchange = drawTree;
  api('pedigree', {id:h.id}).then(tree => {
    if (selected !== h.id || !$('#tree')) return;
    const drawFullTree = () => $('#tree').innerHTML = `<div class="tree-root"><strong>${esc(h.name)}</strong><small>本馬</small></div><div class="parents">${fullBranch(tree.father, Number($('#depth').value), '父')}${fullBranch(tree.mother, Number($('#depth').value), '母')}</div>`;
    drawFullTree(); $('#depth').onchange = drawFullTree;
  }).catch(err => { if (selected === h.id) toast('祖先データの読み込みに失敗しました：' + err.message); });
  $('#edit').onclick = () => openForm(h);
  $('#add-child').onclick = () => {
    if (h.sex === '不明' || h.sex === '騸') { toast('産駒の親にするには、この馬の性別を牡または牝に設定してください。'); return; }
    openForm(null, h);
  };
}
function openForm(h = null, parent = null) {
  const form = $('#horse-form'); form.reset(); $('#form-error').textContent = '';
  $('#form-title').textContent = h ? '馬の情報を編集' : parent ? `${parent.name}の産駒を登録` : '馬を登録';
  for (const [field, sex] of [['sire_id', '牡'], ['dam_id', '牝']]) {
    const registered = horses.filter(x => x.id !== h?.id && (x.sex === sex || x.sex === '不明')).map(x => ({name:x.name, local:!x.source_name && x.status !== '祖先', option:`<option value="${esc(x.id)}">${esc(x.name)}（登録済み・${esc(x.status)}）</option>`}));
    const kind = sex === '牡' ? 'stallion' : 'broodmare';
    const catalog = gameCatalog.horses.filter(x => x.kind === kind && !horses.some(horse => horse.source_name === x.name)).map(x => ({name:x.name, option:`<option value="catalog:${esc(x.name)}">${esc(x.name)}（カタログ）</option>`}));
    const orderedRegistered = registered.sort((a,b) => Number(b.local) - Number(a.local) || a.name.localeCompare(b.name, 'ja'));
    const orderedCatalog = catalog.sort((a,b) => a.name.localeCompare(b.name, 'ja'));
    form.elements[field].innerHTML = '<option value="">不明 / 未登録</option>' + orderedRegistered.concat(orderedCatalog).map(x => x.option).join('');
  }
  for (const field of ['id','version','name','sex','birth_year','sire_id','dam_id','status','notes']) {
    if (h) form.elements[field].value = h[field] ?? '';
    else if (['id','version'].includes(field)) form.elements[field].value = '';
  }
  if (!h) form.elements.status.value = '繁殖';
  if (!h) form.elements.sex.value = '牝';
  form.elements.source_name.innerHTML = '<option value="">自家生産馬 / 未設定</option>' + gameCatalog.horses.map(x => `<option value="${esc(x.name)}">${esc(x.name)}（${x.kind === 'stallion' ? '種牡馬' : '繁殖牝馬'}）</option>`).join('');
  form.elements.source_name.value = h?.source_name || '';
  let factorNote = $('#source-factors');
  if (!factorNote) { factorNote = document.createElement('p'); factorNote.id = 'source-factors'; factorNote.className = 'hint'; form.elements.source_name.closest('label').after(factorNote); }
  const source = gameCatalog.horses.find(x => x.name === form.elements.source_name.value);
  factorNote.textContent = source?.factors?.length ? `確認できる因子：${source.factors.join('・')}` : '因子：カタログで確認できる因子はありません';
  for (const field of ['factor1','factor2']) form.elements[field].innerHTML = '<option value="">なし</option>' + FACTOR_LABELS.map(x => `<option>${x}</option>`).join('');
  const factors = (h?.factors || '').split(',');
  form.elements.factor1.value = factors[0] || ''; form.elements.factor2.value = factors[1] || '';
  form.elements.factors_known.checked = Boolean(h?.factors_known);
  form.elements.featured.checked = h ? Boolean(h.featured) : true;
  if (parent) form.elements[parent.sex === '牡' ? 'sire_id' : 'dam_id'].value = parent.id;
  $('#edit-dialog').showModal(); form.elements.name.focus();
}
function checkDuplicateName() {
  const f = $('#horse-form').elements, name = f.name.value.trim(), current = f.id.value;
  const duplicate = name && horses.some(h => h.name.trim() === name && h.id !== current);
  $('#form-error').textContent = duplicate ? '同じ馬名が既に登録されています。別の名前を入力してください。' : '';
  f.name.setCustomValidity(duplicate ? '同じ馬名が既に登録されています。' : '');
}
async function ensureCatalogHorse(value) {
  if (!value || !value.startsWith('catalog:')) return value;
  const name = value.slice(8), source = gameCatalog.horses.find(x => x.name === name);
  if (!source) throw new Error('カタログ馬が見つかりません。');
  const existing = horses.find(h => h.source_name === name);
  if (existing) return existing.id;
  const created = await api('horses', {name, sex:source.kind === 'stallion' ? '牡' : '牝', status:source.kind === 'stallion' ? '種牡馬' : '繁殖', source_name:name, featured:false, notes:'配合カタログから自動登録'});
  horses.push(created); return created.id;
}
$('#login-form').onsubmit = async e => { e.preventDefault(); const b = e.submitter; b.disabled = true; $('#login-error').textContent = ''; try { await api('login', {password:e.target.password.value}); e.target.reset(); await load(); } catch (err) { $('#login-error').textContent = err.message; } finally { b.disabled = false; } };
$('#horse-form').onsubmit = async e => { e.preventDefault(); const b = e.submitter; b.disabled = true; const f = e.target.elements;
  checkDuplicateName(); if (!f.name.checkValidity()) { b.disabled = false; return; }
  const payload = Object.fromEntries(['id','name','sex','sire_id','dam_id','status','notes'].map(k => [k,f[k].value]));
  try { payload.sire_id = await ensureCatalogHorse(payload.sire_id); payload.dam_id = await ensureCatalogHorse(payload.dam_id); } catch (err) { $('#form-error').textContent = err.message; b.disabled = false; return; }
  payload.version = Number(f.version.value); payload.birth_year = f.birth_year.value === '' ? null : Number(f.birth_year.value); payload.featured = f.featured.checked;
  payload.source_name = f.source_name.value; payload.factors = [f.factor1.value,f.factor2.value].filter(Boolean).join(','); payload.factors_known = f.factors_known.checked;
  try { const h = await api('horses', payload); selected = h.id; $('#edit-dialog').close(); await load(); toast('保存しました。'); } catch (err) { $('#form-error').textContent = err.message; } finally { b.disabled = false; }
};
$('#horse-form').elements.name.addEventListener('input', checkDuplicateName);
$('#add').onclick = () => openForm(); $('#bulk-edit').onclick = openBulkEdit; $('#data-button').onclick = () => $('#data-dialog').showModal();
document.querySelectorAll('.close').forEach(b => b.onclick = () => b.closest('dialog').close());
document.addEventListener('click', e => { const button = e.target.closest('[data-horse]'); if (button) { e.preventDefault(); selected = button.dataset.horse; renderList(); renderDetail(); if (matchMedia('(max-width: 760px)').matches) $('#detail').scrollIntoView({behavior:'smooth', block:'start'}); } });
for (const id of ['search','scope','status']) $('#' + id).addEventListener(id === 'search' ? 'input' : 'change', renderList);
$('#refresh').onclick = async () => { try { await load(); toast('最新のデータに更新しました。'); } catch (err) { toast(err.message); } };
$('#logout').onclick = async () => { try { await api('logout', {}); location.reload(); } catch (err) { toast(err.message); } };
$('#excel-file').onchange = async e => {
  importFile = null; $('#commit-import').hidden = true; $('#data-error').textContent = ''; $('#import-preview').textContent = '';
  const file = e.target.files[0]; if (!file) return;
  try { const buffer = await file.arrayBuffer(); const p = await api('import/preview', buffer, true); importFile = buffer;
    $('#import-preview').innerHTML = `<div class="preview-summary"><strong>${p.roots}頭の管理馬 / 祖先を含め${p.horses.length}頭</strong><p>${p.cells}セルから父母関係を読み取りました。性別は父・母としての登場位置から推定します。元の表記を保持します。</p></div>${p.conflicts.length ? `<p class="error">${p.conflicts.map(esc).join('<br>')}</p>` : ''}<div class="preview-table"><table><thead><tr><th>馬名</th><th>父</th><th>母</th></tr></thead><tbody>${p.horses.map(h => `<tr><td>${esc(h.name)}</td><td>${esc(h.sire || '不明')}</td><td>${esc(h.dam || '不明')}</td></tr>`).join('')}</tbody></table></div>`;
    $('#commit-import').hidden = p.conflicts.length > 0 || horses.length > 0;
    if (horses.length) $('#data-error').textContent = '登録済みのデータがあるため、プレビューのみ表示しています。';
  } catch (err) { $('#data-error').textContent = err.message; }
};
$('#commit-import').onclick = async () => { if (!importFile || importBusy) return; importBusy = true; $('#commit-import').disabled = true; try { const r = await api('import/commit', importFile, true); await load(); $('#data-dialog').close(); $('#commit-import').hidden = true; toast(`${r.count}頭を取り込みました。`); } catch (err) { $('#data-error').textContent = err.message; } finally { importBusy = false; $('#commit-import').disabled = false; } };
$('#restore').onclick = async () => { const file = $('#restore-file').files[0]; if (!file) { $('#data-error').textContent = 'JSONファイルを選択してください。'; return; } $('#restore').disabled = true; try { const r = await api('restore', JSON.parse(await file.text())); await load(); $('#data-dialog').close(); toast(`${r.count}頭を復元しました。`); } catch (err) { $('#data-error').textContent = err.message; } finally { $('#restore').disabled = false; } };
load().catch(err => { if (err.message !== 'ログインしてください。') $('#login-error').textContent = err.message; });

$('#mcp-form').onsubmit = async e => {
  e.preventDefault();
  const form = e.target, button = $('#mcp-check');
  if (!gameCatalog.mcp_enabled || button.disabled) return;
  button.disabled = true; $('#mcp-result').textContent = '外部照会中…';
  try {
    const result = await api('mcp/check-breeding', {sire_name:form.elements.sire_name.value, dam_name:form.elements.dam_name.value});
    $('#mcp-result').textContent = (result.cached ? '保存済みの結果（外部通信なし）\n' : '湯一路さんの公開MCPからの結果\n') + JSON.stringify(result, null, 2);
  } catch (error) { $('#mcp-result').textContent = error.message; }
  finally { button.disabled = !gameCatalog.mcp_enabled; }
};
