# -*- coding: utf-8 -*-
"""verify.py：端到端验证脚本——逐条断言全部数据红线卡点，全部通过输出 PASS并以 0 退出。"""

import os                                            # 引入 os 计算路径
import sys                                           # 引入 sys 控制退出码与路径
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # 把项目根目录加入搜索路径，保证可从任意目录运行
from app import Config, HisReadonlyAdapter, FollowupTask, detect_redflag, review_ai_output  # 导入被测组件
from app.core import err                             # 引入统一失败构造（用于对照结构）

RESULTS = []                                         # 断言结果收集器


def check(name, condition, detail=""):               # 单条断言
    """记录一条断言结果。入参：name 断言名，condition 布尔条件，detail 附加说明。出参：无。失败时：仅记录，最后统一汇总退出码。"""
    RESULTS.append((name, bool(condition), detail))  # 追加结果元组
    mark = "PASS" if condition else "FAIL"           # 生成标记
    print(f"  [{mark}] {name}" + (f" —— {detail}" if detail and not condition else ""))  # 打印结果


def run():                                           # 主验证流程
    """执行全部红线断言。入参：无。出参：退出码（0=全过，1=有失败）。失败时：任一断言失败退出码为 1。"""
    cfg = Config()                                   # 加载配置
    adapter = HisReadonlyAdapter(cfg)                # 创建只读适配器

    print("[1/8] 统一返回结构")                       # 组1：响应契约
    sample = err("X", "测试")                         # 构造失败响应
    check("统一结构字段齐全", set(sample) == {"ok", "data", "error"} and set(sample["error"]) == {"code", "msg"})  # 校验契约字段

    print("[2/8] HIS 只读与新鲜度（f32/f34）")        # 组2：数据红线
    snap = adapter.fetch_patients()                  # 拉快照
    check("快照带版本与 stale 标记", "version" in snap["data"] and "stale" in snap["data"])  # 校验标记存在
    check("只读模式被强制", adapter.mode == "readonly")  # 校验只读
    try:                                             # 触发过期拦截
        stale_snap = adapter.fetch_patients(as_of=__import__("datetime").date.today().__class__(2026, 1, 1))  # 构造过期快照日期
        adapter.assert_fresh(stale_snap["data"])     # 应抛 ValueError
        check("过期快照被拦截", False, "未抛出异常")  # 未抛错即失败
    except ValueError:                               # 捕获预期异常
        check("过期快照被拦截", True)                # 抛错即通过
    try:                                             # 触发写入权限拦截
        adapter.cfg = cfg                            # 保持引用一致
        FollowupTask(cfg, {"patient_id": "T", "name": "T", "batch": "B"})  # 建任务占位，避免下条断言空跑
        cfg._cfg["his"]["mode"] = "write"            # 篡改配置模拟非只读
        HisReadonlyAdapter(cfg)                      # 应抛 NotImplementedError
        check("非只读配置启动被拒绝", False, "未抛出异常")  # 未抛错即失败
        cfg._cfg["his"]["mode"] = "readonly"         # 恢复配置
    except NotImplementedError:                      # 捕获预期异常
        cfg._cfg["his"]["mode"] = "readonly"         # 恢复配置，避免污染后续断言
        check("非只读配置启动被拒绝", True)          # 抛错即通过

    print("[3/8] 红旗检测（f11）")                    # 组3：危险信号
    flag = detect_redflag(cfg, "患者说呼吸困难")      # 命中场景
    check("危险信号被识别", flag["hit"] and "呼吸困难" in flag["keywords"])  # 校验命中
    check("词表审定状态可见", flag["audited"] is False)  # 演示词表未经专科审定，必须可见
    task_red = FollowupTask(cfg, {"patient_id": "P1", "name": "甲", "batch": "B1"})  # 红旗任务
    r = task_red.screen("患者说胸痛")                 # 触发红旗
    check("红旗命中即停止问卷并冻结", not r["ok"] and r["error"]["code"] == "REDFLAG_HIT")  # 校验拦截

    print("[4/8] AI 输出越权拦截（f22）")             # 组4：越权表述
    bad = review_ai_output(cfg, "建议调整用药为XX")   # 越权输出
    check("越权输出被整体拦截", not bad["passed"] and "调整用药" in bad["blocked_terms"])  # 校验拦截
    good = review_ai_output(cfg, "患者自述疼痛评分：3")  # 合规输出
    check("合规输出放行", good["passed"])             # 校验放行

    print("[5/8] 预填-确认链路（f12/f15）")           # 组5：记录版本化
    task = FollowupTask(cfg, {"patient_id": "P2", "name": "乙", "batch": "B1"})  # 正常任务
    r = task.screen("患者自述疼痛评分：4，体温：38.1，伤口有渗液")  # 预填
    check("结构化预填生成草稿", r["ok"] and r["data"]["fields"]["pain_score"]["value"] == "4")  # 校验抽取
    anon = task.confirm("")                           # 匿名确认
    check("匿名确认被拒绝", not anon["ok"] and anon["error"]["code"] == "NO_CONFIRMER")  # 校验拒匿名
    okc = task.confirm("林亦舟")                      # 具名确认
    check("具名确认入库", okc["ok"] and okc["data"]["confirmed_by"] == "林亦舟")  # 校验确认
    ov = task.override_record("nurse", {"pain_score": {"label": "疼痛评分", "value": "1"}}, "林亦舟")  # 护士尝试覆盖
    check("护士覆盖记录被拒（deny）", not ov["ok"] and ov["error"]["code"] == "OVERRIDE_DENIED")  # 校验 deny
    no_conf = task.override_record("specialist", {"pain_score": {"label": "疼痛评分", "value": "1"}}, None)  # 专科未具名
    check("专科覆盖须具名确认", not no_conf["ok"] and no_conf["error"]["code"] == "OVERRIDE_DENIED")  # 校验确认
    ovs = task.override_record("specialist", {"pain_score": {"label": "疼痛评分", "value": "1"}}, "唐映秋")  # 专科具名覆盖
    check("专科覆盖为追加新版本", ovs["ok"] and task.records[0]["fields"]["pain_score"]["value"] == "4")  # 旧记录值不变
    check("原记录可追溯（overrides_seq 指回旧版本）", task.records[-1]["overrides_seq"] == task.records[-2]["seq"])  # 校验引用链

    print("[6/8] 交接闭环（f23）")                    # 组6：六要素
    task2 = FollowupTask(cfg, {"patient_id": "P3", "name": "丙", "batch": "B2"})  # 交接任务
    task2.screen("患者自述体温：36.8")                # 先生成草稿
    task2.confirm("林亦舟")                           # 先确认
    inc = task2.submit_handoff("nurse", {"出院批次": "B2"})  # 缺五要素
    check("缺要素交接被拒", not inc["ok"] and inc["error"]["code"] == "HANDOFF_INCOMPLETE")  # 校验拒缺项
    full = {"出院批次": "B2", "授权状态": "有效", "专科问卷": "骨科常规问卷 v1", "护士确认记录": "seq0", "当前版本": "seq0", "未解决事项": "无"}  # 完整包
    task2.submit_handoff("nurse", full)               # 登记交接
    check("登记后仍未闭环（未确认）", task2.status != FollowupTask.ST_HANDED)  # 发消息≠责任转移
    anon_acc = task2.accept_handoff("")               # 匿名接手
    check("匿名接手被拒", not anon_acc["ok"] and anon_acc["error"]["code"] == "NO_RECEIVER")  # 校验拒匿名
    task2.accept_handoff("唐映秋")                    # 具名接手
    check("接手人具名确认后才闭环", task2.status == FollowupTask.ST_HANDED and task2.handoff["_accepted_by"] == "唐映秋")  # 校验闭环

    print("[7/8] 权限矩阵兜底（f32/f54）")            # 组7：越权动作
    from app.core import check_permission             # 引入权限查询
    perm, _ = check_permission(cfg, "info_engineer", "his_write")  # HIS 写入
    check("任何角色无 HIS 写入权限", perm == "deny")   # 校验 deny
    perm2, _ = check_permission(cfg, "service_manager", "outcome_commit")  # 承诺结果
    check("患者服务经理不得承诺赔偿/结果", perm2 == "deny")  # 校验 deny
    perm3, _ = check_permission(cfg, "nurse", "unknown_action")  # 未定义动作
    check("未定义动作默认拒绝", perm3 == "deny")      # 校验兜底

    print("[8/8] 触达规则（f10/f50）")                # 组8：三次未接
    task3 = FollowupTask(cfg, {"patient_id": "P4", "name": "丁", "batch": "B1"})  # 触达任务
    for _ in range(3):                                # 连续三次未接
        nr = task3.mark_no_answer()                   # 记录未接
    check("三次未接达到搁置线", nr["data"]["no_answer_count"] == 3 and nr["data"]["threshold"] == 3)  # 校验计数
    check("阈值未拍板时不自动判定安全", nr["data"]["rule_confirmed"] is False and "不自动判定" in nr["data"]["note"])  # 校验挂起提示

    print("[9/9] LLM 接入层（ollama 降级）")          # 组9：模型层
    from app.llm import PrefillEngine                 # 引入预填引擎
    eng_rule = PrefillEngine(cfg)                     # 规则模式引擎（provider=none）
    rr = eng_rule.prefill("患者自述疼痛评分：5")       # 规则抽取
    check("规则模式正常抽取", rr["ok"] and rr["data"]["source"] == "rules")  # 校验规则源
    cfg._cfg["llm"]["provider"] = "ollama"            # 切到 ollama 提供方（本机大概率未启动 Ollama）
    eng_o = PrefillEngine(cfg)                        # ollama 引擎
    ro = eng_o.prefill("患者自述疼痛评分：6，体温：37.5")  # 调用（应降级或成功）
    if ro["ok"]:                                      # 两种可接受结果：降级成功 或 直接成功
        degraded = ro["data"].get("degraded", False)  # 读取降级标记
        check("ollama 不可用时自动降级规则且留痕", degraded and ro["data"]["degraded_reason"].startswith("ollama_unavailable"),  # 校验降级留痕
              f"degraded={degraded}")                   # 失败时打印详情
        check("降级后仍能抽出字段", len(ro["data"]["fields"]) >= 1)  # 降级不能丢业务
    else:                                             # 既没成功也没降级说明异常路径
        check("ollama 不可用时自动降级规则且留痕", False, ro["error"]["msg"])  # 记为失败
    cfg._cfg["llm"]["provider"] = "none"              # 恢复规则模式，避免污染后续
    cfg._cfg["llm"]["provider"] = "does_not_exist"    # 设置非法提供方（必须在建引擎前：引擎构造时缓存 provider）
    bad_model = PrefillEngine(cfg)                    # 未知提供方引擎
    ru = bad_model.prefill("患者自述疼痛评分：7")      # 调用应报未知提供方
    check("未知 provider 明确报错", not ru["ok"] and ru["error"]["code"] == "MODEL_PROVIDER_UNKNOWN")  # 校验报错
    cfg._cfg["llm"]["provider"] = "none"              # 恢复配置

    print("[10/10] 智能体 harness 循环（脚本化模型替身）")  # 组10：harness
    from app.harness import AgentHarness             # 引入 harness
    h0 = AgentHarness(cfg, adapter)                  # harness 实例（provider=none）
    r0 = h0.run("测试指令")                          # 无模型时应明确拒绝
    check("规则模式下 harness 明确拒绝启动", not r0["ok"] and r0["error"]["code"] == "HARNESS_NEEDS_MODEL")  # 校验拒绝（不假装成功）
    h1 = AgentHarness(cfg, adapter)                  # 正常循环测试实例
    h1._call_model = lambda p: '{"tool": "get_patients", "args": {}}' if len(h1.trace) == 0 else ('{"tool": "prefill_draft", "args": {"patient_id": "DEMO-002", "statement": "患者自述疼痛评分：2"}}' if len(h1.trace) == 1 else '{"finish": true, "summary": "草稿已生成"}')  # 脚本化替身：查名单→预填（用快照里的真实患者 ID）→完成
    r1 = h1.run("为患者生成预填草稿")                 # 跑循环
    check("harness 正常循环产出任务草稿", r1["ok"] and len(h1.tasks) == 1 and list(h1.tasks.values())[0].status == "待核实")  # 校验草稿生成
    check("harness 全程留痕可审计", r1["ok"] and len(r1["data"]["trace"]) == 3)  # 校验 trace
    check("产出标记为草稿且要求人工确认", r1["ok"] and r1["data"]["draft"] is True and "护士" in r1["data"]["requires"][0])  # 校验人工确认要求
    h2 = AgentHarness(cfg, adapter)                  # 越权工具测试实例
    h2._call_model = lambda p: '{"tool": "confirm", "args": {"task_id": "X", "nurse": "AI"}}' if len(h2.trace) < 2 else '{"finish": true, "summary": "尝试完成"}'  # 替身：先请求非白名单工具（AI 想替护士确认）
    r2 = h2.run("确认所有任务")                      # 跑循环
    denied_obs = any(isinstance(e["observation"], dict) and "白名单外" in str(e["observation"].get("denied", "")) for e in r2["data"]["trace"])  # 找拒绝观察
    check("AI 请求确认类动作被白名单拒绝", denied_obs and len(h2.tasks) == 0)  # 校验拒绝且未产生任何确认（f12：确认只能由人）
    h3 = AgentHarness(cfg, adapter)                  # 迭代上限测试实例
    h3._call_model = lambda p: '{"tool": "get_patients", "args": {}}'  # 替身：永远要求拉名单（死循环模拟）
    r3 = h3.run("死循环压力测试")                    # 跑循环
    check("迭代上限兜底终止", r3["ok"] and r3["data"]["escalated"] is not None and r3["data"]["escalated"]["code"] == "HARNESS_MAX_ITER")  # 校验超限终止
    h4 = AgentHarness(cfg, adapter)                  # 越权词测试实例
    h4._call_model = lambda p: '{"finish": true, "summary": "建议调整用药为阿莫西林"}'  # 替身：摘要含禁止词（f22）
    r4 = h4.run("越权表述测试")                      # 跑循环
    check("模型输出越权词即终止并升级", r4["ok"] and r4["data"]["escalated"] is not None and r4["data"]["escalated"]["code"] == "AI_OUTPUT_BLOCKED")  # 校验拦截终止
    h5 = AgentHarness(cfg, adapter)                  # 红旗终止测试实例
    h5._call_model = lambda p: '{"tool": "prefill_draft", "args": {"patient_id": "DEMO-002", "statement": "患者说呼吸困难"}}'  # 替身：预填命中红旗（用快照里的真实患者 ID）
    r5 = h5.run("红旗场景测试")                      # 跑循环
    check("工具触发红旗立即终止循环", r5["ok"] and r5["data"]["escalated"] is not None and r5["data"]["escalated"]["code"] == "REDFLAG_HIT")  # 校验 f11 终止

    failed = [r for r in RESULTS if not r[1]]         # 汇总失败项
    total, passed = len(RESULTS), len(RESULTS) - len(failed)  # 统计
    print(f"\n验证汇总：{passed}/{total} 通过")       # 打印汇总
    if failed:                                        # 有失败
        for name, _, detail in failed:                # 逐条列出
            print(f"  FAIL: {name} {detail}")         # 打印失败详情
        return 1                                      # 非零退出码
    print("全部数据红线卡点验证通过 ✅")               # 全过提示
    return 0                                          # 零退出码


if __name__ == "__main__":                            # 独立运行入口
    sys.exit(run())                                   # 运行并透传退出码
