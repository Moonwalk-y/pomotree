/* Focus view: pomodoro ring, context (subject / task / note), today's log */
(function () {
  const { $, esc, mmss, minutes } = UI;
  const C = 2 * Math.PI * 140; // ring circumference
  let noteTimer = null;
  let rafOn = false;
  let lastCtxKey = '';
  let lastTimeTxt = '';
  let lastChipsKey = '';
  let lastTasksKey = '';
  let lastDotsKey = '';
  let lastToggleStatus = '';
  let lastStateTxt = '';

  function nowServer() { return Date.now() / 1000 - S.clockSkew; }

  function remainingNow() {
    const t = S.timer;
    if (!t) return 25 * 60;
    if (t.status === 'running' && t.end_at) return Math.max(0, t.end_at - nowServer());
    return Math.max(0, t.remaining);
  }

  function modeLabel(t) {
    if (t.mode === 'short') return '短休息';
    if (t.mode === 'long') return '长休息';
    return '专注';
  }

  function stateLabel(t) {
    if (t.status === 'paused') return '已暂停';
    if (t.status === 'running') return t.mode === 'focus' ? '专注中' : '休息中';
    if (t.mode === 'focus') return '准备开始';
    return t.mode === 'short' ? '休息一下' : '长休息';
  }

  // ---------- render static parts (mode / dots / ctx) ----------
  function setTimer(t) {
    S.timer = t;
    if (!t) return;
    const card = $('#timerCard');
    const isBreak = t.mode !== 'focus';
    card.classList.toggle('break', isBreak);
    const pill = $('#modePill');
    pill.classList.toggle('break', isBreak);
    pill.classList.toggle('running', t.status === 'running');
    $('#modeLabel').textContent = modeLabel(t);

    const mb = $('#monitorBadge');
    if (mb) mb.hidden = !t.monitoring;

    // cycle dots (rebuild only when they actually change)
    const le = Math.max(1, t.long_every || 4);
    const done = (t.cycle > 0 && t.cycle % le === 0) ? le : t.cycle % le;
    const dotsKey = `${le}:${done}:${isBreak}`;
    if (dotsKey !== lastDotsKey) {
      lastDotsKey = dotsKey;
      let dots = '';
      for (let i = 0; i < le; i++) {
        const on = i < done;
        const cur = !isBreak && i === done;
        dots += `<i class="cd${on ? ' on' : ''}${cur ? ' cur' : ''}"><svg viewBox="0 0 24 24"><path d="M12 1.5C6.6 7.4 5 14 12 22.5C19 14 17.4 7.4 12 1.5Z"/></svg></i>`;
      }
      $('#cycleDots').innerHTML = dots;
      $('#cycleDots').title = `本轮已完成 ${done}/${le} 个番茄`;
    }

    // toggle button icon (only on status change; static icons live in init)
    if (t.status !== lastToggleStatus) {
      lastToggleStatus = t.status;
      $('#btnToggle').innerHTML = t.status === 'running' ? ic('pause') : ic('play');
      $('#btnToggle').title = t.status === 'running' ? '暂停 (空格)' : '开始 (空格)';
    }

    // context widgets
    renderSubjectChips();
    renderTaskSelect();
    const ta = $('#noteInput');
    const ctxKey = JSON.stringify(t.ctx);
    if (ctxKey !== lastCtxKey && document.activeElement !== ta) {
      ta.value = t.ctx.note || '';
    }
    lastCtxKey = ctxKey;

    $('#ringProg').setAttribute('stroke', isBreak ? 'url(#ringGradBreak)' : 'url(#ringGrad)');
    paint();
  }

  function paint() {
    const t = S.timer;
    if (!t) return;
    const rem = remainingNow();
    const total = Math.max(1, t.duration);
    const frac = Math.min(1, Math.max(0, 1 - rem / total));
    const timeTxt = mmss(rem);
    if (timeTxt !== lastTimeTxt) {
      lastTimeTxt = timeTxt;
      const [mm, ss] = timeTxt.split(':');
      $('#timeText').innerHTML = `<span class="t-mm">${mm}</span><span class="t-ss">:${ss}</span>`;
    }
    const stTxt = stateLabel(t);
    if (stTxt !== lastStateTxt) {
      lastStateTxt = stTxt;
      $('#stateText').textContent = stTxt;
    }
    const ring = $('#ringProg');
    ring.style.strokeDashoffset = (C * (1 - frac)).toFixed(1);
    const title = `${mmss(rem)} · ${modeLabel(t)} — 番茄树`;
    if (document.title !== title) document.title = title;
  }

  function loop() {
    if (!rafOn) return;
    paint();
    requestAnimationFrame(loop);
  }

  function startLoop() {
    if (rafOn) return;
    rafOn = true;
    requestAnimationFrame(loop);
  }

  // ---------- subject chips / task select ----------
  function renderSubjectChips() {
    const host = $('#subjectChips');
    if (!host) return;
    const cur = S.timer?.ctx?.subject_id;
    const key = `${cur}|` + S.subjects.map((s) => `${s.id}:${s.name}:${s.color}`).join(',');
    if (key === lastChipsKey) return;
    lastChipsKey = key;
    host.innerHTML = S.subjects.map((s) =>
      `<button class="chip${s.id === cur ? ' active' : ''}" data-sid="${s.id}" style="--c:${esc(s.color)}"><i class="dot"></i>${esc(s.name)}</button>`
    ).join('') + `<button class="chip" data-add="1" title="新建学科">＋</button>`;
  }

  function renderTaskSelect(force) {
    const sel = $('#taskSelect');
    if (!sel) return;
    const cur = S.timer?.ctx?.task_id || '';
    const key = `${cur}|` + S.tasks.map((t) => `${t.id}:${t.title}:${t.status}`).join(',');
    if (!force && key === lastTasksKey) return;
    if (!force && document.activeElement === sel) {
      // user is browsing the dropdown: don't rebuild it under their cursor
      if (sel.value !== (cur ? String(cur) : '')) sel.value = cur ? String(cur) : '';
      return;
    }
    lastTasksKey = key;
    const opts = ['<option value="">不关联任务</option>'];
    const open = S.tasks.filter((t) => t.status !== 'done');
    const done = S.tasks.filter((t) => t.status === 'done');
    open.forEach((t) => opts.push(`<option value="${t.id}">${esc(t.title)}</option>`));
    if (done.length) {
      opts.push('<optgroup label="已完成">');
      done.slice(0, 12).forEach((t) => opts.push(`<option value="${t.id}">${esc(t.title)}</option>`));
      opts.push('</optgroup>');
    }
    sel.innerHTML = opts.join('');
    sel.value = cur ? String(cur) : '';
    if (cur && sel.value !== String(cur)) {
      sel.value = '';
      const o = document.createElement('option');
      o.value = String(cur); o.textContent = S.timer?.ctx?.task_title || '当前任务';
      sel.appendChild(o); sel.value = String(cur);
    }
  }

  async function pushContext(patch) {
    try {
      const res = await api.post('/timer/context', patch);
      S.timer = res.timer;
      lastCtxKey = JSON.stringify(S.timer.ctx);
      renderSubjectChips();
      renderTaskSelect(true);
      const saved = $('#ctxSaved');
      saved.textContent = '已保存';
      saved.classList.add('show');
      clearTimeout(saved._t);
      saved._t = setTimeout(() => saved.classList.remove('show'), 1400);
    } catch (e) {
      UI.toast(e.message, 'err');
    }
  }

  // ---------- today's list ----------
  function renderToday() {
    const host = $('#todayList');
    if (!host) return;
    const list = S.todaySessions || [];
    $('#todayCount').textContent = list.length ? `${list.length} 段 · ${minutes(S.today.sec)} 分钟` : '';
    if (!list.length) {
      host.innerHTML = `<div class="empty"><b>今天还没有记录</b>点中间的圆钮开始第一个番茄，学完会自动出现在这里</div>`;
      $('#todayCount').textContent = '';
      return;
    }
    host.innerHTML = list.map((s) => {
      const firstLine = (s.note || '').split('\n').map((x) => x.replace(/^[#\-\s]+/, '').trim()).filter(Boolean)[0] || '';
      const title = s.task_title || s.subject_name || '专注';
      const partial = s.status === 'partial';
      return `<div class="today-item${partial ? ' partial' : ''}" data-id="${s.id}">
        <span class="ti-time">${esc((s.started_at || '').slice(11, 16))}</span>
        <div class="ti-main">
          <div class="ti-title"><i class="dot" style="background:${esc(s.subject_color || '#888')}"></i>${esc(title)}</div>
          <div class="ti-note">${esc(firstLine || (s.source === 'manual' ? s.subject_name : '没有记录内容'))}</div>
        </div>
        <span class="ti-dur">${minutes(s.elapsed_sec)}′</span>
      </div>`;
    }).join('');
  }

  // ---------- goal progress ----------
  function renderGoal() {
    const sec = S.today.sec || 0;
    const goalMin = S.today.goal_min || 120;
    $('#goalText').textContent = `${minutes(sec)} / ${goalMin} 分钟`;
    const pct = Math.min(100, (sec / (goalMin * 60)) * 100);
    const bar = $('#goalBar');
    bar.style.width = pct.toFixed(1) + '%';
    bar.parentElement.classList.toggle('done', pct >= 100);
    bar.parentElement.classList.toggle('zero', pct <= 0.05);
    $('#miniTodayText').textContent = `今日 ${minutes(sec)} 分钟`;
  }

  // ---------- events ----------
  function onEvents(events) {
    (events || []).forEach((ev) => {
      if (ev.type === 'phase_done') {
        if (ev.finished === 'focus') {
          const mins = Math.round((ev.duration || S.timer?.duration || 1500) / 60);
          const nextTxt = ev.next === 'long' ? `长休息 ${S.settings.long_min} 分钟` : `休息 ${S.settings.short_min} 分钟`;
          UI.toast(`完成一个番茄（${mins} 分钟）· ${nextTxt}`, 'ok', 4200);
          flashTitle();
        } else {
          UI.toast('休息结束，准备开始下一个番茄', 'info', 3600);
          flashTitle();
        }
      } else if (ev.type === 'abandoned') {
        UI.toast('已放弃本次专注' + (ev.session_id ? '，已记录学过的部分' : ''), 'info');
      }
    });
  }

  let flashT = null;
  function flashTitle() {
    const base = '番茄树 · PomoTree';
    let n = 0;
    clearInterval(flashT);
    flashT = setInterval(() => {
      n++;
      document.title = n % 2 ? '⏰ 时间到！' : base;
      if (n > 14) { clearInterval(flashT); paint(); }
    }, 700);
  }


  // ---------- completion card: 学习内容 -> AI 详细笔记 ----------
  let summaryRendered = null;
  let summaryDismissed = null;

  function renderSummary() {
    const host = $('#summaryHost');
    if (!host) return;
    const p = S.pendingSummary;
    const side = host.parentElement;
    const setSide = (on) => { if (side) side.classList.toggle('has-summary', on); };
    if (!p || p.id === summaryDismissed) {
      if (host.innerHTML) host.innerHTML = '';
      summaryRendered = null;
      setSide(false);
      return;
    }
    setSide(true);
    const st = p.ai_state || '';
    const key = `${p.id}:${st}:${(p.ai_error || '').slice(0, 40)}`;
    if (summaryRendered === key && host.innerHTML) return;
    summaryRendered = key;
    const mins = Math.round((p.elapsed_sec || 0) / 60);
    const running = st === 'running';
    const failed = st === 'error';
    const note = (p.note || '').replace(/\s+/g, ' ').trim();
    const reading = UI.isReading(p.subject_name || '');
    host.innerHTML = `<div class="card sum-card">
      <div class="sum-head">
        <span class="sum-badge">${ic('check')}刚刚完成</span>
        <span class="sum-meta">${mins} 分钟 · ${esc(p.subject_name || '未分类')}${p.task_title ? ' · ' + esc(p.task_title) : ''}</span>
        <button class="icon-mini" id="sumSkip" title="关闭，不再生成">${ic('x')}</button>
      </div>
      <div class="sum-title-row">
        <div class="sum-title">${running ? (reading ? '正在整理原笔记…' : 'AI 正在把学习内容整理成笔记…') : failed ? '笔记没生成成功' : (reading ? '保存这次的原笔记（不做 AI 扩写）' : '用这次的学习内容生成笔记')}</div>
        <select class="select sum-subj" id="sumSubj" title="记到哪个学科">${S.subjects.map((x) => `<option value="${x.id}"${x.id === p.subject_id ? ' selected' : ''}>${esc(x.name)}</option>`).join('')}</select>
      </div>
      <div class="sum-note">${esc(note.slice(0, 160))}${note.length > 160 ? '…' : ''}</div>
      ${p.focus_score != null ? `<div class="sum-focus">专注度 <b>${p.focus_score}</b>/100 · 相关 ${p.focus_on_task_pct}% · 离题 ${p.focus_drift_count} 次<button class="btn ghost sm" id="sumFocus">查看报告</button></div>` : ''}
      <div class="sum-row">
        <div class="sum-hint" id="sumHint">${running ? (reading ? '马上就好' : '通常半分钟到两分钟，好了会提示') : failed ? esc((p.ai_error || '生成失败').slice(0, 90)) : (reading ? '阅读/读书类不调用 AI，原笔记整理后直接存进知识树' : '点「生成笔记」用这段学习内容生成详细笔记')}</div>
        <button class="btn ${failed ? 'primary' : 'ghost'} sm" id="sumGo"${running ? ' disabled' : ''}>${running ? '生成中…' : failed ? '↻ 重试' : (reading ? '✦ 保存原笔记' : '✦ 生成笔记')}</button>
      </div>
    </div>`;
    host.querySelector('#sumSkip').onclick = dismissSummary;
    const subjSel = host.querySelector('#sumSubj');
    subjSel.onchange = async () => {
      try {
        await api.patch(`/sessions/${p.id}`, { subject_id: Number(subjSel.value) });
        p.subject_id = Number(subjSel.value);
        const sub = S.subjects.find((x) => x.id === p.subject_id);
        if (sub) p.subject_name = sub.name;
        summaryRendered = null;
        renderSummary();
        bus.emit('dataChanged');
      } catch (e) { UI.toast(e.message, 'err'); }
    };
    host.querySelector('#sumGo').onclick = runSummaryGen;
    const sf = host.querySelector('#sumFocus');
    if (sf) sf.onclick = () => openFocusReport(p.id);
  }

  async function dismissSummary() {
    const p = S.pendingSummary;
    if (!p) return;
    summaryDismissed = p.id;
    S.pendingSummary = null;
    renderSummary();
    try { await api.post(`/sessions/${p.id}/notes/dismiss`); } catch (e) { /* ignore */ }
    bus.emit('dataChanged');
  }

  async function runSummaryGen() {
    const p = S.pendingSummary;
    if (!p) return;
    const btn = $('#sumGo');
    const reading = UI.isReading(p.subject_name || '');
    if (btn) { btn.disabled = true; btn.textContent = reading ? '保存中…' : '生成中…'; }
    if ($('#sumHint')) $('#sumHint').textContent = reading ? '正在整理原笔记…' : 'AI 正在按主题逐个写笔记，通常半分钟到两分钟…';
    p.ai_state = 'running';
    try {
      const r = await api.post(`/sessions/${p.id}/notes`, {});
      if (!r.ok) throw new Error(r.error || '生成失败');
      summaryDismissed = p.id; S.pendingSummary = null; renderSummary();
      UI.toast(`${r.raw ? '已保存原笔记' : '已生成笔记'}：${(r.topics || []).join('、')}`, 'ok', 3600);
      bus.emit('dataChanged');
    } catch (e) {
      p.ai_state = 'error'; p.ai_error = e.message;
      summaryRendered = null;
      renderSummary();
      UI.toast(e.message, 'err', 4200);
    }
  }

  // ---------- session detail modal ----------
  function sessionModal(s) {
    const subjOpts = S.subjects.map((x) => `<option value="${x.id}"${x.id === s.subject_id ? ' selected' : ''}>${esc(x.name)}</option>`).join('');
    const st = s.ai_state || '';
    const isRead = () => UI.isReading((S.subjects.find((x) => x.id === Number((document.querySelector('#smSubj') || {}).value)) || {}).name || s.subject_name || '');
    const hint = () => {
      if (isRead()) return '阅读/读书类：原笔记直接整理保存，不调用 AI 扩写';
      return st === 'done' ? '这篇学习内容已经生成过笔记；改了内容可以点「生成笔记」重新生成'
        : st === 'error' ? `上次生成失败：${(s.ai_error || '').slice(0, 80)}`
        : st === 'running' ? 'AI 正在生成笔记…'
        : '';
    };
    UI.openModal({
      title: `${UI.dayLabel(s.date)} ${(s.started_at || '').slice(11, 16)} · ${Math.round((s.elapsed_sec || 0) / 60)} 分钟`,
      width: 580,
      body: `<div class="settings-grid">
          <div class="set-field full"><label>学科</label><select class="select" id="smSubj">${subjOpts}</select></div>
          <div class="set-field full">
            <label>学习内容 <span class="hint" id="smNoteHint">${UI.isReading(s.subject_name || '') ? '阅读/读书类：原笔记直接整理保存，不调用 AI 扩写' : 'AI 按这段内容生成详细笔记：写关键词、摘抄原文、记下不懂的问题都可以'}</span></label>
            <textarea class="input" id="smNote" rows="7" style="resize:vertical">${esc(s.note || '')}</textarea>
            <div class="hint" id="smAiHint" style="margin-top:6px">${esc(hint())}</div>
          </div>
        </div>`,
      footer: `<button class="btn ghost" id="smObs">在 Obsidian 打开当天日志</button><button class="btn ghost" id="smFocus">专注度报告</button><span style="flex:1"></span><button class="btn ghost" data-act="no">关闭</button><button class="btn ghost" data-act="ok">保存</button><button class="btn ai" id="smExpand">${UI.isReading(s.subject_name || '') ? '✦ 保存原笔记' : '✦ 生成笔记'}</button>`,
      onMount(mask, close) {
        const saveNote = async () => {
          await api.patch(`/sessions/${s.id}`, {
            subject_id: Number(mask.querySelector('#smSubj').value),
            note: mask.querySelector('#smNote').value,
          });
        };
        const subSel = mask.querySelector('#smSubj');
        subSel.onchange = () => {
          const rd = UI.isReading((S.subjects.find((x) => x.id === Number(subSel.value)) || {}).name || '');
          mask.querySelector('#smNoteHint').textContent = rd ? '阅读/读书类：原笔记直接整理保存，不调用 AI 扩写' : 'AI 按这段内容生成详细笔记：写关键词、摘抄原文、记下不懂的问题都可以';
          mask.querySelector('#smAiHint').textContent = hint();
          const b = mask.querySelector('#smExpand');
          if (!b.disabled) b.textContent = rd ? '✦ 保存原笔记' : '✦ 生成笔记';
        };
        mask.querySelector('[data-act="no"]').onclick = close;
        mask.querySelector('[data-act="ok"]').onclick = async () => {
          try { await saveNote(); close(); UI.toast('已保存', 'ok'); bus.emit('dataChanged'); } catch (e) { UI.toast(e.message, 'err'); }
        };
        mask.querySelector('#smExpand').onclick = async (ev) => {
          const b = ev.currentTarget;
          const note = mask.querySelector('#smNote').value.trim();
          if (!note) { UI.toast('先写点学习内容（关键词 / 原文 / 问题都行）', 'info'); return; }
          const rd = isRead();
          b.disabled = true; b.textContent = rd ? '保存中…' : '生成中…';
          mask.querySelector('#smAiHint').textContent = rd ? '正在整理原笔记…' : 'AI 正在按主题逐个写笔记，通常半分钟到两分钟…';
          try {
            await saveNote();
            const r = await api.post(`/sessions/${s.id}/notes`, {});
            if (!r.ok) throw new Error(r.error || '生成失败');
            close();
            UI.toast(`${r.raw ? '已保存原笔记' : '已生成笔记'}：${(r.topics || []).join('、')}`, 'ok', 3600);
            bus.emit('dataChanged');
          } catch (e) {
            b.disabled = false; b.textContent = rd ? '✦ 保存原笔记' : '✦ 生成笔记';
            mask.querySelector('#smAiHint').textContent = e.message;
            UI.toast(e.message, 'err', 4200);
          }
        };
        mask.querySelector('#smObs').onclick = async () => {
          try {
            const r = await api.post('/obsidian/open', { path: `日志/${s.date}.md` });
            if (!r.ok) UI.toast('没能打开 Obsidian：先在设置里填对仓库路径并同步一次', 'err', 3600);
          } catch (e) { UI.toast(e.message, 'err'); }
        };
        mask.querySelector('#smFocus').onclick = () => openFocusReport(s.id);
      },
    });
  }

  // ---------- focus report (M1) ----------
  function focusReportModal(rep) {
    if (!rep) { UI.toast('这次专注没有屏幕记录（可能未开启「专注度监控」）', 'info', 3200); return; }
    const cats = rep.categories || {};
    const total = rep.tracked_sec || 0;
    const pct = (n) => total ? Math.round((n || 0) / total * 100) : 0;
    const catLabel = { study: '学习', drift: '离题', privacy: '聊天', other: '其他' };
    const apps = (rep.apps || []).slice(0, 12).map((a) =>
      `<tr><td>${esc(a.app)}</td><td>${esc(catLabel[a.category] || a.category)}</td><td>${mmss(a.sec || 0)}</td><td>${pct(a.sec)}%</td></tr>`).join('');
    const drifts = (rep.drifts || []).map((d) =>
      `<li><b>${esc(d.app)}</b> · ${mmss(d.sec || 0)}${d.title_sample ? ' · ' + esc(d.title_sample) : ''}</li>`).join('')
      || '<li>没有离题，全程在线 👍</li>';
    const sugg = (rep.suggestions || []).map((x) => `<li>${esc(x)}</li>`).join('');
    const bars = [['study', '学习'], ['drift', '离题'], ['privacy', '聊天'], ['other', '其他']].map(([k, lab]) =>
      `<div class="fr-bar"><span>${lab}</span><div class="fr-track"><i class="fr-${k}" style="width:${pct(cats[k])}%"></i></div><b>${pct(cats[k])}%</b></div>`).join('');
    UI.openModal({
      title: '专注度报告', width: 560,
      body: `
        <div class="fr-score">
          <div class="fr-num">${rep.score || 0}<span>/100</span></div>
          <div class="fr-sub">任务相关 ${rep.on_task_pct || 0}% · 离题 ${rep.drift_count || 0} 次 · 追踪 ${mmss(total)} / ${mmss(rep.duration_sec || 0)}</div>
        </div>
        <div class="fr-bars">${bars}</div>
        <div class="settings-section">离题片段</div>
        <ul class="fr-list">${drifts}</ul>
        <div class="settings-section">应用用时</div>
        <table class="fr-table"><thead><tr><th>应用</th><th>类别</th><th>用时</th><th>占比</th></tr></thead>
          <tbody>${apps || '<tr><td colspan="4">无记录</td></tr>'}</tbody></table>
        <div class="settings-section">建议</div>
        <ul class="fr-list">${sugg}</ul>
        <div class="hint" style="margin-top:12px">报告只存在本机数据库，不含截图、不上传。窗口标题仅用于判断是否离题。</div>`,
      footer: `<button class="btn ghost" data-act="no">关闭</button>`,
      onMount(mask, close) { mask.querySelector('[data-act="no"]').onclick = close; },
    });
  }

  async function openFocusReport(sid) {
    try {
      const r = await api.get(`/focus/report?session_id=${sid}`);
      focusReportModal(r.report);
    } catch (e) { UI.toast(e.message, 'err'); }
  }

  // ---------- init ----------
  function init() {
    $('#btnReset').innerHTML = ic('reset');
    $('#btnSkip').innerHTML = ic('skip');
    $('#ringProg').style.strokeDasharray = C.toFixed(1);
    $('#btnToggle').onclick = async () => {
      try {
        const r = await api.post('/timer/toggle');
        setTimer(r.timer);
        if (r.timer.status === 'running') startLoop();
      } catch (e) { UI.toast(e.message, 'err'); }
    };
    $('#btnSkip').onclick = async () => {
      try { const r = await api.post('/timer/skip'); setTimer(r.timer); bus.emit('reloadToday'); } catch (e) { UI.toast(e.message, 'err'); }
    };
    $('#btnReset').onclick = async () => {
      const t = S.timer;
      if (!t || t.status === 'idle') return;
      if (t.mode === 'focus' && t.elapsed > 60) {
        const ok = await UI.confirmDialog({ title: '放弃这一次专注？', text: `已经专注了 ${Math.round(t.elapsed / 60)} 分钟，会被记为「部分完成」保存在今日记录里。`, okText: '放弃', danger: true });
        if (!ok) return;
      }
      try { const r = await api.post('/timer/reset'); setTimer(r.timer); bus.emit('reloadToday'); } catch (e) { UI.toast(e.message, 'err'); }
    };
    $('#subjectChips').addEventListener('click', async (e) => {
      const btn = e.target.closest('.chip');
      if (!btn) return;
      if (btn.dataset.add) return addSubjectPrompt();
      pushContext({ subject_id: Number(btn.dataset.sid) });
    });
    $('#taskSelect').addEventListener('change', (e) => {
      const v = e.target.value;
      pushContext({ task_id: v ? Number(v) : null });
    });
    const ta = $('#noteInput');
    ta.addEventListener('input', () => {
      clearTimeout(noteTimer);
      noteTimer = setTimeout(() => pushContext({ note: ta.value }), 650);
    });
    ta.addEventListener('blur', () => { clearTimeout(noteTimer); pushContext({ note: ta.value }); });
    $('#todayList').addEventListener('click', (e) => {
      const item = e.target.closest('.today-item');
      if (!item) return;
      const s = (S.todaySessions || []).find((x) => String(x.id) === item.dataset.id);
      if (s) sessionModal(s);
    });
    startLoop();
  }

  function addSubjectPrompt() {
    UI.openModal({
      title: '新建学科',
      width: 400,
      body: `<div class="settings-grid">
          <div class="set-field full"><label>名称</label><input class="input" id="nsName" maxlength="24" placeholder="例如：计算机网络"></div>
          <div class="set-field full"><label>颜色</label><input type="color" id="nsColor" value="#5b9dff" style="width:64px;height:36px;padding:2px;background:none;border:1px solid var(--border,#333);border-radius:8px;cursor:pointer"></div>
        </div>`,
      footer: `<button class="btn ghost" data-act="no">取消</button><button class="btn primary" id="nsGo">创建</button>`,
      onMount(mask, close) {
        const nameInput = mask.querySelector('#nsName');
        nameInput.focus();
        const create = async () => {
          const name = nameInput.value.trim();
          if (!name) { UI.toast('先给学科起个名字', 'info'); nameInput.focus(); return; }
          const btn = mask.querySelector('#nsGo');
          btn.disabled = true;
          try {
            const r = await api.post('/subjects', { name, color: mask.querySelector('#nsColor').value });
            const all = await api.get('/subjects');
            S.subjects = all.subjects;
            close();
            await pushContext({ subject_id: r.subject.id });
            UI.toast(`已添加学科「${r.subject.name}」`, 'ok');
          } catch (e) {
            btn.disabled = false;
            UI.toast(e.message, 'err');
          }
        };
        mask.querySelector('[data-act="no"]').onclick = close;
        mask.querySelector('#nsGo').onclick = create;
        nameInput.addEventListener('keydown', (e) => { if (e.key === 'Enter') create(); });
      },
    });
  }

  window.Timer = { init, setTimer, paint, renderToday, renderGoal, renderSummary, renderSubjectChips, renderTaskSelect, onEvents, startLoop, remainingNow, openFocusReport };
})();
