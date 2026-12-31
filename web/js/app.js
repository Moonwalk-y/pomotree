/* App shell: boot, routing, polling, titlebar, settings, desktop integration */
(function () {
  const { $, $$, esc } = UI;
  const POLL_MS = 500;
  let pollBusy = false;
  let ready = false;
  let lastPendKey = null;     // `${id}:${ai_state}` of the completion card last rendered
  let lastJobKey = null;      // `${sid}:${state}:${at}` of the last AI note job seen (null until first poll)

  const MIN_W = 1000, MIN_H = 660;

  // ---------------- theme: 深夜 / 白天 / 流浪地球·MOSS ----------------
  const THEMES = ['dark', 'light', 'moss'];
  const THEME_META = {
    dark:  { name: '深夜', next: 'light', icon: 'sun',  tip: '外观：深夜 → 白天' },
    light: { name: '白天', next: 'moss',  icon: 'moss', tip: '外观：白天 → 流浪地球 · MOSS' },
    moss:  { name: '流浪地球 · MOSS', next: 'dark', icon: 'moon', tip: '外观：MOSS → 深夜' },
  };
  function normTheme(t) { return THEMES.includes(t) ? t : 'dark'; }

  // ---------------- 完成提示音（三选一） ----------------
  const SOUND_STYLES = ['harp', 'wood', 'wind'];
  let chimeAudio = null;
  function playChime(style, kind) {
    try {
      if (chimeAudio) { chimeAudio.pause(); chimeAudio = null; }
      chimeAudio = new Audio(`assets/chime_${style}${kind ? '_' + kind : ''}.wav`);
      const p = chimeAudio.play();
      if (p && p.catch) p.catch(() => {});
    } catch (e) { /* ignore */ }
  }

  function applyTheme(t) {
    t = normTheme(t);
    document.documentElement.setAttribute('data-theme', t);
    const m = THEME_META[t];
    $('#btnTheme').innerHTML = ic(m.icon);
    $('#btnTheme').title = m.tip;
  }

  async function setTheme(t) {
    t = normTheme(t);
    S.settings.theme = t;
    applyTheme(t);
    $$('.theme-pick .tp').forEach((b) => b.classList.toggle('active', b.dataset.t === t));
    try { await api.post('/settings', { theme: t }); } catch (e) { /* ignore */ }
  }

  async function toggleTheme() {
    await setTheme(THEME_META[normTheme(S.settings.theme)].next);
  }

  // ---------------- routing ----------------
  function switchView(name) {
    if (!['focus', 'stats', 'tasks', 'knowledge'].includes(name)) return;
    S.view = name;
    $$('.view').forEach((v) => v.classList.toggle('active', v.dataset.view === name));
    $$('#nav .tab').forEach((t) => t.classList.toggle('active', t.dataset.view === name));
    if (name === 'stats') Stats.load();
    if (name === 'tasks') Tasks.load();
    if (name === 'knowledge') Knowledge.load();
    if (name === 'focus') Timer.paint();
  }

  // ---------------- data reloads ----------------
  async function loadToday() {
    try {
      const r = await api.get(`/sessions?date=${UI.todayISO()}&limit=100`);
      S.todaySessions = (r.sessions || []).slice().reverse();
      Timer.renderToday();
    } catch (e) { /* ignore */ }
  }

  async function refreshLists() {
    try {
      const [subs, tasks, goals] = await Promise.all([api.get('/subjects'), api.get('/tasks'), api.get('/goals')]);
      S.subjects = subs.subjects; S.tasks = tasks.tasks; S.goals = goals.goals;
      Timer.renderSubjectChips();
      Timer.renderTaskSelect();
      if (S.view === 'tasks') Tasks.render();
    } catch (e) { /* ignore */ }
  }

  function onDataChanged() {
    loadToday();
    if (S.timer) {
      Timer.setTimer(S.timer);
      Timer.renderGoal();
      Timer.renderSummary();
    }
    refreshLists();
    if (S.view === 'stats') Stats.load();
    if (S.view === 'knowledge') Knowledge.load();
  }

  // ---------------- polling ----------------
  async function poll() {
    if (pollBusy || !ready) return;
    pollBusy = true;
    try {
      const data = await api.get('/state?ev=' + S.evId);
      S.clockSkew = Date.now() / 1000 - data.server_time;
      S.today = data.today;
      S.evId = data.timer.ev_id;
      Timer.setTimer(data.timer);
      Timer.renderGoal();
      const pend = data.pending_summary || null;
      const pkey = pend ? `${pend.id}:${pend.ai_state || ''}:${(pend.ai_error || '').slice(0, 60)}` : null;
      if (pkey !== lastPendKey) {
        lastPendKey = pkey;
        S.pendingSummary = pend;
        Timer.renderSummary();
      }
      // AI note job (auto-generated after a pomodoro ends): toast + refresh when it finishes
      const job = data.notes_job || null;
      const jkey = job ? `${job.sid}:${job.state}:${job.at || ''}` : null;
      if (lastJobKey === null) {
        lastJobKey = jkey;           // first poll after launch: don't toast about an old job
      } else if (jkey && jkey !== lastJobKey) {
        lastJobKey = jkey;
        if (job.state === 'done') {
          UI.toast(`${job.raw ? '原笔记已保存' : 'AI 笔记已生成'}：${(job.topics || []).join('、') || '完成'}`, 'ok', 4000);
          loadToday(); refreshLists();
          if (S.view === 'knowledge') Knowledge.load();
        } else if (job.state === 'error') {
          UI.toast(`AI 笔记生成失败：${(job.error || '').slice(0, 60)}`, 'err', 4600);
        }
      }
      if (data.events && data.events.length) {
        Timer.onEvents(data.events);
        loadToday();
        refreshLists();
        if (S.view === 'stats') Stats.load();
        if (S.view === 'knowledge') Knowledge.load();
      }
    } catch (e) { /* server hiccup — retry next tick */ }
    pollBusy = false;
  }

  // ---------------- settings modal ----------------
  function settingsModal() {
    const s = S.settings;
    const sw = (id, label, desc, checked) => `
      <label class="switch"><input type="checkbox" id="${id}" ${checked ? 'checked' : ''}><span class="track"></span><span>${label}</span></label>`;
    UI.openModal({
      title: '设置', width: 600,
      body: `
        <div class="settings-section">外观</div>
        <div class="theme-pick">
          <button class="tp${normTheme(s.theme) === 'dark' ? ' active' : ''}" data-t="dark"><i class="sw"></i><span><b>深夜</b><small>深夜书房 · 暖台灯</small></span></button>
          <button class="tp${normTheme(s.theme) === 'light' ? ' active' : ''}" data-t="light"><i class="sw"></i><span><b>白天</b><small>瑞士网格 · 印刷海报</small></span></button>
          <button class="tp${normTheme(s.theme) === 'moss' ? ' active' : ''}" data-t="moss"><i class="sw"></i><span><b>流浪地球 · MOSS</b><small>石墨控制台 · 信号红</small></span></button>
        </div>
        <div class="settings-section">番茄钟节奏</div>
        <div class="settings-grid">
          <div class="set-field"><label>专注时长</label><div class="set-row"><input class="input" type="number" id="setFocus" min="1" max="180" value="${s.focus_min}"><span>分钟</span></div></div>
          <div class="set-field"><label>每几轮番茄后长休息</label><div class="set-row"><input class="input" type="number" id="setEvery" min="1" max="12" value="${s.long_every}"><span>轮</span></div></div>
          <div class="set-field"><label>短休息</label><div class="set-row"><input class="input" type="number" id="setShort" min="1" max="60" value="${s.short_min}"><span>分钟</span></div></div>
          <div class="set-field"><label>长休息</label><div class="set-row"><input class="input" type="number" id="setLong" min="1" max="60" value="${s.long_min}"><span>分钟</span></div></div>
          <div class="set-field"><label>每日目标</label><div class="set-row"><input class="input" type="number" id="setGoal" min="10" max="900" value="${s.daily_goal_min}"><span>分钟</span></div></div>
        </div>
        <div class="settings-section">行为</div>
        <div class="switch-list">
          ${sw('setAutoBreak', '专注结束自动开始休息', '', s.auto_start_break)}
          ${sw('setAutoFocus', '休息结束自动开始专注', '', s.auto_start_focus)}
          ${sw('setSound', '完成时播放提示音', '', s.sound)}
          ${sw('setNotify', '桌面弹窗提醒', '', s.notify)}
          ${sw('setHotkey', '全局快捷键 Ctrl+Alt+P 开始/暂停', '', s.hotkey_enabled)}
          ${sw('setFloat', '显示悬浮小窗', '', s.float_enabled)}
          ${sw('setKeywordAi', '专注结束后自动用 AI 生成详细笔记', '', s.keyword_ai)}
        </div>
        <div class="settings-section">专注度监控（实验）</div>
        <div class="switch-list">
          ${sw('setFocusMonitor', '专注时记录前台窗口，结束生成专注度报告', '', s.focus_monitor)}
        </div>
        <div class="settings-grid">
          <div class="set-field"><label>采样间隔</label><div class="set-row"><input class="input" type="number" id="setFocusPoll" min="2" max="60" value="${s.focus_poll_sec || 5}"><span>秒</span></div></div>
          <div class="set-field full"><div class="desc">开启后，专注期间每隔几秒记录一次当前前台窗口（应用名 + 标题），番茄结束生成专注度报告。只在本机分析，不截屏、不上传；微信 / QQ 等隐私窗口只计为「离开」，不记录内容。报告存本机数据库，默认关闭。</div></div>
        </div>
        <div class="settings-section">完成提示音</div>
        <div class="sound-pick">
          <button type="button" class="sp" data-s="harp"><b>竖琴</b><small>柔和拨弦 · 分解和弦</small></button>
          <button type="button" class="sp" data-s="wood"><b>木琴</b><small>温暖短促 · 木质敲击</small></button>
          <button type="button" class="sp" data-s="wind"><b>风铃</b><small>空灵轻响 · 带混响</small></button>
        </div>
        <div class="sound-try">
          <span class="desc">点音色可立即试听</span>
          <button type="button" class="btn ghost sm" id="setSoundTryBreak">▶ 试听「休息结束」铃声</button>
        </div>
        <div class="settings-section">AI 整理笔记（可选）</div>
        <div class="settings-grid">
          <div class="set-field"><label>接口地址（OpenAI 兼容）</label><input class="input" id="setAiBase" value="${esc(s.ai_base)}"></div>
          <div class="set-field"><label>模型</label><input class="input" id="setAiModel" value="${esc(s.ai_model)}"></div>
          <div class="set-field full"><label>API Key 环境变量名</label><input class="input" id="setAiKey" value="${esc(s.ai_key_env)}"><div class="desc">会读这个环境变量，或 ~/AppData/Local/hermes/.env 里的同名项</div></div>
          <div class="set-field full">
            ${sw('setAiThink', '思考模式（仅对阿里 Token Plan / DashScope 端点生效）', '', s.ai_thinking)}
            <div class="desc">关着更快更省，也不容易把 max_tokens 吃光导致空回复；只有需要强推理时才打开。</div>
          </div>
        </div>
        <div class="settings-section">Obsidian 联动</div>
        <div class="settings-grid">
          <div class="set-field"><label>仓库路径（vault 目录）</label><input class="input" id="setObsVault" value="${esc(s.obsidian_vault || '')}" placeholder="例如 D:\\Obsidian\\我的仓库"></div>
          <div class="set-field"><label>子文件夹（留空 = 仓库根目录）</label><input class="input" id="setObsFolder" value="${esc(s.obsidian_folder || '')}" placeholder="留空则直接写在仓库根目录"></div>
          <div class="set-field full">
            <div class="desc">同步会写入仓库里的 知识点/、学科/、日志/ 和「番茄树索引.md」（带 [[双向链接]]），只管理这几个目录，不动仓库里其他文件。</div>
            <div style="margin-top:10px;display:flex;align-items:center;gap:16px">
              ${sw('setObsAuto', '完成后自动同步', '', s.obsidian_auto)}
              <button class="btn ghost sm" id="setObsSync">${ic('download')} 立即同步</button>
            </div>
          </div>
        </div>
        <div class="settings-section">数据</div>
        <div class="set-field">
          <div class="desc">数据保存在本机：${esc(S.dataDir || 'data/pomotree.db')}（SQLite，随时可以备份这个文件）</div>
          <div style="margin-top:8px"><button class="btn ghost sm" id="setExport">${ic('download')} 导出全部数据 JSON</button></div>
        </div>`,
      footer: `<button class="btn ghost" data-act="no">取消</button><button class="btn primary" data-act="ok">保存设置</button>`,
      onMount(mask, close) {
        mask.querySelector('[data-act="no"]').onclick = close;
        mask.querySelector('#setExport').onclick = exportAll;
        mask.querySelectorAll('.theme-pick .tp').forEach((b) => { b.onclick = () => setTheme(b.dataset.t); });
        let pickedSound = SOUND_STYLES.includes(s.sound_style) ? s.sound_style : 'harp';
        const soundPick = mask.querySelector('.sound-pick');
        const markSound = () => soundPick.querySelectorAll('.sp').forEach((b) => b.classList.toggle('active', b.dataset.s === pickedSound));
        markSound();
        soundPick.querySelectorAll('.sp').forEach((b) => {
          b.onclick = () => { pickedSound = b.dataset.s; markSound(); playChime(pickedSound, ''); };
        });
        mask.querySelector('#setSoundTryBreak').onclick = () => playChime(pickedSound, 'break');
        mask.querySelector('#setObsSync').onclick = async (ev) => {
          const b = ev.currentTarget;
          const obs = {
            obsidian_vault: mask.querySelector('#setObsVault').value.trim(),
            obsidian_folder: mask.querySelector('#setObsFolder').value.trim(),
            obsidian_auto: mask.querySelector('#setObsAuto').checked,
          };
          b.disabled = true;
          try {
            const sr = await api.post('/settings', obs);
            S.settings.obsidian_vault = sr.settings.obsidian_vault;
            S.settings.obsidian_folder = sr.settings.obsidian_folder;
            S.settings.obsidian_auto = sr.settings.obsidian_auto;
            const r = await api.post('/obsidian/export');
            UI.toast(r.ok ? `已同步 ${r.files} 个文件到 ${r.dir}` : (r.error || '同步失败'), r.ok ? 'ok' : 'err', 4200);
          } catch (e) { UI.toast(e.message, 'err'); }
          b.disabled = false;
        };
        mask.querySelector('[data-act="ok"]').onclick = async () => {
          const num = (id) => Number(mask.querySelector('#' + id).value || 0);
          const chk = (id) => mask.querySelector('#' + id).checked;
          const obs = {
            obsidian_vault: mask.querySelector('#setObsVault').value.trim(),
            obsidian_folder: mask.querySelector('#setObsFolder').value.trim(),
            obsidian_auto: chk('setObsAuto'),
          };
          const patch = {
            focus_min: num('setFocus'), short_min: num('setShort'), long_min: num('setLong'),
            long_every: num('setEvery'), daily_goal_min: num('setGoal'),
            auto_start_break: chk('setAutoBreak'), auto_start_focus: chk('setAutoFocus'),
            sound: chk('setSound'), notify: chk('setNotify'), hotkey_enabled: chk('setHotkey'), float_enabled: chk('setFloat'),
            sound_style: pickedSound,
            keyword_ai: chk('setKeywordAi'),
            focus_monitor: chk('setFocusMonitor'), focus_poll_sec: num('setFocusPoll'),
            ai_base: mask.querySelector('#setAiBase').value.trim(), ai_model: mask.querySelector('#setAiModel').value.trim(),
            ai_key_env: mask.querySelector('#setAiKey').value.trim(),
            ai_thinking: chk('setAiThink'),
            ...obs,
          };
          if (patch.focus_min < 1 || patch.short_min < 1 || patch.long_min < 1) return UI.toast('时长至少 1 分钟', 'err');
          try {
            const r = await api.post('/settings', patch);
            S.settings = r.settings;
            close();
            UI.toast('设置已保存', 'ok');
            const st = await api.get('/state');
            S.timer = st.timer; S.today = st.today;
            Timer.setTimer(S.timer); Timer.renderGoal();
            if (S.pywebview && S.pywebview.float_set) S.pywebview.float_set(!!S.settings.float_enabled);
            if (S.settings.daily_goal_min && S.view === 'stats') Stats.load();
          } catch (e) { UI.toast(e.message, 'err'); }
        };
      },
    });
  }

  async function exportAll() {
    try {
      const data = await api.get('/export');
      const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' });
      const a = document.createElement('a');
      const d = new Date();
      const stamp = `${d.getFullYear()}${String(d.getMonth() + 1).padStart(2, '0')}${String(d.getDate()).padStart(2, '0')}`;
      a.href = URL.createObjectURL(blob);
      a.download = `pomotree-backup-${stamp}.json`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      UI.toast('已导出备份', 'ok');
    } catch (e) { UI.toast(e.message, 'err'); }
  }

  // ---------------- window / desktop integration ----------------
  function bindWindowControls() {
    $('#btnMin').onclick = () => S.pywebview && S.pywebview.win_ctl('minimize');
    $('#btnMax').onclick = async () => {
      if (!S.pywebview) return;
      const r = await S.pywebview.win_ctl('maximize');
      $('#btnMax').innerHTML = ic(r && r.maximized ? 'restore' : 'max');
    };
    $('#btnClose').onclick = () => S.pywebview ? S.pywebview.win_ctl('close') : window.close();
    $('#btnMin').innerHTML = ic('min');
    $('#btnMax').innerHTML = ic('max');
    $('#btnClose').innerHTML = ic('x');
  }

  function setupGraceful() {
    if (!S.pywebview) {
      document.body.classList.add('browser-mode');
      $('#btnFloat').onclick = () => window.open('/float', 'pomotree_float', 'width=360,height=140');
      return;
    }
    document.body.classList.remove('browser-mode');
    S.pywebview.float_show(!!S.settings.float_enabled);
    $('#btnFloat').onclick = () => S.pywebview.float_show('toggle');

    // ---- resize grips for the frameless window ----
    const app = $('#app');
    const dirs = ['n', 's', 'e', 'w', 'nw', 'ne', 'sw', 'se'];
    dirs.forEach((d) => {
      const g = document.createElement('div');
      g.className = 'grip ' + d;
      g.addEventListener('mousedown', async (e) => {
        if (e.button !== 0 || !S.pywebview) return;
        e.preventDefault();
        let b;
        try { b = await S.pywebview.get_bounds(); } catch (err) { return; }
        const start = { x: e.screenX, y: e.screenY, bx: b.x, by: b.y, bw: b.width, bh: b.height };
        let pending = null, raf = 0;
        const onMove = (ev) => {
          const dx = ev.screenX - start.x, dy = ev.screenY - start.y;
          let { bx, by, bw, bh } = start;
          if (d.includes('e')) bw = Math.max(MIN_W, start.bw + dx);
          if (d.includes('s')) bh = Math.max(MIN_H, start.bh + dy);
          if (d.includes('w')) { bw = Math.max(MIN_W, start.bw - dx); bx = start.bx + (start.bw - bw); }
          if (d.includes('n')) { bh = Math.max(MIN_H, start.bh - dy); by = start.by + (start.bh - bh); }
          pending = { x: bx, y: by, width: bw, height: bh };
          if (!raf) raf = requestAnimationFrame(() => { raf = 0; if (pending) S.pywebview.set_bounds(pending.x, pending.y, pending.width, pending.height); });
        };
        const onUp = () => {
          window.removeEventListener('mousemove', onMove);
          window.removeEventListener('mouseup', onUp);
        };
        window.addEventListener('mousemove', onMove);
        window.addEventListener('mouseup', onUp);
      });
      app.appendChild(g);
    });
  }

  function bindKeys() {
    document.addEventListener('keydown', (e) => {
      const tag = (e.target.tagName || '').toLowerCase();
      const typing = tag === 'input' || tag === 'textarea' || tag === 'select' || e.target.isContentEditable;
      if (e.code === 'Space' && !typing && !$('#modalHost').children.length) {
        e.preventDefault();
        $('#btnToggle').click();
      }
    });
  }

  // ---------------- boot ----------------
  async function boot() {
    bindWindowControls();
    $('#brandMark').innerHTML = ic('tomato');
    $('#btnSettings').innerHTML = ic('gear');
    $('#subjectChips').innerHTML = '';
    $('#btnReset').innerHTML = ic('reset');
    $('#btnToggle').innerHTML = ic('play');
    $('#btnSkip').innerHTML = ic('skip');

    // the local server may still be starting up: retry a few times before giving up
    let initial = null;
    for (let attempt = 1; attempt <= 4 && !initial; attempt++) {
      try {
        const [st, subs, tasks, goals] = await Promise.all([
          api.get('/state'), api.get('/subjects'), api.get('/tasks'), api.get('/goals'),
        ]);
        initial = { st, subs, tasks, goals };
      } catch (e) {
        if (attempt === 4) {
          UI.toast('启动失败：' + e.message + '，8 秒后自动重试', 'err', 8000);
          setTimeout(boot, 8000);
          return;
        }
        await new Promise((r) => setTimeout(r, 1000 * attempt));
      }
    }
    const { st, subs, tasks, goals } = initial;
    S.settings = st.settings;
    S.today = st.today;
    S.timer = st.timer;
    S.evId = st.timer.ev_id;
    S.dataDir = st.data_dir;
    S.pendingSummary = st.pending_summary || null;
    S.subjects = subs.subjects;
    S.tasks = tasks.tasks;
    S.goals = goals.goals;
    S.clockSkew = Date.now() / 1000 - st.server_time;

    applyTheme(S.settings.theme);
    $('#btnSettings').onclick = settingsModal;
    $('#btnTheme').onclick = toggleTheme;
    $('#btnFloat').innerHTML = ic('float');

    $$('#nav .tab').forEach((t) => t.addEventListener('click', () => switchView(t.dataset.view)));

    Timer.init();
    Stats.init();
    Tasks.init();
    Knowledge.init();

    Timer.setTimer(S.timer);
    Timer.renderGoal();
    Timer.renderSummary();
    await loadToday();
    setupGraceful();
    bindKeys();

    bus.on('dataChanged', onDataChanged);
    bus.on('reloadToday', () => { loadToday(); refreshLists(); });
    bus.on('startTask', async (id) => {
      const t = S.tasks.find((x) => x.id === id);
      if (!t) return;
      try {
        const r = await api.post('/timer/context', { task_id: id, subject_id: t.subject_id || undefined });
        S.timer = r.timer;
        if (S.timer.status === 'idle') {
          const r2 = await api.post('/timer/start');
          S.timer = r2.timer;
        }
        switchView('focus');
        Timer.setTimer(S.timer);
        UI.toast(`开始专注「${t.title}」`, 'ok');
      } catch (e) { UI.toast(e.message, 'err'); }
    });

    ready = true;
    setInterval(poll, POLL_MS);
    poll();
  }

  window.addEventListener('pywebviewready', () => {
    if (window.pywebview && window.pywebview.api) {
      S.pywebview = window.pywebview.api;
      if (ready) setupGraceful();
    }
  });

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();
})();
