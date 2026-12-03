# -*- coding: utf-8 -*-
"""safety.py：安全审查模块——红旗检测、AI 输出越权词拦截、动作红线卡点。"""

import re                                            # 引入 re 做越权词匹配


def detect_redflag(cfg, text):                       # 危险信号检测（f11 硬约束）
    """检测患者陈述中的危险信号。入参：cfg 配置实例，text 患者陈述文本。出参：{"hit": bool, "keywords": [命中词], "audited": 词表是否已经专科审定}。失败时：text 为空返回未命中。"""
    kws = cfg.get("safety.redflag_keywords") or []   # 读取危险信号词表
    audited = bool(cfg.get("safety.redflag_threshold_confirmed"))  # 读取词表审定状态
    hits = [kw for kw in kws if kw and kw in text]   # 逐词做包含匹配（演示用；正式版应交给专科规则引擎）
    return {"hit": bool(hits), "keywords": hits, "audited": audited}  # 返回命中结果与审定状态


def review_ai_output(cfg, text):                     # AI 输出审查（f22 硬约束）
    """拦截 AI 生成文本中的越权表述。入参：cfg 配置实例，text AI 输出文本。出参：{"passed": bool, "blocked_terms": [被拦截词]}。失败时：text 为空视为通过（无内容即无风险）。"""
    terms = cfg.get("safety.forbidden_output_terms") or []  # 读取禁止输出词表
    # 为什么卡：AI 只能整理患者陈述（f22），出现"诊断/调整用药"类词说明越权，必须整体拦截而不是打码后放行
    blocked = [t for t in terms if t and t in text]  # 找出文本中出现的所有禁止词
    return {"passed": not blocked, "blocked_terms": blocked}  # 有任一禁止词即整段拦截


def guard_action(cfg, role, action, confirmed=False, confirmer=None):  # 动作统一卡点
    """统一动作门卫：权限矩阵 + 人工确认双保险。入参：cfg 配置，role 角色，action 动作，confirmed 是否带人工确认标记，confirmer 确认人。出参：None（通过）。失败时：抛 PermissionError（deny/缺确认）。"""
    from .core import check_permission               # 局部导入避免循环依赖
    perm, basis = check_permission(cfg, role, action)  # 第一步：查权限矩阵
    if perm == "deny":                               # 红线动作（如护士覆盖记录、任何角色写 HIS）
        # 为什么卡：deny 项是绝对红线，无论上下文多合理都不放行，防止代码路径绕过配置
        raise PermissionError(f"[{role}] 无权执行 {action}：{basis}")  # 直接中断
    if perm == "confirm" and not confirmed:          # 第二步：confirm 档必须有人工确认标记
        # 为什么卡：专科核对（f15）、问卷发布（f21）等动作由人担责，系统只能生成草稿，确认动作必须落到具名的人
        raise PermissionError(f"[{role}] 执行 {action} 需人工确认，未提供确认人与确认标记：{basis}")  # 中断等待人工
    if perm == "confirm" and confirmed and not confirmer:  # 第三步：确认必须可追溯到人
        raise PermissionError("确认标记缺少确认人，责任不可追溯，拒绝执行")  # 无具名确认人同样拒绝
    return None                                      # 三关全过才放行
