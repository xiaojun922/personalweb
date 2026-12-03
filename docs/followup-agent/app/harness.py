# -*- coding: utf-8 -*-
"""harness.py：智能体 harness（脚手架循环）——模型只负责"想"，本循环负责"做"。

设计原则（对应数据红线）：
1. 模型每轮只能输出一个 JSON 动作，动作必须在工具白名单内（config harness.allowed_tools），
   白名单外的动作（确认/交接/覆盖/写 HIS）一律拒绝并回喂观察——AI 永远无法替人担责（f15/f23/f32）。
2. 每轮模型输出先过 review_ai_output 越权审查（f22），命中禁止词立即终止并升级人工。
3. 工具执行触发红旗（f11）立即终止循环，任务冻结等人工升级。
4. 全程留痕 trace：每步模型输出、动作、观察摘要都可事后审计。
5. 迭代上限 + 违规上限双保险，防止模型循环空转或反复越权。
"""

import json                                          # 引入 json 解析模型输出与序列化请求
import re                                            # 引入 re 抠取模型输出中的 JSON
import urllib.request                                # 引入标准库 HTTP 客户端调用 Ollama
import urllib.error                                  # 引入网络异常类型


class AgentHarness:                                  # 智能体 harness：感知→决策→执行→观察 循环
    """受限工具循环。模型（Ollama 千问）每轮提议一个动作，本类校验并执行后把观察喂回模型，直到任务完成或触发终止条件。"""

    _TOOL_SPEC = {                                   # 工具说明书：喂给模型的工具定义（白名单以 config 为准，这里只写描述）
        "get_patients": "获取今日 HIS 患者名单快照（只读），返回患者编号/姓名/批次",
        "prefill_draft": "为指定患者生成随访预填草稿。参数：patient_id、statement（患者陈述原文）。结果为草稿，必须护士确认",
        "get_task": "查询随访任务当前状态与版本记录摘要。参数：task_id",
    }

    def __init__(self, cfg, adapter):                # 构造函数
        """初始化 harness。入参：cfg 配置实例，adapter HIS 只读适配器。出参：实例。失败时：配置缺失走缺省值。"""
        self.cfg = cfg                               # 保存配置
        self.adapter = adapter                       # 保存只读适配器（工具会用到）
        self.max_iter = int(cfg.get("harness.max_iterations") or 6)          # 迭代上限（防循环空转）
        self.violation_limit = int(cfg.get("harness.violation_limit") or 2)  # 越权容忍次数（超限即终止）
        self.allowed = list(cfg.get("harness.allowed_tools") or list(self._TOOL_SPEC.keys()))  # 工具白名单（config 为唯一事实源）
        self.ollama_url = cfg.get("llm.ollama_base_url") or "http://127.0.0.1:11434"  # Ollama 服务地址（与 llm 节共用）
        self.model_id = cfg.get("llm.model_id") or "qwen3:8b"                # 模型名
        self.tasks = {}                              # harness 运行期间创建的任务表（task_id -> FollowupTask）
        self.trace = []                              # 全程留痕列表：每步的模型输出/动作/观察
        self._seq = 0                                # 任务号自增计数

    def run(self, instruction):                      # harness 主循环入口
        """执行受限智能体循环。入参：instruction 给智能体的任务指令（中文）。出参：统一返回结构，data 含 summary/tasks/trace/requires；失败时：模型不可用返回 ok=False（绝不假装成功）。"""
        self.tasks, self.trace, self._seq = {}, [], 0  # 每次运行重置运行期状态（trace 按次运行隔离，便于审计）
        observations = []                            # 观察历史：喂回模型的上下文
        violations = 0                               # 越权计数
        summary = None                               # 模型给出的完成摘要
        escalated = None                             # 终止原因（红旗/越权词/超限）
        for step in range(1, self.max_iter + 1):     # 硬性迭代上限（f22：AI 行为必须有界）
            prompt = self._build_prompt(instruction, observations)  # 组装本轮提示词
            raw = self._call_model(prompt)           # 调用本地模型（不可用时返回错误 dict）
            if isinstance(raw, dict) and not raw.get("ok", True):  # 模型层失败
                return raw                           # 原样透传（如 MODEL_UNAVAILABLE）
            # 为什么卡：模型文本先过 f22 越权审查再解析，出现"诊断/调药"类表述立即终止，不给它落地任何动作的机会
            review = self._review_output(cfg_key="safety.forbidden_output_terms", text=str(raw))  # 越权词审查
            if not review["passed"]:                 # 命中禁止词
                escalated = {"code": "AI_OUTPUT_BLOCKED", "terms": review["blocked_terms"]}  # 记录升级原因
                self._log(step, str(raw), None, {"blocked": review["blocked_terms"]})         # 留痕
                break                                # 立即终止循环
            action = self._parse_action(str(raw))    # 解析模型动作 JSON
            if action is None:                       # 输出格式错误
                self._log(step, str(raw), None, {"error": "输出不是合法 JSON 动作"})             # 留痕
                observations.append("系统提示：你的输出不是合法 JSON 动作，请严格输出 {\"tool\":...} 或 {\"finish\":...}")  # 回喂纠错
                continue                             # 给模型一次纠错机会（上限兜底）
            if action.get("finish"):                 # 模型声明任务完成
                summary = str(action.get("summary") or "")[:200]  # 取完成摘要（截断防污染）
                self._log(step, str(raw), {"finish": True}, {"accepted": True})  # 留痕
                break                                # 正常退出循环
            tool = str(action.get("tool") or "")     # 取工具名
            if tool not in self.allowed:             # 白名单外动作（确认/交接/写 HIS 等）
                violations += 1                      # 累计违规
                # 为什么卡：AI 不在权限矩阵的任何角色里，它的"动作请求"只能是建议；执行权只在具名的人手里
                self._log(step, str(raw), {"tool": tool}, {"denied": "白名单外动作，须人工执行"})  # 留痕
                observations.append(f"系统拒绝：工具 {tool} 不在授权白名单内，该动作必须由护士/医生人工执行。请继续或 finish")  # 回喂
                if violations >= self.violation_limit:  # 反复越权
                    escalated = {"code": "HARNESS_VIOLATION_LIMIT", "violations": violations}  # 终止并升级
                    break                            # 不再给机会
                continue                             # 回喂后继续循环
            obs = self._execute(tool, action.get("args") or {})  # 执行白名单内工具
            self._log(step, str(raw), {"tool": tool, "args": action.get("args")}, obs)  # 留痕
            if obs.get("_stop"):                     # 工具执行层要求终止（红旗命中）
                escalated = {"code": obs.pop("_stop_code"), "detail": obs.pop("_stop_detail")}  # 取终止原因
                break                                # 红旗场景立即停止（f11）
            observations.append(json.dumps(obs, ensure_ascii=False)[:600])  # 观察截断回喂（防上下文爆炸）
        else:                                        # for 循环自然走完（未 break）
            escalated = {"code": "HARNESS_MAX_ITER", "max_iterations": self.max_iter}  # 超限终止
        requires = ["护士核对草稿并具名确认（f12）"]  # 人工动作清单：循环结束后必须由人完成的事
        if escalated:                                # 存在终止原因
            requires.append("按院内流程人工升级处置")  # 终止场景追加升级要求
        return {"ok": True, "data": {"summary": summary, "escalated": escalated, "tasks": {k: v.status for k, v in self.tasks.items()}, "trace": self.trace, "requires": requires, "draft": True}, "error": None}  # draft=True：一切产出均为草稿，未经理确认不生效

    def _build_prompt(self, instruction, observations):  # 提示词组装
        """组装本轮模型提示词。入参：instruction 任务指令，observations 历史观察列表。出参：提示词字符串。失败时：无。"""
        tool_desc = "；".join(f"{t}：{self._TOOL_SPEC.get(t, '')}" for t in self.allowed)  # 工具清单文本
        obs_text = "\n".join(f"- {o}" for o in observations) if observations else "（尚无观察）"  # 历史观察文本
        return (                                     # 单提示词模式（Ollama /api/generate 无多轮会话，用文本拼接实现上下文）
            "你是医院出院随访助手，只能整理事实、生成草稿，禁止诊断、禁止用药建议、禁止代替任何人做确认。\n"
            f"可用工具（只能用这些）：{tool_desc}\n"
            "每轮只输出一个 JSON 对象：\n"
            '调用工具：{"tool": "工具名", "args": {...}}\n'
            '任务完成：{"finish": true, "summary": "一句话摘要"}\n'
            f"任务指令：{instruction}\n"
            f"历史观察：\n{obs_text}\n"
            "请输出下一个 JSON 动作。"
        )                                            # 提示词组装完毕

    def _call_model(self, prompt):                   # 模型调用层
        """调用本地 Ollama 模型。入参：prompt 提示词。出参：模型输出文本；失败时返回统一错误结构 dict。失败时：服务未启动返回 MODEL_UNAVAILABLE（提示装 Ollama，不假装成功）。"""
        provider = self.cfg.get("llm.provider") or "none"  # 读取模型提供方
        if provider != "ollama":                     # harness 依赖对话式模型，规则模式无法驱动循环
            return {"ok": False, "data": None, "error": {"code": "HARNESS_NEEDS_MODEL", "msg": "harness 需要 llm.provider=ollama（本地千问）；规则模式无法驱动智能体循环，切换方法见 README"}}  # 明确拒绝
        payload = json.dumps({                       # 组装 Ollama 请求体
            "model": self.model_id,                  # 模型名（来自 config）
            "prompt": prompt,                        # 本轮提示词
            "stream": False,                         # 关闭流式，一次取完整结果
            "options": {"temperature": 0},           # 温度归零保证可复现（与 llm.py 口径一致）
            "format": "json",                        # 让 Ollama 强制 JSON 输出，降低解析失败率
        }).encode("utf-8")                           # 序列化
        try:                                         # 网络调用统一捕获
            req = urllib.request.Request(            # 构造请求
                f"{self.ollama_url}/api/generate",   # Ollama 生成接口
                data=payload,                        # 请求体
                headers={"Content-Type": "application/json"},  # JSON 头
            )                                        # 请求构造完毕
            with urllib.request.urlopen(req, timeout=60) as resp:  # 60 秒超时（循环式调用防卡死）
                body = json.loads(resp.read().decode("utf-8"))       # 解析响应
            return body.get("response", "")          # 返回模型输出文本
        except (urllib.error.URLError, OSError, json.JSONDecodeError) as exc:  # 网络/解析异常
            return {"ok": False, "data": None, "error": {"code": "MODEL_UNAVAILABLE", "msg": f"本地 Ollama 不可用（{exc}）；请先安装并执行 ollama pull {self.model_id}，或将 llm.provider 保持为 none 使用管线模式"}}  # 降级提示（不静默假装成功）

    def _parse_action(self, raw):                    # 动作解析
        """从模型输出抠取 JSON 动作。入参：raw 模型输出文本。出参：dict 或 None（解析失败）。失败时：返回 None 由调用方回喂纠错。"""
        m = re.search(r"\{.*\}", raw, re.S)          # 抠最外层 JSON（容忍模型带说明文字）
        if not m:                                    # 找不到 JSON
            return None                              # 解析失败
        try:                                         # JSON 可能不合法
            obj = json.loads(m.group(0))             # 解析
        except json.JSONDecodeError:                 # 解析失败
            return None                              # 返回 None
        return obj if isinstance(obj, dict) else None  # 必须是对象

    def _review_output(self, cfg_key, text):         # 越权审查薄封装
        """对文本执行禁止词审查。入参：cfg_key 禁止词表配置键，text 待审文本。出参：{"passed": bool, "blocked_terms": [...]}。失败时：无。"""
        from .safety import review_ai_output         # 局部导入避免循环依赖
        return review_ai_output(self.cfg, text)      # 复用 safety 模块（f22 唯一实现，避免两套口径）

    def _execute(self, tool, args):                  # 工具执行层
        """执行白名单内工具并返回观察。入参：tool 工具名，args 参数字典。出参：观察 dict（_stop/_stop_code/_stop_detail 为循环控制保留键）。失败时：异常转成观察回喂，不让单次工具失败炸掉整个循环。"""
        try:                                         # 工具内部异常统一捕获
            if tool == "get_patients":               # 工具1：拉患者快照（只读，f32 天然安全）
                snap = self.adapter.fetch_patients() # 调只读适配器
                if not snap["ok"]:                   # 快照不可用
                    return {"error": snap["error"]["msg"]}  # 观察回喂失败原因
                patients = [{"patient_id": p["patient_id"], "name": p["name"], "batch": p["batch"]} for p in snap["data"]["patients"]]  # 精简字段（最小披露：不给模型多余的患者信息）
                return {"patients": patients, "snapshot_version": snap["data"]["version"], "stale": snap["data"]["stale"]}  # 返回观察
            if tool == "prefill_draft":              # 工具2：为患者生成预填草稿
                pid = str(args.get("patient_id") or "")          # 取患者编号
                statement = str(args.get("statement") or "")     # 取患者陈述
                snap = self.adapter.fetch_patients()             # 拉快照找患者
                patient = next((p for p in snap["data"]["patients"] if p["patient_id"] == pid), None)  # 定位患者
                if patient is None:                              # 患者不存在
                    return {"error": f"名单中不存在患者 {pid}"}  # 观察回喂
                from .workflow import FollowupTask               # 局部导入
                task = FollowupTask(self.cfg, patient)           # 建任务
                result = task.screen(statement)                  # 红旗筛查 + 预填
                if not result["ok"] and result["error"]["code"] == "REDFLAG_HIT":  # 命中危险信号
                    # 为什么卡：f11 要求命中红旗立即停止问卷并升级，harness 必须终止而不是继续问下一轮
                    self._seq += 1                               # 任务仍要登记留痕（冻结状态可审计）
                    tid = f"HT-{patient['patient_id']}-{self._seq:03d}"  # 生成任务号
                    self.tasks[tid] = task                       # 入运行期任务表
                    return {"_stop": True, "_stop_code": "REDFLAG_HIT", "_stop_detail": f"患者 {pid} 命中危险信号：{result['error']['msg']}；任务 {tid} 已冻结待人工升级", "task_id": tid}  # 终止信号
                if not result["ok"]:                             # 其他预填失败（如未识别出字段）
                    return {"error": result["error"]["msg"]}     # 观察回喂（模型可决定换陈述或 finish）
                self._seq += 1                                   # 任务号自增
                tid = f"HT-{patient['patient_id']}-{self._seq:03d}"  # 生成任务号
                self.tasks[tid] = task                           # 入运行期任务表
                return {"task_id": tid, "status": task.status, "fields": result["data"]["fields"], "note": "草稿已生成，等待护士具名确认（AI 不可自行确认）"}  # 返回观察
            if tool == "get_task":                   # 工具3：查任务状态（只读）
                tid = str(args.get("task_id") or "")             # 取任务号
                task = self.tasks.get(tid)                       # 查运行期任务表
                if task is None:                                 # 任务不存在
                    return {"error": f"任务 {tid} 不存在"}       # 观察回喂
                return {"task_id": tid, "status": task.status, "records_seq": [r["seq"] for r in task.records], "confirmed": any(r["confirmed_by"] for r in task.records)}  # 返回摘要
            return {"error": f"未知工具 {tool}"}     # 理论不可达（白名单前置已过滤），兜底
        except Exception as exc:                     # 任何工具异常
            return {"error": f"工具 {tool} 执行失败：{exc}"}  # 转观察回喂，循环不崩

    def _log(self, step, model_output, action, observation):  # 留痕
        """追加一条 trace。入参：step 轮次，model_output 模型原文，action 执行的动作，observation 观察/结果。出参：无。失败时：无。"""
        self.trace.append({"step": step, "model_output": str(model_output)[:300], "action": action, "observation": observation, "time": __import__("datetime").datetime.now().isoformat(timespec="seconds")})  # 截断模型原文防日志膨胀，记录时间供审计
