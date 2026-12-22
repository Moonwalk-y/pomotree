/* Stats view: summary cards, weekly bars, subject donut, heatmap, recent log */
(function () {
  const { $, esc, minutes, fmtDur, fmtShort } = UI;
  const WEEK_CN = ['一', '二', '三', '四', '五', '六', '日'];

  function pctDelta(cur, prev) {
    if (!prev && !cur) return { text: '还没有上周数据', cls: '' };
    if (!prev) return { text: '上周没有记录', cls: '' };
    const d = Math.round(((cur - prev) / prev) * 100);
    if (d === 0) return { text: '和上周持平', cls: '' };
    return { text: `${d > 0 ? '↑' : '↓'} ${Math.abs(d)}% 较上周`, cls: d > 0 ? 'up' : 'down' };
  }

  function renderCards(st) {
    const goal = S.today.goal_min || S.settings?.daily_goal_min || 120;
    const isMonday = new Date().getDay() === 1;
    const delta = isMonday
      ? { cls: '', text: st.prev_week_sec ? `上周 ${fmtShort(st.prev_week_sec)}` : '上周没有记录' }
      : pctDelta(st.week_sec, st.prev_week_sec);
    const hours = (st.total_sec / 3600);
    const cards = [
      {
        label: '今日专注', icon: 'clock', glow: 'var(--accent)', color: 'var(--accent)',
        value: minutes(st.today_sec), unit: '分钟',
        sub: `${st.today_pomos} 个番茄 · 目标 ${goal} 分钟`,
      },
      {
        label: '本周专注', icon: 'trend', glow: 'var(--blue)', color: 'var(--blue)',
        value: (st.week_sec / 3600).toFixed(1), unit: '小时',
        sub: `<span class="${delta.cls}">${delta.text}</span>`,
      },
      {
        label: '连续打卡', icon: 'flame', glow: 'var(--amber)', color: 'var(--amber)',
        value: st.streak, unit: '天',
        sub: st.best_streak > st.streak ? `最长连续 ${st.best_streak} 天` : (st.streak ? '今天也保持住了' : '今天学一会儿就算开始'),
      },
      {
        label: '累计成长', icon: 'tomato', glow: 'var(--violet)', color: 'var(--violet)',
        value: hours >= 10 ? hours.toFixed(1) : hours.toFixed(1), unit: '小时',
        sub: `${st.total_pomos} 个番茄 · ${st.knowledge.total} 篇笔记`,
      },
    ];
    $('#statCards').innerHTML = cards.map((c) => `
      <div class="stat">
        <div class="s-glow" style="background:${c.glow}"></div>
        <div class="s-label"><span style="color:${c.color};display:grid">${ic(c.icon)}</span>${c.label}</div>
        <div class="s-value">${c.value}<small>${c.unit}</small></div>
        <div class="s-sub">${c.sub}</div>
      </div>`).join('');

    const first = st.first_day ? `从 ${st.first_day} 开始记录 · 已学习 ${st.active_days} 天` : '开始记录你的第一颗番茄吧';
    $('#statsSub').textContent = first;
  }

  // ---------- weekly bars ----------
  function renderWeek(st) {
    const host = $('#weekChart');
    if (!host) return;
    const w = Math.max(320, host.clientWidth || 480);
    const h = 206;
    const padL = 30, padR = 6, padT = 26, padB = 28;
    const data = st.week.map((d) => ({ ...d, min: d.sec / 60 }));
    const goalMin = S.today.goal_min || S.settings?.daily_goal_min || 120;
    const maxVal = Math.max(60, ...data.map((d) => d.min));
    const rawTop = Math.max(maxVal * 1.15, goalMin * 1.05);   // 让目标线总在坐标范围内
    const mag = Math.pow(10, Math.floor(Math.log10(rawTop)));
    const step = [1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10].find((s2) => s2 * mag >= rawTop) || 10;
    const top = step * mag;
    const innerW = w - padL - padR;
    const innerH = h - padT - padB;
    const slot = innerW / 7;
    const bw = Math.min(40, slot * 0.46);
    const today = UI.todayISO();

    const y = (v) => padT + innerH - (v / top) * innerH;
    let svg = `<svg width="${w}" height="${h}" viewBox="0 0 ${w} ${h}">`;
    svg += `<defs>
      <linearGradient id="barToday" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stop-color="#ffa25c"/><stop offset="100%" stop-color="#ff5a3f"/></linearGradient>
      <linearGradient id="barOther" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stop-color="rgba(255,150,110,.62)"/><stop offset="100%" stop-color="rgba(255,110,80,.28)"/></linearGradient>
      <linearGradient id="barZero" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stop-color="rgba(255,255,255,.10)"/><stop offset="100%" stop-color="rgba(255,255,255,.04)"/></linearGradient>
    </defs>`;
    // baseline & grid
    [0, 0.5, 1].forEach((f, i) => {
      const gy = padT + innerH - f * innerH;
      svg += `<line x1="${padL}" y1="${gy}" x2="${w - padR}" y2="${gy}" stroke="var(--line)" stroke-width="1" stroke-dasharray="${i === 0 ? '0' : '3 5'}"/>`;
      if (f > 0) svg += `<text x="${padL - 7}" y="${gy + 4}" text-anchor="end" font-size="10.5" fill="var(--text-3)" font-family="var(--num)">${Math.round(top * f)}′</text>`;
    });
    // goal line
    if (goalMin > 0 && goalMin <= top) {
      const gy = y(goalMin);
      svg += `<line x1="${padL}" y1="${gy}" x2="${w - padR}" y2="${gy}" stroke="var(--goal-line, rgba(61,220,151,.5))" stroke-width="1.2" stroke-dasharray="4 4"/>`;
      svg += `<text x="${w - padR}" y="${gy - 6}" text-anchor="end" font-size="11" fill="var(--goal-text, rgba(61,220,151,.85))">今日目标 ${goalMin}′</text>`;
    }
    data.forEach((d, i) => {
      const cx = padL + slot * i + slot / 2;
      const isToday = d.date === today;
      const vh = Math.max(3, (d.min / top) * innerH);
      const bx = cx - bw / 2, by = padT + innerH - vh;
      const fill = d.min <= 0 ? 'url(#barZero)' : (isToday ? 'url(#barToday)' : 'url(#barOther)');
      svg += `<rect class="bar-rect" x="${bx}" y="${by}" width="${bw}" height="${vh}" rx="${Math.min(9, bw / 2)}" fill="${fill}"><title>${d.date.slice(5)} · ${Math.round(d.min)} 分钟 · ${d.pomos} 个番茄</title></rect>`;
      if (d.min > 0) {
        svg += `<text x="${cx}" y="${by - 8}" text-anchor="middle" font-size="12" font-weight="600" fill="${isToday ? 'var(--text)' : 'var(--text-2)'}" font-family="var(--num)">${Math.round(d.min)}</text>`;
      }
      svg += `<text x="${cx}" y="${h - 8}" text-anchor="middle" font-size="12" fill="${isToday ? 'var(--accent)' : 'var(--text-3)'}" font-weight="${isToday ? 700 : 400}">${WEEK_CN[d.weekday]}</text>`;
      if (isToday) svg += `<circle cx="${cx}" cy="${h - 22}" r="2" fill="var(--accent)"/>`;
    });
    svg += '</svg>';
    host.innerHTML = svg;
    const ws = st.week_start.slice(5).replace('-', '/');
    $('#weekLabel').textContent = `${ws} 起 · 本周 ${fmtShort(st.week_sec)}`;
  }

  // ---------- donut ----------
  function renderDonut(st) {
    const host = $('#donut');
    const legend = $('#donutLegend');
    const subs = (st.subjects || []).filter((s) => s.sec > 0);
    if (!subs.length) {
      host.innerHTML = `<div class="empty" style="padding:0"><b>还没有数据</b>完成一个番茄后这里会显示你的时间分配</div>`;
      legend.innerHTML = '';
      return;
    }
    let rows = subs.slice(0, 6);
    if (subs.length > 6) {
      const rest = subs.slice(6);
      rows = rows.concat([{ name: '其他', color: '#6a7183', sec: rest.reduce((a, b) => a + b.sec, 0), share: rest.reduce((a, b) => a + b.share, 0) }]);
    }
    const total = subs.reduce((a, b) => a + b.sec, 0);
    const R = 64, CIRC = 2 * Math.PI * R, gap = 3;
    let off = 0;
    let arcs = '';
    rows.forEach((s) => {
      const len = Math.max(0, (s.sec / total) * CIRC - gap);
      arcs += `<circle cx="86" cy="86" r="${R}" fill="none" stroke="${esc(s.color)}" stroke-width="19"
        stroke-dasharray="${len.toFixed(1)} ${(CIRC - len).toFixed(1)}" stroke-dashoffset="${(-off).toFixed(1)}" transform="rotate(-90 86 86)"><title>${esc(s.name)} · ${fmtDur(s.sec)}</title></circle>`;
      off += (s.sec / total) * CIRC;
    });
    host.innerHTML = `<svg viewBox="0 0 172 172">
        <circle cx="86" cy="86" r="${R}" fill="none" stroke="var(--ring-track)" stroke-width="19"/>
        ${arcs}
      </svg>
      <div class="d-center"><b>${(total / 3600).toFixed(1)}h</b><span>累计投入</span></div>`;
    legend.innerHTML = rows.map((s) => `
      <div class="legend-row">
        <i class="dot" style="background:${esc(s.color)}"></i>
        <span class="name">${esc(s.name)}</span>
        <span class="val">${fmtShort(s.sec)} · ${Math.round((s.sec / total) * 100)}%</span>
      </div>`).join('');
  }

  // ---------- heatmap ----------
  function heatLevel(sec) {
    const m = sec / 60;
    if (m <= 0) return '';
    if (m < 25) return 'l1';
    if (m < 50) return 'l2';
    if (m < 90) return 'l3';
    return 'l4';
  }

  function renderHeatmap(st) {
    const host = $('#heatmap');
    if (!host) return;
    const days = st.heatmap || [];
    const avail = host.clientWidth || 640;
    const gap = 4;
    // how many weeks fit nicely: prefer 26 (half a year); shrink for narrow cards
    const weeks = Math.max(10, Math.min(26, Math.floor((avail + gap) / (17 + gap))));
    const cell = Math.max(9, Math.min(22, Math.floor((avail - (weeks - 1) * gap) / weeks)));
    const total = weeks * 7;
    const slice = days.slice(-total);
    const cols = [];
    let col = null;
    slice.forEach((d) => {
      if (d.weekday === 0 || !col) { col = new Array(7).fill(null); cols.push(col); }
      col[d.weekday] = d;
    });
    const cw = cell + gap;
    let monthsHtml = '';
    let prevMonth = -1;
    cols.forEach((wk) => {
      const first = wk.find((x) => x);
      const m = first ? Number(first.date.slice(5, 7)) : -1;
      const show = first && m !== prevMonth;
      if (show) prevMonth = m;
      monthsHtml += `<span style="width:${cw}px">${show ? m + '月' : ''}</span>`;
    });
    let colsHtml = '';
    cols.forEach((wk) => {
      colsHtml += `<div style="display:flex;flex-direction:column;gap:${gap}px;width:${cell}px">` + wk.map((d) => {
        if (!d) return `<i class="heat-cell" style="width:${cell}px;height:${cell}px;opacity:0"></i>`;
        return `<i class="heat-cell ${heatLevel(d.sec)}" style="width:${cell}px;height:${cell}px" title="${d.date} · ${levelsTitle(d.sec)}"></i>`;
      }).join('') + `</div>`;
    });
    $('#heatLabel').textContent = `最近 ${cols.length} 周`;
    host.innerHTML = `<div style="min-width:0">
        <div class="heat-months" style="display:flex;gap:${gap}px">${monthsHtml}</div>
        <div class="heat-cols" style="display:flex;gap:${gap}px">${colsHtml}</div>
        <div class="heat-foot">
          <span class="muted">${st.active_days} 天有学习记录 · 共 ${st.total_pomos} 个完整番茄</span>
          <span class="heat-legend">少 <i class="heat-cell"></i><i class="heat-cell l1"></i><i class="heat-cell l2"></i><i class="heat-cell l3"></i><i class="heat-cell l4"></i> 多</span>
        </div>
      </div>`;
  }

  function levelsTitle(sec) {
    if (sec <= 0) return '没有学习';
    return fmtDur(sec);
  }

  // ---------- recent list ----------
  function renderRecent(sessions) {
    const host = $('#recentTable');
    if (!host) return;
    if (!sessions || !sessions.length) {
      host.innerHTML = `<div class="empty"><b>还没有学习记录</b>完成番茄或点「补录一段」，记录会出现在这里</div>`;
      return;
    }
    host.innerHTML = sessions.map((s) => {
      const note = (s.note || '').split('\n').map((x) => x.replace(/^[#\-\s]+/, '').trim()).filter(Boolean).join(' · ');
      const partial = s.status === 'partial' ? ' · 部分' : '';
      return `<div class="rec-row" data-id="${s.id}">
        <span class="r-date">${UI.dayLabel(s.date)} ${esc((s.started_at || '').slice(11, 16))}</span>
        <span class="r-subj"><i class="dot" style="background:${esc(s.subject_color || '#888')}"></i><span>${esc(s.subject_name || '未分类')}</span></span>
        <span class="r-note" title="${esc(s.note || '')}">${esc(note || s.task_title || '—')}</span>
        <span class="r-dur">${minutes(s.elapsed_sec)}′${partial}</span>
        <span class="r-act"><button class="icon-mini danger" data-del="${s.id}" title="删除这条记录">${ic('trash')}</button></span>
      </div>`;
    }).join('');
  }

  async function loadRecent() {
    try {
      const r = await api.get('/sessions?limit=60');
      renderRecent(r.sessions);
    } catch (e) { /* ignore */ }
  }

  function renderMilestones(st) {
    const host = $('#milestones');
    if (!host) return;
    const k = st.knowledge || { total: 0, mastered: 0, week_new: 0 };
    const rows = [
      { icon: 'calendar', color: 'var(--blue)', label: '开始记录', val: st.first_day ? st.first_day.replace(/-/g, '.') : '—' },
      { icon: 'check', color: 'var(--green)', label: '有学习记录的天数', val: `${st.active_days}`, unit: '天' },
      { icon: 'flame', color: 'var(--amber)', label: '最长连续打卡', val: `${st.best_streak}`, unit: '天' },
      { icon: 'tomato', color: 'var(--accent)', label: '完整完成的番茄', val: `${st.total_pomos}`, unit: '个' },
      { icon: 'clock', color: 'var(--violet)', label: '累计专注时长', val: `${(st.total_sec / 3600).toFixed(1)}`, unit: '小时' },
      { icon: 'tree', color: 'var(--green)', label: '主题笔记', val: `${k.total}`, unit: '篇' },
      { icon: 'sparkle', color: 'var(--accent-2)', label: '本周新增的笔记', val: `${k.week_new}`, unit: '篇' },
    ];
    host.innerHTML = rows.map((r) => `
      <div class="ms-row">
        <span class="ms-ic" style="background:color-mix(in srgb, ${r.color} 16%, transparent);color:${r.color}">${ic(r.icon)}</span>
        <span class="ms-label">${r.label}</span>
        <span class="ms-val">${esc(String(r.val))}${r.unit ? `<small>${esc(r.unit)}</small>` : ''}</span>
      </div>`).join('');
  }

  // ---------- growth rings (one ring = one week, innermost oldest) ----------
  function renderRings(st) {
    const host = $('#yearRing');
    const notes = $('#ringNotes');
    if (!host) return;
    const days = st.heatmap || [];
    const weekMap = new Map();
    days.forEach((d) => {
      const dt = new Date(d.date + 'T00:00:00');
      if (isNaN(dt)) return;
      const off = (dt.getDay() + 6) % 7;           // Monday = 0
      const mon = new Date(dt.getFullYear(), dt.getMonth(), dt.getDate() - off);
      const key = `${mon.getFullYear()}-${String(mon.getMonth() + 1).padStart(2, '0')}-${String(mon.getDate()).padStart(2, '0')}`;
      const w = weekMap.get(key) || { key, min: 0 };
      w.min += (d.sec || 0) / 60;
      weekMap.set(key, w);
    });
    let weeks = Array.from(weekMap.values()).sort((a, b) => (a.key < b.key ? -1 : 1));
    weeks = weeks.slice(-26);
    const n = weeks.length || 1;
    const maxMin = Math.max(1, ...weeks.map((w) => w.min));
    const refMin = Math.max(maxMin, 300);   // 满圈参考：至少 300 分钟/周，数据少时不会一圈就“满”
    const totalMin = weeks.reduce((a, w) => a + w.min, 0);
    const activeWeeks = weeks.filter((w) => w.min > 0).length;
    const best = weeks.reduce((a, w) => (w.min > a.min ? w : a), { key: '', min: 0 });

    const CX = 150, CY = 150, R0 = 52, R1 = 134;
    const step = n > 1 ? (R1 - R0) / (n - 1) : 0;
    let svg = `<svg viewBox="0 0 300 300" xmlns="http://www.w3.org/2000/svg">`;
    weeks.forEach((w, i) => {
      const r = R0 + step * i;
      const C = 2 * Math.PI * r;
      const frac = Math.min(1, w.min / refMin);
      const sw = 1 + 2.4 * frac;
      const hot = i >= n - 4;
      svg += `<circle class="yr-track${hot ? ' hot' : ''}" cx="${CX}" cy="${CY}" r="${r.toFixed(2)}" stroke-width="${sw.toFixed(2)}"/>`;
      if (w.min > 0.01) {
        const arc = Math.max(0.6, C * frac * 0.84);   // keep a gap so a full-data week still reads as an arc
        svg += `<circle class="yr-arc ${hot ? 'yr-hot' : 'yr-cold'}" cx="${CX}" cy="${CY}" r="${r.toFixed(2)}" stroke-width="${sw.toFixed(2)}"
          stroke-dasharray="${arc.toFixed(1)} ${(C - arc).toFixed(1)}" transform="rotate(-90 ${CX} ${CY})"
          opacity="${hot ? 0.95 : 0.62}"><title>${w.key} 这一周 · ${Math.round(w.min)} 分钟</title></circle>`;
      }
    });
    const hrs = totalMin / 60;
    svg += `<text class="yr-center-lab" x="${CX}" y="${CY - 12}" text-anchor="middle">累计专注</text>`;
    svg += `<text class="yr-center-num" x="${CX}" y="${CY + 14}" text-anchor="middle">${hrs >= 100 ? hrs.toFixed(0) : hrs.toFixed(1)}<tspan font-size="11" fill="var(--text-3)"> 小时</tspan></text>`;
    svg += `<text class="yr-center-lab" x="${CX}" y="${CY + 32}" text-anchor="middle">近 ${n} 周</text>`;
    svg += `</svg>`;
    host.innerHTML = svg;

    if ($('#ringLabel')) $('#ringLabel').textContent = `最近 ${n} 周 · 一圈一周`;
    if (notes) {
      notes.innerHTML = `
        <div class="rn-row"><span class="rn-label">有记录的周</span><span class="rn-val">${activeWeeks}<small>/ ${n} 周</small></span></div>
        <div class="rn-row"><span class="rn-label">最佳一周</span><span class="rn-val">${Math.round(best.min)}<small>分钟 · ${best.key ? best.key.slice(5).replace('-', '/') : '—'}</small></span></div>
        <div class="rn-row"><span class="rn-label">最长连续</span><span class="rn-val">${st.best_streak || 0}<small>天</small></span></div>
        <div class="rn-note">每一圈是一周，从里到外由远及近。弧越长、越粗，那一周学得越多；最近四周有记录时用番茄红标出。</div>`;
    }
  }

  function renderAll() {
    if (!S.stats) return;
    renderCards(S.stats);
    renderRings(S.stats);
    renderWeek(S.stats);
    renderDonut(S.stats);
    renderHeatmap(S.stats);
    renderMilestones(S.stats);
    loadRecent();
  }

  async function load() {
    try {
      S.stats = await api.get('/stats');
      renderAll();
    } catch (e) { UI.toast(e.message, 'err'); }
  }

  // ---------- backfill modal ----------
  function backfillModal() {
    const subjOpts = S.subjects.map((s) => `<option value="${s.id}">${esc(s.name)}</option>`).join('');
    const taskOpts = ['<option value="">不关联任务</option>'].concat(S.tasks.filter((t) => t.status !== 'done').map((t) => `<option value="${t.id}">${esc(t.title)}</option>`)).join('');
    const now = new Date();
    const timeVal = `${String(now.getHours()).padStart(2, '0')}:${String(now.getMinutes()).padStart(2, '0')}`;
    UI.openModal({
      title: '补录一段学习',
      width: 470,
      body: `
        <div class="settings-grid">
          <div class="set-field"><label>学科</label><select class="select" id="bfSubj">${subjOpts}</select></div>
          <div class="set-field"><label>任务（可选）</label><select class="select" id="bfTask">${taskOpts}</select></div>
          <div class="set-field"><label>日期</label><input class="input" type="date" id="bfDate" value="${UI.todayISO()}"></div>
          <div class="set-field"><label>结束时间</label><input class="input" type="time" id="bfTime" value="${timeVal}"></div>
          <div class="set-field"><label>时长（分钟）</label><input class="input" type="number" id="bfMin" value="25" min="1" max="600"></div>
          <div class="set-field"><label>&nbsp;</label><div class="desc" style="padding-top:9px">会自动按「结束时间 − 时长」记入统计</div></div>
          <div class="set-field full"><label>学习内容（可选，会整理进知识树）</label><textarea class="input" id="bfNote" rows="3" style="resize:vertical"></textarea></div>
        </div>`,
      footer: `<button class="btn ghost" data-act="no">取消</button><button class="btn primary" data-act="ok">保存记录</button>`,
      onMount(mask, close) {
        mask.querySelector('[data-act="no"]').onclick = close;
        mask.querySelector('#bfTask').addEventListener('change', (e) => {
          const t = S.tasks.find((x) => String(x.id) === e.target.value);
          if (t && t.subject_id) mask.querySelector('#bfSubj').value = String(t.subject_id);
        });
        mask.querySelector('[data-act="ok"]').onclick = async () => {
          const dateV = mask.querySelector('#bfDate').value || UI.todayISO();
          const timeV = mask.querySelector('#bfTime').value || timeVal;
          const mins = Number(mask.querySelector('#bfMin').value || 25);
          if (!(mins > 0)) return UI.toast('时长要大于 0', 'err');
          const ended = new Date(`${dateV}T${timeV}:00`).getTime() / 1000;
          try {
            await api.post('/sessions', {
              subject_id: Number(mask.querySelector('#bfSubj').value),
              task_id: mask.querySelector('#bfTask').value ? Number(mask.querySelector('#bfTask').value) : null,
              minutes: mins, ended_ts: ended, note: mask.querySelector('#bfNote').value || '',
            });
            close();
            UI.toast(`已补录 ${mins} 分钟`, 'ok');
            bus.emit('dataChanged');
          } catch (e) { UI.toast(e.message, 'err'); }
        };
      },
    });
  }

  function init() {
    $('#btnBackfill').onclick = backfillModal;
    $('#btnBackfill2').onclick = backfillModal;
    $('#recentTable').addEventListener('click', async (e) => {
      const btn = e.target.closest('[data-del]');
      if (!btn) return;
      const ok = await UI.confirmDialog({ title: '删除这条记录？', text: '删除后这段时长和对应的知识点会从统计里移除。', okText: '删除', danger: true });
      if (!ok) return;
      try {
        await api.del(`/sessions/${btn.dataset.del}`);
        UI.toast('已删除', 'ok');
        bus.emit('dataChanged');
      } catch (err) { UI.toast(err.message, 'err'); }
    });
    let rz = null;
    window.addEventListener('resize', () => {
      clearTimeout(rz);
      rz = setTimeout(() => { if (S.stats && S.view === 'stats') renderWeek(S.stats); }, 120);
    });
  }

  window.Stats = { init, load, renderAll, renderRecent };
})();
