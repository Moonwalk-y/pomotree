/* Knowledge view: SVG note tree (知识树 → 学科 → 笔记主题) + note list.
   One node per note — click a topic (or a row) to open the note. */
(function () {
  const { $, esc } = UI;
  const FF = '"Segoe UI Variable Text","Segoe UI","Microsoft YaHei UI","Microsoft YaHei",sans-serif';
  const KIND = {
    root:    { h: 46, maxW: 140, font: `600 15px ${FF}`, padX: 24 },
    subject: { h: 42, maxW: 220, font: `700 14.5px ${FF}`, padX: 18, extra: 28 },
    topic:   { h: 40, maxW: 340, font: `600 13.5px ${FF}`, padX: 16, extra: 26 },
  };
  const ROW_H = 58, HGAP = 76;
  const collapsed = new Set();
  const mctx = document.createElement('canvas').getContext('2d');
  let view = { k: 1, tx: 24, ty: 24 };
  let userView = false;
  let bounds = { w: 100, h: 100 };
  let nodeMap = new Map();
  let lastFiltered = null;
  let aiBusy = false;
  let autoCollapsed = false;
  let forceExpand = false;

  function tw(text, font) { mctx.font = font; return mctx.measureText(text).width; }
  function truncate(text, maxW, font) {
    if (tw(text, font) <= maxW) return text;
    let lo = 0, hi = text.length;
    while (lo < hi) {
      const mid = (lo + hi + 1) >> 1;
      if (tw(text.slice(0, mid) + '…', font) <= maxW) lo = mid; else hi = mid - 1;
    }
    return text.slice(0, Math.max(1, lo)) + '…';
  }

  // ---------- data filtering ----------
  function buildFiltered() {
    const k = S.knowledge;
    if (!k) return { name: '知识树', kind: 'root', children: [] };
    const q = (S.kSearch || '').trim().toLowerCase();
    const f = S.kFilter;
    const subjects = [];
    (k.tree.children || []).forEach((sub) => {
      if (f !== 'all' && String(sub.sid) !== String(f)) return;
      let topics = (sub.children || []).slice();
      if (q) topics = topics.filter((tp) => (tp.name || '').toLowerCase().includes(q) || (sub.name || '').toLowerCase().includes(q));
      if (!topics.length) return;
      subjects.push({ ...sub, children: topics });
    });
    return { name: '知识树', kind: 'root', id: 'root', children: subjects };
  }

  // ---------- layout ----------
  function layout(root) {
    nodeMap = new Map();
    const all = [];
    let cursor = 0;

    function dims(n, depth) {
      const k = KIND[n.kind];
      const raw = n.kind === 'root' ? '知识树' : (n.name || '');
      n._raw = raw;
      n._font = k.font;
      n._h = k.h;
      n._depth = depth;
      let maxText = k.maxW - k.padX * 2 - (k.extra || 0);
      if (n.kind === 'subject') maxText -= 26;
      n._label = truncate(raw, Math.max(40, maxText), k.font);
      let w = tw(n._label, k.font) + k.padX * 2 + (k.extra || 0);
      if (n.kind === 'subject') w += 26;
      n._w = Math.max(n.kind === 'root' ? 100 : 64, Math.round(w));
    }

    function place(n, depth) {
      dims(n, depth);
      n._kids = [];
      if (n.kind !== 'topic' && (forceExpand || !collapsed.has(n.id)) && n.children && n.children.length) n._kids = n.children;
      if (!n._kids.length) {
        n._y = cursor;
        cursor += (n.kind === 'topic' ? ROW_H - 8 : ROW_H);
      } else {
        n._kids.forEach((c) => place(c, depth + 1));
        n._y = (n._kids[0]._y + n._kids[n._kids.length - 1]._y) / 2;
      }
      all.push(n);
    }

    if (root.children.length) place(root, 0);

    const depthMax = [];
    all.forEach((n) => { depthMax[n._depth] = Math.max(depthMax[n._depth] || 0, n._w); });
    const depthX = [];
    let acc = 0;
    for (let d = 0; d < depthMax.length; d++) { depthX[d] = acc; acc += (depthMax[d] || 0) + HGAP; }
    all.forEach((n) => { n._x = depthX[n._depth]; });

    let maxX = 0, maxY = -1e9, minY = 1e9;
    all.forEach((n) => {
      maxX = Math.max(maxX, n._x + n._w);
      maxY = Math.max(maxY, n._y + n._h / 2);
      minY = Math.min(minY, n._y - n._h / 2);
    });
    bounds = { w: maxX, h: Math.max(1, maxY - minY), minY };
    return { all, minY };
  }

  // ---------- drawing ----------
  function nodeSvg(n) {
    const x = n._x, y = n._y, w = n._w, h = n._h, top = y - h / 2;
    let inner = '';
    const dataId = n.id || n.pid;
    if (n.kind === 'root') {
      inner += `<rect class="nd-bg" x="${x}" y="${top}" width="${w}" height="${h}" rx="${h / 2}" fill="url(#ndRoot)" filter="url(#ndShadow)"/>`;
      inner += `<text x="${x + w / 2}" y="${y + 0.5}" text-anchor="middle" dominant-baseline="central" font-size="15" font-weight="650" fill="#fff" font-family='${FF}'>${esc(n._label)}</text>`;
    } else if (n.kind === 'subject') {
      const c = n.color || '#8b93a7';
      inner += `<rect class="nd-bg" x="${x}" y="${top}" width="${w}" height="${h}" rx="13" fill="var(--panel-2)" stroke="${esc(c)}" stroke-opacity=".5" stroke-width="1.3" filter="url(#ndShadow)"/>`;
      inner += `<rect x="${x + 6}" y="${top + 8}" width="5" height="${h - 16}" rx="2.5" fill="${esc(c)}"/>`;
      inner += `<text x="${x + 18}" y="${y + 0.5}" dominant-baseline="central" font-size="14.5" font-weight="700" fill="var(--text)" font-family='${FF}'>${esc(n._label)}</text>`;
      inner += `<text x="${x + w - 13}" y="${y + 0.5}" text-anchor="end" dominant-baseline="central" font-size="12" fill="var(--text-3)" font-family="var(--num)">${n.count != null ? n.count : ''}</text>`;
    } else {
      // topic = one note; click opens it
      inner += `<rect class="nd-bg" x="${x}" y="${top}" width="${w}" height="${h}" rx="12" fill="rgba(255,106,77,.09)" stroke="rgba(255,106,77,.5)" stroke-width="1.1" filter="url(#ndShadow)"/>`;
      inner += `<text x="${x + 16}" y="${y + 0.5}" dominant-baseline="central" font-size="13.5" font-weight="600" fill="var(--text)" font-family='${FF}'>${esc(n._label)}</text>`;
      inner += `<circle cx="${x + w - 14}" cy="${y}" r="3.6" fill="var(--accent)"/>`;
    }
    const kids = n.children ? n.children.length : 0;
    if (kids && n._kids.length === 0 && collapsed.has(n.id) && n.kind === 'subject') {
      inner += `<circle cx="${x + w + 11}" cy="${y}" r="11" fill="var(--panel-2)" stroke="var(--line-strong)" stroke-width="1"/>`;
      inner += `<text x="${x + w + 11}" y="${y + 0.5}" text-anchor="middle" dominant-baseline="central" font-size="10.5" fill="var(--text-2)" font-family="var(--num)">${kids}</text>`;
    }
    return `<g class="tree-node" data-id="${esc(String(dataId))}" data-kind="${n.kind}">${inner}</g>`;
  }

  function linkSvg(p, c) {
    const x1 = p._x + p._w, y1 = p._y, x2 = c._x - 1, y2 = c._y;
    const dx = Math.max(20, (x2 - x1) * 0.55);
    const stroke = c.kind === 'subject' ? (c.color || '#8b93a7') : 'rgba(140,150,170,.42)';
    return `<path d="M${x1} ${y1} C${x1 + dx} ${y1}, ${x2 - dx} ${y2}, ${x2} ${y2}" fill="none" stroke="${esc(stroke)}" stroke-opacity=".55" stroke-width="${c.kind === 'subject' ? 1.6 : 1.2}"/>`;
  }

  function autoCollapse() {
    if (autoCollapsed || !S.knowledge) return;
    autoCollapsed = true;
    const subs = S.knowledge.tree.children || [];
    const total = S.knowledge.stats.total || 0;
    if (total <= 12) return;
    const keep = S.kFilter !== 'all' ? 's' + S.kFilter : (subs[0] && subs[0].id);
    subs.forEach((s) => { if (s.id !== keep) collapsed.add(s.id); });
  }

  function renderTree(refit) {
    const host = $('#treeHost');
    if (!host) return;
    autoCollapse();
    forceExpand = !!(S.kSearch || '').trim();
    const root = buildFiltered();
    lastFiltered = root;
    if (!root.children.length) {
      const hasAny = S.knowledge && S.knowledge.stats.total > 0;
      host.innerHTML = `<div class="empty" style="position:absolute;inset:0;display:flex;flex-direction:column;justify-content:center;align-items:center;gap:6px">
        <div style="width:64px;height:64px;border-radius:20px;background:var(--accent-soft);display:grid;place-items:center;color:var(--accent);margin-bottom:6px">${ic('tree', 30)}</div>
        ${hasAny
          ? `<b style="font-size:14px;color:var(--text-2)">没有匹配的笔记</b><span>换个关键词，或把筛选切回「全部」</span>`
          : `<b style="font-size:14px;color:var(--text-2)">知识树还是空的</b><span>专注时在右侧「学习内容」写下关键词 / 原文 / 问题，结束后会自动长出一篇笔记</span>
             <div style="margin-top:12px;padding:12px 16px;border-radius:12px;background:var(--card);border:1px solid var(--line);text-align:left;font-size:12px;color:var(--text-3);line-height:1.8;font-family:var(--mono)">
               <span style="color:var(--accent)"># RUP</span><br>- RUP 是什么，与 UML 的关系<br>&gt; 书上原文照抄<br>问题：为什么 RUP 分四个阶段？
             </div>`}
      </div>`;
      return;
    }
    const { all, minY } = layout(root);

    let svg = `<svg xmlns="http://www.w3.org/2000/svg">
      <defs>
        <linearGradient id="ndRoot" x1="0" y1="0" x2="1" y2="1"><stop offset="0%" stop-color="#ff8a60"/><stop offset="100%" stop-color="#ff4a3a"/></linearGradient>
        <filter id="ndShadow" x="-20%" y="-30%" width="140%" height="180%">
          <feDropShadow dx="0" dy="3" stdDeviation="4" flood-color="#000" flood-opacity=".28"/>
        </filter>
      </defs>
      <g id="treeRoot">`;
    all.forEach((n) => { (n._kids || []).forEach((c) => { svg += linkSvg(n, c); }); });
    all.forEach((n) => { svg += nodeSvg(n); nodeMap.set(String(n.id || n.pid), n); });
    svg += `</g></svg>`;
    host.innerHTML = svg;

    if (refit !== false && !userView) fitView(); else applyView();
  }

  function fitView() {
    const host = $('#treeHost');
    if (!host) return;
    const vw = host.clientWidth || 600, vh = host.clientHeight || 420;
    const pad = 34;
    const k = Math.max(0.6, Math.min(1.15, Math.min((vw - pad * 2) / bounds.w, (vh - pad * 2) / bounds.h)));
    view.k = k;
    view.tx = (vw - bounds.w * k) / 2 + (vw - bounds.w * k > 0 ? 0 : pad);
    view.ty = (vh - bounds.h * k) / 2 - bounds.minY * k;
    if (view.tx < 24) view.tx = 24;
    applyView();
  }

  function applyView() {
    const root = document.getElementById('treeRoot');
    if (!root) return;
    root.setAttribute('transform', `translate(${view.tx.toFixed(1)}, ${view.ty.toFixed(1)}) scale(${view.k.toFixed(3)})`);
  }

  function zoomBy(factor, cx, cy) {
    const host = $('#treeHost');
    const rect = host.getBoundingClientRect();
    const mx = cx == null ? rect.width / 2 : cx;
    const my = cy == null ? rect.height / 2 : cy;
    const nk = Math.max(0.3, Math.min(2.4, view.k * factor));
    const ratio = nk / view.k;
    view.tx = mx - (mx - view.tx) * ratio;
    view.ty = my - (my - view.ty) * ratio;
    view.k = nk;
    userView = true;
    applyView();
  }

  // ---------- header stats / filter / list ----------
  function renderStats() {
    const st = (S.knowledge && S.knowledge.stats) || { total: 0, week_new: 0 };
    const subs = (S.knowledge.tree.children || []).length;
    $('#kStats').innerHTML = `
      <div class="ks"><b>${st.total}</b>篇笔记</div>
      <div class="ks"><b>${subs}</b>个学科</div>
      <div class="ks"><b>${st.week_new || 0}</b>本周新增</div>`;
  }

  function renderFilter() {
    const host = $('#kFilter');
    if (!host || !S.knowledge) return;
    const subs = (S.knowledge.tree.children || []);
    let html = `<button class="chip${S.kFilter === 'all' ? ' active' : ''}" data-f="all" style="--c:var(--accent)">全部 <span class="n">${S.knowledge.stats.total}</span></button>`;
    subs.forEach((s) => {
      html += `<button class="chip${String(S.kFilter) === String(s.sid) ? ' active' : ''}" data-f="${s.sid}" style="--c:${esc(s.color)}"><i class="dot"></i>${esc(s.name)} <span class="n">${s.count}</span></button>`;
    });
    host.innerHTML = html;
  }

  function renderList() {
    const host = $('#kList');
    if (!host || !S.knowledge) return;
    const root = lastFiltered || buildFiltered();
    let shown = 0, html = '';
    root.children.forEach((sub) => {
      (sub.children || []).forEach((tp) => {
        shown++;
        html += `<div class="kl-note" data-sid="${sub.sid}" data-topic="${esc(tp.name)}" title="点击查看笔记">
          <i class="dot" style="background:${esc(sub.color)}"></i>
          <div class="kl-note-main">
            <div class="kl-note-title">${esc(tp.name)}</div>
            <div class="kl-note-sub">${esc(sub.name)} · 更新于 ${esc((tp.note_updated || '').slice(0, 10))}</div>
          </div>
          <span class="kl-note-go">${ic('chevronRight')}</span>
        </div>`;
      });
    });
    host.innerHTML = html || `<div class="empty"><b>还没有笔记</b>在专注时写下学习内容，结束后会自动生成这里的第一篇笔记</div>`;
    $('#kListCount').textContent = `${shown} 篇`;
  }

  function render() {
    if (!S.knowledge) return;
    renderStats();
    renderFilter();
    renderTree(true);
    renderList();
  }

  async function load() {
    try {
      S.knowledge = await api.get('/knowledge');
      render();
    } catch (e) { UI.toast(e.message, 'err'); }
  }

  async function refreshTree(payload) {
    if (payload && payload.tree) {
      S.knowledge = { tree: payload.tree, points: payload.points, stats: payload.stats };
      render();
    } else {
      await load();
    }
  }

  // ---------- actions ----------
  async function aiOrganize() {
    if (aiBusy) return;
    aiBusy = true;
    const btn = $('#btnAI');
    const old = btn.innerHTML;
    btn.disabled = true; btn.innerHTML = '✦ 整理中…';
    try {
      const r = await api.post('/ai/organize', { scope: 'today' });
      if (r.tree) await refreshTree(r);
      if (r.ok) {
        UI.toast(r.done > 0 ? `已生成 ${r.done} 篇笔记：${(r.topics || []).join('、')}` : '今天的笔记都已经生成过了', 'ok', 3800);
        bus.emit('dataChanged');
      } else {
        UI.toast(r.error || 'AI 生成笔记失败', 'err', 4200);
      }
    } catch (e) { UI.toast(e.message, 'err'); }
    aiBusy = false; btn.disabled = false; btn.innerHTML = old;
  }

  // ---------- note modal ----------
  async function openNote(n) {
    try {
      const r = await api.get(`/knowledge/note?subject_id=${n.subject_id}&topic=${encodeURIComponent(n.name)}`);
      if (!r.ok) { UI.toast(r.error || '这篇笔记还没生成', 'err'); return; }
      noteModal(n, r.note);
    } catch (e) { UI.toast(e.message, 'err'); }
  }

  function noteModal(n, note) {
    const sub = S.subjects.find((x) => String(x.id) === String(n.subject_id)) || {};
    const sname = sub.name || n.subject_name || '';
    const updated = (note.updated_at || '').slice(0, 16);
    const body = `<div class="note-meta">
        ${sname ? `<span class="nm-tag">${esc(sname)}</span>` : ''}
        <span>${note.source === 'manual' ? '手动编辑' : note.source === 'raw' ? '原笔记' : 'AI 笔记'}</span>${updated ? `<i>·</i><span>更新于 ${esc(updated)}</span>` : ''}
      </div>
      <div class="md-body" id="noteMd">${UI.md(note.content || '', { breaks: note.source === 'raw' })}</div>
      <div id="noteEditWrap" hidden><textarea class="input" id="noteEdit" spellcheck="false"></textarea></div>`;
    UI.openModal({
      title: n.name, width: 780, body,
      footer: `<button class="btn ghost sm" id="noteObs">在 Obsidian 打开</button>
               <button class="btn ghost sm danger" id="noteDel">删除</button>
               <span style="flex:1"></span>
               <button class="btn ghost sm" id="noteRegen">${note.source === 'raw' ? '↻ 重新整理原笔记' : '↻ 重新生成'}</button>
               <button class="btn ghost sm" id="noteEditBtn">编辑</button>
               <button class="btn primary" data-act="no">关闭</button>`,
      onMount(mask, close) {
        const modalEl = mask.querySelector('.modal'); if (modalEl) modalEl.classList.add('note-modal');
        const mdEl = mask.querySelector('#noteMd');
        const ta = mask.querySelector('#noteEdit');
        const editWrap = mask.querySelector('#noteEditWrap');
        const editBtn = mask.querySelector('#noteEditBtn');
        let editing = false;
        mask.querySelector('[data-act="no"]').onclick = close;
        editBtn.onclick = async () => {
          if (!editing) {
            editing = true; ta.value = note.content || '';
            mdEl.hidden = true; editWrap.hidden = false; editBtn.textContent = '保存'; ta.focus();
            return;
          }
          editBtn.disabled = true;
          try {
            const r = await api.post('/knowledge/note', { subject_id: n.subject_id, topic: n.name, content: ta.value });
            note.content = ta.value; note.source = 'manual';
            note.updated_at = new Date().toISOString().slice(0, 16).replace('T', ' ');
            mdEl.innerHTML = UI.md(ta.value); mdEl.hidden = false; editWrap.hidden = true;
            editing = false; editBtn.textContent = '编辑';
            if (r.tree) await refreshTree(r);
            UI.toast('笔记已保存', 'ok');
          } catch (e) { UI.toast(e.message, 'err'); }
          editBtn.disabled = false;
        };
        mask.querySelector('#noteObs').onclick = async () => {
          try {
            const r = await api.post('/obsidian/open', { path: `知识点/${sname}/${n.name}.md` });
            if (!r.ok) UI.toast('没能打开 Obsidian：先在设置里确认仓库路径并同步一次', 'err', 3600);
          } catch (e) { UI.toast(e.message, 'err'); }
        };
        mask.querySelector('#noteDel').onclick = async () => {
          const ok = await UI.confirmDialog({ title: `删除笔记「${n.name}」？`, text: '这篇笔记会从知识树和 Obsidian 里移除（学习记录本身保留，之后可以重新生成）。', okText: '删除', danger: true });
          if (!ok) return;
          try {
            const r = await api.del(`/knowledge/note/${note.id}`);
            close();
            if (r && r.tree) await refreshTree(r); else await load();
            UI.toast('笔记已删除', 'ok');
            bus.emit('dataChanged');
          } catch (e) { UI.toast(e.message, 'err'); }
        };
        mask.querySelector('#noteRegen').onclick = async (ev) => {
          const b = ev.currentTarget;
          if (!note.session_id) { UI.toast('这篇笔记没有对应的学习记录，没法重新生成', 'info'); return; }
          const regenLbl = note.source === 'raw' ? '↻ 重新整理原笔记' : '↻ 重新生成';
          b.disabled = true; b.textContent = note.source === 'raw' ? '整理中…' : '生成中…';
          try {
            const r = await api.post(`/sessions/${note.session_id}/notes`, {});
            if (!r.ok) throw new Error(r.error || '生成失败');
            const rr = await api.get(`/knowledge/note?subject_id=${n.subject_id}&topic=${encodeURIComponent(r.topics && r.topics[0] ? r.topics[0] : n.name)}`);
            if (rr.ok) {
              note.content = rr.note.content; note.updated_at = rr.note.updated_at; note.source = rr.note.source;
              mdEl.innerHTML = UI.md(note.content, { breaks: note.source === 'raw' });
            }
            if (r.tree) await refreshTree(r);
            UI.toast(`${r.raw ? '已保存原笔记' : '已重新生成'}：${(r.topics || []).join('、')}`, 'ok', 3200);
            bus.emit('dataChanged');
          } catch (e) { UI.toast(e.message, 'err', 4000); }
          b.disabled = false; b.textContent = regenLbl;
        };
      },
    });
  }

  // ---------- init & pointer interactions ----------
  function init() {
    if ($('#btnAI')) $('#btnAI').onclick = aiOrganize;
    if ($('#btnSync')) $('#btnSync').onclick = async () => {
      const b = $('#btnSync');
      b.disabled = true; b.textContent = '同步中…';
      try {
        const r = await api.post('/obsidian/export');
        UI.toast(r.ok ? `已同步 ${r.files} 个文件到 Obsidian（${r.dir}）` : (r.error || '同步失败'), r.ok ? 'ok' : 'err', 4200);
      } catch (e) { UI.toast(e.message, 'err'); }
      b.disabled = false; b.textContent = '同步 Obsidian';
    };
    $('#kSearchIcon').innerHTML = ic('search');

    $('#kSearch').addEventListener('input', UI.debounce((e) => {
      S.kSearch = e.target.value || '';
      renderTree(true);
      renderList();
    }, 180));

    $('#kFilter').addEventListener('click', (e) => {
      const b = e.target.closest('.chip');
      if (!b) return;
      S.kFilter = b.dataset.f;
      if (S.kFilter !== 'all') collapsed.delete('s' + S.kFilter);
      renderFilter();
      renderTree(true);
      renderList();
    });

    $('#kList').addEventListener('click', (e) => {
      const row = e.target.closest('.kl-note');
      if (!row) return;
      const sub = S.subjects.find((x) => String(x.id) === String(row.dataset.sid)) || {};
      openNote({ name: row.dataset.topic, subject_id: Number(row.dataset.sid), subject_name: sub.name || '' });
    });

    const tools = document.querySelector('.tree-tools');
    if (tools) tools.addEventListener('click', (e) => {
      const b = e.target.closest('button');
      if (!b) return;
      if (b.dataset.zoom === 'in') zoomBy(1.22);
      else if (b.dataset.zoom === 'out') zoomBy(1 / 1.22);
      else { userView = false; fitView(); }
    });

    // ---- pointer: pan / zoom / node click ----
    const host = $('#treeHost');
    let drag = null;
    host.addEventListener('mousedown', (e) => {
      if (e.button !== 0) return;
      drag = { x: e.clientX, y: e.clientY, tx: view.tx, ty: view.ty, moved: false };
    });
    window.addEventListener('mousemove', (e) => {
      if (!drag) return;
      const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
      if (!drag.moved && Math.abs(dx) + Math.abs(dy) > 4) {
        drag.moved = true;
        host.querySelector('svg')?.classList.add('panning');
      }
      if (drag.moved) {
        view.tx = drag.tx + dx;
        view.ty = drag.ty + dy;
        userView = true;
        applyView();
      }
    });
    window.addEventListener('mouseup', (e) => {
      if (!drag) return;
      const wasDrag = drag.moved;
      drag = null;
      host.querySelector('svg')?.classList.remove('panning');
      if (wasDrag) return;
      const g = e.target.closest ? e.target.closest('.tree-node') : null;
      if (!g || !host.contains(g)) return;
      const n = nodeMap.get(g.dataset.id);
      if (!n) return;
      if (n.kind === 'topic') {
        openNote(n);
      } else if (n.id && (n.children || []).length) {
        if (collapsed.has(n.id)) collapsed.delete(n.id); else collapsed.add(n.id);
        renderTree(true);
      }
    });
    host.addEventListener('wheel', (e) => {
      e.preventDefault();
      const rect = host.getBoundingClientRect();
      zoomBy(Math.exp(-e.deltaY * 0.0012), e.clientX - rect.left, e.clientY - rect.top);
    }, { passive: false });

    let rt = null;
    const ro = new ResizeObserver(() => {
      clearTimeout(rt);
      rt = setTimeout(() => {
        if (S.view === 'knowledge' && !userView && S.knowledge && S.knowledge.stats.total > 0) renderTree(false);
        if (S.view === 'knowledge') fitIfAuto();
      }, 120);
    });
    ro.observe(host);

    $('#treeLegend').innerHTML = `
      <span class="lg"><i class="sw" style="background:linear-gradient(90deg,#5b9dff,#3ddc97,#a78bfa)"></i>学科</span>
      <span class="lg"><i class="sw" style="background:var(--accent)"></i>主题 = 一篇笔记，点它看笔记</span>
      <span class="lg">滚轮缩放 · 拖动平移 · 点学科折叠</span>`;
  }

  function fitIfAuto() {
    if (!userView) fitView();
  }

  window.Knowledge = { init, load, render, renderTree };
})();
