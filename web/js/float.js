/* Floating mini pomodoro window (always on top) + expandable 随手记 panel */
(function () {
  const $ = (s) => document.querySelector(s);
  const C = 2 * Math.PI * 20;
  const H_COLLAPSED = 88, H_OPEN_NO_PENDING = 204, H_OPEN_PENDING = 268;

  let timer = null;
  let skew = 0;
  let settings = null;
  let evId = 0;
  let pending = null;          // pending_summary from /api/state
  let lastPendId = null;

  let expanded = false;
  let appliedH = null;
  let noteDirty = false;
  let noteSaveTimer = null;
  let pendBusy = false;
  let pendHoldUntil = 0;        // keep "已生成" visible for a moment before hiding the block

  let lastToggleIcon = null;

  function remainingNow() {
    if (!timer) return 25 * 60;
    if (timer.status === 'running' && timer.end_at) return Math.max(0, timer.end_at - (Date.now() / 1000 - skew));
    return Math.max(0, timer.remaining);
  }

  function mmss(sec) {
    sec = Math.max(0, Math.ceil(sec));
    return `${String(Math.floor(sec / 60)).padStart(2, '0')}:${String(sec % 60).padStart(2, '0')}`;
  }

  function ctxName(t) {
    if (t.ctx && t.ctx.task_title) return t.ctx.task_title;
    const note = (t.ctx && t.ctx.note) || '';
    const m = note.match(/^\s*#\s*(.+)$/m);
    if (m) return m[1].trim().slice(0, 18);
    if (t.ctx && t.ctx.subject_name && t.ctx.subject_name !== '未分类') return t.ctx.subject_name;
    return '';
  }

  function render() {
    if (!timer) return;
    const pill = $('#pill');
    const shell = $('#shell');
    const isBreak = timer.mode !== 'focus';
    pill.classList.toggle('break', isBreak);
    pill.classList.toggle('focus', !isBreak);
    pill.classList.toggle('running', timer.status === 'running');
    pill.classList.toggle('paused', timer.status === 'paused');
    if (shell) {
      shell.classList.toggle('break', isBreak);
      shell.classList.toggle('focus', !isBreak);
      shell.classList.toggle('running', timer.status === 'running');
    }

    const rem = remainingNow();
    const frac = Math.min(1, Math.max(0, 1 - rem / Math.max(1, timer.duration)));
    $('#fTime').textContent = mmss(rem);
    $('#fProg').style.strokeDasharray = C.toFixed(1);
    $('#fProg').style.strokeDashoffset = (C * (1 - frac)).toFixed(1);
    // Only touch the buttons' DOM when their icon actually changes. render() runs every
    // animation frame; rewriting innerHTML 60x/s destroys the mousedown target mid-click,
    // so Chromium never synthesises a `click` event — clicks then fail at random.
    const tIcon = timer.status === 'running' ? 'pause' : 'play';
    if (tIcon !== lastToggleIcon) {
      lastToggleIcon = tIcon;
      $('#fToggle').innerHTML = ic(tIcon);
    }

    const mode = timer.mode === 'short' ? '短休息' : timer.mode === 'long' ? '长休息' : '专注';
    let label;
    if (timer.status === 'paused') label = `已暂停 · ${mode}`;
    else if (timer.status === 'running') label = `${mode}中`;
    else label = timer.mode === 'focus' ? '准备开始 · 专注' : `${mode} · 准备开始`;
    const name = ctxName(timer);
    $('#fLabelText').textContent = name ? `${label} · ${name}` : label;
    document.title = `${mmss(rem)} · ${mode}`;
  }

  async function req(method, path, body) {
    const opt = { method, headers: {} };
    if (body) { opt.headers['Content-Type'] = 'application/json'; opt.body = JSON.stringify(body); }
    const r = await fetch('/api' + path, opt);
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(j.error || ('HTTP ' + r.status));
    return j;
  }

  function withCtx(t) {
    const ctx = t.ctx || {};
    if (ctx.task_id) {
      const task = (window.__tasks || []).find((x) => x.id === ctx.task_id);
      if (task) t.ctx.task_title = task.title;
    }
    if (ctx.subject_id) {
      const sub = (window.__subjects || []).find((x) => x.id === ctx.subject_id);
      if (sub) t.ctx.subject_name = sub.name;
    }
    return t;
  }

  // ---------- 本次学习内容 (ctx.note) — two-way synced with the main window ----------
  function syncNoteField() {
    const ta = $('#fNote');
    if (!ta || !timer) return;
    if (document.activeElement === ta) return;       // never overwrite while the user is typing
    if (noteDirty) return;                            // local edit not saved yet
    const val = (timer.ctx && timer.ctx.note) || '';
    if (ta.value !== val) ta.value = val;
  }

  function setNoteState(text, color) {
    const st = $('#noteState');
    if (!st) return;
    st.textContent = text || '';
    st.style.color = color || 'var(--green)';
  }

  async function saveNote() {
    const ta = $('#fNote');
    if (!ta) return;
    const v = ta.value;
    setNoteState('保存中…', 'var(--text-3)');
    try {
      const r = await req('POST', '/timer/context', { note: v });
      if (r.timer) timer = withCtx(r.timer);
      if (ta.value === v) {
        noteDirty = false;
        setNoteState('已保存');
        setTimeout(() => { if (!noteDirty && $('#noteState').textContent === '已保存') setNoteState('', ''); }, 1500);
      } else {
        // typed more while saving — save again
        scheduleNoteSave(200);
      }
    } catch (e) {
      setNoteState('保存失败', 'var(--red)');
    }
  }

  function scheduleNoteSave(ms) {
    clearTimeout(noteSaveTimer);
    noteSaveTimer = setTimeout(saveNote, ms == null ? 600 : ms);
  }

  // ---------- 刚刚完成 → 用学习内容生成 AI 笔记（自动开始，可重试） ----------
  function renderPending() {
    const blk = $('#pendBlock');
    if (!blk) return;
    const p = pending;
    if (!p) {
      if (Date.now() < pendHoldUntil) return;          // let "已生成 …" stay readable
      if (!blk.hidden) { blk.hidden = true; lastPendId = null; applyWindowHeight(); }
      return;
    }
    if (blk.hidden) blk.hidden = false;
    const st = p.ai_state || '';
    lastPendId = `${p.id}:${st}`;
    const mins = Math.round((p.elapsed_sec || 0) / 60);
    $('#pendMeta').textContent = `${mins} 分钟 · ${p.subject_name || ''}${p.task_title ? ' · ' + p.task_title : ''}`;
    const preview = (p.note || '').replace(/\s+/g, ' ').trim();
    $('#pendNote').textContent = preview || '（没有学习内容）';
    const btn = $('#pendGo');
    const reading = UI.isReading(p.subject_name || '');
    if (st === 'running') {
      btn.disabled = true; btn.textContent = '整理中…';
      setPendState(reading ? '正在整理原笔记…' : 'AI 正在整理笔记…', 'var(--text-3)');
    } else if (st === 'error') {
      btn.disabled = false; btn.textContent = '重试';
      setPendState('生成失败', 'var(--red)');
    } else {
      btn.disabled = false; btn.textContent = reading ? '保存原笔记' : '生成笔记';
      setPendState('', '');
    }
    applyWindowHeight();
  }

  function setPendState(text, color) {
    const st = $('#pendState');
    if (!st) return;
    st.textContent = text || '';
    st.style.color = color || 'var(--text-3)';
  }

  async function regeneratePending() {
    if (pendBusy || !pending) return;
    pendBusy = true;
    const btn = $('#pendGo'); btn.disabled = true; btn.textContent = '整理中…';
    const reading = UI.isReading(pending.subject_name || '');
    setPendState(reading ? '正在整理原笔记…' : 'AI 正在整理笔记…', 'var(--text-3)');
    try {
      const r = await req('POST', `/sessions/${pending.id}/notes`, {});
      if (!r.ok) throw new Error(r.error || '生成失败');
      setPendState(`${r.raw ? '已保存：' : '已生成：'}${(r.topics || []).join('、')}`.slice(0, 22), 'var(--green)');
      pendHoldUntil = Date.now() + 2200;
      pending = null;
    } catch (e) {
      setPendState(String(e.message || '生成失败').slice(0, 30), 'var(--red)');
      btn.disabled = false; btn.textContent = '重试';
    }
    pendBusy = false;
  }

  // ---------- poll ----------
  async function poll() {
    try {
      const data = await req('GET', '/state?ev=' + evId);
      skew = Date.now() / 1000 - data.server_time;
      settings = data.settings;
      const th = settings.theme === 'light' ? 'light' : settings.theme === 'moss' ? 'moss' : 'dark';
      document.documentElement.setAttribute('data-theme', th);
      timer = withCtx(data.timer);
      evId = data.timer.ev_id;
      pending = data.pending_summary || null;
      if (!window.__tasks || !window.__subjects) {
        const [t, s] = await Promise.all([req('GET', '/tasks'), req('GET', '/subjects')]);
        window.__tasks = t.tasks; window.__subjects = s.subjects;
        timer = withCtx(timer);
      }
      render();
      if (expanded) syncNoteField();
      renderPending();
      (data.events || []).forEach((ev) => {
        if (ev.type === 'phase_done') flash();
      });
    } catch (e) { /* retry next tick */ }
  }

  let flashT = null;
  function flash() {
    const pill = $('#pill');
    clearInterval(flashT);
    let n = 0;
    flashT = setInterval(() => {
      n++;
      pill.style.transform = n % 2 ? 'scale(1.035)' : 'none';
      if (n > 10) { clearInterval(flashT); pill.style.transform = 'none'; }
    }, 320);
  }

  // ---------- expand / collapse the note panel (resizes the window) ----------
  function targetHeight() {
    if (!expanded) return H_COLLAPSED;
    const pendVisible = !$('#pendBlock').hidden;
    return pendVisible ? H_OPEN_PENDING : H_OPEN_NO_PENDING;
  }

  async function applyWindowHeight(force) {
    const h = targetHeight();
    if (!force && h === appliedH) return;
    appliedH = h;
    const api = window.pywebview && window.pywebview.api;
    if (!api || !api.get_bounds || !api.set_bounds) return;   // browser preview: CSS only
    try {
      const b = await api.get_bounds();
      const maxH = Math.max(160, (window.screen.availHeight || 900) - b.y - 12);
      await api.set_bounds(b.x, b.y, b.width, Math.round(Math.min(h, maxH)));
    } catch (e) { /* ignore */ }
  }

  async function togglePanel() {
    expanded = !expanded;
    document.body.classList.toggle('expanded', expanded);
    $('#fNoteBtn').classList.toggle('active', expanded);
    if (expanded) {
      renderPending();
      syncNoteField();
    }
    await applyWindowHeight(true);
    if (expanded) {
      try { $('#fNote').focus(); } catch (e) { /* ignore */ }
    }
  }

  function stopDrag(e) { e.stopPropagation(); }

  async function timerAction(path) {
    try {
      const r = await req('POST', path);
      if (r.timer) { timer = withCtx(r.timer); window.__tasks = null; render(); }
    } catch (e) { /* ignore */ }
  }

  document.addEventListener('DOMContentLoaded', () => {
    $('#fSkip').innerHTML = ic('skip');
    $('#fNoteBtn').innerHTML = ic('edit');
    $('#fToggle').onclick = () => timerAction('/timer/toggle');
    $('#fSkip').onclick = () => timerAction('/timer/skip');
    $('#fNoteBtn').onclick = togglePanel;
    ['#fToggle', '#fSkip', '#fNoteBtn', '#fClose', '#fMain'].forEach((sel) => {
      $(sel).addEventListener('mousedown', stopDrag);
    });
    $('#fMain').onclick = async () => {
      try {
        if (window.pywebview && window.pywebview.api) await window.pywebview.api.open_main();
        else window.open('/', '_blank');
      } catch (e) { /* ignore */ }
    };
    $('#fClose').onclick = async () => {
      try {
        if (window.pywebview && window.pywebview.api) await window.pywebview.api.float_hide();
      } catch (e) { /* ignore */ }
    };

    // The panel stays open when you click elsewhere on screen — only the ✎ button
    // (or Esc) toggles it, so you can keep typing / reading while switching windows.
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape' && expanded && !pendBusy) togglePanel();
    });

    // note textarea (学习内容) — synced with the main window
    const ta = $('#fNote');
    ta.addEventListener('mousedown', stopDrag);
    ta.addEventListener('input', () => {
      noteDirty = true;
      setNoteState('…', 'var(--text-3)');
      scheduleNoteSave(650);
    });
    ta.addEventListener('blur', () => { if (noteDirty) { clearTimeout(noteSaveTimer); saveNote(); } });
    ta.addEventListener('keydown', (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') { e.preventDefault(); clearTimeout(noteSaveTimer); saveNote(); }
    });

    // 刚刚完成 block: regenerate button
    $('#pendGo').addEventListener('mousedown', stopDrag);
    $('#pendGo').onclick = regeneratePending;

    // drag the pill (whole bar) by screen-coordinate delta
    $('#pill').addEventListener('mousedown', (e) => {
      if (e.target.closest('button') || e.target.closest('#fMain')) return;
      if (window.pywebview && window.pywebview.api && window.pywebview.api.get_bounds) {
        const sx = e.screenX, sy = e.screenY;
        let base = null;
        window.pywebview.api.get_bounds().then((b) => { base = b; });
        const onMove = (ev) => {
          if (!base) return;
          window.pywebview.api.set_bounds(base.x + (ev.screenX - sx), base.y + (ev.screenY - sy), base.width, base.height);
        };
        const onUp = () => { window.removeEventListener('mousemove', onMove); window.removeEventListener('mouseup', onUp); };
        window.addEventListener('mousemove', onMove);
        window.addEventListener('mouseup', onUp);
      }
    });

    poll();
    setInterval(poll, 400);
    // pywebview's initial window size can differ from what we ask for — snap to the
    // exact collapsed height once the page is up (set_bounds works precisely).
    setTimeout(() => applyWindowHeight(true), 350);
    requestAnimationFrame(function loop() { render(); requestAnimationFrame(loop); });
  });
})();
