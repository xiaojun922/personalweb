# 智能患者情况监测与记录系统

基于 `xiaojun922/personalweb` 的 `docs/` 基础资料（出院随访与患者协作业务挖掘报告、现场调研报告、访谈记录、流程图、系统架构设计）实现的 FastAPI 全栈系统：登录界面、患者监测上报、受限 Harness 智能体循环、具名确认与版本化记录、红旗升级、交接闭环、智能咨询。

## 1. 快速启动

```bash
cd patient-monitoring-system
python -m pip install -r requirements.txt
cp .env.example .env          # 在 .env 中填入自己的 HARNESS_API_KEY（切勿提交 .env 到仓库）
python main.py api            # 默认 http://127.0.0.1:8765
```

浏览器打开 <http://127.0.0.1:8765>，接口文档见 <http://127.0.0.1:8765/docs>。

演示账号（密码 `123456`）：`head01` 护理部负责人、`nurse01` 普通医护（随访护士）、`doctor01` 专科医生、`manager01` 患者服务经理、`admin01` 管理员。

**负责人与普通医护的区别**：两者都能上报监测、确认记录、咨询和发起交接；负责人额外拥有「人手安排」权限（`staff_schedule`），可为患者指定随访医护与班次。普通医护的界面不会出现人手安排入口，接口层也会硬拒绝。

## 2. 已实现的业务闭环

1. **登录与权限白名单**：PBKDF2 口令散列 + 会话令牌；角色-动作矩阵在 `config.yaml`，未定义动作一律拒绝。
2. **患者监测上报**：提交患者/家属陈述与自述体征 → 红旗词确定性检测优先 → Harness 受限循环生成结构化草稿。
3. **Harness API 接入**：模型层使用 OpenAI 兼容 Chat Completions，实测密钥对应 `https://api.deepseek.com/v1`，模型 `deepseek-flash`（备选 `deepseek-v4-pro`）。密钥只从 `.env` 的 `HARNESS_API_KEY` 读取，代码中无硬编码。
4. **具名确认与版本化记录**：AI 产物永远是草稿；护士具名确认后追加版本记录，专科覆盖也只追加新版本并指回原版本，原记录不可改写。
5. **红旗升级**：命中危险信号立即停止问卷、冻结任务、生成告警，须专科医生具名复核。
6. **交接闭环**：六要素缺一不可，发起人/接手人均须具名，“发消息”不等于责任转移。
7. **智能咨询**：基于只读患者快照与已确认记录回答；模型输出过越权词审查，附免责声明，全程 trace 留痕。
8. **持久化与审计**：SQLite 存储（替代原资料的纯内存演示），关键动作写入 `audit_log`。

## 3. Harness 的安全边界

| 约束 | 实现 |
|---|---|
| AI 不诊断/调药/代签 | 系统提示词 + `safety.review_ai_output` 输出审查，命中禁止词整体拦截 |
| AI 只能提议白名单工具 | `config.yaml harness.tools`，确认/覆盖/交接/HIS 写入永远不在名单内 |
| 红旗先于模型 | `safety.redflag_gate` 在调用 Harness 前确定性检测，命中即冻结 |
| 循环有界 | 迭代上限 6、越权上限 2，全程 trace 留痕 |
| 模型不可用不停摆 | 自动降级规则抽取/确定性回答，响应中标记 `degraded` 与原因 |

## 4. 目录结构

```
patient-monitoring-system/
├── main.py                 # 启动入口：api / verify / demo
├── config.yaml             # 唯一配置入口（阈值、词表、权限、模型地址）
├── .env                    # Harness API 密钥（不入库）
├── app/
│   ├── api.py              # FastAPI 路由 + 静态页面
│   ├── core.py             # 配置、统一返回、SQLite、会话、权限
│   ├── safety.py           # 红旗检测、越权词审查
│   ├── harness.py          # DeepSeek 驱动的受限工具循环
│   ├── workflow.py         # 监测、确认、覆盖、告警、交接、咨询
│   ├── models.py           # Pydantic 请求模型
│   └── __init__.py
├── static/                 # 登录页 + 单页应用（原生 HTML/CSS/JS）
├── tests/verify.py         # 25 项端到端验证（含可选真实 API 验证）
└── data/                   # SQLite 数据库（运行后生成）
```

## 5. 验证

```bash
python main.py verify                    # 24 项离线红线断言 + 1 项可选 API 测试
LIVE_HARNESS_TEST=1 python main.py verify  # 额外验证真实 Harness API 连通性
python main.py demo                      # 打印演示账号与模型配置
```

## 6. 主要接口

| 方法 | 路径 | 功能 |
|---|---|---|
| POST | `/api/auth/login` | 登录 |
| GET | `/api/patients` | 患者监测总览 |
| POST | `/api/monitor/submit` | 上报情况并生成草稿（红旗冻结） |
| POST | `/api/monitor/confirm` | 护士具名确认草稿 |
| POST | `/api/monitor/override` | 专科追加覆盖版本 |
| POST | `/api/consult` | 智能咨询（Harness 驱动） |
| POST | `/api/alerts/handle` | 红旗人工复核 |
| POST | `/api/handoff` / `/api/handoff/accept` | 发起交接 / 接手确认 |
| GET | `/api/overview` | 草稿、告警、交接、咨询列表 |

## 7. 已知限制（如实声明）

- 患者数据为内置合成演示数据（`demo_mode: true`），未接真实 HIS；系统也不存在 HIS 写入路径。
- 红旗词表未经专科医生审定（`redflag_threshold_confirmed: false`），仅用于演示，不得作为真实升级判定依据。
- 未接真实患者身份系统，登录使用本地演示账号，仅适合本地试点与历史回放。
- 完成率 85% 为占位指标，分母口径未固定前不用于验收。
