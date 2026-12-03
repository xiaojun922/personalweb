# -*- coding: utf-8 -*-
"""llm.py：模型接入层——默认规则模式（零依赖可跑），支持 Ollama 本地千问 / transformers 本地权重。"""

import json                                         # 引入 json 解析 Ollama 响应
import re                                            # 引入 re 做规则抽取
import urllib.request                                # 引入标准库 HTTP 客户端调用 Ollama（不引入额外依赖）
import urllib.error                                  # 引入网络异常类型用于降级捕获


class PrefillEngine:                                 # 预填引擎：规则模式 / 千问模式统一出口
    """把患者自然语言陈述转成结构化字段草稿；所有输出都是"草稿"，必须护士确认后才能入库（f12/f15）。"""

    _RULES = [                                       # 规则模式的抽取规则：正则 + 字段名 + 中文标签
        (r"疼痛\s*(?:评分|分数)?\s*[：:]?\s*([0-9]|10)", "pain_score", "疼痛评分"),      # 疼痛评分 0-10
        (r"体温\s*[：:]?\s*(3[0-9](?:\.[0-9])?)", "temperature", "体温"),              # 体温 36-39.x
        (r"(?:已经|已)(?:停|停用)([^，。；\s]{1,6}药)", "medication_note", "用药备注"),  # 已停某药（仅记录事实，不作建议）
        (r"伤口\s*(?:有|出现)?\s*(红肿|渗液|化脓|裂开)", "wound_state", "伤口状态"),    # 伤口异常描述
        (r"((?:还没|没有|未)排气)", "bowel_state", "排气情况"),                        # 排气异常（捕获组：group(1) 取完整短语）
    ]

    def __init__(self, cfg):                         # 构造函数
        """初始化引擎。入参：cfg 配置实例。出参：实例。失败时：provider 未知值在调用时才报错（延迟校验）。"""
        self.cfg = cfg                               # 保存配置
        self.provider = cfg.get("llm.provider") or "none"  # 读取模型提供方，缺省规则模式
        self.model_id = cfg.get("llm.model_id")      # 读取模型 ID（千问模式下使用）
        self.revision = cfg.get("llm.revision")      # 读取权重版本锁定值
        self.ollama_url = cfg.get("llm.ollama_base_url") or "http://127.0.0.1:11434"  # Ollama 服务地址（默认本机端口）

    def prefill(self, statement):                    # 预填入口
        """生成结构化草稿。入参：statement 患者陈述文本。出参：统一返回结构，data 含 fields/源信息/是否草稿标记。失败时：千问模式未就绪返回 ok=False。"""
        if self.provider == "none":                  # 规则模式：纯正则，不依赖任何模型
            return self._prefill_rules(statement)    # 走规则抽取
        if self.provider == "ollama":                # Ollama 本地千问模式（推荐：部署简单、数据不出域）
            return self._prefill_ollama(statement)   # 走 Ollama 抽取（服务未启动时自动降级规则模式）
        if self.provider == "transformers":          # 千问本地模式
            # 为什么卡：真实模型接入前必须锁定 revision，否则同一份随访记录两次回放结果可能不同，违反可复现要求
            if not self.revision:                    # 版本未锁定
                return {"ok": False, "data": None, "error": {"code": "MODEL_REVISION_MISSING", "msg": "llm.revision 未锁定权重版本，拒绝启动模型预填（保证回放可复现）"}}  # 拒绝未锁定版本
            return self._prefill_model(statement)    # 走模型抽取（未安装依赖时报错）
        return {"ok": False, "data": None, "error": {"code": "MODEL_PROVIDER_UNKNOWN", "msg": f"未知模型提供方：{self.provider}"}}  # 未知配置明确报错

    def _prefill_ollama(self, statement):            # Ollama 模式抽取实现
        """调用本地 Ollama 服务做结构化抽取。入参：statement 患者陈述文本。出参：统一返回结构，data 含 fields/源信息/是否草稿。失败时：服务未启动或抽取为空自动降级规则模式（降级会记录在 source 与 degraded 标记里）。"""
        if not statement or not statement.strip():   # 空陈述没有可抽取内容（两种模式口径一致）
            return {"ok": False, "data": None, "error": {"code": "EMPTY_STATEMENT", "msg": "患者陈述为空，无法预填"}}  # 明确拒绝
        # 为什么卡：提示词里明确"只抽取、不作诊断/用药建议"，把 f22 越权红线压到模型入口，输出还会再过安全审查
        prompt = (                                   # 结构化抽取提示词：限定只输出 JSON 字段
            "你是医院出院随访的记录辅助助手。只从患者陈述中抽取事实字段，禁止诊断、禁止用药建议。"
            "可抽取字段：pain_score(疼痛评分0-10)、temperature(体温)、medication_note(用药备注)、"
            "wound_state(伤口状态)、bowel_state(排气情况)。"
            "只输出 JSON 对象，键为字段英文键、值为中文标签+抽取值，无字段则输出 {}。"
            f"患者陈述：{statement}"
        )                                            # 提示词组装完毕
        payload = json.dumps({                       # 组装 Ollama /api/generate 请求体
            "model": self.model_id,                  # 模型名（如 qwen3:8b），来自 config.yaml
            "prompt": prompt,                        # 抽取提示词
            "stream": False,                         # 关闭流式：一次拿完整结果，便于解析
            "options": {"temperature": 0},           # 温度归零：同一输入稳定输出，保证回放可复现
        }).encode("utf-8")                           # 序列化为字节
        try:                                         # 网络调用可能失败（服务未启动/超时），统一捕获
            req = urllib.request.Request(            # 构造 HTTP 请求
                f"{self.ollama_url}/api/generate",   # Ollama 生成接口
                data=payload,                        # 请求体
                headers={"Content-Type": "application/json"},  # JSON 头
            )                                        # 请求构造完毕
            with urllib.request.urlopen(req, timeout=30) as resp:  # 发请求，30 秒超时防卡死
                body = json.loads(resp.read().decode("utf-8"))       # 解析响应
            raw = body.get("response", "").strip()   # 取模型输出文本
        except (urllib.error.URLError, OSError, json.JSONDecodeError) as exc:  # 网络/解析异常
            # 为什么降级：随访不能因为模型服务挂了就停摆，先走规则模式保业务可用，降级必须留痕供事后审计
            return self._prefill_rules(statement, degraded=f"ollama_unavailable: {exc}")  # 自动降级并记录原因
        fields = self._parse_model_fields(raw)       # 解析模型 JSON 输出
        if not fields:                               # 模型没抽出任何字段
            return self._prefill_rules(statement, degraded="model_no_fields")  # 降级规则模式兜底
        return {"ok": True, "data": {"fields": fields, "source": f"ollama:{self.model_id}", "model_id": self.model_id, "draft": True, "degraded": False}, "error": None}  # 返回模型草稿

    def _parse_model_fields(self, raw):              # 解析模型输出
        """把模型输出文本解析成字段字典。入参：raw 模型原始输出。出参：{英文键:{label,value}}，解析失败返回空 dict。失败时：静默返回空（调用方会降级）。"""
        m = re.search(r"\{.*\}", raw, re.S)          # 从输出里抠出最外层 JSON（模型可能带说明文字）
        if not m:                                    # 找不到 JSON
            return {}                                # 返回空触发降级
        try:                                         # JSON 可能不合法，统一捕获
            obj = json.loads(m.group(0))             # 解析 JSON
        except json.JSONDecodeError:                 # 解析失败
            return {}                                # 返回空触发降级
        valid_keys = {"pain_score", "temperature", "medication_note", "wound_state", "bowel_state"}  # 白名单字段键
        labels = {"pain_score": "疼痛评分", "temperature": "体温", "medication_note": "用药备注", "wound_state": "伤口状态", "bowel_state": "排气情况"}  # 中文标签映射
        fields = {}                                  # 结果容器
        for k, v in obj.items():                     # 逐字段校验
            if k in valid_keys and v:                # 只收白名单键且值非空
                # 为什么卡：字段值强制转字符串并截断 50 字符，防止模型输出超长内容污染随访记录
                fields[k] = {"label": labels[k], "value": str(v)[:50]}  # 记录字段
        return fields                                # 返回解析结果

    def _prefill_rules(self, statement, degraded=None):  # 规则模式抽取实现
        """正则抽取字段。入参：statement 陈述文本；degraded 降级原因（可选）。出参：统一返回结构，data 含 fields（{英文键:{label,value}}）与 source=rules。失败时：statement 为空返回 ok=False。"""
        if not statement or not statement.strip():   # 空陈述没有可抽取内容
            return {"ok": False, "data": None, "error": {"code": "EMPTY_STATEMENT", "msg": "患者陈述为空，无法预填"}}  # 明确拒绝
        fields = {}                                  # 抽取结果容器
        for pattern, key, label in self._RULES:      # 逐条规则扫描
            m = re.search(pattern, statement)        # 在陈述里找匹配
            if m:                                    # 命中则记录字段
                fields[key] = {"label": label, "value": m.group(1)}  # 记录中文标签与抽取值
        # 为什么卡：抽取不到任何字段时不能返回"空草稿"冒充成功，必须让护士知道规则没识别出来，防止漏填被当成已填
        if not fields and not degraded:              # 一条规则都没命中且不是降级场景
            return {"ok": False, "data": None, "error": {"code": "NO_FIELD_EXTRACTED", "msg": "规则模式未识别出任何字段，请人工填写或启用千问模型"}}  # 如实返回失败
        data = {"fields": fields, "source": "rules", "model_id": None, "draft": True}  # 组装返回数据（draft=True 表示未确认）
        if degraded:                                 # 存在降级原因
            data["degraded"] = True                  # 标记降级
            data["degraded_reason"] = degraded       # 记录降级原因供审计
        return {"ok": True, "data": data, "error": None}  # 返回草稿（即使部分为空，护士可人工补填）

    def _prefill_model(self, statement):             # 千问模式抽取实现（占位实现，需先确认硬件与依赖）
        """调用本地千问权重做抽取。入参：statement 陈述文本。出参：统一返回结构。失败时：依赖未安装返回 ok=False（不抛异常，保证服务不崩）。"""
        try:                                         # 模型依赖可能缺失，统一捕获
            from transformers import AutoModelForCausalLM, AutoTokenizer  # 官方推荐加载方式（延迟导入：规则模式不触发安装需求）
        except ImportError:                          # 依赖缺失
            return {"ok": False, "data": None, "error": {"code": "MODEL_DEPS_MISSING", "msg": "未安装 transformers，请确认运行时与硬件后再启用 llm.provider=transformers"}}  # 降级提示
        return {"ok": False, "data": None, "error": {"code": "MODEL_NOT_READY", "msg": f"千问本地推理尚未就绪：需先确认显卡/运行时并锁定 {self.model_id} 的权重版本"}}  # 占位：模型接入属后续阶段
