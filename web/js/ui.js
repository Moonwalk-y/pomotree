/* UI helpers: formatting, toasts, modals, tiny DOM utilities */
(function () {
  const $ = (sel, root) => (root || document).querySelector(sel);
  const $$ = (sel, root) => Array.from((root || document).querySelectorAll(sel));
  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

  function el(html) {
    const t = document.createElement('template');
    t.innerHTML = html.trim();
    return t.content.firstElementChild;
  }

  // ---- time formatting -------------------------------------------------
  function minutes(sec) { return Math.round((sec || 0) / 60); }

  function fmtDur(sec, opts) {
    sec = Math.max(0, Math.round(sec || 0));
    const h = Math.floor(sec / 3600), m = Math.round((sec % 3600) / 60);
    if (h > 0) return m > 0 ? `${h} 小时 ${m} 分` : `${h} 小时`;
    if (m > 0) return `${m} 分钟`;
    return sec > 0 ? '不到 1 分钟' : '0 分钟';
  }

  function fmtShort(sec) {
    sec = Math.max(0, Math.round(sec || 0));
    const h = Math.floor(sec / 3600), m = Math.round((sec % 3600) / 60);
    if (h > 0) return `${h}h ${String(m).padStart(2, '0')}m`;
    return `${m}m`;
  }

  function mmss(sec) {
    sec = Math.max(0, Math.ceil(sec));
    const m = Math.floor(sec / 60), s = sec % 60;
    return `${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
  }

  function todayISO() {
    const d = new Date();
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
  }

  function hhmm(iso) { return (iso || '').slice(11, 16); }

  function dayLabel(iso) {
    const t = todayISO();
    if (iso === t) return '今天';
    const y = new Date(Date.now() - 86400000);
    const ys = `${y.getFullYear()}-${String(y.getMonth() + 1).padStart(2, '0')}-${String(y.getDate()).padStart(2, '0')}`;
    if (iso === ys) return '昨天';
    return iso ? iso.slice(5).replace('-', '/') : '';
  }

  function dueInfo(dateStr) {
    if (!dateStr) return null;
    const d = new Date(dateStr + 'T00:00:00');
    const today = new Date(); today.setHours(0, 0, 0, 0);
    const days = Math.round((d - today) / 86400000);
    if (days < 0) return { cls: 'over', text: `已过期 ${-days} 天` };
    if (days === 0) return { cls: 'urgent', text: '今天截止' };
    if (days <= 3) return { cls: 'urgent', text: `还剩 ${days} 天` };
    if (days <= 14) return { cls: 'warn', text: `还剩 ${days} 天` };
    return { cls: '', text: `${dateStr.slice(5).replace('-', '/')} 截止` };
  }

  // ---- toast -----------------------------------------------------------
  function toast(msg, kind, ms) {
    const host = $('#toastHost');
    if (!host) return;
    const iconName = kind === 'ok' ? 'check' : kind === 'err' ? 'info' : 'tomato';
    const t = el(`<div class="toast ${kind || ''}"><span class="t-ic">${ic(iconName)}</span><span>${esc(msg)}</span></div>`);
    host.appendChild(t);
    setTimeout(() => {
      t.classList.add('out');
      setTimeout(() => t.remove(), 240);
    }, ms || 2800);
  }

  // ---- modal -----------------------------------------------------------
  function openModal({ title, body, footer, width, onMount, closeOnMask = true }) {
    const host = $('#modalHost');
    const mask = el(`<div class="modal-mask"><div class="modal" style="${width ? `width:${width}px` : ''}">
        <div class="modal-head"><h3>${esc(title)}</h3><button class="icon-btn m-close">${ic('x')}</button></div>
        <div class="m-body">${body || ''}</div>
        <div class="modal-foot">${footer || ''}</div>
      </div></div>`);
    const close = () => { mask.remove(); document.removeEventListener('keydown', onKey); };
    const onKey = (e) => {
      // stacked modals: Escape only closes the topmost one
      if (e.key === 'Escape' && host.lastElementChild === mask) close();
    };
    mask.querySelector('.m-close').onclick = close;
    if (closeOnMask) mask.addEventListener('mousedown', (e) => { if (e.target === mask) close(); });
    document.addEventListener('keydown', onKey);
    host.appendChild(mask);
    if (onMount) onMount(mask, close);
    return { mask, close };
  }

  function confirmDialog({ title, text, okText = '确定', danger = false }) {
    return new Promise((resolve) => {
      openModal({
        title, width: 400,
        body: `<p class="confirm-text">${esc(text || '')}</p>`,
        footer: `<button class="btn ghost" data-act="no">取消</button><button class="btn ${danger ? 'danger' : 'primary'}" data-act="yes">${esc(okText)}</button>`,
        onMount(mask, close) {
          mask.querySelector('[data-act="no"]').onclick = () => { close(); resolve(false); };
          mask.querySelector('[data-act="yes"]').onclick = () => { close(); resolve(true); };
        },
      });
    });
  }

  // small helper: debounce
  function debounce(fn, ms) {
    let t = null;
    return function (...a) {
      clearTimeout(t);
      t = setTimeout(() => fn.apply(this, a), ms);
    };
  }

  // ---- tiny markdown renderer for notes (headings, lists, bold, code, quotes, hr, tables) ----
  function md(src, opts) {
    const breaks = !!(opts && opts.breaks);   // 原笔记（阅读类）保留用户自己的换行
    const lines = String(src || '').replace(/\r/g, '').split('\n');
    const inline = (s) => esc(s)
      .replace(/`([^`]+)`/g, '<code>$1</code>')
      .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
      .replace(/(^|[^*])\*([^*\n]+)\*(?!\*)/g, '$1<em>$2</em>');
    const out = [];
    let list = null, para = [], quote = [], tbl = null;
    const flushPara = () => { if (para.length) { out.push(`<p>${breaks ? para.map(inline).join('<br>') : inline(para.join(' '))}</p>`); para = []; } };
    const flushList = () => { if (list) { out.push(`</${list}>`); list = null; } };
    const flushQuote = () => { if (quote.length) { out.push(`<blockquote>${quote.map((q) => `<p>${inline(q)}</p>`).join('')}</blockquote>`); quote = []; } };
    const isSep = (cells) => cells.length > 0 && cells.every((c) => /^:?-{2,}:?$/.test(c.replace(/\s+/g, '')) || c === '');
    const flushTable = () => {
      if (!tbl) return;
      let rows = tbl.filter((r) => !isSep(r));
      let head = null;
      if (rows.length) { head = rows[0]; rows = rows.slice(1); }
      const th = head ? `<thead><tr>${head.map((c) => `<th>${inline(c)}</th>`).join('')}</tr></thead>` : '';
      const tb = rows.length ? `<tbody>${rows.map((r) => `<tr>${r.map((c) => `<td>${inline(c)}</td>`).join('')}</tr>`).join('')}</tbody>` : '';
      out.push(`<div class="md-table-wrap"><table>${th}${tb}</table></div>`);
      tbl = null;
    };
    const flushAll = () => { flushPara(); flushList(); flushQuote(); flushTable(); };
    const splitRow = (t) => t.replace(/^\|/, '').replace(/\|$/, '').split('|').map((s) => s.trim());
    for (const raw of lines) {
      const t = raw.trim();
      if (!t) { flushAll(); continue; }
      let m;
      if (/^\|.*\|$/.test(t) || (t.startsWith('|') && t.indexOf('|', 1) > 0)) {
        flushPara(); flushList(); flushQuote();
        (tbl = tbl || []).push(splitRow(t));
        continue;
      }
      flushTable();
      if ((m = t.match(/^(#{1,4})\s+(.*)$/))) { flushAll(); const lv = Math.min(4, m[1].length + 1); out.push(`<h${lv}>${inline(m[2])}</h${lv}>`); continue; }
      if (/^(-{3,}|\*{3,}|_{3,})$/.test(t)) { flushAll(); out.push('<hr>'); continue; }
      if ((m = t.match(/^>\s?(.*)$/))) { flushPara(); flushList(); quote.push(m[1]); continue; }
      flushQuote();
      if ((m = t.match(/^[-*•]\s+(.*)$/))) {
        flushPara(); if (list !== 'ul') { flushList(); out.push('<ul>'); list = 'ul'; }
        out.push(`<li>${inline(m[1])}</li>`); continue;
      }
      if ((m = t.match(/^\d+[.、)]\s+(.*)$/))) {
        flushPara(); if (list !== 'ol') { flushList(); out.push('<ol>'); list = 'ol'; }
        out.push(`<li>${inline(m[1])}</li>`); continue;
      }
      flushList();
      para.push(t);
    }
    flushAll();
    return out.join('\n');
  }

  // 阅读 / 读书类学科：不调 AI，原笔记整理存好（与 pt_core.READING_HINTS 保持一致）
  function isReading(name) {
    const n = String(name || '').trim().toLowerCase();
    return ['阅读', '读书', '看书', 'read', 'book'].some((k) => n.includes(k));
  }

  window.UI = { $, $$, esc, el, minutes, fmtDur, fmtShort, mmss, todayISO, hhmm, dayLabel, dueInfo, toast, openModal, confirmDialog, debounce, md, isReading };
  window.$ = $; window.$$ = $$;
})();
