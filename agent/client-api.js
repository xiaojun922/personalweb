/* client-api.js
 * 浏览器端 API 兼容层：拦截 /api/* 请求，用 localStorage 实现全部业务端点。
 * 目的：让同一套 UI 作为纯静态站点运行在 GitHub Pages 上，无需后端或本机隧道。
 * 数据仅存于使用者浏览器（localStorage），不跨设备共享。
 */
(function () {
  'use strict';

  // ---------- 常量：与 config.yaml 保持一致 ----------
  var REDFLAG = ['呼吸困难', '胸痛', '意识模糊', '大量出血', '持续高热', '伤口化脓', '下肢肿胀疼痛', '无法进食'];
  var WATCH = ['低热', '疼痛加重', '睡眠差', '食欲下降'];
  var FORBIDDEN = ['诊断', '调整用药', '处方'];
  var USERS = [
    { username: 'head01', display_name: '顾明岚', role: 'head', role_label: '护理部负责人', password: '123456' },
    { username: 'nurse01', display_name: '林亦舟', role: 'nurse', role_label: '普通医护（随访护士）', password: '123456' },
    { username: 'doctor01', display_name: '唐映秋', role: 'specialist', role_label: '专科医生', password: '123456' },
    { username: 'manager01', display_name: '叶书', role: 'service_manager', role_label: '患者服务经理', password: '123456' },
    { username: 'admin01', display_name: '系统管理员', role: 'admin', role_label: '管理员', password: '123456' }
  ];
  var ACTIONS = {
    nurse: ['monitor_submit', 'record_confirm', 'consult', 'handoff_submit'],
    head: ['monitor_submit', 'record_confirm', 'consult', 'handoff_submit', 'staff_schedule'],
    specialist: ['consult', 'redflag_review', 'record_override', 'handoff_accept'],
    service_manager: ['consult'],
    admin: ['consult', 'user_list']
  };
  var PATIENTS = [
    ['P001', '王建国', 68, '男', '2026-12-B1', '膝关节置换术后', '2026-12-06', '138****1024', '王女士（女儿）', '已授权'],
    ['P002', '李秀兰', 72, '女', '2026-12-B1', '髋关节置换术后', '2026-12-07', '139****8871', '李先生（儿子）', '已授权'],
    ['P003', '张伟', 55, '男', '2026-12-B2', '腰椎融合术后', '2026-12-08', '136****3312', '本人', '已授权'],
    ['P004', '陈静', 63, '女', '2026-12-B2', '全髋关节置换术后', '2026-12-08', '137****2210', '陈先生（丈夫）', '已授权'],
    ['P005', '赵国栋', 70, '男', '2026-12-B3', '膝关节置换术后', '2026-12-09', '135****7788', '赵女士（女儿）', '已授权']
  ].map(function (p) {
    return { patient_id: p[0], name: p[1], age: p[2], sex: p[3], batch: p[4], surgery: p[5], discharge_date: p[6],
      contact_phone: p[7], contact_name: p[8], authorization: p[9], snapshot_version: 'SNAP-20261210-01',
      refreshed_at: '2026-12-10', stale: 0, status: '正常监测' };
  });

  // ---------- 本地存储 ----------
  var KEY = 'qinghe_followup_state_v1';
  function load() {
    try {
      var s = JSON.parse(localStorage.getItem(KEY) || '{}');
      s.drafts = s.drafts || []; s.records = s.records || []; s.alerts = s.alerts || [];
      s.handoffs = s.handoffs || []; s.consultations = s.consultations || [];
      s.assignments = s.assignments || []; s.sessions = s.sessions || {};
      return s;
    } catch (e) { return { drafts: [], records: [], alerts: [], handoffs: [], consultations: [], assignments: [], sessions: {} }; }
  }
  function save(s) { localStorage.setItem(KEY, JSON.stringify(s)); }
  function uid(prefix) {
    return prefix + '-' + new Date().toISOString().replace(/[-:.T]/g, '').slice(0, 14) + '-' + Math.random().toString(16).slice(2, 8);
  }
  function now() { return new Date().toISOString().replace('T', ' ').slice(0, 19); }

  function currentUser(token) {
    if (!token) return null;
    var s = load();
    var u = s.sessions[token];
    return u || null;
  }
  function ok(data) { return { ok: true, data: data, error: null }; }
  function err(code, msg) { return { ok: false, data: null, error: { code: code, msg: msg } }; }
  function allowed(user, action) {
    return !!user && (ACTIONS[user.role] || []).indexOf(action) >= 0;
  }
  function response(obj, status) {
    return new Response(JSON.stringify(obj), {
      status: status || 200,
      headers: { 'Content-Type': 'application/json' }
    });
  }

  // ---------- 规则抽取（模型不可用时的确定性降级） ----------
  function extractFields(text, extra) {
    extra = extra || {};
    function pick(re) { var m = String(text || '').match(re); return m ? m[1].trim() : ''; }
    var pain = pick(/疼痛(?:评分|score)?\s*[:：]?\s*(\d{1,2})\s*分?/) || extra.pain_score || '';
    var temp = pick(/体温\s*[:：]?\s*(3[5-9](?:\.\d)?)\s*°?C?/) || extra.temperature || '';
    var hr = pick(/心率\s*[:：]?\s*(\d{2,3})\s*次?/) || extra.heart_rate || '';
    var sleep = /睡眠(一般|尚可|良好|差)|睡眠差/.test(text) ? (text.match(/睡眠(一般|尚可|良好|差)/) || [])[1] || '差' : '';
    var appetite = (text.match(/食欲(正常|尚可|下降|差)/) || [])[1] || '';
    var wound = (text.match(/(伤口[^\s，。；]{0,12}(?:干燥|无渗液|渗液|红肿|化脓)[^\s，。；]{0,8})/) || [])[1] || '';
    return {
      pain_score: pain, temperature: temp, heart_rate: hr,
      sleep: sleep, appetite: appetite, wound: wound,
      note: '术后情况由患者自述整理，待具名护士核对确认'
    };
  }
  function hits(text, words) {
    var found = [];
    words.forEach(function (w) { if (String(text || '').indexOf(w) >= 0) found.push(w); });
    return found;
  }

  // ---------- 可选模型调用（用户自行配置密钥，缺省则用规则模式） ----------
  function getApiKey() { try { return localStorage.getItem('qinghe_harness_key') || ''; } catch (e) { return ''; } }
  function modelAvailable() { return !!getApiKey(); }

  function callModel(messages) {
    var key = getApiKey();
    if (!key) return Promise.resolve(null);
    return fetch('https://api.deepseek.com/v1/chat/completions', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'Authorization': 'Bearer ' + key },
      body: JSON.stringify({ model: 'deepseek-flash', messages: messages, temperature: 0.2, max_tokens: 600, stream: false })
    }).then(function (r) { return r.ok ? r.json() : null; })
      .then(function (j) { return j && j.choices && j.choices[0] ? j.choices[0].message.content : null; })
      .catch(function () { return null; });
  }

  function modelExtract(text, extra) {
    var sys = '你是随访记录整理助手。只输出JSON，不要其他文字。字段：pain_score,temperature,heart_rate,sleep,appetite,wound,note。无法确定的字段填空字符串。只做事实整理，不做诊断、不给用药建议。';
    return callModel([{ role: 'system', content: sys }, { role: 'user', content: String(text || '') + '\n补充：' + JSON.stringify(extra || {}) }])
      .then(function (out) {
        if (!out) return { fields: extractFields(text, extra), degraded: true };
        try {
          var cleaned = out.replace(/```json|```/g, '').trim();
          var obj = JSON.parse(cleaned);
          return { fields: Object.assign(extractFields(text, extra), obj), degraded: false };
        } catch (e) { return { fields: extractFields(text, extra), degraded: true }; }
      });
  }

  function modelAnswer(question, patient, records, s) {
    var facts = {
      patient: patient,
      confirmed_records: s.records.filter(function (r) { return r.patient_id === patient.patient_id; })
        .map(function (r) { return { seq: r.seq, confirmed_by: r.confirmed_by, fields: r.fields }; })
    };
    var sys = '你是随访信息查询助手。只能依据给定JSON事实回答；事实中没有的信息必须明确说“资料中没有，需人工核实”。不要诊断、不要给用药建议、不要编造。回答简洁，100字以内。';
    return callModel([{ role: 'system', content: sys },
      { role: 'user', content: '事实：' + JSON.stringify(facts) + '\n问题：' + question }])
      .then(function (out) {
        if (out) return { answer: out, degraded: false };
        var rec = facts.confirmed_records;
        var a = patient.name + '（' + patient.patient_id + '）档案：出院批次 ' + patient.batch + '，' + patient.surgery +
          '，授权状态' + patient.authorization + '。已确认随访记录 ' + rec.length + ' 条。';
        if (/病理|用药|诊断|处方/.test(question)) a += '资料中没有相关记录，请人工核实。';
        a += ' 本助手不提供诊疗意见。';
        return { answer: a, degraded: true };
      });
  }

  // ---------- 路由 ----------
  function handle(method, path, body, token) {
    var s = load();
    var user = currentUser(token);

    // 健康检查 / 元数据
    if (path === '/health') return Promise.resolve(response(ok({ status: 'up', system: '智能患者随访监测系统（浏览器版）', harness_enabled: modelAvailable(), model: modelAvailable() ? 'deepseek-flash' : 'rule-based' })));
    if (path === '/api/meta' && method === 'GET') {
      return Promise.resolve(response(ok({
        system: { name: '智能患者随访监测系统', demo_mode: true },
        users: USERS.map(function (u) { return { username: u.username, display_name: u.display_name, role: u.role, role_label: u.role_label }; }),
        demo_password: '123456', model: modelAvailable() ? 'deepseek-flash' : 'rule-based',
        model_key_configured: modelAvailable()
      })));
    }

    // 鉴权
    if (path === '/api/auth/login' && method === 'POST') {
      var u = USERS.filter(function (x) { return x.username === body.username && x.password === body.password; })[0];
      if (!u) return Promise.resolve(response(err('BAD_CREDENTIALS', '账号或密码错误'), 401));
      var t = uid('TK');
      s.sessions[t] = { username: u.username, display_name: u.display_name, role: u.role };
      save(s);
      return Promise.resolve(response(ok({ token: t, username: u.username, display_name: u.display_name, role: u.role })));
    }
    if (path === '/api/auth/me' && method === 'GET') {
      if (!user) return Promise.resolve(response(err('UNAUTHORIZED', '未登录'), 401));
      var uu = USERS.filter(function (x) { return x.username === user.username; })[0] || user;
      return Promise.resolve(response(ok({
        username: uu.username, display_name: uu.display_name, role: uu.role, role_label: uu.role_label,
        actions: (ACTIONS[uu.role] || []).reduce(function (a, k) { a[k] = 'auto'; return a; }, {})
      })));
    }
    if (path === '/api/auth/logout' && method === 'POST') {
      if (token) { delete s.sessions[token]; save(s); }
      return Promise.resolve(response(ok({ logged_out: true })));
    }

    // 配置模型密钥
    if (path === '/api/config/model-key' && method === 'POST') {
      localStorage.setItem('qinghe_harness_key', String(body.key || '').trim());
      return Promise.resolve(response(ok({ configured: modelAvailable() })));
    }

    // 患者
    if (path === '/api/patients' && method === 'GET') {
      if (!user) return Promise.resolve(response(err('UNAUTHORIZED', '未登录'), 401));
      var list = PATIENTS.map(function (p) {
        var alertN = s.alerts.filter(function (a) { return a.patient_id === p.patient_id && a.status === 'pending'; }).length;
        var recN = s.records.filter(function (r) { return r.patient_id === p.patient_id; }).length;
        return Object.assign({}, p, {
          status: alertN ? '红旗升级中' : '正常监测', alert_count: alertN, record_count: recN
        });
      });
      return Promise.resolve(response(ok(list)));
    }
    var pm = path.match(/^\/api\/patients\/([^/]+)\/records$/);
    if (pm && method === 'GET') {
      if (!user) return Promise.resolve(response(err('UNAUTHORIZED', '未登录'), 401));
      return Promise.resolve(response(ok(s.records.filter(function (r) { return r.patient_id === pm[1]; }))));
    }
    var p2 = path.match(/^\/api\/patients\/([^/]+)$/);
    if (p2 && method === 'GET') {
      if (!user) return Promise.resolve(response(err('UNAUTHORIZED', '未登录'), 401));
      var pt = PATIENTS.filter(function (x) { return x.patient_id === p2[1]; })[0];
      return Promise.resolve(response(pt ? ok(pt) : err('PATIENT_NOT_FOUND', '患者不存在')));
    }

    // 监测上报
    if (path === '/api/monitor/submit' && method === 'POST') {
      if (!user) return Promise.resolve(response(err('UNAUTHORIZED', '未登录'), 401));
      if (!allowed(user, 'monitor_submit')) return Promise.resolve(response(err('PERMISSION_DENIED', '当前角色无权上报')));
      var patient = PATIENTS.filter(function (x) { return x.patient_id === body.patient_id; })[0];
      if (!patient) return Promise.resolve(response(err('PATIENT_NOT_FOUND', '患者不在只读名单中')));
      var text = String(body.statement || '');
      var rf = hits(text, REDFLAG);
      var taskId = uid('HT'), reportId = uid('RPT');
      if (rf.length) {
        s.alerts.unshift({ alert_id: uid('AL'), patient_id: body.patient_id, task_id: taskId, hits: rf,
          status: 'pending', created_at: now(), created_by: user.username });
        save(s);
        return Promise.resolve(response({
          ok: false, data: { task_id: taskId, report_id: reportId, hits: rf },
          error: { code: 'REDFLAG_HIT', msg: '检测到危险信号：' + rf.join('、') + '；问卷已停止，任务冻结并转人工升级' }
        }));
      }
      var extra = { pain_score: body.pain_score, temperature: body.temperature, heart_rate: body.heart_rate };
      return modelExtract(text, extra).then(function (res) {
        var draft = { draft_id: uid('DR'), task_id: taskId, report_id: reportId, patient_id: body.patient_id,
          fields: res.fields, source: res.degraded ? 'rule-based' : 'harness:deepseek-flash',
          degraded: res.degraded, created_at: now(), created_by: user.username };
        s.drafts.unshift(draft); save(s);
        return response(ok({ task_id: taskId, report_id: reportId, draft_id: draft.draft_id, fields: draft.fields,
          source: draft.source, degraded: draft.degraded, requires: ['护士核对草稿并具名确认'] }));
      });
    }

    if (path === '/api/monitor/confirm' && method === 'POST') {
      if (!user) return Promise.resolve(response(err('UNAUTHORIZED', '未登录'), 401));
      if (!allowed(user, 'record_confirm')) return Promise.resolve(response(err('PERMISSION_DENIED', '当前角色无权确认记录')));
      var name = String(body.confirmer || '').trim();
      if (!name) return Promise.resolve(response({ ok: false, data: null,
        error: { code: 'VALIDATION_ERROR', msg: '具名确认人不能为空' } }, 422));
      var d = s.drafts.filter(function (x) { return x.draft_id === body.draft_id; })[0];
      if (!d) return Promise.resolve(response(err('DRAFT_NOT_FOUND', '草稿不存在')));
      var seq = s.records.filter(function (r) { return r.patient_id === d.patient_id; }).length + 1;
      var rec = { record_id: uid('REC'), patient_id: d.patient_id, task_id: d.task_id, seq: seq,
        source: d.source, confirmed_by: name, confirmed_at: now(), fields: d.fields };
      s.records.unshift(rec);
      s.drafts = s.drafts.filter(function (x) { return x.draft_id !== body.draft_id; });
      save(s);
      return Promise.resolve(response(ok({ record_id: rec.record_id, seq: seq, confirmed_by: name })));
    }

    if (path === '/api/monitor/override' && method === 'POST') {
      if (!user) return Promise.resolve(response(err('PERMISSION_DENIED', '只有专科医生可覆盖记录')));
      var base = s.records.filter(function (r) { return r.record_id === body.record_id; })[0];
      if (!base) return Promise.resolve(response(err('RECORD_NOT_FOUND', '记录不存在')));
      var seq2 = s.records.filter(function (r) { return r.patient_id === base.patient_id; }).length + 1;
      var ov = { record_id: uid('REC'), patient_id: base.patient_id, task_id: base.task_id, seq: seq2,
        source: 'specialist-override', confirmed_by: String(body.reviewer || user.display_name), confirmed_at: now(),
        fields: Object.assign({}, base.fields, body.fields || {}), overrides: base.record_id };
      s.records.unshift(ov); save(s);
      return Promise.resolve(response(ok({ record_id: ov.record_id, seq: seq2 })));
    }

    // 告警
    if (path === '/api/alerts/handle' && method === 'POST') {
      if (!allowed(user, 'redflag_review')) return Promise.resolve(response(err('PERMISSION_DENIED', '只有专科医生可复核红旗')));
      var a = s.alerts.filter(function (x) { return x.alert_id === body.alert_id; })[0];
      if (!a) return Promise.resolve(response(err('ALERT_NOT_FOUND', '告警不存在')));
      a.status = 'handled'; a.reviewer = body.reviewer; a.note = body.note || ''; a.handled_at = now(); save(s);
      return Promise.resolve(response(ok({ alert_id: a.alert_id, status: 'handled' })));
    }

    // 交接
    if (path === '/api/handoff' && method === 'POST') {
      if (!allowed(user, 'handoff_submit')) return Promise.resolve(response(err('PERMISSION_DENIED', '当前角色无权发起交接')));
      var required = ['task_id','batch','authorization','questionnaire','nurse_record','current_version','unresolved','submitter'];
      var miss = required.filter(function (k) { return !String(body[k] || '').trim(); });
      if (miss.length) return Promise.resolve(response(err('MISSING_FIELDS', '交接六要素缺失：' + miss.join('、'))));
      var h = { handoff_id: uid('HO'), payload: body, submitted_by: body.submitter, submitted_at: now(),
        accepted_by: '', accepted_at: '', status: 'pending' };
      s.handoffs.unshift(h); save(s);
      return Promise.resolve(response(ok({ handoff_id: h.handoff_id, status: 'pending', message_equals_transfer: false })));
    }
    if (path === '/api/handoff/accept' && method === 'POST') {
      if (!allowed(user, 'handoff_accept')) return Promise.resolve(response(err('PERMISSION_DENIED', '只有专科医生可接手')));
      var ho = s.handoffs.filter(function (x) { return x.handoff_id === body.handoff_id; })[0];
      if (!ho) return Promise.resolve(response(err('HANDOFF_NOT_FOUND', '交接不存在')));
      if (!String(body.receiver || '').trim()) return Promise.resolve(response(err('NAME_REQUIRED', '接手人须具名')));
      ho.status = '已交接'; ho.accepted_by = body.receiver; ho.accepted_at = now(); save(s);
      return Promise.resolve(response(ok({ handoff_id: ho.handoff_id, status: ho.status, accepted_by: ho.accepted_by })));
    }

    // 咨询
    if (path === '/api/consult' && method === 'POST') {
      if (!user) return Promise.resolve(response(err('UNAUTHORIZED', '未登录'), 401));
      if (!allowed(user, 'consult')) return Promise.resolve(response(err('PERMISSION_DENIED', '当前角色无权咨询')));
      var q = String(body.question || '');
      var rf2 = hits(q, REDFLAG);
      var pt2 = PATIENTS.filter(function (x) { return x.patient_id === body.patient_id; })[0];
      if (!pt2) return Promise.resolve(response(err('PATIENT_NOT_FOUND', '患者不存在')));
      if (rf2.length) {
        return Promise.resolve(response(ok({ chat_id: uid('CH'), answer: '检测到危险信号（' + rf2.join('、') + '），已停止自动答复并转人工升级。',
          degraded: false, escalated: true, trace: [] })));
      }
      return modelAnswer(q, pt2, s, s).then(function (r) {
        var out = r.answer;
        if (FORBIDDEN.some(function (w) { return out.indexOf(w) >= 0; })) {
          out = '该问题涉及诊疗判断，本助手不作回答，请转交护士/医生人工处理。';
        }
        var chat = { chat_id: uid('CH'), patient_id: body.patient_id, question: q, answer: out,
          degraded: r.degraded, created_at: now(), created_by: user.username };
        s.consultations.unshift(chat); save(s);
        return response(ok({ chat_id: chat.chat_id, answer: out, degraded: r.degraded, escalated: false,
          trace: [{ step: 1, action: { tool: r.degraded ? 'rule-based' : 'harness:deepseek-flash', args: {} } }],
          disclaimer: '本答复仅用于随访信息整理，不提供诊疗意见。' }));
      });
    }

    // 总览
    if (path === '/api/overview' && method === 'GET') {
      if (!user) return Promise.resolve(response(err('UNAUTHORIZED', '未登录'), 401));
      var drafts = s.drafts.map(function (d) { return Object.assign({}, d); });
      var alerts = s.alerts.map(function (a) { return Object.assign({}, a); });
      var handoffs = s.handoffs.map(function (h) { return Object.assign({}, h, { payload: h.payload }); });
      var chats = s.consultations.map(function (c) { return Object.assign({}, c); });
      return Promise.resolve(response(ok({ drafts: drafts, alerts: alerts, handoffs: handoffs, consultations: chats })));
    }

    // 人手安排
    if (path === '/api/staff' && method === 'GET') {
      if (!user) return Promise.resolve(response(err('UNAUTHORIZED', '未登录'), 401));
      return Promise.resolve(response(ok(USERS.filter(function (u) { return ['nurse','specialist','head'].indexOf(u.role) >= 0; })
        .map(function (u) { return { username: u.username, display_name: u.display_name, role: u.role, role_label: u.role_label }; }))));
    }
    if (path === '/api/staff/assignments' && method === 'GET') {
      if (!allowed(user, 'staff_schedule')) return Promise.resolve(response(err('PERMISSION_DENIED', '只有负责人可查看人手安排')));
      return Promise.resolve(response(ok(s.assignments)));
    }
    if (path === '/api/staff/schedule' && method === 'POST') {
      if (!allowed(user, 'staff_schedule')) return Promise.resolve(response(err('PERMISSION_DENIED', '只有负责人可安排人手')));
      var pt3 = PATIENTS.filter(function (x) { return x.patient_id === body.patient_id; })[0];
      if (!pt3) return Promise.resolve(response(err('PATIENT_NOT_FOUND', '患者不存在')));
      var st = USERS.filter(function (x) { return x.username === body.staff_username; })[0];
      if (!st) return Promise.resolve(response(err('STAFF_NOT_FOUND', '医护账号不存在')));
      var as = { assignment_id: uid('AS'), patient_id: body.patient_id, staff_username: st.username,
        staff_name: st.display_name, shift: body.shift, note: body.note || '', created_by: user.username, created_at: now() };
      s.assignments.unshift(as); save(s);
      return Promise.resolve(response(ok(as)));
    }

    // 用户列表
    if (path === '/api/users' && method === 'GET') {
      if (!allowed(user, 'user_list')) return Promise.resolve(response(err('PERMISSION_DENIED', '当前角色无权查看账号列表')));
      return Promise.resolve(response(ok(USERS.map(function (u) {
        return { username: u.username, role: u.role, display_name: u.display_name, role_label: u.role_label, active: 1 };
      }))));
    }

    return Promise.resolve(response(err('NOT_FOUND', '接口不存在：' + path), 404));
  }

  // ---------- 拦截 fetch ----------
  var nativeFetch = window.fetch.bind(window);
  window.fetch = function (input, init) {
    var url = (typeof input === 'string') ? input : (input && input.url) || '';
    var method = ((init && init.method) || 'GET').toUpperCase();
    if (url.indexOf('/api/') >= 0 || url.indexOf('/health') >= 0) {
      var path = url.replace(/^https?:\/\/[^/]+/, '').split('?')[0];
      var headers = (init && init.headers) || {};
      var token = '';
      if (headers.Authorization) token = String(headers.Authorization).replace(/^Bearer\s+/i, '');
      else if (headers.authorization) token = String(headers.authorization).replace(/^Bearer\s+/i, '');
      var body = init && init.body ? (typeof init.body === 'string' ? JSON.parse(init.body) : init.body) : null;
      try {
        return handle(method, path, body || {}, token);
      } catch (e) {
        return Promise.resolve(response(err('CLIENT_ERROR', String(e && e.message || e)), 500));
      }
    }
    return nativeFetch(input, init);
  };
})();
