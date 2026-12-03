# 出院随访与患者协作 · 智能体系统（阶段 0：离线可跑骨架）

依据调研材料 healthcare-f01–f54 的硬约束实现，当前为**纯离线演示模式**：
不连接真实 HIS、不发起外呼、不写任何库；所有患者数据为内置合成演示数据。

## 目录结构

```
followup-agent/
├── config.yaml          # 全局配置：阈值/词表/权限矩阵/模型/harness（唯一配置入口）
├── requirements.txt     # 依赖清单（PyYAML + FastAPI + uvicorn）
├── main.py              # CLI 入口：demo / agent / api / verify
├── app/
│   ├── core.py          # 统一返回结构、配置加载、角色权限校验
│   ├── safety.py        # 红旗检测、AI 越权词拦截、动作统一卡点
│   ├── his.py           # HIS 只读适配器（版本/每日刷新/待刷新拦截）
│   ├── llm.py           # 预填引擎：规则模式（默认）/ Ollama 千问 / transformers
│   ├── workflow.py      # 随访任务状态机：预填→确认→交接→闭环
│   ├── harness.py       # 智能体 harness：受限工具循环（模型提议→白名单校验→执行→观察回喂）
│   └── api.py           # 本地 HTTP API（FastAPI 实现，自动交互文档 /docs）
└── tests/
    └── verify.py        # 端到端验证脚本（38 条红线断言）
```

## 启动与自测

```bash
# 1) 安装依赖（PyYAML + FastAPI + uvicorn）
python -m pip install -r requirements.txt

# 2) 自测：38 条数据红线断言（应输出 38/38 通过，退出码 0）
python tests/verify.py

# 3) 演示：离线跑通全流程（红旗拦截→预填→确认→交接→闭环→三次未接）
python main.py demo

# 4) 智能体 harness 循环演示（需先启用 Ollama，见下文；未启用会打印启用指引）
python main.py agent

# 5) 启动本地 API（只绑 127.0.0.1）
python main.py api
```

## API 速查（均为统一返回结构 {"ok","data","error"}）

| 方法 | 路径 | 说明 |
|------|------|------|
| GET  | /health | 健康检查 |
| GET  | /patients | 患者快照（带 version / stale 标记） |
| GET  | /record/{task_id} | 查看任务版本化记录（参数直接写在路径里） |
| POST | /followup | `{"patient_id","statement"}` 创建任务+红旗筛查+预填 |
| POST | /confirm | `{"task_id","nurse"}` 护士具名确认入库 |
| POST | /handoff/submit | `{"task_id","role","package"}` 发起交接（六要素校验） |
| POST | /handoff/accept | `{"task_id","receiver"}` 接手人具名确认闭环 |
| POST | /no_answer | `{"task_id"}` 记录一次未接通 |

示例：

```bash
curl -X POST http://127.0.0.1:8710/followup -H "Content-Type: application/json" -d "{\"patient_id\":\"DEMO-001\",\"statement\":\"患者自述疼痛评分：2\"}"
curl -X POST http://127.0.0.1:8710/confirm   -H "Content-Type: application/json" -d "{\"task_id\":\"T-DEMO-001-001\",\"nurse\":\"林亦舟\"}"
```

## FastAPI 使用入门（给没用过的人看）

FastAPI 是这次唯一引入的 Web 框架（你已确认），配合 uvicorn 运行。三分钟上手：

1. **启动服务**：`python main.py api`。启动后终端会停住（这是正常的，服务正在运行），按 Ctrl+C 关闭。
2. **打开交互文档**：浏览器访问 `http://127.0.0.1:8710/docs`。这是 FastAPI 自动生成的可视化调试页——每个接口都能点开 "Try it out"，填参数、点 Execute，不用写任何 curl。
3. **改接口去哪**：全部路由都写在 `app/api.py`。加一个接口只需三步：
   - 写一个 Pydantic 模型（class XxxReq(BaseModel)）声明请求体字段，字段类型/必填自动校验；
   - 用 `@app.post("/路径")` 装饰一个函数，函数入参写 `req: XxxReq` 即可拿到校验后的数据；
   - 函数里调用业务方法，返回统一结构（用文件里现成的 `_ok()` / `_fail()`）。
4. **报错怎么看**：缺字段/类型不对时 FastAPI 自动返回 422，`detail` 数组里写明缺了哪个字段；业务失败返回统一结构里的 `error.code` + 中文 `msg`，两层分开看。
5. **常用命令**：`pip install fastapi uvicorn` 装依赖；`uvicorn app.api:app --reload` 可热重载开发（改代码自动重启，本项目默认入口 `python main.py api` 不带热重载，避免演示时进程状态漂移）。

## 已实现的硬约束（对应证据编号）

| 约束 | 实现 | 证据 |
|------|------|------|
| HIS 只读、无写入授权 | 适配器仅只读；mode≠readonly 拒绝启动；任何角色 his_write=deny | f32 |
| 每日刷新、版本同步、超期标待刷新、快照不得伪装当前 | 快照带 version/stale；stale 数据禁止进入预填 | f34 |
| 危险信号立即停止问卷并升级 | 命中红旗词表即冻结任务，等待人工处置 | f11 |
| 辅助结果显示原记录、未经确认不得覆盖 | 记录只追加版本；护士覆盖=deny；专科覆盖须具名确认 | f15 |
| AI 不诊断/调药/代签 | 越权词表整体拦截 AI 输出；禁止动作入权限矩阵 | f22/f52 |
| 交接六要素、接手人确认才闭环 | 缺要素拒绝；发消息≠责任转移；匿名确认拒绝 | f23 |
| 三次未接搁置、阈值未拍板 | 计数达阈值仅搁置挂起，不自动判定安全 | f10 |
| 完成口径未固定不得当验收 | metrics.metric_denominator_fixed=false | f53 |
| 反馈关联原编号与版本 | 记录/交接包均带版本与任务号 | f54 |
| 患者晚间偏好、家属协助 | followup.contact_window / assist_family_contact | f50 |
| 问卷模板须专科审核 | questionnaire_publish=confirm；红旗词表 audited 状态可见 | f21 |

## 千问模型接入（已支持 Ollama）

config.yaml 的 `llm` 节：`provider: none` 为规则模式（当前默认，零模型依赖）。

**方式一：Ollama（推荐，部署最简单）**
```bash
# 1) 安装 Ollama 后拉取模型（约 5GB，Q4 量化）
ollama pull qwen3:8b
# 2) 把 config.yaml 中 llm.provider 改为 "ollama" 即可
```
模型不可用或抽取为空时**自动降级规则模式**，响应带 `degraded: true` 与原因留痕。

**方式二：transformers 本地权重**：需确认显卡配置，并在 `llm.revision`
锁定权重版本 commit（未锁定时系统拒绝启动模型预填，保证回放可复现）。

## 智能体 harness（受限工具循环）

`app/harness.py` 实现了一个标准智能体 harness：**模型只负责"想"（每轮提议一个 JSON 动作），
harness 负责"做"（校验→执行→把观察喂回模型），循环直到完成或触发终止条件**。

与通用 harness 的关键区别（评审重点）：医疗场景下 AI 不能自主决策，所以控制权被刻意锁死——

- **工具白名单**（`config.yaml harness.allowed_tools`）：只有 `get_patients`（只读快照）、
  `prefill_draft`（生成草稿）、`get_task`（查状态）三个只读/草稿类工具；
  **确认、交接、覆盖记录、写 HIS 永远不在名单内**——AI 请求即被拒绝并回喂，反复越权（≥2 次）终止转人工（f15/f23/f32）。
- **每轮输出先过 f22 越权审查**：模型文本出现"诊断/调药"等禁止词，循环立即终止并标记升级。
- **工具触发红旗（f11）立即终止**：任务冻结待人工升级。
- **迭代上限 6 轮 + 全程 trace 留痕**：每轮的模型输出、动作、观察均可事后审计。
- **产出永远标记 `draft: true`**：循环结束后 `requires` 明确列出必须由护士完成的人工动作。

启用方式与 Ollama 相同（`llm.provider: ollama`）；规则模式下 `python main.py agent`
会明确拒绝并打印指引，绝不假装成功。API 调用：`POST /agent/run`，body 为
`{"instruction": "查看今日患者名单，为其中的患者逐一生成随访预填草稿建议"}`。

## 已知边界

- 红旗词表为演示用，未经专科审定（`safety.redflag_threshold_confirmed: false`）。
- 任务表为内存存储，进程重启即清空；持久化属后续阶段。
- 傅景（隐私质控）未访谈，隐私/留存/审计规则未落地，故不接真实数据源。
