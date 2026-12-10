# -*- coding: utf-8 -*-
"""workflow.py：患者监测、预填草稿、具名确认、版本化记录、红旗升级、交接与咨询的业务流程。

硬约束（来自调研资料）：
- f11：红旗命中立即停止问卷、冻结任务、升级人工，绝不调用模型继续追问。
- f12/f15：AI 产出只能是草稿；入库必须护士具名确认；记录只追加版本，不覆盖。
- f23：交接六要素齐全且接手人具名确认才闭环，发消息不等于责任转移。
- f22/f32：AI 不诊断不调药；不存在任何 HIS 写入路径。
"""

import json                                              # json：字段序列化
import secrets                                           # secrets：生成业务单号

from .core import check_permission, err, now_iso, ok     # 公共底座
from .harness import Harness, rule_extract_fields        # 受限智能体循环与规则降级
from .safety import detect_redflag, detect_watch, normalize_answer, redflag_gate, review_ai_output  # 确定性安全卡点


def new_id(prefix):                                      # 生成业务单号
    """生成带前缀的唯一单号。入参：prefix 前缀。出参：字符串。失败时：无。"""
    return f"{prefix}-{now_iso().replace(':', '').replace('-', '').replace('T', '')[:15]}-{secrets.token_hex(3)}"  # 时间+随机


def get_patient(db, patient_id):                         # 读取患者快照
    """读取 HIS 只读快照中的患者。入参：db 实例，patient_id 编号。出参：统一响应。失败时：PATIENT_NOT_FOUND。"""
    row = db.query_one("SELECT * FROM patients WHERE patient_id=?", (patient_id,))  # 只读查询
    if not row:                                          # 患者不存在
        return err("PATIENT_NOT_FOUND", f"患者 {patient_id} 不在只读名单快照中")  # 明确失败
    return ok(row)                                       # 返回快照


def get_patient_records(db, patient_id, limit=20):       # 读取版本化记录
    """读取患者已确认记录（版本链）。入参：db，patient_id，limit 条数。出参：统一响应。失败时：空列表。"""
    rows = db.query(                                     # 按版本倒序
        "SELECT * FROM records WHERE patient_id=? ORDER BY seq DESC LIMIT ?",  # SQL
        (patient_id, limit),                             # 参数
    )                                                    # 查询完毕
    for row in rows:                                     # 遍历
        row["fields"] = json.loads(row.pop("fields_json"))  # 解析字段 JSON
    return ok(rows)                                      # 返回记录列表


def patient_status(db, patient_id):                      # 计算监测状态
    """计算患者当前状态。入参：db，patient_id。出参：状态字符串。失败时：返回"未知"。"""
    alert = db.query_one(                                # 未处置红旗
        "SELECT 1 FROM alerts WHERE patient_id=? AND status='open' AND level='red' LIMIT 1",  # SQL
        (patient_id,),                                   # 参数
    )                                                    # 查询完毕
    if alert:                                            # 有未处置红旗
        return "红旗冻结"                                # 最高优先级
    draft = db.query_one(                                # 待确认草稿
        "SELECT 1 FROM drafts WHERE patient_id=? AND status='pending' LIMIT 1",  # SQL
        (patient_id,),                                   # 参数
    )                                                    # 查询完毕
    if draft:                                            # 有草稿
        return "待确认"                                  # 次优先级
    return "正常监测"                                    # 默认状态


def patients_overview(db):                               # 患者总览
    """生成监测总览列表。入参：db。出参：统一响应，data 为患者列表。失败时：无。"""
    rows = db.query("SELECT * FROM patients ORDER BY batch, patient_id")  # 只读快照
    result = []                                          # 结果列表
    for row in rows:                                     # 遍历患者
        item = dict(row)                                 # 复制行
        item["status"] = patient_status(db, row["patient_id"])  # 附加状态
        item["alert_count"] = db.query_one(              # 未处置告警数
            "SELECT COUNT(*) AS n FROM alerts WHERE patient_id=? AND status='open'",  # SQL
            (row["patient_id"],),                        # 参数
        )["n"]                                           # 取值
        item["record_count"] = db.query_one(             # 已确认记录数
            "SELECT COUNT(*) AS n FROM records WHERE patient_id=?",  # SQL
            (row["patient_id"],),                        # 参数
        )["n"]                                           # 取值
        result.append(item)                              # 加入结果
    return ok(result)                                    # 返回


def submit_monitor(db, cfg, user, payload):              # 患者情况上报与预填
    """上报患者情况并生成预填草稿。入参：db，cfg，user 当前用户，payload 上报内容。出参：统一响应（含 task_id/draft_id）。失败时：红旗冻结返回 ok=False 且 data 带单号；模型失败自动降级规则模式。"""
    allowed, _ = check_permission(cfg, user, "monitor_submit")  # 权限卡点
    if not allowed:                                      # 无权限
        return err("PERMISSION_DENIED", "当前角色无权提交患者监测数据")  # 兜底拒绝
    patient_res = get_patient(db, payload.patient_id)    # 只读快照
    if not patient_res["ok"]:                            # 患者不存在
        return patient_res                               # 透传错误
    patient = patient_res["data"]                        # 取患者
    statement = str(payload.statement)                   # 患者陈述
    vitals = {                                           # 自述体征
        "pain_score": str(payload.pain_score or ""),     # 疼痛
        "temperature": str(payload.temperature or ""),   # 体温
        "heart_rate": str(payload.heart_rate or ""),     # 心率
    }                                                    # 完毕
    combined = statement + " " + " ".join(vitals.values())  # 合并检测文本
    gate = redflag_gate(cfg, combined)                   # 红旗闸门：先于任何模型调用
    report_id, task_id = new_id("RPT"), new_id("HT")     # 生成单号
    db.execute(                                          # 先留存原始上报（不可篡改）
        "INSERT INTO reports(report_id,patient_id,submitted_by,statement,pain_score,temperature,heart_rate,redflags,created_at) "
        "VALUES(?,?,?,?,?,?,?,?,?)",                     # SQL
        (report_id, patient["patient_id"], user["username"], statement, vitals["pain_score"],  # 参数
         vitals["temperature"], vitals["heart_rate"], "[]", now_iso()),  # 参数续
    )                                                    # 留存完毕
    if gate:                                             # 红旗命中
        hits = detect_redflag(cfg, combined)["data"]["hits"]  # 取命中词
        db.execute("UPDATE reports SET redflags=? WHERE report_id=?",  # 写回命中词
                   (json.dumps(hits, ensure_ascii=False), report_id))  # 参数
        db.execute(                                      # 创建冻结任务
            "INSERT INTO tasks(task_id,patient_id,report_id,status,redflag,created_at,updated_at) VALUES(?,?,?,?,?,?,?)",  # SQL
            (task_id, patient["patient_id"], report_id, "冻结待升级", "、".join(hits), now_iso(), now_iso()),  # 参数
        )                                                # 完成
        db.execute(                                      # 创建红旗告警
            "INSERT INTO alerts(alert_id,patient_id,task_id,level,keywords,message,created_at) VALUES(?,?,?,?,?,?,?)",  # SQL
            (new_id("AL"), patient["patient_id"], task_id, "red", "、".join(hits),  # 参数
             f"患者陈述命中危险信号：{'、'.join(hits)}；问卷已停止，任务冻结，等待专科人工升级", now_iso()),  # 参数续
        )                                                # 完成
        db.audit(user["username"], "monitor_redflag", task_id, {"hits": hits, "report_id": report_id})  # 审计
        gate["data"] = {"task_id": task_id, "report_id": report_id, "hits": hits}  # 附带单号便于追溯
        return gate                                      # 返回冻结结果
    db.execute(                                          # 未命中：创建正常任务
        "INSERT INTO tasks(task_id,patient_id,report_id,status,created_at,updated_at) VALUES(?,?,?,?,?,?)",  # SQL
        (task_id, patient["patient_id"], report_id, "预填生成中", now_iso(), now_iso()),  # 参数
    )                                                    # 完成
    context = {                                          # 模型上下文（最小披露）
        "patient": {k: patient[k] for k in ("patient_id", "name", "batch", "surgery", "authorization")},  # 患者摘要
        "statement": statement,                          # 陈述原文
        "vitals": vitals,                                # 体征
    }                                                    # 完毕
    drafts = []                                          # 草稿表暂存（供 save_draft 工具写入）
    def tool_get_patient(args):                          # 只读工具：患者快照
        return {"patient": context["patient"]}           # 观察回喂
    def tool_get_records(args):                          # 只读工具：历史记录
        return get_patient_records(db, patient["patient_id"], limit=5)["data"]  # 观察回喂
    def tool_save_draft(args):                           # 写草稿工具（只写草稿，不入库确认）
        fields = args.get("fields")                      # 取字段
        if not isinstance(fields, dict) or not fields:   # 字段不合法
            return {"error": "fields 必须是非空对象"}     # 观察回喂
        clean = {str(k): str(v)[:200] for k, v in fields.items() if str(k) in  # 仅允许白名单字段
                 ("pain_score", "temperature", "heart_rate", "sleep", "appetite", "wound", "note")}  # 字段过滤
        draft_id = new_id("DR")                          # 草稿号
        db.execute(                                      # 写入草稿表
            "INSERT INTO drafts(draft_id,patient_id,task_id,report_id,fields_json,source,created_at) VALUES(?,?,?,?,?,?,?)",  # SQL
            (draft_id, patient["patient_id"], task_id, report_id,  # 参数
             json.dumps(clean, ensure_ascii=False), "harness:" + Harness(cfg).model, now_iso()),  # 参数续
        )                                                # 完成
        drafts.append(draft_id)                          # 记录草稿号
        return {"draft_id": draft_id, "saved": True, "note": "草稿已生成，须护士具名确认（AI 不可自行确认）"}  # 观察
    harness = Harness(cfg)                               # 构造 harness
    instruction = (                                      # 任务指令
        f"请为 {patient['patient_id']} 的本次陈述生成结构化预填草稿，并保存。陈述：{statement}；"  # 指令主体
        f"自述体征：{json.dumps(vitals, ensure_ascii=False)}"  # 体征
    )                                                    # 完毕
    result = harness.run(instruction, "monitor", context, {  # 运行受限循环
        "get_patient": tool_get_patient,                 # 工具1
        "get_records": tool_get_records,                 # 工具2
        "save_draft": tool_save_draft,                   # 工具3
    })                                                   # 结束
    degraded = False                                     # 降级标记
    degraded_reason = ""                                 # 降级原因
    if not result["ok"]:                                 # 模型失败
        degraded, degraded_reason = True, result["error"]["msg"]  # 留痕
    elif not drafts:                                     # 模型没保存草稿（直接 finish 或越权终止）
        degraded, degraded_reason = True, "模型未保存草稿，按规则模式降级"  # 留痕
    if degraded:                                         # 需要规则降级
        fields = rule_extract_fields(statement, **vitals)  # 确定性抽取
        draft_id = new_id("DR")                          # 草稿号
        source = "rules:degraded"                        # 来源留痕
        db.execute(                                      # 写入降级草稿
            "INSERT INTO drafts(draft_id,patient_id,task_id,report_id,fields_json,source,created_at) VALUES(?,?,?,?,?,?,?)",  # SQL
            (draft_id, patient["patient_id"], task_id, report_id,  # 参数
             json.dumps(fields, ensure_ascii=False), source, now_iso()),  # 参数续
        )                                                # 完成
        drafts.append(draft_id)                          # 加入草稿列表
    else:                                                # 模型草稿成功
        row = db.query_one("SELECT fields_json,source FROM drafts WHERE draft_id=?", (drafts[0],))  # 取草稿
        fields, source = json.loads(row["fields_json"]), row["source"]  # 解析字段与来源
    db.execute("UPDATE tasks SET status=?,updated_at=? WHERE task_id=?",  # 更新任务状态
               ("草稿待确认", now_iso(), task_id))       # 参数
    db.audit(user["username"], "monitor_submit", task_id, {"draft_id": drafts[0], "degraded": degraded})  # 审计
    watch = detect_watch(cfg, combined)                  # 关注词提示
    return ok({                                          # 返回结果
        "task_id": task_id,                              # 任务号
        "report_id": report_id,                          # 上报号
        "draft_id": drafts[0],                           # 草稿号
        "fields": fields,                                # 结构化字段
        "source": source,                                # 来源
        "degraded": degraded,                            # 是否降级
        "degraded_reason": degraded_reason,              # 降级原因
        "watch_terms": watch,                            # 关注词
        "trace": (result.get("data") or {}).get("trace", []),  # 审计轨迹（模型失败时为空）
        "requires": (result.get("data") or {}).get("requires", []),  # 人工动作（模型失败时为空）
    })                                                   # 返回结束


def confirm_draft(db, cfg, user, draft_id, confirmer):   # 护士具名确认
    """护士具名确认草稿并追加版本记录。入参：db，cfg，user，draft_id，confirmer 确认人姓名。出参：统一响应。失败时：PERMISSION_DENIED/DRAFT_NOT_FOUND/NO_CONFIRMER。"""
    allowed, _ = check_permission(cfg, user, "record_confirm")  # 权限卡点
    if not allowed:                                      # 无权限
        return err("PERMISSION_DENIED", "当前角色无权确认随访记录")  # 拒绝
    if not str(confirmer or "").strip():                 # 空确认人
        return err("NO_CONFIRMER", "确认人必须具名，禁止代签")  # f12 硬卡
    draft = db.query_one("SELECT * FROM drafts WHERE draft_id=?", (draft_id,))  # 查草稿
    if not draft:                                        # 草稿不存在
        return err("DRAFT_NOT_FOUND", f"草稿 {draft_id} 不存在")  # 失败
    if draft["status"] != "pending":                     # 已处理
        return err("DRAFT_ALREADY_HANDLED", "草稿已处理，不能重复确认")  # 防重复
    prev = db.query_one("SELECT MAX(seq) AS s FROM records WHERE patient_id=?", (draft["patient_id"],))  # 最大版本
    seq = int(prev["s"] or 0) + 1                        # 只追加新版本
    record_id = new_id("REC")                            # 记录号
    # 为什么卡：f15 原记录不可覆盖，新版本只追加；确认人必须具名，AI 永远不能代签
    db.execute(                                          # 写入确认记录
        "INSERT INTO records(record_id,patient_id,task_id,seq,fields_json,source,confirmed_by,confirmed_at,created_at) "
        "VALUES(?,?,?,?,?,?,?,?,?)",                     # SQL
        (record_id, draft["patient_id"], draft["task_id"], seq, draft["fields_json"],  # 参数
         draft["source"], str(confirmer).strip(), now_iso(), now_iso()),  # 参数续
    )                                                    # 完成
    db.execute("UPDATE drafts SET status='confirmed' WHERE draft_id=?", (draft_id,))  # 草稿状态
    db.execute("UPDATE tasks SET status='已确认',updated_at=? WHERE task_id=?",  # 任务状态
               (now_iso(), draft["task_id"]))            # 参数
    db.audit(confirmer, "record_confirm", record_id, {"draft_id": draft_id, "seq": seq})  # 审计
    return ok({"record_id": record_id, "seq": seq, "confirmed_by": str(confirmer).strip()})  # 返回


def override_record(db, cfg, user, record_id, confirmer, fields):  # 专科覆盖（追加版本）
    """专科医生具名确认后追加覆盖版本。入参：db，cfg，user，record_id，confirmer，fields。出参：统一响应。失败时：权限/记录不存在。"""
    allowed, mode = check_permission(cfg, user, "record_override")  # 权限卡点
    if not allowed:                                      # 护士无覆盖权（f15）
        return err("PERMISSION_DENIED", "当前角色无权覆盖已确认记录")  # 拒绝
    if not str(confirmer or "").strip():                 # 空确认人
        return err("NO_CONFIRMER", "覆盖必须具名确认")    # 硬卡
    old = db.query_one("SELECT * FROM records WHERE record_id=?", (record_id,))  # 查原记录
    if not old:                                          # 不存在
        return err("RECORD_NOT_FOUND", f"记录 {record_id} 不存在")  # 失败
    merged = json.loads(old["fields_json"])              # 继承原字段
    merged.update({str(k): str(v)[:200] for k, v in fields.items()})  # 覆盖指定字段
    new_record = new_id("REC")                           # 新记录号
    # 为什么卡：f15 只追加新版本并指回原版本 seq，原记录永不改写
    db.execute(                                          # 追加新版本
        "INSERT INTO records(record_id,patient_id,task_id,seq,fields_json,source,confirmed_by,confirmed_at,overrides_seq,created_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?)",                   # SQL
        (new_record, old["patient_id"], old["task_id"], old["seq"] + 1,  # 参数
         json.dumps(merged, ensure_ascii=False), "specialist_override", str(confirmer).strip(),  # 参数续
         now_iso(), old["seq"], now_iso()),              # 参数续
    )                                                    # 完成
    db.audit(confirmer, "record_override", new_record, {"original": record_id, "overrides_seq": old["seq"]})  # 审计
    return ok({"record_id": new_record, "seq": old["seq"] + 1, "overrides_seq": old["seq"]})  # 返回


def handle_alert(db, cfg, user, alert_id, reviewer, note=""):  # 红旗人工处置
    """专科医生具名复核红旗告警。入参：db，cfg，user，alert_id，reviewer，note。出参：统一响应。失败时：权限/告警不存在。"""
    allowed, _ = check_permission(cfg, user, "redflag_review")  # 权限卡点
    if not allowed:                                      # 非专科
        return err("PERMISSION_DENIED", "红旗复核须专科医生具名处理")  # 拒绝
    if not str(reviewer or "").strip():                  # 空复核人
        return err("NO_REVIEWER", "复核人必须具名")      # 硬卡
    alert = db.query_one("SELECT * FROM alerts WHERE alert_id=?", (alert_id,))  # 查告警
    if not alert:                                        # 不存在
        return err("ALERT_NOT_FOUND", f"告警 {alert_id} 不存在")  # 失败
    db.execute(                                          # 置为已处置
        "UPDATE alerts SET status='handled',handled_by=?,handled_at=? WHERE alert_id=?",  # SQL
        (str(reviewer).strip(), now_iso(), alert_id))    # 参数
    if alert["task_id"]:                                 # 关联任务
        db.execute("UPDATE tasks SET status='人工升级中',updated_at=? WHERE task_id=?",  # 任务状态
                   (now_iso(), alert["task_id"]))        # 参数
    db.audit(reviewer, "redflag_review", alert_id, {"note": note})  # 审计
    return ok({"alert_id": alert_id, "handled_by": str(reviewer).strip()})  # 返回


def submit_handoff(db, cfg, user, data):                 # 发起交接
    """六要素齐全才受理交接；发消息不等于责任转移。入参：db，cfg，user，data 请求模型。出参：统一响应。失败时：权限/要素缺失。"""
    allowed, _ = check_permission(cfg, user, "handoff_submit")  # 权限卡点
    if not allowed:                                      # 无权限
        return err("PERMISSION_DENIED", "当前角色无权发起交接")  # 拒绝
    required = cfg.get("handoff.required_fields") or []  # 配置中的六要素
    mapping = {                                          # 请求字段到中文要素的映射
        "出院批次": data.batch,                          # 1
        "授权状态": data.authorization,                  # 2
        "专科问卷": data.questionnaire,                  # 3
        "护士确认记录": data.nurse_record,               # 4
        "当前版本": data.current_version,                # 5
        "未解决事项": data.unresolved,                   # 6
    }                                                    # 完毕
    missing = [k for k in required if not str(mapping.get(k) or "").strip()]  # 缺项
    if missing:                                          # 缺一不可
        return err("HANDOFF_INCOMPLETE", f"交接六要素缺失：{'、'.join(missing)}")  # f23 硬卡
    handoff_id = new_id("HO")                            # 交接号
    payload = dict(mapping)                              # 载荷
    payload["submitter"] = str(data.submitter).strip()   # 发起人具名
    db.execute(                                          # 写入交接包
        "INSERT INTO handoffs(handoff_id,task_id,payload_json,submitted_by,submitted_at) VALUES(?,?,?,?,?)",  # SQL
        (handoff_id, data.task_id, json.dumps(payload, ensure_ascii=False),  # 参数
         str(data.submitter).strip(), now_iso()),        # 参数续
    )                                                    # 完成
    db.execute("UPDATE tasks SET status='交接待确认',updated_at=? WHERE task_id=?",  # 任务状态
               (now_iso(), data.task_id))                # 参数
    db.audit(data.submitter, "handoff_submit", handoff_id, payload)  # 审计
    return ok({"handoff_id": handoff_id, "status": "pending", "message_equals_transfer": False})  # 返回


def accept_handoff(db, cfg, user, handoff_id, receiver):  # 接手人确认
    """接手人具名确认后闭环。入参：db，cfg，user，handoff_id，receiver。出参：统一响应。失败时：权限/空接手人/不存在。"""
    allowed, _ = check_permission(cfg, user, "handoff_accept")  # 权限卡点
    if not allowed:                                      # 无权限
        return err("PERMISSION_DENIED", "当前角色无权确认交接")  # 拒绝
    if not str(receiver or "").strip():                  # 空接手人
        return err("NO_RECEIVER", "接手人必须具名，禁止自动判定完成")  # f23 硬卡
    row = db.query_one("SELECT * FROM handoffs WHERE handoff_id=?", (handoff_id,))  # 查交接
    if not row:                                          # 不存在
        return err("HANDOFF_NOT_FOUND", f"交接 {handoff_id} 不存在")  # 失败
    if row["status"] == "accepted":                      # 重复确认
        return err("HANDOFF_ALREADY_ACCEPTED", "交接已确认")  # 拒绝
    db.execute(                                          # 具名确认
        "UPDATE handoffs SET accepted_by=?,accepted_at=?,status='accepted' WHERE handoff_id=?",  # SQL
        (str(receiver).strip(), now_iso(), handoff_id))  # 参数
    db.execute("UPDATE tasks SET status='已交接',updated_at=? WHERE task_id=?",  # 任务闭环
               (now_iso(), row["task_id"]))              # 参数
    db.audit(receiver, "handoff_accept", handoff_id, {"task_id": row["task_id"]})  # 审计
    return ok({"handoff_id": handoff_id, "status": "已交接", "accepted_by": str(receiver).strip()})  # 返回


def consult(db, cfg, user, payload):                     # 智能咨询
    """基于只读档案与已确认记录回答随访咨询。入参：db，cfg，user，payload（patient_id/question）。出参：统一响应。失败时：红旗冻结 ok=False。"""
    allowed, _ = check_permission(cfg, user, "consult")  # 权限卡点
    if not allowed:                                      # 无权限
        return err("PERMISSION_DENIED", "当前角色无权使用咨询功能")  # 拒绝
    patient_res = get_patient(db, payload.patient_id)    # 只读档案
    if not patient_res["ok"]:                            # 不存在
        return patient_res                               # 透传
    patient = patient_res["data"]                        # 取患者
    question = str(payload.question)                     # 问题
    gate = redflag_gate(cfg, question)                   # 红旗闸门：先于模型
    if gate:                                             # 命中危险信号
        alert_id = new_id("AL")                          # 告警号
        db.execute(                                      # 记录告警
            "INSERT INTO alerts(alert_id,patient_id,task_id,level,keywords,message,created_at) VALUES(?,?,?,?,?,?,?)",  # SQL
            (alert_id, patient["patient_id"], "", "red", "咨询提问",  # 参数
             f"咨询问题命中危险信号：{question[:100]}；已停止自动回答，转人工升级", now_iso()),  # 参数续
        )                                                # 完成
        db.audit(user["username"], "consult_redflag", alert_id, {"question": question[:200]})  # 审计
        gate["data"] = {"alert_id": alert_id}            # 附带告警号
        return gate                                      # 返回冻结
    records = get_patient_records(db, patient["patient_id"], limit=5)["data"]  # 已确认记录摘要
    context = {                                          # 模型上下文（最小披露）
        "patient": {k: patient[k] for k in ("patient_id", "name", "batch", "surgery", "authorization")},  # 档案
        "confirmed_records": [{"seq": r["seq"], "fields": r["fields"]} for r in records],  # 记录
    }                                                    # 完毕
    def tool_get_patient(args):                          # 只读工具
        return context["patient"]                        # 观察
    def tool_get_records(args):                          # 只读工具
        return context["confirmed_records"]              # 观察
    harness = Harness(cfg)                               # 构造 harness
    result = harness.run(                                # 运行循环
        f"请回答随访人员关于 {patient['patient_id']} 的问题：{question}",  # 指令
        "consult", context,                              # 模式与上下文
        {"get_patient": tool_get_patient, "get_records": tool_get_records},  # 白名单工具
    )                                                    # 结束
    degraded, degraded_reason = False, ""                # 降级标记
    if not result["ok"]:                                 # 模型失败
        degraded, degraded_reason = True, result["error"]["msg"]  # 留痕
        answer = (                                       # 确定性兜底回答
            f"已核实档案：{patient['name']}（{patient['patient_id']}），{patient['surgery']}，出院批次 {patient['batch']}，"
            f"授权状态 {patient['authorization']}。目前已有 {len(records)} 条具名确认记录。"
            "Harness API 暂不可用，本次回答未使用模型；本系统只提供随访辅助，不构成诊疗建议，如需诊疗判断请转专科医生。"
        )                                                # 兜底回答完毕
        trace = []                                       # 无模型轨迹
        escalated = {"code": result["error"]["code"]}    # 终止原因
    else:                                                # 模型成功
        data = result["data"]                            # 取数据
        answer = normalize_answer(data.get("summary") or "")  # 摘要即回答
        trace = data.get("trace") or []                  # 轨迹
        escalated = data.get("escalated")                # 终止原因
        if not answer:                                   # 空回答
            degraded, degraded_reason = True, "模型未给出摘要"  # 留痕
            answer = "模型未给出可用回答；请转人工随访护士处理。本系统不构成诊疗建议。"  # 兜底
    review = review_ai_output(cfg, answer)               # 回答过安全审查（双保险）
    if not review["passed"]:                             # 越权词命中
        answer = "回答命中越权词已被拦截，未向用户展示；请转专科医生人工处理。"  # 替换安全回答
        escalated = {"code": "AI_OUTPUT_BLOCKED", "terms": review["blocked_terms"]}  # 终止原因
    chat_id = new_id("CH")                               # 咨询号
    db.execute(                                          # 留存咨询记录
        "INSERT INTO consultations(chat_id,patient_id,username,role,question,answer,trace_json,redflag_hit,created_at) "
        "VALUES(?,?,?,?,?,?,?,?,?)",                     # SQL
        (chat_id, patient["patient_id"], user["username"], user["role"], question,  # 参数
         answer, json.dumps(trace, ensure_ascii=False), 0, now_iso()),  # 参数续
    )                                                    # 完成
    db.audit(user["username"], "consult", chat_id, {"patient_id": patient["patient_id"], "degraded": degraded})  # 审计
    return ok({                                          # 返回
        "chat_id": chat_id,                              # 咨询号
        "answer": answer,                                # 回答
        "degraded": degraded,                            # 降级标记
        "degraded_reason": degraded_reason,              # 降级原因
        "escalated": escalated,                          # 终止原因
        "trace": trace,                                  # 审计轨迹
        "model": Harness(cfg).model,                     # 模型名
        "disclaimer": "本回答仅供随访记录辅助，不构成诊断或用药建议",  # 免责声明
    })                                                   # 返回结束


def lists_overview(db):                                  # 各类列表总览
    """一次性返回草稿/告警/交接/咨询列表。入参：db。出参：统一响应。失败时：无。"""
    drafts = db.query("SELECT * FROM drafts ORDER BY created_at DESC LIMIT 50")  # 草稿
    for row in drafts:                                   # 遍历
        row["fields"] = json.loads(row.pop("fields_json"))  # 解析字段
    alerts = db.query("SELECT * FROM alerts ORDER BY created_at DESC LIMIT 50")  # 告警
    handoffs = db.query("SELECT * FROM handoffs ORDER BY submitted_at DESC LIMIT 50")  # 交接
    for row in handoffs:                                 # 遍历
        row["payload"] = json.loads(row.pop("payload_json"))  # 解析载荷
    chats = db.query("SELECT * FROM consultations ORDER BY created_at DESC LIMIT 50")  # 咨询
    for row in chats:                                    # 遍历
        row.pop("trace_json", None)                      # 列表不返回完整轨迹（减负）
    return ok({"drafts": drafts, "alerts": alerts, "handoffs": handoffs, "consultations": chats})  # 返回


def staff_list(db):                                      # 可安排医护列表
    """返回可被安排的医护账号（普通医护与专科）。入参：db。出参：统一响应。失败时：无。"""
    rows = db.query(                                     # 只读查询账号
        "SELECT username,display_name,role FROM users WHERE role IN ('nurse','specialist','head') AND active=1 ORDER BY role,username"  # SQL
    )                                                    # 查询完毕
    return ok(rows)                                      # 返回列表


def staff_schedule(db, cfg, user, data):                 # 负责人安排人手
    """负责人为指定患者安排随访医护。入参：db，cfg，user，data 请求模型。出参：统一响应。失败时：权限拒绝/患者不存在/账号不存在。"""
    allowed, _ = check_permission(cfg, user, "staff_schedule")  # 权限卡点：只有负责人有此动作
    if not allowed:                                      # 普通医护无此权限
        return err("PERMISSION_DENIED", "只有负责人可以进行人手安排")  # 兜底拒绝
    patient = db.query_one("SELECT patient_id,name FROM patients WHERE patient_id=?", (data.patient_id,))  # 查患者
    if not patient:                                      # 患者不存在
        return err("PATIENT_NOT_FOUND", f"患者 {data.patient_id} 不在只读名单中")  # 失败
    staff = db.query_one("SELECT username,display_name,role FROM users WHERE username=? AND active=1", (data.staff_username,))  # 查医护
    if not staff:                                        # 账号不存在
        return err("STAFF_NOT_FOUND", f"医护账号 {data.staff_username} 不存在或已停用")  # 失败
    assignment_id = new_id("AS")                         # 安排单号
    db.execute(                                          # 写入安排记录
        "INSERT INTO staff_assignments(assignment_id,patient_id,staff_username,staff_name,shift,note,created_by,created_at) "
        "VALUES(?,?,?,?,?,?,?,?)",                       # SQL
        (assignment_id, data.patient_id, staff["username"], staff["display_name"],  # 参数
         str(data.shift).strip(), str(data.note or "").strip(), user["username"], now_iso()),  # 参数续
    )                                                    # 完成
    db.audit(user["username"], "staff_schedule", assignment_id,  # 审计留痕
             {"patient_id": data.patient_id, "staff": staff["username"], "shift": data.shift})  # 详情
    return ok({"assignment_id": assignment_id, "patient_id": data.patient_id,  # 返回
               "staff_name": staff["display_name"], "shift": data.shift})  # 完毕


def staff_assignments(db, cfg, user):                    # 查看安排列表
    """查看人手安排列表（仅负责人可见）。入参：db，cfg，user。出参：统一响应。失败时：权限拒绝。"""
    allowed, _ = check_permission(cfg, user, "staff_schedule")  # 权限卡点
    if not allowed:                                      # 非负责人
        return err("PERMISSION_DENIED", "只有负责人可以查看人手安排")  # 拒绝
    return ok(db.query("SELECT * FROM staff_assignments ORDER BY created_at DESC LIMIT 100"))  # 返回列表
