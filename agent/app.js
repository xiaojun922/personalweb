/* app.js：前端单页逻辑——登录、监测、咨询、确认、交接的交互与统一错误处理 */

// ============ 全局状态 ============
let token = localStorage.getItem('pm_token') || '';      // 登录令牌
let user = null;                                         // 当前用户
let meta = null;                                         // 系统元数据
let patients = [];                                       // 患者列表
let overview = null;                                     // 总览数据

// ============ 工具函数 ============
const $ = (id) => document.getElementById(id);            // 快捷取元素

function escapeHtml(s) {                                  // HTML 转义，防止注入
  return String(s ?? '').replace(/[&<>"']/g, (c) => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
}

function applyRoleUI() {                                  // 按权限显示/隐藏功能入口
  const canSchedule = !!(user?.actions?.staff_schedule);  // 负责人独有权限
  $('nav-staff').classList.toggle('hidden', !canSchedule);  // 普通医护看不到人手安排入口
  if (!canSchedule) {                                     // 无权限时不在菜单内
    const item = document.querySelector('.nav-item.active');  // 当前激活页
    if (item && item.dataset.page === 'staff') {          // 若停留在人手安排页
      document.querySelector('[data-page="overview"]').click();  // 退回总览
    }                                                     // 完毕
  }                                                       // 完毕
}                                                         // 函数结束

function toast(msg) {                                     // 右下角提示
  const el = $('toast');                                  // 取提示元素
  el.textContent = msg;                                   // 设置文本
  el.classList.remove('hidden');                          // 显示
  clearTimeout(toast.timer);                              // 清除旧定时器
  toast.timer = setTimeout(() => el.classList.add('hidden'), 3200);  // 3.2 秒后隐藏
}

async function api(path, options = {}) {                  // 统一 API 请求
  const headers = {'Content-Type': 'application/json', ...(options.headers || {})};  // 请求头
  if (token) headers.Authorization = 'Bearer ' + token;    // 附带令牌
  const resp = await fetch(path, {...options, headers});   // 发起请求
  let body;                                                // 响应体
  try { body = await resp.json(); } catch (e) { throw new Error('服务返回非 JSON 内容'); }  // 解析
  if (resp.status === 401) { logoutLocal(); throw new Error('登录已过期，请重新登录'); }  // 401 处理
  if (!body.ok) { throw new Error(body.error?.msg || '请求失败'); }  // 统一错误处理
  return body.data;                                        // 返回业务数据
}

function logoutLocal() {                                  // 本地清除登录态
  token = ''; user = null;                                // 清空状态
  localStorage.removeItem('pm_token');                    // 清除令牌
  $('app-view').classList.add('hidden');                  // 隐藏主界面
  $('login-view').classList.remove('hidden');             // 显示登录页
}

function statusBadge(status) {                            // 状态徽标渲染
  const cls = status.includes('红旗') ? 'st-red' : status.includes('待') ? 'st-draft' : status.includes('交接') ? 'st-done' : 'st-normal';  // 样式映射
  return `<span class="badge-status ${cls}">${escapeHtml(status)}</span>`;  // 返回 HTML
}

// ============ 登录 ============
async function loadMeta() {                               // 加载系统元数据与演示账号
  meta = await api('/api/meta');                          // 请求元数据
  $('demo-pwd').textContent = meta.demo_password;         // 显示演示密码
  $('demo-list').innerHTML = meta.users.map(u =>           // 渲染演示账号按钮
    `<button type="button" class="demo-chip" data-user="${escapeHtml(u.username)}">${escapeHtml(u.display_name)} · ${escapeHtml(u.role_label)}</button>`
  ).join('');                                             // 完毕
  $('model-badge').textContent = 'Harness API · ' + (meta.harness_model || '');  // 模型徽标
  $('demo-list').querySelectorAll('.demo-chip').forEach(btn => {  // 绑定点击
    btn.addEventListener('click', () => {                 // 点击事件
      $('login-username').value = btn.dataset.user;       // 填入账号
      $('login-password').value = meta.demo_password;     // 填入密码
    });                                                   // 完成
  });                                                     // 绑定结束
}

$('login-form').addEventListener('submit', async (e) => { // 登录表单提交
  e.preventDefault();                                     // 阻止默认提交
  $('login-error').textContent = '';                      // 清空错误
  try {                                                   // 请求登录
    const data = await api('/api/auth/login', {method: 'POST', body: JSON.stringify({
      username: $('login-username').value.trim(), password: $('login-password').value  // 表单值
    })});                                                 // 请求完毕
    token = data.token;                                   // 保存令牌
    user = await api('/api/auth/me');                     // 获取含权限清单的用户信息
    localStorage.setItem('pm_token', token);              // 持久化令牌
    $('login-view').classList.add('hidden');              // 隐藏登录
    $('app-view').classList.remove('hidden');             // 显示主界面
    $('user-info').textContent = `${user.display_name}（${user.role}）`;  // 用户信息
    applyRoleUI();                                        // 按角色显示可用功能
    await loadAll();                                      // 加载全部数据
  } catch (err) { $('login-error').textContent = err.message; }  // 显示错误
});

$('logout-btn').addEventListener('click', async () => {   // 退出登录
  try { await api('/api/auth/logout', {method: 'POST'}); } catch (e) {}  // 通知服务端
  logoutLocal();                                          // 本地清理
});

// ============ 导航 ============
document.querySelectorAll('.nav-item').forEach(btn => {  // 侧边栏导航
  btn.addEventListener('click', () => {                  // 点击事件
    document.querySelectorAll('.nav-item').forEach(b => b.classList.remove('active'));  // 清除激活
    btn.classList.add('active');                         // 设置激活
    document.querySelectorAll('.page').forEach(p => p.classList.add('hidden'));  // 隐藏所有页
    $('page-' + btn.dataset.page).classList.remove('hidden');  // 显示目标页
    if (btn.dataset.page === 'overview') loadOverview();  // 刷新总览
    if (btn.dataset.page === 'patients') loadPatients();  // 刷新患者
    if (btn.dataset.page === 'records' || btn.dataset.page === 'handoff') loadOverview();  // 刷新列表
  });                                                    // 完成
});

// ============ 总览 ============
async function loadAll() {                                // 登录后初始化
  await loadOverview();                                   // 总览
  await loadPatients();                                   // 患者
  populateSelects();                                      // 填充下拉框
}

async function loadOverview() {                           // 加载总览数据
  try {                                                   // 请求
    const [patientsData, listData] = await Promise.all([  // 并行请求
      api('/api/patients'), api('/api/overview')          // 两个接口
    ]);                                                   // 完毕
    patients = patientsData; overview = listData;         // 保存数据
    renderStats(); renderPatientTables(); renderCompactLists(); populateSelects();  // 渲染
  } catch (e) { toast(e.message); }                       // 提示错误
}

function renderStats() {                                  // 渲染统计卡片
  const red = overview.alerts.filter(a => a.status === 'open' && a.level === 'red').length;  // 未处置红旗
  const drafts = overview.drafts.filter(d => d.status === 'pending').length;  // 待确认草稿
  const confirmed = patients.filter(p => p.status === '正常监测').length;    // 正常患者
  const handoffs = overview.handoffs.filter(h => h.status === 'pending').length;  // 待接交接
  $('stats').innerHTML = [                                // 卡片数组
    ['在管患者', patients.length, ''],                    // 1
    ['正常监测', confirmed, 'teal'],                      // 2
    ['待确认草稿', drafts, 'amber'],                      // 3
    ['未处置红旗', red, 'red'],                           // 4
    ['待接交接', handoffs, 'amber'],                      // 5
  ].map(([label, value, cls]) => `<div class="stat"><div class="stat-label">${label}</div><div class="stat-value ${cls}">${value}</div></div>`).join('');  // 渲染完毕
}

function renderPatientTables() {                          // 渲染患者表格（总览与档案）
  const head = '<thead><tr><th>患者编号</th><th>姓名</th><th>年龄/性别</th><th>出院批次</th><th>术式</th><th>授权状态</th><th>状态</th><th>记录数</th></tr></thead>';  // 表头
  const body = patients.map(p => `<tr>
    <td class="link" data-open-patient="${escapeHtml(p.patient_id)}">${escapeHtml(p.patient_id)}</td>
    <td>${escapeHtml(p.name)}</td><td>${p.age} / ${escapeHtml(p.sex)}</td>
    <td>${escapeHtml(p.batch)}</td><td>${escapeHtml(p.surgery)}</td>
    <td>${escapeHtml(p.authorization)}</td><td>${statusBadge(p.status)}</td><td>${p.record_count}</td>
  </tr>`).join('');                                       // 表格内容
  const html = head + '<tbody>' + body + '</tbody>';      // 完整表格
  $('patient-table').innerHTML = html;                    // 总览表
  $('patient-detail-table').innerHTML = html;             // 档案表
  document.querySelectorAll('[data-open-patient]').forEach(el => {  // 绑定查看详情
    el.addEventListener('click', () => showPatientDetail(el.dataset.openPatient));  // 点击
  });                                                    // 完毕
}

function renderCompactLists() {                           // 总览页的紧凑列表
  const drafts = overview.drafts.filter(d => d.status === 'pending');  // 待确认
  $('overview-drafts').innerHTML = drafts.length ? drafts.map(d =>    // 渲染
    `<div class="list-item"><b>${escapeHtml(d.patient_id)}</b> · 草稿 ${escapeHtml(d.draft_id)}<div class="meta">来源：${escapeHtml(d.source)} · ${escapeHtml(d.created_at)}</div></div>`
  ).join('') : '<div class="empty">暂无待确认草稿</div>';  // 完毕
  const alerts = overview.alerts.filter(a => a.status === 'open');  // 未处置告警
  $('overview-alerts').innerHTML = alerts.length ? alerts.map(a =>
    `<div class="list-item"><b>${escapeHtml(a.patient_id)}</b> · ${escapeHtml(a.keywords)}<div class="meta">${escapeHtml(a.message)}</div></div>`
  ).join('') : '<div class="empty">暂无未处置告警</div>';  // 完毕
}

$('refresh-overview').addEventListener('click', loadOverview);  // 刷新按钮

// ============ 患者档案 ============
async function loadPatients() {                           // 加载患者档案页
  await loadOverview();                                   // 复用总览接口
}

async function showPatientDetail(pid) {                   // 显示患者详情
  try {                                                   // 请求详情与记录
    const [p, recs] = await Promise.all([api('/api/patients/' + encodeURIComponent(pid)), api('/api/patients/' + encodeURIComponent(pid) + '/records')]);  // 并行
    $('detail-title').textContent = `${p.name}（${p.patient_id}）`;  // 标题
    const fields = Object.entries(p).filter(([k]) => !['stale','record_count'].includes(k));  // 字段
    $('detail-content').innerHTML = `<div class="detail-grid">${fields.map(([k,v]) => `<div><b>${escapeHtml(k)}</b><br>${escapeHtml(v)}</div>`).join('')}</div>
      <hr style="border:0;border-top:1px solid var(--line);margin:14px 0">
      <b>具名确认记录（${recs.length} 条）</b>` + (recs.length ? recs.map(r =>
        `<div class="list-item">版本 ${r.seq} · 确认人 ${escapeHtml(r.confirmed_by)} · ${escapeHtml(r.confirmed_at)}<div class="meta">${escapeHtml(JSON.stringify(r.fields))}</div></div>`
      ).join('') : '<div class="empty">尚无已确认记录</div>');  // 内容完毕
    $('patient-detail').classList.remove('hidden');       // 显示详情面板
    $('patient-detail').scrollIntoView({behavior:'smooth'});  // 滚动
  } catch (e) { toast(e.message); }                       // 错误提示
}

// ============ 下拉框填充 ============
function populateSelects() {                              // 填充患者下拉框
  const options = patients.map(p => `<option value="${escapeHtml(p.patient_id)}">${escapeHtml(p.patient_id)} · ${escapeHtml(p.name)}</option>`).join('');  // 选项
  for (const id of ['monitor-patient','consult-patient','staff-patient']) {  // 三个下拉框
    const el = $(id); const old = el.value;              // 保存旧值
    el.innerHTML = options;                              // 填充
    if (old && [...el.options].some(o => o.value === old)) el.value = old;  // 恢复选择
  }                                                      // 完毕
}

// ============ 情况上报 ============
$('monitor-form').addEventListener('submit', async (e) => {  // 上报表单
  e.preventDefault();                                     // 阻止默认
  $('monitor-error').textContent = '';                    // 清空错误
  $('monitor-result').textContent = '正在调用 Harness 受限循环，请稍候……';  // 加载提示
  try {                                                   // 提交
    const data = await api('/api/monitor/submit', {method:'POST', body: JSON.stringify({
      patient_id: $('monitor-patient').value,            // 患者
      statement: $('monitor-statement').value,           // 陈述
      pain_score: $('monitor-pain').value,               // 疼痛
      temperature: $('monitor-temp').value,              // 体温
      heart_rate: $('monitor-hr').value                  // 心率
    })});                                                 // 完毕
    const fields = Object.entries(data.fields).map(([k,v]) => `  ${k}: ${v || '（未提取）'}`).join('\n');  // 字段文本
    $('monitor-result').innerHTML = `<b>任务：</b>${escapeHtml(data.task_id)}<br><b>草稿：</b>${escapeHtml(data.draft_id)}<br>
      <b>来源：</b>${escapeHtml(data.source)}${data.degraded ? '（规则降级：' + escapeHtml(data.degraded_reason) + '）' : ''}<br>
      <b>结构化草稿：</b>\n<pre style="white-space:pre-wrap">${escapeHtml(fields)}</pre>
      <b>人工动作：</b>${escapeHtml((data.requires || []).join('；'))}<br>
      <b>工具轨迹：</b>${(data.trace || []).map(t => `第${t.step}轮 ${t.action ? (t.action.tool || 'finish') : '审查拦截'}`).join(' → ') || '无'}`;  // 显示结果
    toast('草稿已生成，请到「随访记录」具名确认');          // 提示
  } catch (err) {                                         // 失败
    $('monitor-result').textContent = err.message;        // 显示错误
    $('monitor-error').textContent = err.message;         // 表单错误
  }                                                       // 完毕
});

// ============ 智能咨询 ============
function addBubble(text, cls) {                            // 添加聊天气泡
  const div = document.createElement('div');              // 创建元素
  div.className = 'chat-bubble ' + cls;                   // 样式
  div.textContent = text;                                 // 文本
  $('chat-messages').appendChild(div);                    // 加入
  $('chat-messages').scrollTop = $('chat-messages').scrollHeight;  // 滚动到底
}

async function sendConsult(question) {                    // 发送咨询
  const q = String(question || '').trim();                 // 问题
  if (!q) return;                                         // 空问题忽略
  addBubble(q, 'user');                                   // 显示用户消息
  $('consult-input').value = '';                          // 清空输入
  try {                                                   // 请求咨询
    const data = await api('/api/consult', {method:'POST', body: JSON.stringify({
      patient_id: $('consult-patient').value, question: q  // 参数
    })});                                                 // 完毕
    addBubble(data.answer + (data.degraded ? '\n\n（规则降级：' + data.degraded_reason + '）' : ''), 'ai');  // 回答
  } catch (err) { addBubble(err.message, 'error'); }        // 错误
}

$('consult-send').addEventListener('click', () => sendConsult($('consult-input').value));  // 发送按钮
$('consult-input').addEventListener('keydown', e => { if (e.key === 'Enter') sendConsult(e.target.value); });  // 回车发送
document.querySelectorAll('.chat-suggest .chip').forEach(btn => {  // 推荐问题
  btn.addEventListener('click', () => sendConsult(btn.dataset.q));  // 点击发送
});

// ============ 随访记录与交接 ============
async function renderRecords() {                          // 渲染记录页
  if (!overview) await loadOverview();                    // 确保数据已加载
  const drafts = overview.drafts;                         // 草稿
  $('draft-list').innerHTML = drafts.length ? drafts.map(d =>  // 渲染草稿
    `<div class="list-item"><b>${escapeHtml(d.patient_id)}</b> · ${escapeHtml(d.draft_id)} · 来源 ${escapeHtml(d.source)}
      <div class="meta">${escapeHtml(JSON.stringify(d.fields))}</div>
      <div style="margin-top:8px;display:flex;gap:8px">
        <input type="text" class="confirm-input" data-id="${escapeHtml(d.draft_id)}" placeholder="确认人姓名" style="max-width:180px;padding:6px 8px;border:1px solid var(--line);border-radius:7px">
        <button class="btn btn-primary btn-mini" data-confirm="${escapeHtml(d.draft_id)}" ${d.status !== 'pending' ? 'disabled' : ''}>具名确认</button>
        <span class="meta">${escapeHtml(d.status)}</span>
      </div></div>`
  ).join('') : '<div class="empty">暂无草稿</div>';        // 完毕
  const rows = await api('/api/overview');                 // 取最新数据
  const allRecords = [];                                   // 汇总记录
  for (const p of patients) {                             // 遍历患者
    const recs = await api(`/api/patients/${encodeURIComponent(p.patient_id)}/records`);  // 记录
    recs.forEach(r => allRecords.push({...r, patient_id: p.patient_id}));  // 加入
  }                                                       // 完毕
  allRecords.sort((a,b) => b.seq - a.seq);                 // 排序
  $('record-table').innerHTML = '<thead><tr><th>记录号</th><th>患者</th><th>版本</th><th>确认人</th><th>来源</th><th>字段</th></tr></thead><tbody>' + 
    allRecords.map(r => `<tr><td>${escapeHtml(r.record_id)}</td><td>${escapeHtml(r.patient_id)}</td><td>${r.seq}${r.overrides_seq ? `（覆盖 v${r.overrides_seq}）` : ''}</td><td>${escapeHtml(r.confirmed_by)}</td><td>${escapeHtml(r.source)}</td><td>${escapeHtml(JSON.stringify(r.fields))}</td></tr>`).join('') + '</tbody>';  // 表格
  document.querySelectorAll('[data-confirm]').forEach(btn => {  // 绑定确认
    btn.addEventListener('click', async () => {           // 点击事件
      const input = document.querySelector(`.confirm-input[data-id="${btn.dataset.confirm}"]`);  // 找输入框
      const name = input?.value.trim();                   // 确认人
      if (!name) { toast('请填写确认人姓名，禁止代签'); return; }  // 具名校验
      try {                                               // 请求确认
        await api('/api/monitor/confirm', {method:'POST', body: JSON.stringify({draft_id: btn.dataset.confirm, confirmer: name})});  // 提交
        toast('记录已确认并追加新版本');                   // 提示
        await loadOverview(); await renderRecords();       // 刷新
      } catch (e) { toast(e.message); }                   // 错误
    });                                                   // 完成
  });                                                     // 完毕
}

async function renderHandoff() {                          // 渲染交接页
  if (!overview) await loadOverview();                    // 确保数据
  $('alert-list').innerHTML = overview.alerts.length ? overview.alerts.map(a =>
    `<div class="list-item"><b>${escapeHtml(a.patient_id)}</b> · ${escapeHtml(a.level === 'red' ? '红旗' : '关注')} · ${escapeHtml(a.keywords)}
      <div class="meta">${escapeHtml(a.message)} · ${escapeHtml(a.status)}</div>
      ${a.status === 'open' ? `<div style="margin-top:8px;display:flex;gap:8px">
        <input type="text" class="review-input" data-id="${escapeHtml(a.alert_id)}" placeholder="专科复核人姓名" style="max-width:200px;padding:6px 8px;border:1px solid var(--line);border-radius:7px">
        <button class="btn btn-primary btn-mini" data-review="${escapeHtml(a.alert_id)}">具名复核</button></div>` : `<div class="meta">处置人：${escapeHtml(a.handled_by)} · ${escapeHtml(a.handled_at)}</div>`}
     </div>`
  ).join('') : '<div class="empty">暂无告警</div>';        // 完毕
  $('handoff-list').innerHTML = overview.handoffs.length ? overview.handoffs.map(h =>
    `<div class="list-item"><b>${escapeHtml(h.handoff_id)}</b> · 任务 ${escapeHtml(h.task_id)} · ${escapeHtml(h.status)}
      <div class="meta">${escapeHtml(JSON.stringify(h.payload))}</div>
      ${h.status === 'pending' ? `<div style="margin-top:8px;display:flex;gap:8px">
        <input type="text" class="accept-input" data-id="${escapeHtml(h.handoff_id)}" placeholder="接手人姓名" style="max-width:200px;padding:6px 8px;border:1px solid var(--line);border-radius:7px">
        <button class="btn btn-primary btn-mini" data-accept="${escapeHtml(h.handoff_id)}">接手确认</button></div>` : `<div class="meta">接手人：${escapeHtml(h.accepted_by)} · ${escapeHtml(h.accepted_at)}</div>`}
     </div>`
  ).join('') : '<div class="empty">暂无交接记录</div>';     // 完毕
  document.querySelectorAll('[data-review]').forEach(btn => btn.addEventListener('click', async () => {  // 红旗复核
    const input = document.querySelector(`.review-input[data-id="${btn.dataset.review}"]`);  // 输入
    const name = input?.value.trim(); if (!name) { toast('请填写专科复核人姓名'); return; }  // 校验
    try { await api('/api/alerts/handle', {method:'POST', body: JSON.stringify({alert_id: btn.dataset.review, reviewer: name, note: '已按院内流程升级'})}); toast('告警已具名复核'); await loadOverview(); await renderHandoff(); } catch (e) { toast(e.message); }  // 提交
  }));                                                    // 完毕
  document.querySelectorAll('[data-accept]').forEach(btn => btn.addEventListener('click', async () => {  // 交接确认
    const input = document.querySelector(`.accept-input[data-id="${btn.dataset.accept}"]`);  // 输入
    const name = input?.value.trim(); if (!name) { toast('请填写接手人姓名'); return; }  // 校验
    try { await api('/api/handoff/accept', {method:'POST', body: JSON.stringify({handoff_id: btn.dataset.accept, receiver: name})}); toast('交接已具名确认闭环'); await loadOverview(); await renderHandoff(); } catch (e) { toast(e.message); }  // 提交
  }));                                                    // 完毕
}

$('handoff-form').addEventListener('submit', async (e) => {  // 发起交接
  e.preventDefault();                                     // 阻止默认
  $('handoff-error').textContent = '';                    // 清空错误
  try {                                                   // 提交
    await api('/api/handoff', {method:'POST', body: JSON.stringify({
      task_id: $('ho-task').value.trim(), batch: $('ho-batch').value.trim(),  // 字段
      authorization: $('ho-auth').value.trim(), questionnaire: $('ho-questionnaire').value.trim(),  // 字段
      nurse_record: $('ho-record').value.trim(), current_version: $('ho-version').value.trim(),  // 字段
      unresolved: $('ho-unresolved').value.trim(), submitter: $('ho-submitter').value.trim()  // 字段
    })});                                                 // 完毕
    toast('交接已发起，须接手人具名确认后闭环');            // 提示
    $('handoff-form').reset();                            // 重置
    await loadOverview(); await renderHandoff();           // 刷新
  } catch (err) { $('handoff-error').textContent = err.message; }  // 错误
});

// ============ 人手安排（仅负责人） ============
async function renderStaff() {                            // 渲染人手安排页
  try {                                                   // 请求医护与安排记录
    const [members, assignments] = await Promise.all([api('/api/staff'), api('/api/staff/assignments')]);  // 并行
    const sel = $('staff-member'); const old = sel.value; // 保存旧选择
    sel.innerHTML = members.map(m => `<option value="${escapeHtml(m.username)}">${escapeHtml(m.display_name)} · ${escapeHtml(m.role_label || m.role)}</option>`).join('');  // 填充医护
    if (old && [...sel.options].some(o => o.value === old)) sel.value = old;  // 恢复
    $('staff-list').innerHTML = assignments.length ? assignments.map(a =>  // 渲染安排记录
      `<div class="list-item"><b>${escapeHtml(a.patient_id)}</b> → ${escapeHtml(a.staff_name)} · ${escapeHtml(a.shift)}
        <div class="meta">${escapeHtml(a.note)} · 安排人 ${escapeHtml(a.created_by)} · ${escapeHtml(a.created_at)}</div></div>`
    ).join('') : '<div class="empty">暂无人手安排记录</div>';  // 完毕
  } catch (e) { toast(e.message); }                       // 错误提示
}                                                         // 函数结束

$('staff-form').addEventListener('submit', async (e) => {  // 保存安排
  e.preventDefault();                                     // 阻止默认
  $('staff-error').textContent = '';                      // 清空错误
  try {                                                   // 提交
    await api('/api/staff/schedule', {method:'POST', body: JSON.stringify({
      patient_id: $('staff-patient').value,              // 患者
      staff_username: $('staff-member').value,           // 医护
      shift: $('staff-shift').value,                     // 班次
      note: $('staff-note').value                        // 说明
    })});                                                 // 完毕
    toast('人手安排已保存');                              // 提示
    $('staff-shift').value = ''; $('staff-note').value = '';  // 清空
    await renderStaff();                                  // 刷新
  } catch (err) { $('staff-error').textContent = err.message; }  // 错误
});                                                       // 完毕

$('staff-refresh').addEventListener('click', renderStaff);  // 刷新按钮

// ============ 页面切换钩子 ============
function showPageHook(page) {                             // 页面切换后渲染
  if (page === 'records') renderRecords();                // 记录页
  if (page === 'handoff') renderHandoff();                // 交接页
  if (page === 'staff') renderStaff();                    // 人手安排页（仅负责人）
}                                                         // 钩子完毕
document.querySelectorAll('.nav-item').forEach(btn => {   // 追加切换监听
  btn.addEventListener('click', () => showPageHook(btn.dataset.page));  // 调用钩子
});                                                       // 完毕

// ============ 初始化 ============
window.addEventListener('DOMContentLoaded', async () => { // 页面加载完成
  try { await loadMeta(); } catch (e) { toast(e.message); }  // 元数据
  if (token) {                                            // 已有令牌
    try {                                                 // 恢复会话
      user = await api('/api/auth/me');                   // 获取当前用户
      $('login-view').classList.add('hidden');            // 隐藏登录
      $('app-view').classList.remove('hidden');           // 显示主界面
      $('user-info').textContent = `${user.display_name}（${user.role}）`;  // 用户信息
      applyRoleUI();                                      // 按角色显示可用功能
      await loadAll();                                    // 加载数据
    } catch (e) { logoutLocal(); }                        // 令牌失效
  }                                                       // 完毕
});                                                       // 初始化结束
