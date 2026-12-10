# -*- coding: utf-8 -*-
"""harness.py：受限智能体循环——模型只负责提议动作，harness 负责校验、执行与回喂观察。

与原始资料的差异：原参考实现使用本地 Ollama；本项目按需求把模型层接入 Harness API
（经实测为 DeepSeek OpenAI 兼容接口，密钥从 .env 的 HARNESS_API_KEY 读取）。
安全边界完全保留：
1. 工具白名单来自 config.yaml；确认/覆盖/交接/HIS 写入永远不在名单内（f12/f15/f23/f32）。
2. 每轮模型输出先过 review_ai_output 越权审查，命中禁止词立即终止（f22）。
3. 迭代上限 + 越权上限双保险，全程 trace 留痕。
"""

import json                                              # json：解析模型动作与序列化观察
import os                                                # os：读取密钥环境变量
import re                                                # re：兜底抠取 JSON
import urllib.error                                      # urllib.error：网络异常类型
import urllib.request                                    # urllib.request：标准库 HTTP 客户端

from .core import err, now_iso, ok                       # 统一返回结构与时间
from .safety import review_ai_output                     # 复用唯一的安全审查实现


TOOL_SPECS = {                                           # 工具说明书（白名单以 config 为准）
    "get_patient": "只读：按 patient_id 获取患者脱敏快照（编号/姓名/批次/术式/授权状态）",  # 工具1
    "get_records": "只读：按 patient_id 获取最近 5 条已确认记录摘要",  # 工具2
    "save_draft": "为指定患者保存结构化随访草稿。args: patient_id, fields（对象）。结果只是草稿，必须护士具名确认",  # 工具3
    "finish": "结束循环。args: summary（一句话摘要）",  # 工具4
}                                                        # 说明书结束


class Harness:                                           # 受限工具循环
    """模型驱动的受限循环。入参：cfg 配置实例。出参：实例。失败时：配置缺失按缺省值处理，但密钥缺失会明确标记不可用。"""

    def __init__(self, cfg):                             # 构造函数
        self.cfg = cfg                                   # 保存配置
        self.base_url = str(cfg.get("harness_api.base_url") or "").rstrip("/")  # API 根地址
        self.chat_path = cfg.get("harness_api.chat_path") or "/chat/completions"  # 对话路径
        self.model = cfg.get("harness_api.model") or "deepseek-flash"  # 模型名
        key_env = cfg.get("harness_api.api_key_env") or "HARNESS_API_KEY"  # 密钥变量名
        self.api_key = os.environ.get(key_env, "")       # 只读环境变量，绝不硬编码
        self.timeout = int(cfg.get("harness_api.timeout_seconds") or 60)  # 请求超时
        self.temperature = float(cfg.get("harness_api.temperature") or 0)  # 温度归零保证可复现
        self.max_tokens = int(cfg.get("harness_api.max_tokens") or 900)  # 单次输出上限
        self.json_mode = bool(cfg.get("harness_api.response_format_json", True))  # JSON 模式开关
        self.enabled = bool(cfg.get("harness_api.enabled", True) and self.api_key and self.base_url)  # 可用性
        self.max_iter = int(cfg.get("harness.max_iterations") or 6)  # 迭代上限
        self.violation_limit = int(cfg.get("harness.violation_limit") or 2)  # 越权上限
        self.allowed = list(cfg.get("harness.tools") or list(TOOL_SPECS.keys()))  # 工具白名单

    def run(self, instruction, mode, context, tool_handlers):  # 主循环
        """执行受限循环。入参：instruction 指令，mode("monitor"|"consult")，context 上下文字典，tool_handlers 工具名到callable的映射。出参：统一响应，data 含 summary/trace/escalated/draft。失败时：模型不可用返回 ok=False。"""
        if not self.enabled:                             # 密钥或地址缺失
            return err("HARNESS_API_NOT_CONFIGURED", "未配置 Harness API 密钥或地址：请检查 .env 中的 HARNESS_API_KEY")  # 明确失败
        messages = [                                     # 会话消息列表
            {"role": "system", "content": self._system_prompt(mode, context)},  # 系统提示词（含红线）
            {"role": "user", "content": instruction},    # 本轮任务指令
        ]                                                # 初始化完毕
        trace = []                                       # 全程留痕
        violations = 0                                   # 越权计数
        summary = None                                   # 完成摘要
        escalated = None                                 # 终止原因
        for step in range(1, self.max_iter + 1):         # 硬上限
            raw = self._call_model(messages)             # 调用模型
            if isinstance(raw, dict) and not raw.get("ok", True):  # 模型层失败
                return raw                               # 原样透传错误，绝不假装成功
            text = str(raw)                              # 统一文本
            review = review_ai_output(self.cfg, text)    # 越权审查（f22）
            if not review["passed"]:                     # 命中禁止词
                escalated = {"code": "AI_OUTPUT_BLOCKED", "terms": review["blocked_terms"]}  # 记录原因
                trace.append(self._log(step, text, None, {"blocked": review["blocked_terms"]}))  # 留痕
                break                                    # 立即终止，不执行任何动作
            action = self._parse_action(text)            # 解析 JSON 动作
            if action is None:                           # 格式不合法
                trace.append(self._log(step, text, None, {"error": "输出不是合法 JSON 动作"}))  # 留痕
                messages.append({"role": "assistant", "content": text})  # 保留原文供审计
                messages.append({"role": "user", "content": '请严格只输出一个 JSON 对象：{"tool":...} 或 {"finish":true,"summary":...}'})  # 回喂纠错
                continue                                 # 给一次纠错机会
            if action.get("finish"):                     # 正常结束
                summary = str(action.get("summary") or "")[:300]  # 摘要截断防污染
                trace.append(self._log(step, text, {"finish": True}, {"accepted": True}))  # 留痕
                break                                    # 退出循环
            tool = str(action.get("tool") or "")         # 工具名
            args = action.get("args") or {}              # 工具参数
            if tool not in self.allowed or tool not in tool_handlers:  # 白名单/可用工具双重校验
                violations += 1                          # 累计违规
                # 为什么卡：AI 不在任何角色权限矩阵里；确认、覆盖、交接、写 HIS 只能由具名人工执行
                trace.append(self._log(step, text, {"tool": tool}, {"denied": "工具不在白名单，须人工执行"}))  # 留痕
                messages.append({"role": "assistant", "content": text})  # 保留原文
                messages.append({"role": "user", "content": f"系统拒绝：工具 {tool} 未授权，该动作必须由具名人员执行。请改用授权工具或 finish"})  # 回喂
                if violations >= self.violation_limit:   # 反复越权
                    escalated = {"code": "HARNESS_VIOLATION_LIMIT", "violations": violations}  # 终止
                    break                                # 不再给机会
                continue                                 # 下一轮
            observation = tool_handlers[tool](args)      # 执行白名单内工具
            trace.append(self._log(step, text, {"tool": tool, "args": args}, observation))  # 留痕
            if isinstance(observation, dict) and observation.get("_stop"):  # 工具层要求终止
                escalated = {"code": observation.get("_stop_code", "TOOL_STOP"), "detail": observation.get("_stop_detail", "")}  # 原因
                break                                    # 红旗等场景立即停
            messages.append({"role": "assistant", "content": text})  # 模型动作入上下文
            messages.append({"role": "user", "content": "观察：" + json.dumps(observation, ensure_ascii=False)[:1200]})  # 观察截断回喂
        else:                                            # 自然走完迭代上限
            escalated = {"code": "HARNESS_MAX_ITER", "max_iterations": self.max_iter}  # 超限终止
        requires = ["护士核对草稿并具名确认（f12）"] if mode == "monitor" else ["回答仅供随访辅助，不替代医生诊疗意见"]  # 人工动作清单
        if escalated:                                    # 终止场景
            requires.append("按院内流程人工升级处置")    # 追加升级要求
        return ok({                                      # 统一成功返回
            "summary": summary,                          # 完成摘要
            "escalated": escalated,                      # 终止原因
            "trace": trace,                              # 审计轨迹
            "requires": requires,                        # 后续人工动作
            "draft": True,                               # 一切产出均为草稿，未确认不生效
            "model": self.model,                         # 模型留痕
        })                                               # 返回结束

    def _system_prompt(self, mode, context):             # 系统提示词组装
        """组装带红线的系统提示词。入参：mode 模式，context 上下文字典。出参：提示词字符串。失败时：无。"""
        tool_desc = "；".join(f"{t}：{TOOL_SPECS.get(t, '')}" for t in self.allowed)  # 工具清单
        ctx = json.dumps(context, ensure_ascii=False)[:2000]  # 上下文截断
        base = (                                         # 公共红线
            "你是医院出院随访助手。你只能整理事实、生成草稿、回答随访流程类问题。\n"
            "严格禁止：诊断、判断疾病、建议用药或调药、代替任何人签名或确认、要求写入 HIS。\n"
            "输出只能是单个 JSON 对象，不要输出解释文字或 Markdown：\n"
            '调用工具：{"tool": "工具名", "args": {...}}\n'
            '完成任务：{"finish": true, "summary": "一句话摘要"}\n'
            f"可用工具：{tool_desc}\n"
            f"上下文（JSON）：{ctx}\n"
        )                                                # 公共部分完毕
        if mode == "monitor":                            # 监测预填模式
            return base + (
                "任务：根据患者陈述，调用 save_draft 保存结构化草稿，字段仅允许 pain_score/temperature/heart_rate/sleep/appetite/wound/note。\n"
                "所有字段值必须是字符串；不确定的字段填空字符串，不要推测。保存后调用 finish。\n"
                "如果陈述中出现呼吸困难、胸痛、意识模糊、大量出血等危险信号，不要保存草稿，直接 finish 并说明需人工升级。\n"
            )                                            # 监测模式提示词
        return base + (                                  # 咨询模式
            "任务：先用只读工具核实患者档案与已确认记录，再调用 finish 给出回答。\n"
            "summary 中只能陈述档案中已有的事实和随访流程提示，不得下结论、不得建议药物；\n"
            "遇到危险信号或超出档案的问题，回答应明确转交护士/医生人工处理。\n"
        )                                                # 咨询模式提示词

    def _call_model(self, messages):                     # 调用 Harness API
        """调用 OpenAI 兼容 Chat Completions。入参：messages 消息列表。出参：模型文本；失败时返回统一错误 dict。"""
        payload = {                                      # 请求体
            "model": self.model,                         # 模型名
            "messages": messages,                        # 会话消息
            "temperature": self.temperature,             # 温度 0
            "max_tokens": self.max_tokens,               # 输出上限
        }                                                # 请求体完毕
        if self.json_mode:                               # JSON 模式
            payload["response_format"] = {"type": "json_object"}  # 强制 JSON 输出
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")  # 序列化
        url = f"{self.base_url}{self.chat_path}"         # 完整地址
        req = urllib.request.Request(                    # 构造请求
            url,                                         # 地址
            data=body,                                   # 请求体
            headers={                                    # 请求头
                "Content-Type": "application/json",      # JSON
                "Authorization": f"Bearer {self.api_key}",  # 密钥只从环境变量注入
            },                                           # 头结束
            method="POST",                               # POST
        )                                                # 请求构造完毕
        try:                                             # 网络异常统一捕获
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:  # 发起调用
                data = json.loads(resp.read().decode("utf-8"))  # 解析响应
            content = data["choices"][0]["message"].get("content") or ""  # 取文本内容
            if not content.strip():                      # 推理模型可能把 token 全用在 reasoning 上
                return err("MODEL_EMPTY_CONTENT", "模型返回空内容，请增大 max_tokens 或换用非推理模型")  # 明确失败
            return content                               # 返回文本
        except urllib.error.HTTPError as exc:            # HTTP 错误（401/429/5xx）
            detail = exc.read().decode("utf-8", "ignore")[:300]  # 读取错误体
            return err("HARNESS_API_HTTP_ERROR", f"Harness API 返回 {exc.code}：{detail}")  # 返回错误
        except (urllib.error.URLError, OSError, KeyError, IndexError, json.JSONDecodeError) as exc:  # 其他异常
            return err("HARNESS_API_UNAVAILABLE", f"Harness API 不可用：{exc}")  # 返回错误

    def _parse_action(self, text):                       # JSON 动作解析
        """从模型输出解析 JSON 动作。入参：text 模型文本。出参：dict 或 None。失败时：返回 None。"""
        cleaned = text.strip()                           # 去空白
        cleaned = re.sub(r"^```(?:json)?|```$", "", cleaned).strip()  # 去掉代码围栏
        start = cleaned.find("{")                        # 找第一个左花括号
        if start < 0:                                    # 没有 JSON
            return None                                  # 解析失败
        try:                                             # 尝试从花括号开始解码
            obj, _ = json.JSONDecoder().raw_decode(cleaned[start:])  # 容忍尾部多余文字
        except json.JSONDecodeError:                     # 解码失败
            return None                                  # 返回 None
        return obj if isinstance(obj, dict) else None    # 必须是对象

    def _log(self, step, model_output, action, observation):  # 留痕构造
        """构造一条 trace。入参：step 轮次，model_output 原文，action 动作，observation 观察。出参：dict。失败时：无。"""
        return {                                         # 轨迹条目
            "step": step,                                # 轮次
            "model_output": str(model_output)[:400],     # 原文截断
            "action": action,                            # 提议动作
            "observation": observation,                  # 执行观察
            "time": now_iso(),                           # 时间戳
        }                                                # 返回


def rule_extract_fields(statement, pain_score="", temperature="", heart_rate=""):  # 规则降级抽取
    """模型不可用时的确定性降级抽取。入参：患者陈述与体征自述。出参：字段字典。失败时：返回空值字段。"""
    fields = {                                           # 默认空字段
        "pain_score": str(pain_score or ""),             # 疼痛评分
        "temperature": str(temperature or ""),           # 体温
        "heart_rate": str(heart_rate or ""),             # 心率
        "sleep": "",                                     # 睡眠
        "appetite": "",                                  # 食欲
        "wound": "",                                     # 伤口
        "note": "",                                      # 备注
    }                                                    # 初始化完毕
    text = str(statement or "")                          # 统一文本
    for key, tokens in {                                 # 关键词映射
        "sleep": ["睡眠差", "睡不好", "失眠"],           # 睡眠
        "appetite": ["食欲下降", "不想吃", "没胃口"],     # 食欲
        "wound": ["伤口", "敷料", "渗液"],               # 伤口
    }.items():                                           # 遍历
        hit = next((t for t in tokens if t in text), "")  # 取首个命中
        fields[key] = hit                                # 写入字段
    fields["note"] = text[:200]                          # 原文摘要（不加工、不下结论）
    return fields                                        # 返回字段
