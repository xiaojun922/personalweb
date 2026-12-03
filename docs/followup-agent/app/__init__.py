# -*- coding: utf-8 -*-
"""app 包：出院随访与患者协作智能体系统核心模块。"""

from .core import Config, ok, err, check_permission, require_allowed  # 统一返回/配置/权限
from .safety import detect_redflag, review_ai_output, guard_action    # 安全审查
from .his import HisReadonlyAdapter                                   # HIS 只读适配器
from .llm import PrefillEngine                                        # 预填引擎
from .workflow import FollowupTask                                    # 随访任务状态机

__all__ = ["Config", "ok", "err", "check_permission", "require_allowed", "detect_redflag", "review_ai_output", "guard_action", "HisReadonlyAdapter", "PrefillEngine", "FollowupTask"]  # 对外导出清单
