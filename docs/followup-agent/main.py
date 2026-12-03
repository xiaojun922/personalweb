# -*- coding: utf-8 -*-
"""main.py：命令行入口——demo 演示全流程 / api 启动本地服务 / verify 运行验证脚本。"""

import sys                                           # 引入 sys 读取命令行参数


def _demo():                                         # demo 子命令：离线跑通全流程
    """用合成数据完整走一遍：建任务→红旗拦截→预填→确认→交接→闭环。入参：无。出参：无（打印过程）。失败时：任一环节拒绝会打印统一错误结构。"""
    from app import Config, HisReadonlyAdapter, FollowupTask  # 导入核心组件
    cfg = Config()                                   # 加载配置
    adapter = HisReadonlyAdapter(cfg)                # 创建只读适配器
    snap = adapter.fetch_patients()                  # 拉取患者快照
    print("[1] 患者快照：", snap["data"]["version"], "stale =", snap["data"]["stale"])  # 打印快照信息
    adapter.assert_fresh(snap["data"])               # 新鲜度断言（过期会抛错）
    p1 = snap["data"]["patients"][0]                 # 取演示患者甲
    task = FollowupTask(cfg, p1)                     # 创建随访任务
    print("[2] 红旗拦截演示：")                       # 演示 f11 卡点
    r = task.screen("患者说昨晚开始呼吸困难")          # 命中危险信号的陈述
    print("   ", r)                                  # 打印拦截结果（应为 ok=False + REDFLAG_HIT）
    task2 = FollowupTask(cfg, snap["data"]["patients"][1])  # 用患者乙演示正常链路
    r = task2.screen("患者自述疼痛评分：3，体温：37.2")  # 正常陈述
    print("[3] 预填草稿：", r["data"]["fields"])       # 打印抽取字段
    r = task2.confirm("林亦舟")                       # 护士具名确认
    print("[4] 护士确认：", r["data"])                 # 打印确认结果
    bad = task2.submit_handoff("nurse", {"出院批次": "B20261101"})  # 故意缺五要素
    print("[5] 缺要素交接被拒：", bad["error"])        # 应返回 HANDOFF_INCOMPLETE
    full = {"出院批次": "B20261101", "授权状态": "有效", "专科问卷": "骨科常规问卷 v1", "护士确认记录": "seq0 已确认", "当前版本": "seq0", "未解决事项": "无"}  # 完整六要素
    r = task2.submit_handoff("nurse", full)          # 重新发起完整交接
    print("[6] 交接登记：", r["data"]["note"])         # 打印"未闭环"提示
    r = task2.accept_handoff("唐映秋")                # 接手人具名确认
    print("[7] 交接闭环：", r["data"])                 # 打印闭环结果
    r = task2.mark_no_answer(); r = task2.mark_no_answer(); r = task2.mark_no_answer()  # 连续三次未接
    print("[8] 三次未接处置：", r["data"]["note"])     # 打印搁置说明（阈值未拍板提示）


def _api():                                          # api 子命令：启动本地服务
    """启动本地 HTTP API。入参：无。出参：无（阻塞）。失败时：端口占用抛异常退出。"""
    from app import Config                           # 导入配置
    from app.api import serve                        # 导入服务函数
    serve(Config())                                  # 加载配置并启动服务


def _verify():                                       # verify 子命令：转调验证脚本
    """运行测试验证。入参：无。出参：无（打印 PASS/FAIL）。失败时：任一断言失败以非零码退出。"""
    import os                                        # 引入 os 计算路径
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "tests"))  # 把 tests 目录加入搜索路径
    import verify                                    # 导入验证脚本
    sys.exit(verify.run())                           # 运行并透传退出码


if __name__ == "__main__":                           # 命令行入口
    cmd = sys.argv[1] if len(sys.argv) > 1 else "demo"  # 缺省执行 demo
    {"demo": _demo, "api": _api, "verify": _verify}.get(cmd, _demo)()  # 按子命令分发，未知命令回退 demo
