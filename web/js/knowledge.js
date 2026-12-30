/* Knowledge view: SVG note tree (知识树 → 学科 → 笔记主题) + note list.
   One node per note — click a topic (or a row) to open the note. */
(function () {
  const { $, esc } = UI;
  const FF = '"Noto Serif SC","Source Han Serif SC","SimSun",Georgia,serif';
  const LABEL_FONT = `13.5px ${FF}`;
  const SUBJ_FONT = `700 15.5px ${FF}`;
  const ROOT_FONT = `700 17px ${FF}`;
  // 植物图鉴布局：根在最下方，学科是主枝，主题笔记是枝头一片叶子
  const GEO = { leafGap: 46, subjGap: 112, trunk: 124, branch: 96 };
  // 主题可用 CSS 变量 --kb-label-ang（斜排标签角度，默认 42）和 --kb-edge（curve|elbow）切换图的样式
  let LABEL_ANG = 42, COS = Math.cos(LABEL_ANG * Math.PI / 180), SIN = Math.sin(LABEL_ANG * Math.PI / 180);
  let EDGE = 'curve';
  function readStyleVars() {
    const cs = getComputedStyle(document.documentElement);
    const a = parseFloat(cs.getPropertyValue('--kb-label-ang'));
    LABEL_ANG = isFinite(a) ? a : 42;
    COS = Math.cos(LABEL_ANG * Math.PI / 180);
    SIN = Math.sin(LABEL_ANG * Math.PI / 180);
    EDGE = (cs.getPropertyValue('--kb-edge').trim() || 'curve');
  }
  const MAX_LABEL_PX = 132;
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

  // ---------- layout (botanical plate: root at the bottom, branches grow up) ----------
  function hashStr(str) {
    let h = 0;
    for (let i = 0; i < (str || '').length; i++) h = (h * 31 + str.charCodeAt(i)) | 0;
    return Math.abs(h);
  }

  function localDate(d) {
    const p = (n) => String(n).padStart(2, '0');
    return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
  }

  function isFresh(n) {
    const d = (n.note_updated || n.note_date || '').slice(0, 10);
    if (!d) return false;
    // server stamps are local time; comparing against a UTC date is off by one day before 08:00 (UTC+8)
    const cutoff = localDate(new Date(Date.now() - 7 * 864e5));
    return d >= cutoff;
  }

  function layout(root) {
    readStyleVars();
    nodeMap = new Map();
    const all = [];
    const subs = root.children || [];
    const leafY = -(GEO.trunk + GEO.branch);
    let x = 0;
    const subjXs = [];

    subs.forEach((sub) => {
      const open = !!(forceExpand || !collapsed.has(sub.id)) && sub.children && sub.children.length;
      const kids = open ? sub.children : [];
      sub._kids = kids;
      sub._open = !!open;
      if (open) {
        kids.forEach((t, i) => {
          t._x = x + i * GEO.leafGap;
          t._y = leafY;
          t._depth = 2;
          t._raw = t.name || '';
          t._label = truncate(t._raw, MAX_LABEL_PX, LABEL_FONT);
          t._lw = tw(t._label, LABEL_FONT);
          t._fresh = isFresh(t);
          const mid = (kids.length - 1) / 2;
          t._tilt = mid > 0 ? ((i - mid) / mid) * 17 : 0;
          all.push(t);
          nodeMap.set(String(t.id || t.pid), t);
        });
        sub._x = (kids[0]._x + kids[kids.length - 1]._x) / 2;
        x += (kids.length - 1) * GEO.leafGap;
      } else {
        sub._x = x + 30;
        x += 60;
      }
      sub._y = open ? -GEO.trunk : -58;
      sub._depth = 1;
      sub._raw = sub.name || '';
      sub._font = SUBJ_FONT;
      sub._count = sub.count != null ? sub.count : ((sub.children || []).length);
      sub._w = tw(sub._raw, SUBJ_FONT);
      all.push(sub);
      nodeMap.set(String(sub.id), sub);
      subjXs.push(sub._x);
      x += GEO.subjGap;
    });

    const rootX = subs.length ? (subs[0]._x + subs[subs.length - 1]._x) / 2 : 0;
    root._x = rootX;
    root._y = 0;
    root._depth = 0;
    nodeMap.set('__root', root);

    let minX = rootX - 90, maxX = rootX + 90, minY = -10, maxY = 58;
    subs.forEach((sub) => {
      minX = Math.min(minX, sub._x - 24);
      maxX = Math.max(maxX, sub._x + 20 + sub._w + 46);
      if (!sub._open) minY = Math.min(minY, sub._y - 36);
      sub._kids.forEach((t) => {
        minX = Math.min(minX, t._x - 14);
        const ex = t._x + 4 + t._lw * COS;
        const ey = t._y - 30 - t._lw * SIN;
        maxX = Math.max(maxX, ex + 16);
        minY = Math.min(minY, ey - 14);
      });
    });
    bounds = { w: Math.max(1, maxX - minX), h: Math.max(1, maxY - minY), minX, minY };
    return { all, minY, minX };
  }

  // ---------- drawing ----------
  function branchSvg(x1, y1, x2, y2, w, sway, cls) {
    const midY = (y1 + y2) / 2;
    const cls2 = `tree-branch${cls ? ' ' + cls : ''}`;
    if (EDGE === 'elbow') {
      // 瑞士网格版：正交折线
      return `<path class="${cls2}" d="M${x1.toFixed(1)} ${y1.toFixed(1)} L${x1.toFixed(1)} ${midY.toFixed(1)} L${x2.toFixed(1)} ${midY.toFixed(1)} L${x2.toFixed(1)} ${y2.toFixed(1)}" stroke-width="${w.toFixed(2)}"/>`;
    }
    const c1x = x1 + sway, c2x = x2 - sway;
    return `<path class="${cls2}" d="M${x1.toFixed(1)} ${y1.toFixed(1)} C${c1x.toFixed(1)} ${midY.toFixed(1)}, ${c2x.toFixed(1)} ${midY.toFixed(1)}, ${x2.toFixed(1)} ${y2.toFixed(1)}" stroke-width="${w.toFixed(2)}"/>`;
  }

  function subjectSvg(n) {
    const x = n._x, y = n._y;
    const c = n.color || '#8b93a7';
    let inner = '';
    inner += `<circle cx="${x}" cy="${y}" r="9.5" fill="none" stroke="${esc(c)}" stroke-opacity=".35" stroke-width="1"/>`;
    if (n._open) {
      inner += `<circle class="tree-subj-dot" cx="${x}" cy="${y}" r="4.2" fill="${esc(c)}"/>`;
      inner += `<text class="tree-subj-label" x="${x + 14}" y="${y + 1}" dominant-baseline="central">${esc(n._raw)}</text>`;
      inner += `<text class="tree-subj-count" x="${(x + 14 + n._w + 8).toFixed(1)}" y="${y + 2}" dominant-baseline="central">${n._count} 篇</text>`;
      const hw = Math.max(60, n._w + 60);
      inner += `<rect x="${x - 14}" y="${y - 18}" width="${hw}" height="36" fill="transparent"/>`;
    } else {
      // 收起：小枝丛 + 数字芽
      inner += `<path class="tree-branch" d="M${x} ${y - 6} C${x - 4} ${y - 16}, ${x - 10} ${y - 22}, ${x - 17} ${y - 25}" stroke-width="1.3"/>`;
      inner += `<path class="tree-branch" d="M${x} ${y - 6} C${x} ${y - 18}, ${x} ${y - 24}, ${x} ${y - 28}" stroke-width="1.3"/>`;
      inner += `<path class="tree-branch" d="M${x} ${y - 6} C${x + 5} ${y - 16}, ${x + 11} ${y - 22}, ${x + 17} ${y - 25}" stroke-width="1.3"/>`;
      inner += `<circle class="tree-leaf new" cx="${x - 17}" cy="${y - 25}" r="4"/>`;
      inner += `<circle class="tree-leaf new" cx="${x}" cy="${y - 28}" r="4.6"/>`;
      inner += `<circle class="tree-leaf new" cx="${x + 17}" cy="${y - 25}" r="4"/>`;
      inner += `<circle cx="${x}" cy="${y}" r="12.5" fill="var(--panel-2)" stroke="${esc(c)}" stroke-opacity=".85" stroke-width="1.3"/>`;
      inner += `<text x="${x}" y="${y + 0.5}" text-anchor="middle" dominant-baseline="central" font-size="11.5" fill="var(--text)" font-family="var(--num)" font-weight="600">${n._count}</text>`;
      inner += `<text class="tree-subj-label" x="${x + 20}" y="${y + 1}" dominant-baseline="central">${esc(n._raw)}</text>`;
      inner += `<rect x="${x - 18}" y="${y - 32}" width="${n._w + 64}" height="48" fill="transparent"/>`;
    }
    return `<g class="tree-node" data-id="${esc(String(n.id))}" data-kind="subject">${inner}</g>`;
  }

  function leafSvg(n) {
    const x = n._x, y = n._y;
    const ang = -LABEL_ANG;
    const ex = x + 4 + n._lw * COS;
    const ey = y - 30 - n._lw * SIN;
    let inner = '';
    inner += `<rect x="${(x - 12).toFixed(1)}" y="${(ey - 8).toFixed(1)}" width="${(ex - x + 26).toFixed(1)}" height="${(y + 12 - ey + 8).toFixed(1)}" fill="transparent"/>`;
    inner += `<g class="tree-leaf${n._fresh ? ' new' : ''}" transform="translate(${x.toFixed(1)}, ${y.toFixed(1)}) rotate(${(n._tilt || 0).toFixed(1)})">
        <path d="M0 1 C-7.4 -4.5 -8.4 -15.5 0 -25.5 C8.4 -15.5 7.4 -4.5 0 1 Z"/>
        <path d="M0 1 L0 6" fill="none" stroke="var(--branch)" stroke-width="1.4" stroke-linecap="round"/>
        <path d="M0 -2 L0 -19" fill="none" stroke="rgba(0,0,0,.20)" stroke-width=".8" stroke-linecap="round"/>
      </g>`;
    inner += `<text class="leaf-label${n._fresh ? ' new' : ''}" transform="translate(${(x + 3).toFixed(1)}, ${(y - 29).toFixed(1)}) rotate(${ang})">${esc(n._label)}</text>`;
    return `<g class="tree-node" data-id="${esc(String(n.id || n.pid))}" data-kind="topic">${inner}</g>`;
  }

  function rootSvg(root) {
    const x = root._x;
    let inner = '';
    inner += `<line x1="${x - 84}" y1="7" x2="${x + 84}" y2="7" stroke="var(--line-strong)" stroke-width="1"/>`;
    inner += `<path class="tree-branch" d="M${x} 4 C${x - 10} 5, ${x - 22} 9, ${x - 32} 17" stroke-width="1.6"/>`;
    inner += `<path class="tree-branch" d="M${x} 4 C${x + 12} 6, ${x + 22} 10, ${x + 28} 18" stroke-width="1.6"/>`;
    inner += `<circle class="tree-root-fruit" cx="${x}" cy="-5" r="6.4"/>`;
    inner += `<path d="M${x} -11 C${x - 2} -17, ${x - 7} -18, ${x - 11} -16" fill="none" stroke="var(--leaf-old)" stroke-width="1.8" stroke-linecap="round"/>`;
    inner += `<text class="tree-root-label" x="${x}" y="44" text-anchor="middle">知识树</text>`;
    return `<g class="tree-node" data-id="__root" data-kind="root">${inner}</g>`;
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
    layout(root);
    const subs = root.children || [];

    let svg = `<svg xmlns="http://www.w3.org/2000/svg"><g id="treeRoot">`;
    // branches first: root -> subject (thick, gently swaying), subject -> leaf (thin twigs)
    subs.forEach((sub) => {
      const count = sub._count || 1;
      const w = sub._open ? Math.min(8, 2.2 + count * 0.32) : 2.0;
      const sway = ((hashStr(sub._raw) % 9) - 4) * 3.2;
      svg += branchSvg(root._x, -6, sub._x, sub._y, w, sway, 'trunk');
      sub._kids.forEach((t) => {
        const sw = ((hashStr(t._raw) % 7) - 3) * 4.5;
        svg += branchSvg(sub._x, sub._y, t._x, t._y + 6, t._fresh ? 2.1 : 1.5, sw, t._fresh ? 'twig new' : 'twig');
      });
    });
    subs.forEach((sub) => { svg += subjectSvg(sub); sub._kids.forEach((t) => { svg += leafSvg(t); }); });
    svg += rootSvg(root);
    svg += `</g></svg>`;
    host.innerHTML = svg;

    if (refit !== false && !userView) fitView(); else applyView();
  }

  function fitView() {
    const host = $('#treeHost');
    if (!host) return;
    const vw = host.clientWidth || 600, vh = host.clientHeight || 420;
    const pad = 30;
    const k = Math.max(0.5, Math.min(1.35, Math.min((vw - pad * 2) / bounds.w, (vh - pad * 2) / bounds.h)));
    view.k = k;
    view.tx = (vw - bounds.w * k) / 2 - bounds.minX * k;
    view.ty = (vh - bounds.h * k) / 2 - bounds.minY * k;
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
            const now = new Date();
            const p = (x) => String(x).padStart(2, '0');
            note.updated_at = `${localDate(now)} ${p(now.getHours())}:${p(now.getMinutes())}`;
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
      } else if (n.kind === 'subject' && (n.children || []).length) {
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
      <span class="lg"><i class="sw" style="background:var(--accent)"></i>这周新长的叶子</span>
      <span class="lg"><i class="sw" style="background:var(--leaf-old)"></i>往期笔记</span>
      <span class="lg">点叶子看笔记 · 点枝干折叠 · 滚轮缩放拖动</span>`;
  }

  function fitIfAuto() {
    if (!userView) fitView();
  }

  window.Knowledge = { init, load, render, renderTree };
})();
