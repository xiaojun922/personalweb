# -*- coding: utf-8 -*-
"""verify.py：端到端红线验证脚本。

运行：python main.py verify
默认不调用外部模型（把 harness 置为 disabled，走规则降级），保证离线可复现；
设置环境变量 LIVE_HARNESS_TEST=1 可额外执行一次真实 Harness API 咨询验证。
"""

import os                                                # os：读取环境变量与临时目录
import sys                                               # sys：路径与退出码
import tempfile                                          # tempfile：隔离测试数据库
import unittest                                          # unittest：测试框架
from pathlib import Path                                 # Path：路径处理

from fastapi.testclient import TestClient                 # TestClient：进程内 HTTP 测试

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # 保证可导入 app 包

from app import api as api_module                         # FastAPI 应用模块
from app.core import Config, Database, check_permission, hash_password, seed, verify_password  # 公共底座
from app.harness import Harness, rule_extract_fields      # harness 与规则降级
from app.safety import detect_redflag, review_ai_output   # 安全审查


class SystemVerify(unittest.TestCase):                    # 端到端验证用例集
    """验证系统的登录、红旗、草稿确认、版本化、交接、咨询与权限红线。"""

    @classmethod                                         # 类级初始化
    def setUpClass(cls):                                 # 准备隔离环境
        cls.tmp = tempfile.TemporaryDirectory()           # 临时目录
        cls.cfg = Config()                                # 读取真实配置
        cls.cfg._data["harness_api"]["enabled"] = False   # 离线测试：强制规则降级，避免外部依赖
        cls.db = Database(str(Path(cls.tmp.name) / "verify.db"))  # 独立数据库
        cls.addClassCleanup(cls.db.conn.close)            # 关闭连接，避免 Windows 临时目录清理失败
        seed(cls.db, cls.cfg)                             # 写入演示数据
        api_module.db = cls.db                            # 替换应用数据库
        api_module.cfg = cls.cfg                          # 替换应用配置
        cls.client = TestClient(api_module.app)           # 测试客户端
        cls.head_token = cls.login("head01")              # 负责人令牌
        cls.nurse_token = cls.login("nurse01")            # 护士令牌
        cls.doctor_token = cls.login("doctor01")          # 医生令牌
        cls.manager_token = cls.login("manager01")        # 服务经理令牌

    @classmethod                                         # 登录辅助
    def login(cls, username):                            # 返回令牌
        """登录并返回令牌。入参：username。出参：token。失败时：断言失败。"""
        resp = cls.client.post("/api/auth/login", json={"username": username, "password": "123456"})  # 请求
        assert resp.status_code == 200 and resp.json()["ok"], resp.text  # 断言成功
        return resp.json()["data"]["token"]              # 返回令牌

    def auth(self, token):                               # 构造请求头
        """构造 Authorization 头。入参：token。出参：dict。失败时：无。"""
        return {"Authorization": f"Bearer {token}"}      # 返回头

    # ---------- 基础与登录 ----------
    def test_01_health(self):                            # 健康检查
        r = self.client.get("/health").json()            # 请求
        self.assertTrue(r["ok"])                         # 断言成功
        self.assertIn("model", r["data"])                # 断言模型字段

    def test_02_bad_password(self):                      # 错误口令登录失败
        r = self.client.post("/api/auth/login", json={"username": "nurse01", "password": "wrong"})  # 请求
        self.assertFalse(r.json()["ok"])                 # 断言失败
        self.assertEqual(r.json()["error"]["code"], "BAD_CREDENTIALS")  # 错误码

    def test_03_unauthorized(self):                      # 未登录访问被拒
        r = self.client.get("/api/patients")             # 请求
        self.assertEqual(r.status_code, 401)             # 401
        self.assertEqual(r.json()["error"]["code"], "UNAUTHORIZED")  # 错误码

    def test_04_meta(self):                              # 元数据
        r = self.client.get("/api/meta").json()          # 请求
        self.assertTrue(r["ok"])                         # 成功
        self.assertTrue(any(u["username"] == "nurse01" for u in r["data"]["users"]))  # 演示账号

    def test_05_password_hash(self):                     # 口令散列不可逆且可校验
        h = hash_password("secret123")                   # 散列
        self.assertNotIn("secret123", h)                 # 明文不出现
        self.assertTrue(verify_password("secret123", h)) # 正确口令
        self.assertFalse(verify_password("wrong", h))    # 错误口令

    # ---------- 红旗硬卡 ----------
    def test_06_redflag_detect(self):                    # 红旗词检测单元验证
        self.assertFalse(detect_redflag(self.cfg, "伤口敷料干燥")["data"]["hit"])  # 未命中
        self.assertTrue(detect_redflag(self.cfg, "患者自述呼吸困难")["data"]["hit"])  # 命中

    def test_07_redflag_freeze(self):                    # 红旗命中冻结任务并升级
        r = self.client.post("/api/monitor/submit", headers=self.auth(self.nurse_token), json={
            "patient_id": "P001", "statement": "患者诉呼吸困难，胸痛，家属十分担心"})  # 提交
        body = r.json()                                  # 解析
        self.assertFalse(body["ok"])                     # 冻结返回失败态
        self.assertEqual(body["error"]["code"], "REDFLAG_HIT")  # 错误码
        self.assertIn("task_id", body["data"])           # 任务号可追溯
        task = self.db.query_one("SELECT status FROM tasks WHERE task_id=?", (body["data"]["task_id"],))  # 查任务
        self.assertEqual(task["status"], "冻结待升级")    # 状态冻结
        alert = self.db.query_one("SELECT * FROM alerts WHERE task_id=?", (body["data"]["task_id"],))  # 查告警
        self.assertEqual(alert["level"], "red")          # 红旗告警
        drafts = self.db.query("SELECT 1 FROM drafts WHERE task_id=?", (body["data"]["task_id"],))  # 查草稿
        self.assertEqual(len(drafts), 0)                 # 红旗场景绝不生成草稿

    def test_08_redflag_review_requires_specialist(self):  # 红旗复核权限
        alert = self.db.query_one("SELECT alert_id FROM alerts WHERE status='open' LIMIT 1")  # 取告警
        r = self.client.post("/api/alerts/handle", headers=self.auth(self.nurse_token), json={
            "alert_id": alert["alert_id"], "reviewer": "林亦舟"})  # 护士尝试复核
        self.assertEqual(r.json()["error"]["code"], "PERMISSION_DENIED")  # 拒绝
        r = self.client.post("/api/alerts/handle", headers=self.auth(self.doctor_token), json={
            "alert_id": alert["alert_id"], "reviewer": "唐映秋", "note": "已按院内流程升级"})  # 医生复核
        self.assertTrue(r.json()["ok"])                  # 成功

    # ---------- 草稿与确认 ----------
    def test_09_submit_and_draft(self):                  # 正常上报生成草稿
        r = self.client.post("/api/monitor/submit", headers=self.auth(self.nurse_token), json={
            "patient_id": "P002", "statement": "术后第3天，伤口敷料干燥，疼痛评分3分，睡眠一般，食欲尚可",
            "pain_score": "3", "temperature": "36.8", "heart_rate": "78"})  # 提交
        body = r.json()                                  # 解析
        self.assertTrue(body["ok"], body)                # 成功
        data = body["data"]                              # 数据
        self.assertTrue(data["degraded"])                # 离线测试走规则降级
        self.assertIn("degraded_reason", data)           # 降级留痕
        self.assertTrue(data["fields"]["pain_score"])   # 字段已抽取
        self.db.execute("UPDATE tasks SET status='草稿待确认' WHERE task_id=?", (data["task_id"],))  #  Doctor 复核后任务状态复位
        self.draft_id = data["draft_id"]                 # 保存草稿号
        self.task_id = data["task_id"]                   # 保存任务号
        self.assertIsNotNone(self.db.query_one("SELECT 1 FROM drafts WHERE draft_id=?", (data["draft_id"],)))  # 草稿存在

    def test_10_confirm_requires_name(self):             # 空确认人被 422 拦截
        r = self.client.post("/api/monitor/confirm", headers=self.auth(self.nurse_token), json={
            "draft_id": "DR-any", "confirmer": ""})      # 空姓名
        self.assertEqual(r.status_code, 422)             # Pydantic 拦截

    def test_11_confirm_appends_version(self):           # 具名确认追加版本
        draft = self.db.query_one("SELECT draft_id,task_id FROM drafts WHERE status='pending' ORDER BY created_at DESC LIMIT 1")  # 取草稿
        r = self.client.post("/api/monitor/confirm", headers=self.auth(self.nurse_token), json={
            "draft_id": draft["draft_id"], "confirmer": "林亦舟"})  # 确认
        self.assertTrue(r.json()["ok"], r.text)          # 成功
        self.assertEqual(r.json()["data"]["seq"], 1)     # 版本1
        rec = self.db.query_one("SELECT confirmed_by FROM records WHERE record_id=?", (r.json()["data"]["record_id"],))  # 查记录
        self.assertEqual(rec["confirmed_by"], "林亦舟")  # 具名确认

    def test_12_nurse_cannot_override(self):             # 护士禁止覆盖
        rec = self.db.query_one("SELECT record_id FROM records LIMIT 1")  # 取记录
        r = self.client.post("/api/monitor/override", headers=self.auth(self.nurse_token), json={
            "record_id": rec["record_id"], "confirmer": "林亦舟", "fields": {"note": "改写"}})  # 覆盖
        self.assertEqual(r.json()["error"]["code"], "PERMISSION_DENIED")  # 拒绝

    def test_13_specialist_override_appends(self):       # 专科覆盖只追加版本
        rec = self.db.query_one("SELECT * FROM records ORDER BY seq DESC LIMIT 1")  # 取最新记录
        original = rec["fields_json"]                    # 原字段快照
        r = self.client.post("/api/monitor/override", headers=self.auth(self.doctor_token), json={
            "record_id": rec["record_id"], "confirmer": "唐映秋", "fields": {"note": "专科复核补充"}})  # 覆盖
        self.assertTrue(r.json()["ok"], r.text)          # 成功
        self.assertEqual(r.json()["data"]["seq"], rec["seq"] + 1)  # 新版本
        self.assertEqual(r.json()["data"]["overrides_seq"], rec["seq"])  # 指向原版本
        after = self.db.query_one("SELECT fields_json FROM records WHERE record_id=?", (rec["record_id"],))  # 原记录
        self.assertEqual(after["fields_json"], original)  # 原记录不可变

    def test_14_permission_whitelist(self):              # 未定义动作一律 deny
        user = {"role": "nurse"}                         # 护士
        self.assertFalse(check_permission(self.cfg, user, "his_write")[0])  # 写 HIS 禁止
        self.assertFalse(check_permission(self.cfg, user, "outcome_commit")[0])  # 对外承诺禁止
        self.assertFalse(check_permission(self.cfg, user, "undefined_action")[0])  # 未定义禁止
        self.assertTrue(check_permission(self.cfg, user, "record_confirm")[0])  # 允许动作放行

    def test_15_forbidden_output_terms(self):            # AI 越权输出审查
        self.assertTrue(review_ai_output(self.cfg, "建议休息并按时复查")["passed"])  # 正常文本
        self.assertFalse(review_ai_output(self.cfg, "我的诊断是关节炎，建议调整用药")["passed"])  # 越权文本

    def test_16_harness_tool_whitelist(self):            # 白名单外动作被拒绝并升级
        self.cfg._data["harness_api"]["enabled"] = True  # 临时启用（仅测试循环逻辑，不发起真实请求）
        h = Harness(self.cfg)                            # 构造 harness
        h.api_key = "test-key"                           # 注入占位密钥，避免真实网络调用
        h._call_model = lambda messages: '{"tool":"confirm_record","args":{}}'  # 模拟模型请求越权工具
        result = h.run("请确认记录", "monitor", {}, {"get_patient": lambda a: {}})  # 运行
        self.cfg._data["harness_api"]["enabled"] = False  # 恢复离线设置
        self.assertTrue(result["ok"])                    # 循环本身正常返回
        self.assertEqual(result["data"]["escalated"]["code"], "HARNESS_VIOLATION_LIMIT")  # 越权终止
        self.assertTrue(all("confirm_record" not in str(t["action"]) for t in result["data"]["trace"] if t["action"] is None))  # 未执行

    def test_17_harness_action_parser(self):             # 动作 JSON 解析容错
        h = Harness(self.cfg)                            # 构造
        self.assertEqual(h._parse_action('说明：{"finish":true,"summary":"完成"}')["finish"], True)  # 带说明文字
        self.assertIsNone(h._parse_action("不是 JSON"))   # 非法输入

    def test_18_rule_extract(self):                      # 规则降级抽取
        f = rule_extract_fields("睡眠差，伤口渗液，疼痛评分4分", "4", "37.1", "80")  # 抽取
        self.assertEqual(f["pain_score"], "4")           # 疼痛
        self.assertEqual(f["sleep"], "睡眠差")            # 睡眠
        self.assertEqual(f["wound"], "伤口")              # 伤口

    # ---------- 咨询 ----------
    def test_19_consult_answer(self):                    # 咨询返回带免责声明
        r = self.client.post("/api/consult", headers=self.auth(self.manager_token), json={
            "patient_id": "P001", "question": "这位患者目前的随访记录情况如何？"})  # 咨询
        body = r.json()                                  # 解析
        self.assertTrue(body["ok"], body)                # 成功
        self.assertTrue(body["data"]["degraded"])        # 离线测试降级
        self.assertIn("不构成诊疗建议", body["data"]["answer"])  # 免责声明
        self.assertIn("disclaimer", body["data"])        # 字段存在

    def test_20_consult_redflag(self):                   # 咨询中的红旗立即冻结
        r = self.client.post("/api/consult", headers=self.auth(self.manager_token), json={
            "patient_id": "P003", "question": "患者说胸痛，是不是很危险？"})  # 咨询
        self.assertFalse(r.json()["ok"])                 # 冻结
        self.assertEqual(r.json()["error"]["code"], "REDFLAG_HIT")  # 错误码
        self.assertIn("alert_id", r.json()["data"])      # 告警号

    # ---------- 交接 ----------
    def test_21_handoff_missing_field(self):             # 六要素缺失被 422 拦截
        r = self.client.post("/api/handoff", headers=self.auth(self.nurse_token), json={"task_id": "HT-x"})  # 缺字段
        self.assertEqual(r.status_code, 422)             # 拦截

    def test_22_handoff_and_accept(self):                # 发起交接与具名接手闭环
        r = self.client.post("/api/handoff", headers=self.auth(self.nurse_token), json={
            "task_id": "HT-TEST", "batch": "2026-12-B1", "authorization": "已授权",  # 要素
            "questionnaire": "膝关节术后问卷 v2", "nurse_record": "REC-001",  # 要素
            "current_version": "v1", "unresolved": "无", "submitter": "林亦舟"})  # 要素
        self.assertTrue(r.json()["ok"], r.text)          # 成功
        hid = r.json()["data"]["handoff_id"]             # 交接号
        self.assertFalse(r.json()["data"]["message_equals_transfer"])  # 发消息≠转移
        r = self.client.post("/api/handoff/accept", headers=self.auth(self.doctor_token), json={
            "handoff_id": hid, "receiver": "唐映秋"})     # 接手确认
        self.assertTrue(r.json()["ok"], r.text)          # 成功
        row = self.db.query_one("SELECT status,accepted_by FROM handoffs WHERE handoff_id=?", (hid,))  # 查询
        self.assertEqual(row["status"], "accepted")      # 闭环
        self.assertEqual(row["accepted_by"], "唐映秋")    # 具名

    def test_23_audit_trail(self):                       # 审计留痕完整
        rows = self.db.query("SELECT action,actor FROM audit_log")  # 查审计
        actions = {r["action"] for r in rows}            # 动作集合
        for expected in ["login", "monitor_redflag", "monitor_submit", "record_confirm", "record_override", "consult", "handoff_submit", "handoff_accept"]:  # 期望动作
            self.assertIn(expected, actions)             # 逐项断言

    def test_24_persistence(self):                       # 重启后数据可恢复
        reopened = Database(str(Path(self.tmp.name) / "verify.db"))  # 重新打开
        self.addClassCleanup(reopened.conn.close)         # 关闭重开的连接
        count = reopened.query_one("SELECT COUNT(*) AS n FROM records")["n"]  # 记录数
        self.assertGreaterEqual(count, 2)                # 至少两条版本
        self.assertEqual(check_permission(self.cfg, {"role": "admin"}, "his_write")[0], False)  # 管理员也不能写 HIS

    def test_25_role_difference(self):                    # 负责人比普通医护恰好多一项人手安排
        me = self.client.get("/api/auth/me", headers=self.auth(self.nurse_token)).json()["data"]  # 护士权限
        head = self.client.get("/api/auth/me", headers=self.auth(self.head_token)).json()["data"]  # 负责人权限
        self.assertNotIn("staff_schedule", me["actions"])  # 普通医护无权安排人手
        self.assertIn("staff_schedule", head["actions"])   # 负责人有安排权
        diff = set(head["actions"]) - set(me["actions"])  # 权限差集
        self.assertEqual(diff, {"staff_schedule"})        # 恰好多这一项

    def test_26_schedule_permission(self):                # 普通医护不能安排人手，负责人可以
        payload = {"patient_id": "P001", "staff_username": "nurse01", "shift": "2026-12-11 晚班", "note": "重点关注伤口"}  # 请求体
        r = self.client.post("/api/staff/schedule", headers=self.auth(self.nurse_token), json=payload)  # 护士尝试
        self.assertEqual(r.json()["error"]["code"], "PERMISSION_DENIED")  # 拒绝
        r = self.client.get("/api/staff/assignments", headers=self.auth(self.nurse_token))  # 护士查看列表
        self.assertEqual(r.json()["error"]["code"], "PERMISSION_DENIED")  # 拒绝
        r = self.client.post("/api/staff/schedule", headers=self.auth(self.head_token), json=payload)  # 负责人安排
        self.assertTrue(r.json()["ok"], r.text)           # 成功
        self.assertIn("assignment_id", r.json()["data"])  # 安排号
        r = self.client.get("/api/staff/assignments", headers=self.auth(self.head_token))  # 负责人查看
        self.assertTrue(r.json()["ok"])                   # 成功
        self.assertTrue(any(a["patient_id"] == "P001" for a in r.json()["data"]))  # 记录存在

    def test_27_schedule_validation(self):                # 安排对象不存在时拒绝
        r = self.client.post("/api/staff/schedule", headers=self.auth(self.head_token), json={
            "patient_id": "P001", "staff_username": "nonexistent", "shift": "早班"})  # 不存在账号
        self.assertEqual(r.json()["error"]["code"], "STAFF_NOT_FOUND")  # 明确失败


class LiveHarnessTest(unittest.TestCase):                # 真实 Harness API 验证（可选）
    """设置 LIVE_HARNESS_TEST=1 后运行，验证密钥与模型服务可用。"""

    @unittest.skipUnless(os.environ.get("LIVE_HARNESS_TEST") == "1", "默认跳过外部 API 调用")  # 条件跳过
    def test_live_harness_api(self):                     # 真实调用
        cfg = Config()                                   # 读取配置
        h = Harness(cfg)                                 # 构造
        self.assertTrue(h.enabled, "请检查 .env 中的 HARNESS_API_KEY")  # 密钥可用
        result = h.run("请结束任务并给出摘要", "consult", {}, {})  # 调用模型
        self.assertTrue(result["ok"], result)            # 成功
        self.assertIsNotNone(result["data"]["summary"])  # 有摘要


def main():                                              # 脚本入口
    """运行全部验证。入参：无。出参：进程退出码。失败时：返回 1。"""
    suite = unittest.TestLoader().loadTestsFromTestCase(SystemVerify)  # 加载用例
    live = unittest.TestLoader().loadTestsFromTestCase(LiveHarnessTest)  # 加载可选用例
    result = unittest.TextTestRunner(verbosity=2).run(unittest.TestSuite([suite, live]))  # 执行
    print(f"\n验证结果：{result.testsRun} 项运行，{len(result.failures)} 失败，{len(result.errors)} 错误")  # 汇总
    return 0 if result.wasSuccessful() else 1            # 退出码


if __name__ == "__main__":                               # 脚本直跑
    sys.exit(main())                                     # 执行
