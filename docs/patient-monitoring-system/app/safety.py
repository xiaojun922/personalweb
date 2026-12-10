# -*- coding: utf-8 -*-
"""safety.py：确定性安全审查——红旗检测、关注词检测、AI 输出越权拦截。

为什么单独成模块：安全审查必须在模型调用之前和之后各执行一次，且不能被模型输出绕过（f11/f22）。
本模块只做字符串规则，不做语义判断；语义层面的风险由 harness 的受限工具循环兜底。
"""

from .core import err, ok                                # 引入统一返回结构


def detect_redflag(cfg, text):                           # 红旗词检测
    """检测患者陈述中的危险信号。入参：cfg 配置，text 文本。出参：统一响应，data 为命中词列表。失败时：text 非字符串返回空列表。"""
    words = cfg.get("safety.redflag_keywords") or []     # 词表来自配置（唯一事实源）
    content = str(text or "")                            # 统一转字符串，避免 None 崩溃
    hits = [w for w in words if w in content]            # 全量匹配（演示口径，不漏报）
    if not hits:                                         # 未命中
        return ok({"hits": [], "hit": False})            # 正常返回
    # 为什么卡：f11 命中红旗必须停止问卷、冻结任务、升级人工；调用方据此跳过模型层
    return ok({"hits": hits, "hit": True, "level": "red"})  # 返回命中详情


def detect_watch(cfg, text):                             # 关注词检测
    """检测需要护士复核但不必冻结的表述。入参：cfg 配置，text 文本。出参：命中词列表。失败时：返回空列表。"""
    words = cfg.get("safety.watch_terms") or []          # 关注词表
    content = str(text or "")                            # 统一字符串
    return [w for w in words if w in content]            # 返回命中词


def review_ai_output(cfg, text):                         # AI 输出越权审查
    """审查 AI 输出是否含诊断/用药类越权词。入参：cfg 配置，text 模型文本。出参：{"passed","blocked_terms"}。失败时：无。"""
    terms = cfg.get("safety.forbidden_output_terms") or []  # 禁止词表
    content = str(text or "")                            # 统一字符串
    blocked = [t for t in terms if t in content]         # 命中项
    # 为什么卡：f22 禁止 AI 诊断、调药、代签；出现即整体作废，不允许"截掉违规词继续用"
    return {"passed": not blocked, "blocked_terms": blocked}  # 返回审查结论


def redflag_gate(cfg, text):                             # 红旗硬卡
    """模型调用前的红旗闸门。入参：cfg 配置，text 患者陈述。出参：None 表示放行；否则返回统一错误 dict。失败时：无。"""
    result = detect_redflag(cfg, text)                   # 确定性检测
    if not result["data"]["hit"]:                        # 未命中
        return None                                      # 放行进入模型层
    return err("REDFLAG_HIT",                            # 统一错误码
               f"检测到危险信号：{'、'.join(result['data']['hits'])}；问卷已停止，任务冻结并转人工升级")  # 错误响应 dict


def normalize_answer(text, max_len=2000):                # 回答长度与空白规整
    """规整 AI 回答。入参：text 文本，max_len 最大长度。出参：字符串。失败时：返回空串。"""
    return str(text or "").strip()[:max_len]             # 去首尾空白并截断，防止超长污染界面
