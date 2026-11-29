let breedingResults = [];
let routeResults = [];
function openBreeding() {
  if (!$('#breeding-origin')) {
    const label = document.createElement('label');
    label.innerHTML = '種牡馬区分<select id="breeding-origin"><option value="">すべて</option><option value="homebred">自家産</option><option value="external">自家産以外</option></select>';
    $('#breeding-search').closest('label').after(label);
    $('#breeding-origin').onchange = renderBreeding;
  }
  const mares = horses.filter(h => h.sex === '牝' && h.status === '繁殖');
  $('#breeding-mare').innerHTML = mares.map(h => `<option value="${esc(h.id)}">${esc(h.name)}${h.sex === '不明' ? '（性別未設定）' : ''}</option>`).join('');
  if (mares.some(h => h.id === selected)) $('#breeding-mare').value = selected;
  breedingResults = []; $('#breeding-error').textContent = '';
  const oldFilter = $('#breeding-filter');
  if (oldFilter) (oldFilter.closest('label') || oldFilter).outerHTML = '<fieldset id="breeding-filter" class="condition-group"><legend>条件（複数選択可）</legend><label><input type="checkbox" value="nicks"> ニックス</label><label><input type="checkbox" value="omoshiro"> 面白</label><label><input type="checkbox" value="migoto"> 見事</label><label><input type="checkbox" value="kotta"> 凝った</label><label><input type="checkbox" value="dangerous"> 危険</label><label><input type="checkbox" value="safe"> 危険なし</label></fieldset>';
  if (!$('#route-search')) {
    const el = document.createElement('section'); el.id = 'route-search'; el.className = 'route-search';
    el.innerHTML = '<h3>3代までの種牡馬組み合わせ</h3><p class="hint">外部サイトにはアクセスせず、このアプリ内の保存済み血統と参照済みマスターだけで探索します。</p><div class="route-controls"><label>最大世代<select id="route-depth"><option value="2">2代</option><option value="3" selected>3代</option></select></label><label>最終条件<select id="route-condition"><option value="perfect">見事＋面白</option><option value="kotta">見事＋面白＋凝った</option></select></label><button id="run-route" class="secondary">組み合わせを探す</button></div><p id="route-status" class="hint"></p><div id="route-results"></div>';
    $('#breeding-results').before(el);
    $('#run-route').onclick = runRouteSearch;
  }
  const sort = $('#breeding-sort');
  if (sort && !sort.querySelector('[value="omoshiro"]')) {
    sort.insertAdjacentHTML('beforeend', '<option value="omoshiro">面白を先頭</option><option value="migoto">見事を先頭</option><option value="kotta">凝ったを先頭</option><option value="dangerous">危険を先頭</option>');
  }
  $('#breeding-results').innerHTML = '<p class="muted">牝馬を選び「配合を比較」を押してください。</p>';
  $('#breeding-dialog').showModal();
}
$('#breeding-button').onclick = openBreeding;
$('#stallion-add').onclick = () => { openForm(); const f = $('#horse-form').elements; f.sex.value = '牡'; f.status.value = '種牡馬'; $('#form-title').textContent = '種牡馬を登録'; };
$('#horse-form').elements.source_name.onchange = e => {
  const source = gameCatalog.horses.find(h => h.name === e.target.value);
  const factorNote = $('#source-factors');
  if (factorNote) factorNote.textContent = source?.factors?.length ? `確認できる因子：${source.factors.join('・')}` : '因子：カタログで確認できる因子はありません';
  if (!source) return;
  const f = $('#horse-form').elements;
  if (!f.name.value) f.name.value = source.name;
  f.sex.value = source.kind === 'stallion' ? '牡' : '牝';
  f.status.value = source.kind === 'stallion' ? '種牡馬' : '繁殖';
};
$('#run-breeding').onclick = async () => { const b = $('#run-breeding'); b.disabled = true; $('#breeding-error').textContent = ''; try {
  const result = await api('breeding', {dam_id:$('#breeding-mare').value, scope:$('#breeding-scope').value, long_weight:Number($('#long-weight').value)});
  breedingResults = result.results; renderBreeding();
} catch (e) { $('#breeding-error').textContent = e.message; } finally { b.disabled = false; } };
function resultBadge(value, danger = false) { return value === null ? '<span class="result-unknown">判定不可</span>' : value ? `<span class="result-yes ${danger ? 'result-danger' : ''}">${danger ? '危険' : '成立'}</span>` : '<span class="result-no">—</span>'; }
function renderBreeding() {
  const filters = [...$('#breeding-filter').querySelectorAll('input:checked')].map(x => x.value), sort = $('#breeding-sort').value, search = $('#breeding-search').value.toLowerCase();
  const origin = $('#breeding-origin').value;
  const results = breedingResults.filter(r => r.sire_name.toLowerCase().includes(search) && (!origin || origin === (r.homebred ? 'homebred' : 'external')) && filters.every(filter => filter === 'safe' ? r.dangerous === false : filter === 'nicks' ? r.nicks > 0 : r[filter] === true));
  results.sort((a,b) => {
    if (sort === 'name') return a.sire_name.localeCompare(b.sire_name,'ja');
    if (['omoshiro','migoto','kotta','dangerous'].includes(sort)) { const av = a[sort] === true ? 1 : 0, bv = b[sort] === true ? 1 : 0; return bv - av || a.sire_name.localeCompare(b.sire_name,'ja'); }
    const av = sort === 'nicks' ? (a.nicks ?? -1) : a.nitro[sort], bv = sort === 'nicks' ? (b.nicks ?? -1) : b.nitro[sort]; return bv - av || a.sire_name.localeCompare(b.sire_name,'ja');
  });
  const header = (key, label) => `<button class="quiet table-sort" data-table-sort="${key}" title="${label}で並び替え">${label} ↕</button>`;
  $('#breeding-results').innerHTML = `<p class="muted">${results.length} / ${breedingResults.length}頭${breedingResults.length ? ` · ${esc(breedingResults[0].dam_name)}との配合` : ''}</p><div class="breeding-table"><table><thead><tr><th>${header('name','種牡馬')}</th><th>${header('nicks','ニックス')}</th><th>${header('omoshiro','面白')}</th><th>${header('migoto','見事')}</th><th>${header('kotta','凝った')}</th><th>${header('dangerous','危険')}</th><th>${header('speed','ニトロSP')}<br>${header('stamina','ST')} / ${header('power','PW')}</th><th>詳細</th></tr></thead><tbody>${results.map((r,i) => `<tr><td><strong>${esc(r.sire_name)}</strong></td><td>${r.nicks === null ? '<span class="result-unknown">判定不可</span>' : r.nicks ? '★'.repeat(r.nicks) : '—'}</td><td>${resultBadge(r.omoshiro)}</td><td>${resultBadge(r.migoto)}</td><td>${resultBadge(r.kotta)}</td><td>${resultBadge(r.dangerous,true)}</td><td>${r.nitro.speed} / ${r.nitro.stamina} / ${r.nitro.power}<small>${r.nitro.complete ? '参考値' : '収録因子分のみ'}</small></td><td><button class="quiet" data-result="${i}">見る</button></td></tr><tr id="result-${i}" hidden><td colspan="8"><div class="breeding-explanation"><strong>クロス</strong><p>${r.crosses.length ? r.crosses.map(c => `${esc(c.name)} ${c.father.join('×')} × ${c.mother.join('×')} ${esc(c.effects.join('・'))}`).join('<br>') : r.pedigree_complete ? 'なし' : '登録済み血統では未検出（未登録の祖先あり）'}</p><p>合計血量：${r.blood}%${r.pedigree_complete ? '' : '（判明分）'}</p>${r.kotta_pairs.length ? `<p>凝った配合の候補：${r.kotta_pairs.map(p => p.map(esc).join(' × ')).join('、')}${r.dangerous ? '（危険な配合のため不成立）' : ''}</p>` : ''}${r.kotta_exception ? '<p>参照ツールの例外ペアに該当</p>' : ''}${r.missing.length ? `<p class="error">血統データ未登録：${r.missing.map(esc).join('、')}。馬の編集で既存馬データとの対応または父母を登録してください。</p>` : ''}${r.unknown_factors.length ? `<p class="hint">因子情報未確認：${r.unknown_factors.map(esc).join('、')}。ニトロは未確認馬を除いた参考値です。</p>` : ''}<button class="secondary" data-use-sire="${esc(r.sire_id)}">この種牡馬を登録・表示</button></div></td></tr>`).join('')}</tbody></table></div>${!results.length ? '<p class="muted">条件に合う候補はありません。判定不可の馬は成立条件の絞り込みでは表示されません。</p>' : ''}`;
  $('#breeding-results').querySelectorAll('[data-table-sort]').forEach(b => b.onclick = () => { const key = b.dataset.tableSort; $('#breeding-sort').value = key; renderBreeding(); });
  $('#breeding-results').querySelectorAll('[data-result]').forEach(b => b.onclick = () => { const row = $('#result-' + b.dataset.result); row.hidden = !row.hidden; b.textContent = row.hidden ? '見る' : '閉じる'; });
  $('#breeding-results').querySelectorAll('[data-use-sire]').forEach(b => b.onclick = () => {
    const id = b.dataset.useSire; $('#breeding-dialog').close();
    if (!id.startsWith('catalog:')) { selected = id; render(); return; }
    const name = id.slice(8), existing = horses.find(h => h.source_name === name);
    if (existing) { selected = existing.id; openForm(existing); $('#horse-form').elements.status.value = '種牡馬'; return; }
    openForm(); const f = $('#horse-form').elements; f.name.value = name; f.sex.value = '牡'; f.status.value = '種牡馬'; f.source_name.value = name;
  });
}
$('#breeding-search').addEventListener('input', renderBreeding); $('#breeding-sort').addEventListener('change', renderBreeding);
document.addEventListener('change', e => { if (e.target.closest('#breeding-filter')) renderBreeding(); });
for (const id of ['breeding-mare','breeding-scope','long-weight']) $('#' + id).onchange = () => { breedingResults = []; $('#breeding-results').innerHTML = '<p class="muted">条件を変更しました。「配合を比較」で再計算してください。</p>'; };

async function runRouteSearch() {
  const button = $('#run-route'); button.disabled = true; $('#route-status').textContent = 'ローカルで探索中…'; $('#route-results').innerHTML = '';
  try {
    const result = await api('breeding/routes', {dam_id:$('#breeding-mare').value, depth:Number($('#route-depth').value), condition:$('#route-condition').value, scope:$('#breeding-scope').value});
    routeResults = result.routes;
    $('#route-status').textContent = `${routeResults.length}件を表示（表示上限${result.limit}件・評価${result.evaluations}組${result.pruned_dangerous ? '・危険な中間配合を除外' : ''}・外部アクセスなし）`;
    $('#route-results').innerHTML = routeResults.length ? `<div class="route-list">${routeResults.map(r => `<div class="route-card"><strong>${r.names.map(esc).join(' → ')}</strong><span>${r.result.omoshiro ? '面白 ' : ''}${r.result.migoto ? '見事 ' : ''}${r.result.kotta ? '凝った' : ''}</span><small>ニトロ参考 SP ${r.result.nitro.speed} / ST ${r.result.nitro.stamina} / PW ${r.result.nitro.power}</small></div>`).join('')}</div>` : '<p class="muted">条件に合う組み合わせは見つかりませんでした。</p>';
  } catch (e) { $('#route-status').textContent = ''; $('#breeding-error').textContent = e.message; } finally { button.disabled = false; }
}
