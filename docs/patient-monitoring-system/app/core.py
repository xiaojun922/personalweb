# -*- coding: utf-8 -*-
"""core.py：配置、统一返回结构、SQLite 存储、登录会话与权限校验的基础设施。

所有模块的公共底座。设计要点：
1. 配置只来自 config.yaml + .env，密钥绝不写死在代码里（f22/技术方案第 10 条）。
2. 所有对外接口统一返回 {"ok": bool, "data": ..., "error": {"code": str, "msg": str}}。
3. 权限是白名单：未在 config.yaml roles 中定义的动作一律 deny。
4. HIS 只提供只读快照，本模块不提供任何写入 HIS 的方法（f32）。
"""

import base64                                            # base64：构造会话令牌时做字节编码
import hashlib                                           # hashlib：PBKDF2 口令散列
import hmac                                              # hmac：恒定时间比较散列值
import json                                              # json：审计详情序列化
import os                                                # os：读取环境变量与路径
import secrets                                           # secrets：生成不可预测盐值与令牌
import sqlite3                                           # sqlite3：本地持久化存储
from datetime import datetime, timedelta, timezone        # datetime：会话有效期与时间戳
from pathlib import Path                                 # Path：跨平台路径处理

import yaml                                              # yaml：解析唯一配置入口 config.yaml

BASE_DIR = Path(__file__).resolve().parent.parent        # 项目根目录（app 的上一级）
CONFIG_PATH = BASE_DIR / "config.yaml"                   # 配置文件路径
ENV_PATH = BASE_DIR / ".env"                             # 密钥文件路径（不入库）


def load_dotenv(path=ENV_PATH):                          # 加载 .env 到环境变量
    """加载密钥文件。入参：path 为 .env 路径。出参：无。失败时：文件不存在则静默跳过，字段格式错误也跳过。"""
    if not path.exists():                                # 文件不存在（例如部署时用环境变量注入）
        return                                           # 直接返回，不抛异常
    for raw in path.read_text(encoding="utf-8").splitlines():  # 逐行读取
        line = raw.strip()                               # 去掉首尾空白
        if not line or line.startswith("#") or "=" not in line:  # 注释行/空行/非法行跳过
            continue                                     # 进入下一行
        key, _, value = line.partition("=")              # 按第一个等号切分
        value = value.strip().strip('"').strip("'")      # 去掉引号与空白
        os.environ.setdefault(key.strip(), value)        # 不覆盖已有环境变量（部署优先级更高）


class Config:                                            # 配置包装类：支持 dotted key 读取
    """配置对象。入参：配置文件路径。出参：实例。失败时：文件缺失/格式错误抛出启动异常，绝不静默使用默认值。"""

    def __init__(self, path=CONFIG_PATH):                # 构造函数
        load_dotenv()                                    # 先加载 .env，保证配置项可引用环境变量
        if not path.exists():                            # 配置文件必须存在
            raise FileNotFoundError(f"配置文件不存在：{path}")  # 明确失败，不猜配置
        self._data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}  # 解析 YAML

    def get(self, dotted_key, default=None):             # 读取配置
        """按 a.b.c 读取配置。入参：dotted_key 点分键，default 缺省值。出参：配置值或缺省值。失败时：返回缺省值。"""
        node = self._data                                # 从根节点开始
        for part in dotted_key.split("."):               # 逐级下钻
            if not isinstance(node, dict) or part not in node:  # 任一级不存在
                return default                           # 返回缺省值
            node = node[part]                            # 移动到下一级
        return node                                      # 返回最终值

    @property
    def raw(self):                                       # 暴露只读原始字典
        """返回原始配置字典。入参：无。出参：dict。失败时：无。"""
        return self._data                                # 供需要整节配置的模块使用


def ok(data=None, **extra):                              # 成功响应构造器
    """构造统一成功响应。入参：data 业务数据，extra 附加字段。出参：dict。失败时：无。"""
    result = {"ok": True, "data": data, "error": None}   # 固定三字段结构
    result.update(extra)                                 # 允许附加兼容字段
    return result                                        # 返回响应体


def err(code, msg, status=200):                          # 失败响应构造器
    """构造统一失败响应。入参：code 错误码，msg 中文说明，status 仅作兼容占位。出参：dict。失败时：无。"""
    return {"ok": False, "data": None, "error": {"code": code, "msg": msg}}  # 统一错误结构，状态码由路由层决定


def now_iso():                                           # 当前时间 ISO 字符串
    """返回带时区的当前时间。入参：无。出参：ISO 8601 字符串。失败时：无。"""
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")  # 本地时区+秒级精度


def hash_password(password, salt=None, iterations=120000):  # 口令散列
    """PBKDF2-HMAC-SHA256 口令散列。入参：password 明文，salt 盐（缺省随机），iterations 迭代次数。出参：可存储字符串。失败时：无。"""
    salt = salt or secrets.token_bytes(16)               # 每次注册生成独立随机盐，防止彩虹表
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)  # 派生密钥
    return f"pbkdf2_sha256${iterations}${base64.b64encode(salt).decode()}${base64.b64encode(digest).decode()}"  # 拼接存储格式


def verify_password(password, stored):                   # 口令校验
    """校验口令。入参：password 明文，stored 存储串。出参：bool。失败时：返回 False，不泄露细节。"""
    try:                                                 # 存储串可能被人工破坏
        algo, iterations, salt_b64, digest_b64 = stored.split("$")  # 拆字段
        if algo != "pbkdf2_sha256":                      # 算法不匹配
            return False                                 # 拒绝
        salt = base64.b64decode(salt_b64)                # 还原盐
        expected = base64.b64decode(digest_b64)          # 还原期望散列
        actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, int(iterations))  # 重新计算
        return hmac.compare_digest(actual, expected)     # 恒定时间比较，防时序侧信道
    except (ValueError, TypeError):                      # 格式异常
        return False                                     # 统一拒绝


class Database:                                          # SQLite 存储封装
    """本地持久化存储。入参：db 文件路径。出参：实例。失败时：连接异常向上抛出，不静默降级为内存。"""

    def __init__(self, path):                            # 构造函数
        target = Path(path)                              # 路径对象
        target.parent.mkdir(parents=True, exist_ok=True)  # 确保 data 目录存在
        self.conn = sqlite3.connect(str(target), check_same_thread=False)  # 允许 FastAPI 线程池共享连接
        self.conn.row_factory = sqlite3.Row              # 查询返回字典式行
        self.conn.execute("PRAGMA journal_mode=WAL")     # WAL 提升并发读性能
        self.conn.execute("PRAGMA foreign_keys=ON")      # 开启外键约束
        self.init_schema()                               # 首次启动建表

    def init_schema(self):                               # 建表
        """创建业务表。入参：无。出参：无。失败时：SQL 异常向上抛出。"""
        schema = """
        CREATE TABLE IF NOT EXISTS users (
            username TEXT PRIMARY KEY,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL,
            display_name TEXT NOT NULL,
            active INTEGER NOT NULL DEFAULT 1
        );
        CREATE TABLE IF NOT EXISTS sessions (
            token TEXT PRIMARY KEY,
            username TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS patients (
            patient_id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            age INTEGER NOT NULL,
            sex TEXT NOT NULL,
            batch TEXT NOT NULL,
            surgery TEXT NOT NULL,
            discharge_date TEXT NOT NULL,
            contact_phone TEXT NOT NULL,
            contact_name TEXT NOT NULL,
            authorization TEXT NOT NULL,
            snapshot_version TEXT NOT NULL,
            refreshed_at TEXT NOT NULL,
            stale INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS tasks (
            task_id TEXT PRIMARY KEY,
            patient_id TEXT NOT NULL,
            report_id TEXT NOT NULL,
            status TEXT NOT NULL,
            redflag TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS reports (
            report_id TEXT PRIMARY KEY,
            patient_id TEXT NOT NULL,
            submitted_by TEXT NOT NULL,
            statement TEXT NOT NULL,
            pain_score TEXT NOT NULL DEFAULT '',
            temperature TEXT NOT NULL DEFAULT '',
            heart_rate TEXT NOT NULL DEFAULT '',
            redflags TEXT NOT NULL DEFAULT '[]',
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS drafts (
            draft_id TEXT PRIMARY KEY,
            patient_id TEXT NOT NULL,
            task_id TEXT NOT NULL,
            report_id TEXT NOT NULL,
            fields_json TEXT NOT NULL,
            source TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS records (
            record_id TEXT PRIMARY KEY,
            patient_id TEXT NOT NULL,
            task_id TEXT NOT NULL,
            seq INTEGER NOT NULL,
            fields_json TEXT NOT NULL,
            source TEXT NOT NULL,
            confirmed_by TEXT NOT NULL,
            confirmed_at TEXT NOT NULL,
            overrides_seq INTEGER,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS alerts (
            alert_id TEXT PRIMARY KEY,
            patient_id TEXT NOT NULL,
            task_id TEXT NOT NULL,
            level TEXT NOT NULL,
            keywords TEXT NOT NULL,
            message TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'open',
            created_at TEXT NOT NULL,
            handled_by TEXT NOT NULL DEFAULT '',
            handled_at TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS consultations (
            chat_id TEXT PRIMARY KEY,
            patient_id TEXT NOT NULL,
            username TEXT NOT NULL,
            role TEXT NOT NULL,
            question TEXT NOT NULL,
            answer TEXT NOT NULL,
            trace_json TEXT NOT NULL DEFAULT '[]',
            redflag_hit INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS handoffs (
            handoff_id TEXT PRIMARY KEY,
            task_id TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            submitted_by TEXT NOT NULL,
            submitted_at TEXT NOT NULL,
            accepted_by TEXT NOT NULL DEFAULT '',
            accepted_at TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'pending'
        );
        CREATE TABLE IF NOT EXISTS staff_assignments (
            assignment_id TEXT PRIMARY KEY,
            patient_id TEXT NOT NULL,
            staff_username TEXT NOT NULL,
            staff_name TEXT NOT NULL,
            shift TEXT NOT NULL,
            note TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS audit_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            actor TEXT NOT NULL,
            action TEXT NOT NULL,
            target TEXT NOT NULL,
            detail TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        """
        self.conn.executescript(schema)                  # 一次性执行建表脚本
        self.conn.commit()                               # 提交 DDL

    def execute(self, sql, params=()):                   # 写操作
        """执行 INSERT/UPDATE/DELETE。入参：sql 语句，params 参数。出参：cursor。失败时：异常向上抛出。"""
        cur = self.conn.execute(sql, params)             # 执行语句
        self.conn.commit()                               # 立即提交，保证审计留痕不丢
        return cur                                       # 返回游标供调用方取 lastrowid

    def query(self, sql, params=()):                     # 读操作
        """执行 SELECT 并返回字典列表。入参：sql 语句，params 参数。出参：list[dict]。失败时：异常向上抛出。"""
        return [dict(row) for row in self.conn.execute(sql, params).fetchall()]  # Row 转 dict

    def query_one(self, sql, params=()):                 # 单条读操作
        """执行 SELECT 并返回首条。入参：sql 语句，params 参数。出参：dict 或 None。失败时：异常向上抛出。"""
        row = self.conn.execute(sql, params).fetchone()  # 取第一条
        return dict(row) if row else None                # 没有结果返回 None

    def audit(self, actor, action, target, detail):      # 审计留痕
        """记录一次关键动作。入参：actor 操作人，action 动作，target 对象，detail 详情 dict。出参：无。失败时：无。"""
        self.execute(                                    # 写入审计表
            "INSERT INTO audit_log(actor,action,target,detail,created_at) VALUES(?,?,?,?,?)",  # SQL
            (actor, action, target, json.dumps(detail, ensure_ascii=False), now_iso()),  # 参数
        )                                                # 写入完成


DEMO_USERS = [                                           # 演示账号：角色来自调研材料六角色
    ("head01", "顾明岚", "head"),                       # 护理部负责人：比普通医护多一项人手安排权限
    ("nurse01", "林亦舟", "nurse"),                     # 随访护士：可提交监测、确认草稿、发起交接
    ("doctor01", "唐映秋", "specialist"),               # 专科医生：红旗复核、版本覆盖、交接确认
    ("manager01", "叶书", "service_manager"),           # 患者服务经理：投诉受理、咨询
    ("admin01", "系统管理员", "admin"),                 # 管理员：账号查看、咨询
]                                                        # 列表结束


DEMO_PATIENTS = [                                        # 合成演示患者（demo_mode=true，绝不接真实 HIS）
    ("P001", "王建国", 68, "男", "2026-12-B1", "膝关节置换术后", "2026-12-06", "138****1024", "王女士（女儿）", "已授权"),
    ("P002", "李秀兰", 72, "女", "2026-12-B1", "髋关节置换术后", "2026-12-07", "139****8871", "李先生（儿子）", "已授权"),
    ("P003", "张伟", 55, "男", "2026-12-B2", "腰椎融合术后", "2026-12-08", "136****3312", "本人", "已授权"),
    ("P004", "陈静", 61, "女", "2026-12-B2", "肩关节置换术后", "2026-12-08", "137****5520", "陈先生（丈夫）", "待复核"),
    ("P005", "赵国栋", 66, "男", "2026-12-B3", "膝关节置换术后", "2026-12-09", "135****7790", "本人", "已授权"),
]                                                        # 列表结束


def seed(db, cfg):                                       # 初始化演示数据
    """写入演示账号与患者快照。入参：db 数据库实例，cfg 配置。出参：无。失败时：已存在的数据不覆盖。"""
    password = cfg.get("auth.demo_password", "123456")   # 演示初始口令来自配置
    iterations = int(cfg.get("auth.password_iterations", 120000))  # 迭代次数来自配置
    for username, display_name, role in DEMO_USERS:      # 遍历演示账号
        if not db.query_one("SELECT 1 FROM users WHERE username=?", (username,)):  # 幂等：已存在则跳过
            db.execute(                                  # 插入账号
                "INSERT INTO users(username,password_hash,role,display_name) VALUES(?,?,?,?)",  # SQL
                (username, hash_password(password, iterations=iterations), role, display_name),  # 参数
            )                                            # 完成插入
    for pid, name, age, sex, batch, surgery, discharge, phone, contact, authz in DEMO_PATIENTS:  # 遍历患者
        if not db.query_one("SELECT 1 FROM patients WHERE patient_id=?", (pid,)):  # 幂等
            db.execute(                                  # 插入只读快照
                "INSERT INTO patients(patient_id,name,age,sex,batch,surgery,discharge_date,contact_phone,contact_name,authorization,snapshot_version,refreshed_at,stale) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",      # SQL
                (pid, name, age, sex, batch, surgery, discharge, phone, contact, authz, "SNAP-20261210-01", "2026-12-10", 0),  # 参数
            )                                            # 完成插入


def create_session(db, username, cfg):                   # 创建登录会话
    """创建会话令牌。入参：db 实例，username 用户名，cfg 配置。出参：令牌字符串。失败时：无。"""
    token = secrets.token_urlsafe(32)                    # 密码学安全随机令牌
    hours = int(cfg.get("system.session_hours", 12))     # 会话有效期
    expires = (datetime.now(timezone.utc) + timedelta(hours=hours)).isoformat()  # 过期时间
    db.execute("INSERT INTO sessions(token,username,expires_at,created_at) VALUES(?,?,?,?)",  # SQL
               (token, username, expires, now_iso()))    # 写入会话
    return token                                         # 返回令牌


def get_user_by_token(db, token):                        # 令牌换用户
    """根据令牌取当前用户。入参：db 实例，token 令牌。出参：用户 dict 或 None。失败时：返回 None。"""
    if not token:                                        # 空令牌
        return None                                      # 未登录
    row = db.query_one(                                  # 联表查询用户与会话
        "SELECT u.username,u.role,u.display_name,u.active,s.expires_at FROM sessions s "
        "JOIN users u ON u.username=s.username WHERE s.token=?", (token,))  # SQL
    if not row or not row["active"]:                     # 会话不存在或账号停用
        return None                                      # 未登录
    if row["expires_at"] < datetime.now(timezone.utc).isoformat():  # 过期判断（ISO 字符串可比较）
        return None                                      # 会话过期
    return {"username": row["username"], "role": row["role"], "display_name": row["display_name"]}  # 返回用户信息


def check_permission(cfg, user, action):                 # 权限矩阵校验
    """白名单权限校验。入参：cfg 配置，user 当前用户，action 动作名。出参：(是否允许, 模式)。失败时：一律 deny。"""
    if not user:                                         # 未登录
        return False, "deny"                             # 兜底拒绝
    role_cfg = (cfg.get("roles") or {}).get(user["role"]) or {}  # 取角色配置
    actions = role_cfg.get("actions") or {}              # 取动作表
    mode = actions.get(action)                           # 查动作模式
    if mode not in ("auto", "confirm"):                  # 未定义/deny/非法值
        return False, "deny"                             # 白名单兜底拒绝（f32/f54）
    return True, mode                                    # 返回允许与模式
