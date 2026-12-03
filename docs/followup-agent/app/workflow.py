# -*- coding: utf-8 -*-
"""workflow.py：随访任务状态机——预填草稿 → 护士确认入库（只追加不覆盖）→ 交接六要素校验 → 接手人确认闭环（f10/f15/f23 硬约束）。"""

from datetime import datetime                       # 引入时间戳用于记录留痕


class FollowupTask:                                 # 单条随访任务
    """承载一条随访从生成到交接闭环的全生命周期；所有记录只追加版本，禁止覆盖原记录（f15）。"""

    # 状态常量：提出 → 待核实 → 待确认 → 已交接（对应材料中服务任务生命周期）
    ST_CREATED = "已提出"                            # 任务创建
    ST_DRAFT = "待核实"                              # 预填草稿已生成，待护士核实
    ST_CONFIRMED = "待确认交接"                       # 护士已确认入库，待交接
    ST_HANDED = "已交接"                             # 接手人已确认，闭环完成

    def __init__(self, cfg, patient):                # 构造函数
        """创建随访任务。入参：cfg 配置实例，patient 患者字典（来自 HIS 快照）。出参：实例。失败时：patient 缺关键字段抛 ValueError。"""
        self.cfg = cfg                               # 保存配置
        for key in ("patient_id", "name", "batch"):  # 校验必填患者字段
            if not patient.get(key):                 # 字段缺失
                raise ValueError(f"患者信息缺少 {key}，无法创建随访任务")  # 数据不完整直接拒绝
        self.patient = dict(patient)                 # 拷贝患者信息，隔离外部修改
        self.status = self.ST_CREATED                # 初始状态：已提出
        self.records = []                            # 版本化记录列表：只 append，不修改历史项（f15 原记录可追溯）
        self.no_answer_count = 0                     # 未接次数计数（f10 三次未接规则）
        self.handoff = None                          # 交接包（f23 六要素）
        self.redflag = None                          # 红旗检测结果

    def screen(self, statement):                     # 第一步：安全筛查 + 预填草稿
        """对患者陈述做红旗检测与结构化预填。入参：statement 陈述文本。出参：统一返回结构，data 含 redflag/fields/draft_id。失败时：红旗命中返回 ok=False 并强制停止问卷（f11）。"""
        from .safety import detect_redflag           # 局部导入避免循环依赖
        flag = detect_redflag(self.cfg, statement or "")  # 先做危险信号检测
        self.redflag = flag                          # 把检测结果挂在任务上留痕
        if flag["hit"]:                              # 命中危险信号
            # 为什么卡：f11 要求命中危险信号立即按院内既有流程升级、不能继续问卷，所以这里直接中止并冻结任务，等待人工升级
            self.status = self.ST_CREATED            # 冻结在初始态，等待人工升级处置
            return {"ok": False, "data": {"redflag": flag, "action": "停止问卷，立即按院内既有流程升级，任务冻结待人工处置"}, "error": {"code": "REDFLAG_HIT", "msg": f"命中危险信号：{'、'.join(flag['keywords'])}；已停止问卷并冻结任务"}}  # 明确失败原因
        from .llm import PrefillEngine               # 红旗未命中才继续预填
        engine = PrefillEngine(self.cfg)             # 创建预填引擎
        result = engine.prefill(statement or "")     # 生成草稿
        if not result["ok"]:                         # 预填失败
            return result                            # 原样透传失败（护士需人工填写）
        draft_id = len(self.records)                 # 草稿版本号 = 当前记录数（append-only 计数）
        self.records.append({"seq": draft_id, "kind": "draft", "fields": result["data"]["fields"], "source": result["data"]["source"], "created_at": datetime.now().isoformat(timespec="seconds"), "confirmed_by": None})  # 草稿入版本链，confirmed_by 为空表示未确认
        self.status = self.ST_DRAFT                  # 进入待核实态
        return {"ok": True, "data": {"draft_id": draft_id, "fields": result["data"]["fields"], "status": self.status}, "error": None}  # 返回草稿信息

    def confirm(self, nurse):                        # 第二步：护士确认草稿入库
        """护士确认后草稿转为正式记录。入参：nurse 确认护士名。出参：统一返回结构，data 含 confirmed_seq/status。失败时：无草稿/已确认/nurse 为空返回 ok=False。"""
        if nurse is None or not str(nurse).strip():  # 确认人必须具名
            # 为什么卡：确认动作是责任转移点，匿明确认无法追责，等于没确认
            return {"ok": False, "data": None, "error": {"code": "NO_CONFIRMER", "msg": "确认必须具名（护士名不能为空）"}}  # 拒绝匿名确认
        drafts = [r for r in self.records if r["kind"] == "draft" and r["confirmed_by"] is None]  # 找最新未确认草稿
        if not drafts:                               # 没有待确认草稿
            return {"ok": False, "data": None, "error": {"code": "NO_DRAFT", "msg": "没有待确认的预填草稿"}}  # 明确报错
        draft = drafts[-1]                           # 取最后一条（最新）草稿
        draft["confirmed_by"] = str(nurse).strip()   # 落下确认人（原记录对象上补标记，不改动 fields 内容）
        draft["confirmed_at"] = datetime.now().isoformat(timespec="seconds")  # 记录确认时间留痕
        self.status = self.ST_CONFIRMED              # 进入待交接态
        return {"ok": True, "data": {"confirmed_seq": draft["seq"], "confirmed_by": draft["confirmed_by"], "status": self.status}, "error": None}  # 返回确认结果

    def override_record(self, role, new_fields, confirmer):  # 覆盖记录：全流程最严卡点
        """尝试覆盖已确认记录。入参：role 发起角色，new_fields 新字段，confirmer 覆盖确认人。出参：统一返回结构。失败时：权限不足或未经专科确认返回 ok=False。"""
        from .safety import guard_action             # 引入统一卡点
        from .core import err                        # 引入失败响应构造
        try:                                         # 权限/确认异常统一捕获转成响应
            guard_action(self.cfg, role, "record_override", confirmed=bool(confirmer), confirmer=confirmer)  # 过权限三关
        except PermissionError as e:                 # 任何一关未过
            # 为什么卡：f15 规定未经专科确认的结果不能覆盖原记录；护士档在矩阵里直接是 deny，专科档也要二次具名确认
            return err("OVERRIDE_DENIED", str(e))    # 拒绝并返回原因
        last = [r for r in self.records if r["confirmed_by"]]  # 找已确认记录
        if not last:                                 # 没有已确认记录
            return err("NO_CONFIRMED_RECORD", "没有已确认记录可覆盖")  # 明确报错
        prev = last[-1]                              # 取最新已确认记录
        self.records.append({"seq": len(self.records), "kind": "override", "fields": dict(new_fields or {}), "overrides_seq": prev["seq"], "approved_by": confirmer, "created_at": datetime.now().isoformat(timespec="seconds"), "confirmed_by": confirmer})  # 覆盖以"新版本+引用旧版本"方式追加，旧记录永不被修改
        return {"ok": True, "data": {"new_seq": self.records[-1]["seq"], "overrides_seq": prev["seq"], "note": "原记录保留可追溯，仅追加新版本"}, "error": None}  # 返回覆盖结果

    def submit_handoff(self, role, package):         # 第三步：发起交接（f23 六要素校验）
        """护士发起交接。入参：role 发起角色，package 交接内容字典。出参：统一返回结构。失败时：权限不足或缺要素返回 ok=False。"""
        from .safety import guard_action             # 引入统一卡点
        from .core import err                        # 引入失败构造
        if self.status != self.ST_CONFIRMED:         # 交接前必须已有护士确认的记录
            return err("NOT_CONFIRMED", "随访记录尚未经护士确认，不允许发起交接")  # 未确认不准交接
        try:                                         # 权限异常统一捕获
            guard_action(self.cfg, role, "handoff_submit", confirmed=True, confirmer=role)  # 发起本身视为具名动作
        except PermissionError as e:                 # 权限未过
            return err("HANDOFF_DENIED", str(e))     # 返回拒绝原因
        required = self.cfg.get("handoff.required_fields") or []  # 读取六要素清单
        missing = [k for k in required if not package.get(k)]      # 找出缺失要素
        if missing:                                  # 有缺失
            # 为什么卡：f23 要求交接必须带全六要素，缺项会让接手人无法判断责任边界，必须拒绝而不是"先交了再补"
            return err("HANDOFF_INCOMPLETE", f"交接缺少必需要素：{'、'.join(missing)}")  # 列出缺项
        self.handoff = dict(package)                 # 保存交接包
        self.handoff["_from"] = role                 # 记录发起人
        self.handoff["_accepted"] = False            # 接手确认标记：初始未确认
        return {"ok": True, "data": {"status": self.status, "accepted": False, "note": "交接包已登记；发送消息不等于责任转移，等待接手人确认"}, "error": None}  # 明确"未闭环"

    def accept_handoff(self, receiver):              # 第四步：接手人确认——责任转移的唯一生效点
        """接手人确认交接。入参：receiver 接手人具名。出参：统一返回结构。失败时：无交接包/匿名确认返回 ok=False。"""
        from .core import err                        # 引入失败构造
        if not self.handoff:                         # 还没发起交接
            return err("NO_HANDOFF", "尚未登记交接包，无法确认")  # 明确报错
        if self.handoff.get("_accepted"):            # 已确认过
            return err("ALREADY_ACCEPTED", "该交接已被确认，不可重复确认")  # 防重复闭环
        if receiver is None or not str(receiver).strip():  # 接手人必须具名
            # 为什么卡：f23 规定"接手人明确确认后才结束本岗待办"，匿名的"已读"不构成责任转移
            return err("NO_RECEIVER", "接手确认必须具名，发送消息不等于责任转移")  # 拒绝非具名确认
        self.handoff["_accepted"] = True             # 置确认标记
        self.handoff["_accepted_by"] = str(receiver).strip()       # 记录接手人
        self.handoff["_accepted_at"] = datetime.now().isoformat(timespec="seconds")  # 记录确认时间
        self.status = self.ST_HANDED                 # 状态推进到已交接（此时才允许结束待办）
        return {"ok": True, "data": {"status": self.status, "accepted_by": self.handoff["_accepted_by"]}, "error": None}  # 返回闭环结果

    def mark_no_answer(self):                        # 触达失败计数（f10/f50）
        """记录一次未接通。入参：无。出参：统一返回结构，data 含未接次数与处置建议。失败时：不会失败（纯计数）。"""
        self.no_answer_count += 1                    # 累加未接次数
        limit = int(self.cfg.get("followup.max_no_answer") or 3)  # 读取阈值（默认 3 次）
        rule_confirmed = bool(self.cfg.get("followup.no_answer_rule_confirmed"))  # 读取阈值是否已拍板
        reached = self.no_answer_count >= limit      # 是否达到搁置线
        note = "三次未接已搁置；升级阈值未经护理部书面确认，仅搁置挂起，不自动判定为安全" if reached and not rule_confirmed else ("达到阈值，按已确认规则处置" if reached else "继续按排程重拨")  # 生成处置说明
        return {"ok": True, "data": {"no_answer_count": self.no_answer_count, "threshold": limit, "rule_confirmed": rule_confirmed, "note": note}, "error": None}  # 返回计数与处置
