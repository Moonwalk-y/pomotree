/* Tasks & goals view */
(function () {
  const { $, esc } = UI;
  let goalFormMode = null; // null | 'new' | {id}

  async function load() {
    try {
      const [t, g] = await Promise.all([api.get('/tasks'), api.get('/goals')]);
      S.tasks = t.tasks;
      S.goals = g.goals;
      render();
    } catch (e) { UI.toast(e.message, 'err'); }
  }

  function render() {
    renderGoals();
    renderTasks();
  }

  // ---------- goals ----------
  function deadlineTag(g) {
    if (!g.deadline) return '';
    const d = UI.dueInfo(g.deadline);
    if (!d) return '';
    return `<span class="tag ${d.cls}">${ic('calendar')}${esc(d.text)}</span>`;
  }

  function renderGoals() {
    const host = $('#goalList');
    if (!host) return;
    if (!S.goals.length) {
      host.innerHTML = `<div class="card empty"><b>还没有目标</b>先写下这学期最重要的 2-3 个目标，例如「计网期中复习」。任务挂到目标下面，进度会自动汇总。</div>`;
      return;
    }
    host.innerHTML = S.goals.map((g) => {
      const p = Math.round((g.progress || 0) * 100);
      const pomoRatio = g.est_pomos ? Math.min(100, Math.round((g.done_pomos / g.est_pomos) * 100)) : 0;
      return `<div class="goal${g.done ? ' done' : ''}" data-id="${g.id}">
        <div class="g-actions">
          <button class="icon-mini" data-edit title="编辑">${ic('edit')}</button>
          <button class="icon-mini danger" data-del title="删除">${ic('trash')}</button>
        </div>
        <div class="goal-top">
          <div style="min-width:0">
            <div class="goal-title">${esc(g.title)}</div>
            ${g.note ? `<div class="goal-note">${esc(g.note)}</div>` : ''}
          </div>
        </div>
        <div class="goal-meta">
          ${deadlineTag(g)}
          <span class="tag">${ic('layers')}${g.task_done}/${g.task_total} 任务</span>
          <span class="tag">${ic('tomato')}${g.done_pomos}/${g.est_pomos} 番茄</span>
          ${g.done ? `<span class="tag ok">${ic('check')}已达成</span>` : ''}
        </div>
        <div class="goal-prog">
          <div class="gp-info"><span>任务完成度</span><b>${p}%</b></div>
          <div class="bar${p >= 100 ? ' done' : ''}${p <= 0.05 ? ' zero' : ''}"><i style="width:${p}%"></i></div>
        </div>
      </div>`;
    }).join('');
  }

  function goalForm(existing) {
    goalFormMode = existing ? { id: existing.id } : 'new';
    const g = existing || { title: '', note: '', deadline: '' };
    $('#goalFormHost').innerHTML = `<div class="form-panel">
      <div class="fld"><label>目标名称</label><input class="input" id="gTitle" placeholder="例如：计网期中复习" value="${esc(g.title)}"></div>
      <div class="row">
        <div class="fld"><label>截止日期（可选）</label><input class="input" type="date" id="gDeadline" value="${esc((g.deadline || '').slice(0, 10))}"></div>
      </div>
      <div class="fld"><label>说明（可选）</label><input class="input" id="gNote" placeholder="想达成什么样算完成" value="${esc(g.note || '')}"></div>
      <div class="fp-foot">
        <button class="btn ghost sm" id="gCancel">取消</button>
        <button class="btn primary sm" id="gSave">${existing ? '保存' : '创建目标'}</button>
      </div>
    </div>`;
    const titleEl = $('#gTitle');
    titleEl.focus();
    titleEl.select();
    $('#gCancel').onclick = () => { $('#goalFormHost').innerHTML = ''; goalFormMode = null; };
    $('#gSave').onclick = async () => {
      const title = titleEl.value.trim();
      if (!title) return UI.toast('先给目标起个名字', 'err');
      const payload = { title, note: $('#gNote').value.trim(), deadline: $('#gDeadline').value || null };
      try {
        if (existing) await api.patch(`/goals/${existing.id}`, payload);
        else await api.post('/goals', payload);
        $('#goalFormHost').innerHTML = '';
        goalFormMode = null;
        UI.toast(existing ? '目标已更新' : '目标已创建', 'ok');
        await load();
        bus.emit('dataChanged');
      } catch (e) { UI.toast(e.message, 'err'); }
    };
    $('#goalFormHost').querySelectorAll('input').forEach((inp) => {
      inp.addEventListener('keydown', (e) => { if (e.key === 'Enter') $('#gSave').click(); });
    });
  }

  // ---------- tasks ----------
  function renderTasks() {
    const host = $('#taskList');
    if (!host) return;
    const open = S.tasks.filter((t) => t.status !== 'done');
    const done = S.tasks.filter((t) => t.status === 'done');
    UI.$$('#taskSeg button').forEach((b) => b.classList.toggle('active', b.dataset.tab === S.taskTab));
    UI.$$('#taskSeg button').forEach((b) => {
      b.textContent = b.dataset.tab === 'open' ? `进行中 ${open.length}` : `已完成 ${done.length}`;
    });
    const list = S.taskTab === 'open' ? open : done;
    if (!list.length) {
      host.innerHTML = S.taskTab === 'open'
        ? `<div class="card empty"><b>没有进行中的任务</b>点右上角「新任务」，把接下来要做的事拆成 1-3 个番茄能完成的大小。</div>`
        : `<div class="card empty"><b>还没有完成的任务</b>完成的任务会归档在这里。</div>`;
      return;
    }
    host.innerHTML = list.map((t) => {
      const est = t.est_pomos || 1;
      const le = Math.max(1, S.settings?.long_every || 4);
      // represent estimated pomodoros as small dots; show count text if many
      let dots = '';
      if (est <= 8) {
        for (let i = 0; i < est; i++) dots += `<i class="${i < t.done_pomos ? 'on' : ''}"></i>`;
        dots = `<span class="t-prog" title="已完成 ${t.done_pomos}/${est} 个番茄">${dots}</span>`;
      }
      const due = t.due_date ? UI.dueInfo(t.due_date) : null;
      return `<div class="task${t.status === 'done' ? ' done' : ''}" data-id="${t.id}">
        <button class="check" data-toggle title="${t.status === 'done' ? '标记为未完成' : '标记完成'}">${ic('check')}</button>
        <div class="t-body">
          <div class="t-title">${esc(t.title)}</div>
          <div class="t-meta">
            <span class="t-subj"><i class="dot" style="background:${esc(t.subject_color || '#888')}"></i>${esc(t.subject_name || '未分类')}</span>
            <span class="t-pomo" title="已完成 ${t.done_pomos} / 预计 ${est} 个番茄">${ic('tomato')}${t.done_pomos}/${est}</span>
            ${t.seconds ? `<span>${UI.fmtShort(t.seconds)}</span>` : ''}
            ${t.goal_title ? `<span class="t-goal">${ic('flag')}${esc(t.goal_title)}</span>` : ''}
            ${due ? `<span class="tag ${due.cls}" style="padding:1px 7px;font-size:11px">${esc(due.text)}</span>` : ''}
          </div>
        </div>
        ${t.status !== 'done' ? `<button class="icon-mini t-start" data-start title="用这个任务开始专注">${ic('play')}</button>` : ''}
        <div class="t-act"><button class="icon-mini danger" data-del title="删除任务">${ic('trash')}</button></div>
      </div>`;
    }).join('');
  }

  function taskForm() {
    const subjOpts = S.subjects.map((s) => `<option value="${s.id}">${esc(s.name)}</option>`).join('');
    const goalOpts = ['<option value="">不挂目标</option>'].concat(S.goals.filter((g) => !g.done).map((g) => `<option value="${g.id}">${esc(g.title)}</option>`)).join('');
    $('#taskFormHost').innerHTML = `<div class="form-panel">
      <div class="fld"><label>任务</label><input class="input" id="tTitle" placeholder="例如：计网第 4 章 课后题"></div>
      <div class="row">
        <div class="fld"><label>学科</label><select class="select" id="tSubj">${subjOpts}</select></div>
        <div class="fld"><label>所属目标</label><select class="select" id="tGoal">${goalOpts}</select></div>
        <div class="fld shrink"><label>预计番茄</label><input class="input" type="number" id="tEst" value="2" min="1" max="99"></div>
      </div>
      <div class="fp-foot">
        <button class="btn ghost sm" id="tCancel">取消</button>
        <button class="btn primary sm" id="tSave">添加任务</button>
      </div>
    </div>`;
    const tEl = $('#tTitle');
    tEl.focus();
    $('#tCancel').onclick = () => { $('#taskFormHost').innerHTML = ''; };
    const submit = async () => {
      const title = tEl.value.trim();
      if (!title) return UI.toast('写一下任务内容', 'err');
      try {
        await api.post('/tasks', {
          title, subject_id: Number($('#tSubj').value), goal_id: $('#tGoal').value ? Number($('#tGoal').value) : null,
          est_pomos: Number($('#tEst').value || 1),
        });
        $('#taskFormHost').innerHTML = '';
        UI.toast('任务已添加', 'ok');
        await load();
        bus.emit('dataChanged');
      } catch (e) { UI.toast(e.message, 'err'); }
    };
    $('#tSave').onclick = submit;
    $('#taskFormHost').querySelectorAll('input').forEach((inp) => inp.addEventListener('keydown', (e) => { if (e.key === 'Enter') submit(); }));
  }

  function init() {
    $('#btnAddGoal').onclick = () => goalForm(null);
    $('#btnAddTask').onclick = taskForm;

    $('#taskSeg').addEventListener('click', (e) => {
      const b = e.target.closest('button[data-tab]');
      if (!b) return;
      S.taskTab = b.dataset.tab;
      renderTasks();
    });

    $('#taskList').addEventListener('click', async (e) => {
      const row = e.target.closest('.task');
      if (!row) return;
      const id = Number(row.dataset.id);
      const t = S.tasks.find((x) => x.id === id);
      if (!t) return;
      try {
        if (e.target.closest('[data-toggle]')) {
          const toDone = t.status !== 'done';
          await api.patch(`/tasks/${id}`, { status: toDone ? 'done' : 'open' });
          if (toDone) UI.toast(`完成「${t.title}」`, 'ok');
          await load();
          bus.emit('dataChanged');
        } else if (e.target.closest('[data-del]')) {
          const ok = await UI.confirmDialog({ title: '删除这个任务？', text: `「${t.title}」会被删除，已有的学习记录会保留。`, okText: '删除', danger: true });
          if (!ok) return;
          await api.del(`/tasks/${id}`);
          await load();
          bus.emit('dataChanged');
        } else if (e.target.closest('[data-start]')) {
          bus.emit('startTask', id);
        }
      } catch (err) { UI.toast(err.message, 'err'); }
    });

    $('#goalList').addEventListener('click', async (e) => {
      const row = e.target.closest('.goal');
      if (!row) return;
      const id = Number(row.dataset.id);
      const g = S.goals.find((x) => x.id === id);
      if (!g) return;
      try {
        if (e.target.closest('[data-edit]')) {
          goalForm(g);
        } else if (e.target.closest('[data-del]')) {
          const ok = await UI.confirmDialog({ title: '删除这个目标？', text: `「${g.title}」会被删除，下面的任务会保留但不再归属这个目标。`, okText: '删除', danger: true });
          if (!ok) return;
          await api.del(`/goals/${id}`);
          await load();
          bus.emit('dataChanged');
        }
      } catch (err) { UI.toast(err.message, 'err'); }
    });
  }

  window.Tasks = { init, load, render };
})();
