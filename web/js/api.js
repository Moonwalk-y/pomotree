/* Tiny fetch wrapper + shared client state */
(function () {
  async function req(method, path, body) {
    const opt = { method, headers: {} };
    if (body !== undefined) {
      opt.headers['Content-Type'] = 'application/json';
      opt.body = JSON.stringify(body);
    }
    // GETs are polled constantly: a hung request must not wedge the UI.
    // Mutations (e.g. AI note generation) can legitimately take minutes -> no timeout.
    if (method === 'GET' && typeof AbortSignal !== 'undefined' && AbortSignal.timeout) {
      opt.signal = AbortSignal.timeout(10000);
    }
    let r;
    try {
      r = await fetch('/api' + path, opt);
    } catch (e) {
      if (e && e.name === 'TimeoutError') throw new Error('本地服务响应超时，正在重试');
      throw new Error('无法连接本地服务：' + e.message);
    }
    let j = null;
    try { j = await r.json(); } catch (e) { /* ignore */ }
    if (!r.ok) throw new Error((j && j.error) || ('HTTP ' + r.status));
    return j;
  }

  window.api = {
    get: (p) => req('GET', p),
    post: (p, b) => req('POST', p, b || {}),
    patch: (p, b) => req('PATCH', p, b || {}),
    del: (p) => req('DELETE', p),
  };

  // shared client state
  window.S = {
    view: 'focus',
    settings: null,
    subjects: [],
    tasks: [],
    goals: [],
    timer: null,
    today: { sec: 0, pomos: 0, goal_min: 120 },
    todaySessions: [],
    stats: null,
    knowledge: null,
    taskTab: 'open',
    kFilter: 'all',
    kSearch: '',
    pendingSummary: null,
    evId: 0,
    clockSkew: 0,        // server_time - local clock (seconds)
    serverTime: 0,       // last server_time seen
    pywebview: null,
    floatVisible: true,
  };

  // simple pub/sub
  const handlers = {};
  window.bus = {
    on(name, fn) { (handlers[name] = handlers[name] || []).push(fn); },
    emit(name, payload) { (handlers[name] || []).forEach((fn) => { try { fn(payload); } catch (e) { console.error(e); } }); },
  };
})();
