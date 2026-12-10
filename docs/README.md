# 出院随访与患者协作 · 智能体系统

> 开源创新思维综合项目 · 清禾综合医院骨科术后出院随访场景
> AI 随访记录辅助 + 排程辅助 + 红旗升级 + 交接闭环，全程数据红线代码级卡死。

## 一、项目简介

针对清禾综合医院骨科常规术后出院随访的三大痛点（随访时效不足、文书重复填写、危险信号升级与交接留痕缺位），基于四份实地调研材料（业务挖掘报告 / 现场调研报告 / 访谈记录 / 流程图）设计并实现的可运行智能体系统。

**核心设计原则**：AI 只做受限字段抽取与排程辅助，所有输出均为草稿，必须经随访护士具名确认才入库；AI 禁止诊断、调药、写入 HIS、覆盖已确认记录、代签、自动判定完成——这些不是文档里的口号，而是测试脚本逐条断言的代码卡点（当前 38/38 通过）。系统包含一个**智能体 harness**（`app/harness.py`）：模型每轮提议动作，harness 按工具白名单校验执行并回喂观察，AI 无法触达任何须人工担责的动作。

- 详细设计：见 [系统架构设计.md](系统架构设计.md)
- 调研依据：见 [出院随访与患者协作-业务挖掘报告.md](出院随访与患者协作-业务挖掘报告.md) 等四份材料（所有实现决策可追溯到证据编号 f01–f54）

## 二、目录结构

```
docs/
├── README.md                ← 本文件
├── LICENSE                  ← MIT 开源协议
├── 系统架构设计.md            ← 分层架构 / 数据模型 / 接口设计 / 红线卡点
├── 技术方案.md / 技术方案.docx ← 技术方案文档
├── 出院随访与患者协作-业务挖掘报告.md   ← 调研材料（证据编号来源）
├── 出院随访与患者协作-现场调研报告.md
├── 访谈记录-report.md
├── 流程图.md
├── index.html               ← 项目介绍页
├── MVP系统Demo/             ← 静态原型页（界面示意）
├── MVP开发提示词/           ← 开发过程记录
└── followup-agent/          ← ★ 可运行后端系统（FastAPI + 智能体 harness）
    ├── main.py              # 入口：demo / agent / api / verify 四个子命令
    ├── config.yaml          # 唯一配置入口（词表/权限矩阵/阈值/模型/harness 白名单，零硬编码）
    ├── requirements.txt     # 依赖：PyYAML + FastAPI + uvicorn
    ├── app/                 # 业务包（core/safety/his/llm/workflow/harness/api）
    └── tests/verify.py      # 38 条红线断言的端到端验证脚本
```

## 三、运行方式

```bash
cd followup-agent
python -m pip install -r requirements.txt
```

| 命令 | 作用 |
|---|---|
| `python tests/verify.py` | 运行 38 条数据红线断言（应输出 38/38 通过） |
| `python main.py demo` | 离线跑通全流程演示（创建任务→预填→确认→交接闭环） |
| `python main.py agent` | 智能体 harness 循环演示（需启用 Ollama；未启用时打印启用指引） |
| `python main.py api` | 启动本地 API 服务（`http://127.0.0.1:8710`） |

服务启动后浏览器打开 `http://127.0.0.1:8710/docs`，可看到 FastAPI 自动生成的交互式调试页，每个接口可直接 "Try it out" 调用。

## 四、依赖

- Python 3.10+
- PyYAML（配置解析）
- FastAPI + uvicorn（Web 服务）
- 可选：本地 Ollama 服务 + `qwen3:8b` 模型（启用真实 LLM 抽取；未安装时系统自动降级规则模式，不影响运行）

## 五、测试

```bash
cd followup-agent
python tests/verify.py
```

38 条断言覆盖 10 组卡点：统一返回结构、HIS 只读与新鲜度、红旗检测、AI 越权拦截、预填-确认-版本化链路、交接六要素闭环、权限矩阵兜底、三次未接搁置、LLM 降级留痕、智能体 harness 循环（白名单拒绝/迭代上限/越权词终止/红旗终止）。

## 六、部署与配置说明

- 监听地址固定 `127.0.0.1`（患者数据不出本机）；端口在 `config.yaml` 的 `system.api_port` 修改。
- 所有阈值、红旗词表、权限矩阵、交接要素、模型配置集中在 `config.yaml`，代码零硬编码、零密钥。
- 启用真实 LLM：安装 Ollama 并 `ollama pull qwen3:8b`，然后把 `config.yaml` 中 `llm.provider` 改为 `"ollama"` 即可；模型不可用时自动降级规则模式并在响应中留痕。

## 七、已知局限（如实声明）

1. 任务与记录为内存存储，进程重启即清空；持久化是下一阶段第一件事。
2. 红旗词表为演示口径，须专科医生审定后（`redflag_threshold_confirmed: true`）才能用于真实升级判定。
3. `demo_mode: true`，仅使用内置合成演示数据，未连接真实 HIS。
4. 完成 85% 率目标为占位，分母口径经业务负责人固定前不作为验收依据。

## 八、智能患者情况监测与记录系统（新增）

完整可运行产物见 [patient-monitoring-system/](patient-monitoring-system/README.md)。该系统在上述资料基础上补齐了登录界面、智能咨询界面、SQLite 持久化、审计留痕，并把受限 harness 循环接入 OpenAI 兼容模型 API（密钥从 `.env` 读取，不入库）。

```bash
cd patient-monitoring-system
python -m pip install -r requirements.txt
cp .env.example .env          # 填入自己的 HARNESS_API_KEY
python main.py verify         # 25 项红线断言
python main.py api            # http://127.0.0.1:8765
```

演示账号：`head01` 护理部负责人（比普通医护多一项「人手安排」权限）/ `nurse01` 普通医护 / `doctor01` / `manager01` / `admin01`，密码 `123456`。

## License

[MIT](LICENSE)
