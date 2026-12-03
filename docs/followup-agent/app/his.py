# -*- coding: utf-8 -*-
"""his.py：HIS 只读适配器——患者名单快照、每日刷新、版本标记、待刷新拦截（f32/f34 硬约束）。"""

import copy                                          # 引入 copy 做快照深拷贝，防止外部篡改内部数据
from datetime import date, timedelta                 # 引入日期类型计算刷新周期


class HisReadonlyAdapter:                            # HIS 适配器：只有读方法，类里不存在任何写 HIS 的接口
    """只读患者名单适配器。demo_mode=True 时使用内置合成数据；绝不支持写入（f32）。"""

    _DEMO_PATIENTS = [                               # 内置合成演示数据（非真实患者，仅用于离线回放）
        {"patient_id": "DEMO-001", "name": "演示患者甲", "surgery": "骨科常规术后", "batch": "B20261101", "auth_state": "有效", "questionnaire": "骨科常规问卷 v1", "contact_ok": True},   # 演示患者1：信息齐全
        {"patient_id": "DEMO-002", "name": "演示患者乙", "surgery": "骨科常规术后", "batch": "B20261101", "auth_state": "有效", "questionnaire": "骨科常规问卷 v1", "contact_ok": True},   # 演示患者2：信息齐全
        {"patient_id": "DEMO-003", "name": "演示患者丙", "surgery": "骨科常规术后", "batch": "B20261102", "auth_state": "待确认", "questionnaire": "骨科常规问卷 v1", "contact_ok": False},  # 演示患者3：授权待确认、联系方式不可用
    ]

    def __init__(self, cfg):                         # 构造函数
        """初始化适配器。入参：cfg 配置实例。出参：实例。失败时：demo_mode=False 且未提供外部数据源时抛 NotImplementedError。"""
        self.cfg = cfg                               # 保存配置引用
        self.mode = cfg.get("his.mode")              # 读取接入模式
        self.refresh = cfg.get("his.refresh")        # 读取刷新周期
        self.stale_days = int(cfg.get("his.stale_after_days") or 1)  # 读取过期天数阈值
        if self.mode != "readonly":                  # 无论演示与否，非只读一律拒绝
            # 为什么卡：f32 明确 HIS 只有只读接口，任何非只读配置都视为非法，直接拒绝启动，不给"演示模式下写入"留口子
            raise NotImplementedError("仅支持 his.mode=readonly；系统未获得任何 HIS 写入授权")  # 阻止非法配置

    def fetch_patients(self, as_of=None):            # 拉取患者名单快照
        """拉取患者名单快照并打上刷新/版本/待刷新标记。入参：as_of 快照日期（date），缺省今天。出参：{"ok":..., "data": {"snapshot_date", "version", "stale", "reason", "patients": [...]}}（统一返回结构）。失败时：非演示模式抛 NotImplementedError。"""
        if not self.cfg.get("system.demo_mode"):     # 只在演示模式提供合成数据
            # 为什么卡：真实 HIS 接入需要傅景侧合规审批（其未访谈，权限空白），当前无任何接入依据
            return {"ok": False, "data": None, "error": {"code": "HIS_NO_ACCESS", "msg": "未接入真实 HIS：数据访问审批主体未确认（傅景未访谈），当前仅允许演示模式"}}  # 拒绝并说明
        snap_day = as_of or date.today()             # 快照日期缺省为今天
        stale_after = timedelta(days=self.stale_days)  # 计算过期时长（f34：超过一个周期）
        is_stale = (date.today() - snap_day) > stale_after  # 判断该快照是否已超期
        version = f"snap-{snap_day.isoformat()}"     # 生成版本号：按快照日期命名，保证可追溯（f34 版本同步）
        patients = copy.deepcopy(self._DEMO_PATIENTS)  # 深拷贝合成数据，防止调用方修改污染内部状态
        return {"ok": True, "data": {"snapshot_date": snap_day.isoformat(), "version": version, "stale": is_stale, "reason": "超一个周期未刷新，标注待刷新" if is_stale else "数据新鲜", "patients": patients}, "error": None}  # 返回带标记的快照

    def assert_fresh(self, snapshot):                # 新鲜度断言：stale 数据禁止进入预填流程
        """校验快照是否可用。入参：snapshot 为 fetch_patients 的 data 部分。出参：None。失败时：stale 为真抛 ValueError。"""
        if snapshot.get("stale"):                    # 快照已超期
            # 为什么卡：f34 要求"历史快照不能伪装成当前状态"，过期数据做预填会污染护理记录，必须在入口拦截
            raise ValueError(f"数据快照 {snapshot.get('version')} 已超过 {self.stale_days} 天未刷新，状态：待刷新，禁止用于随访预填")  # 拦截过期数据
        return None                                  # 新鲜数据放行
