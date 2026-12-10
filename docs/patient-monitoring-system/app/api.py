# -*- coding: utf-8 -*-
"""api.py：FastAPI 接口层——登录、监测、记录、咨询、交接、告警与静态页面。

所有端点统一返回 {"ok","data","error"}；鉴权失败 401，参数错误由 Pydantic 自动 422。
只绑定 127.0.0.1（config.yaml 可改），患者数据不出本机。
"""

import os                                                # os：读取密钥环境变量（只判断是否存在）
from pathlib import Path                                 # Path：静态文件路径

from fastapi import FastAPI, Request                      # FastAPI：Web 框架
from fastapi.responses import FileResponse, JSONResponse  # 响应类型
from fastapi.staticfiles import StaticFiles               # 静态资源挂载

from . import workflow                                   # 业务流程层
from .core import (DEMO_USERS, Config, Database, check_permission, create_session,  # 公共底座
                   err, get_user_by_token, ok, seed, verify_password)
from .models import (AlertHandleRequest, ConfirmRequest, ConsultRequest,  # 请求模型
                     HandoffAcceptRequest, HandoffRequest, LoginRequest,  # 请求模型
                     MonitorSubmitRequest, OverrideRequest, StaffScheduleRequest)  # 人手安排请求

BASE_DIR = Path(__file__).resolve().parent.parent        # 项目根目录
STATIC_DIR = BASE_DIR / "static"                         # 静态资源目录

cfg = Config()                                           # 全局唯一配置
db = Database(cfg.get("system.database"))                # 全局 SQLite 存储
seed(db, cfg)                                            # 幂等写入演示账号与患者快照

app = FastAPI(                                           # FastAPI 实例
    title=str(cfg.get("system.name")),                   # 标题来自配置
    version=str(cfg.get("system.version") or "1.0.0"),   # 版本
    description="患者情况智能监测与记录系统：受限 harness + 人工确认闭环 + 全程审计",  # 说明
)                                                        # 实例完毕
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")  # 挂载静态资源


def respond(result):                                     # 统一响应包装
    """把业务层返回值转成 HTTP 响应。入参：dict 或 (dict, status) 元组。出参：dict/JSONResponse。失败时：无。"""
    if isinstance(result, tuple):                        # 业务层显式指定状态码
        body, status = result                            # 拆包
        return JSONResponse(status_code=status, content=body)  # 返回带状态码的响应
    return result                                        # 默认 200


def guard(request):                                      # 登录守卫
    """从 Authorization 头取当前用户。入参：request FastAPI 请求。出参：(user, error_response)。失败时：user=None 且带 401 响应。"""
    header = request.headers.get("Authorization", "")    # 读取请求头
    token = header[7:] if header.startswith("Bearer ") else ""  # 去掉 Bearer 前缀
    user = get_user_by_token(db, token)                  # 令牌换用户
    if not user:                                         # 未登录/过期
        body = err("UNAUTHORIZED", "请先登录，会话可能已过期", 401)  # 统一错误
        return None, JSONResponse(status_code=401, content=body)  # 返回 401
    return user, None                                    # 登录有效


@app.get("/health")                                      # 健康检查
def health():                                            # 健康检查处理
    """健康检查。入参：无。出参：统一响应，含 harness API 配置状态（不返回密钥）。失败时：无。"""
    return ok({"status": "up", "system": cfg.get("system.name"),  # 状态
               "harness_enabled": bool(os.environ.get(str(cfg.get("harness_api.api_key_env")))),  # 仅返回是否配置
               "model": cfg.get("harness_api.model")})   # 模型名


@app.get("/")                                            # 首页
def index():                                             # 返回登录/应用页面
    """返回前端单页入口。入参：无。出参：HTML 文件。失败时：文件缺失由 FastAPI 抛 404。"""
    return FileResponse(str(STATIC_DIR / "index.html"))  # 静态页面


@app.get("/api/meta")                                    # 前端元数据
def meta():                                              # 返回角色与演示账号说明
    """返回前端所需元数据。入参：无。出参：统一响应。失败时：无。"""
    roles = cfg.get("roles") or {}                       # 角色配置
    return ok({                                          # 返回
        "system_name": cfg.get("system.name"),           # 系统名
        "demo_password": cfg.get("auth.demo_password"),  # 演示口令（仅演示模式）
        "users": [{"username": u[0], "display_name": u[1], "role": u[2],  # 账号列表
                   "role_label": (roles.get(u[2]) or {}).get("label", u[2])}  # 角色中文名
                  for u in DEMO_USERS],  # 演示账号
        "redflag_keywords": cfg.get("safety.redflag_keywords"),  # 红旗词表（用于前端提示）
        "harness_model": cfg.get("harness_api.model"),   # 模型名
    })                                                   # 结束


@app.post("/api/auth/login")                             # 登录
def login(req: LoginRequest):                            # 登录处理
    """登录。入参：req 用户名/口令。出参：统一响应含 token 与角色。失败时：BAD_CREDENTIALS。"""
    row = db.query_one("SELECT * FROM users WHERE username=?", (req.username,))  # 查用户
    if not row or not row["active"] or not verify_password(req.password, row["password_hash"]):  # 校验失败
        return err("BAD_CREDENTIALS", "用户名或口令错误")  # 不区分用户是否存在，避免枚举
    token = create_session(db, req.username, cfg)        # 创建会话
    db.audit(req.username, "login", req.username, {})    # 审计
    return ok({"token": token, "username": row["username"],  # 返回 token
               "role": row["role"], "display_name": row["display_name"]})  # 用户信息


@app.post("/api/auth/logout")                            # 登出
def logout(request: Request):                            # 登出处理
    """登出。入参：request。出参：统一响应。失败时：未登录返回 401。"""
    user, failure = guard(request)                       # 登录守卫
    if failure:                                          # 未登录
        return failure                                   # 返回 401
    header = request.headers.get("Authorization", "")    # 取头
    db.execute("DELETE FROM sessions WHERE token=?", (header[7:],))  # 删除会话
    db.audit(user["username"], "logout", user["username"], {})  # 审计
    return ok({"logged_out": True})                      # 返回


@app.get("/api/auth/me")                                 # 当前用户
def me(request: Request):                                # 当前用户处理
    """获取当前用户。入参：request。出参：统一响应。失败时：401。"""
    user, failure = guard(request)                       # 守卫
    if failure:                                          # 未登录
        return failure                                   # 401
    actions = (cfg.get("roles") or {}).get(user["role"], {}).get("actions", {})  # 权限清单
    return ok({**user, "actions": actions})              # 返回用户与权限


@app.get("/api/patients")                                # 患者总览
def patients(request: Request):                          # 患者列表处理
    """患者监测总览。入参：request。出参：患者列表含状态。失败时：401。"""
    _, failure = guard(request)                          # 守卫
    if failure:                                          # 未登录
        return failure                                   # 401
    return workflow.patients_overview(db)                # 业务层返回


@app.get("/api/patients/{patient_id}")                   # 患者详情
def patient_detail(patient_id: str, request: Request):   # 患者详情处理
    """患者详情。入参：patient_id，request。出参：统一响应。失败时：401/患者不存在。"""
    _, failure = guard(request)                          # 守卫
    if failure:                                          # 未登录
        return failure                                   # 401
    return workflow.get_patient(db, patient_id)          # 业务层返回


@app.get("/api/patients/{patient_id}/records")           # 患者记录
def patient_records(patient_id: str, request: Request):  # 记录处理
    """患者版本化记录。入参：patient_id，request。出参：统一响应。失败时：401。"""
    _, failure = guard(request)                          # 守卫
    if failure:                                          # 未登录
        return failure                                   # 401
    return workflow.get_patient_records(db, patient_id)  # 业务层返回


@app.post("/api/monitor/submit")                         # 上报监测
def monitor_submit(req: MonitorSubmitRequest, request: Request):  # 上报处理
    """患者情况上报。入参：req 上报内容，request。出参：草稿或冻结结果。失败时：401/红旗冻结。"""
    user, failure = guard(request)                       # 守卫
    if failure:                                          # 未登录
        return failure                                   # 401
    return respond(workflow.submit_monitor(db, cfg, user, req))  # 业务层返回


@app.post("/api/monitor/confirm")                        # 确认草稿
def monitor_confirm(req: ConfirmRequest, request: Request):  # 确认处理
    """护士具名确认草稿。入参：req，request。出参：统一响应。失败时：401/权限/空确认人。"""
    user, failure = guard(request)                       # 守卫
    if failure:                                          # 未登录
        return failure                                   # 401
    return workflow.confirm_draft(db, cfg, user, req.draft_id, req.confirmer)  # 业务层返回


@app.post("/api/monitor/override")                       # 专科覆盖
def monitor_override(req: OverrideRequest, request: Request):  # 覆盖处理
    """专科追加覆盖版本。入参：req，request。出参：统一响应。失败时：401/权限/记录不存在。"""
    user, failure = guard(request)                       # 守卫
    if failure:                                          # 未登录
        return failure                                   # 401
    return workflow.override_record(db, cfg, user, req.record_id, req.confirmer, req.fields)  # 业务层返回


@app.post("/api/alerts/handle")                          # 红旗处置
def alerts_handle(req: AlertHandleRequest, request: Request):  # 处置处理
    """红旗人工复核。入参：req，request。出参：统一响应。失败时：401/权限。"""
    user, failure = guard(request)                       # 守卫
    if failure:                                          # 未登录
        return failure                                   # 401
    return workflow.handle_alert(db, cfg, user, req.alert_id, req.reviewer, req.note)  # 业务层返回


@app.post("/api/handoff")                                # 发起交接
def handoff_submit(req: HandoffRequest, request: Request):  # 交接处理
    """发起交接。入参：req 六要素，request。出参：统一响应。失败时：401/要素缺失。"""
    user, failure = guard(request)                       # 守卫
    if failure:                                          # 未登录
        return failure                                   # 401
    return workflow.submit_handoff(db, cfg, user, req)   # 业务层返回


@app.post("/api/handoff/accept")                         # 交接确认
def handoff_accept(req: HandoffAcceptRequest, request: Request):  # 确认处理
    """接手人具名确认。入参：req，request。出参：统一响应。失败时：401/权限。"""
    user, failure = guard(request)                       # 守卫
    if failure:                                          # 未登录
        return failure                                   # 401
    return workflow.accept_handoff(db, cfg, user, req.handoff_id, req.receiver)  # 业务层返回


@app.post("/api/consult")                                # 智能咨询
def consult(req: ConsultRequest, request: Request):      # 咨询处理
    """智能咨询（Harness API 驱动）。入参：req，request。出参：回答与轨迹。失败时：401/红旗冻结。"""
    user, failure = guard(request)                       # 守卫
    if failure:                                          # 未登录
        return failure                                   # 401
    return respond(workflow.consult(db, cfg, user, req)) # 业务层返回


@app.get("/api/overview")                                # 总览数据
def overview(request: Request):                          # 总览处理
    """草稿/告警/交接/咨询列表。入参：request。出参：统一响应。失败时：401。"""
    _, failure = guard(request)                          # 守卫
    if failure:                                          # 未登录
        return failure                                   # 401
    return workflow.lists_overview(db)                   # 业务层返回


@app.get("/api/users")                                   # 用户列表（管理员）
def users(request: Request):                             # 用户列表处理
    """查看账号列表。入参：request。出参：统一响应。失败时：401/权限。"""
    user, failure = guard(request)                       # 守卫
    if failure:                                          # 未登录
        return failure                                   # 401
    allowed, _ = check_permission(cfg, user, "user_list")  # 权限卡点
    if not allowed:                                      # 非管理员
        return err("PERMISSION_DENIED", "当前角色无权查看账号列表")  # 拒绝
    rows = db.query("SELECT username,role,display_name,active FROM users ORDER BY username")  # 只读查询
    roles = cfg.get("roles") or {}                       # 角色配置
    for row in rows:                                     # 遍历
        row["role_label"] = (roles.get(row["role"]) or {}).get("label", row["role"])  # 中文角色名
    return ok(rows)                                      # 返回


@app.get("/api/staff")                                   # 可安排医护列表
def staff_list(request: Request):                        # 医护列表处理
    """获取可安排医护列表。入参：request。出参：统一响应。失败时：401。"""
    _, failure = guard(request)                          # 守卫
    if failure:                                          # 未登录
        return failure                                   # 401
    return workflow.staff_list(db)                       # 业务层返回


@app.get("/api/staff/assignments")                       # 人手安排列表
def staff_assignments(request: Request):                 # 安排列表处理
    """查看人手安排列表（负责人权限）。入参：request。出参：统一响应。失败时：401/权限。"""
    user, failure = guard(request)                       # 守卫
    if failure:                                          # 未登录
        return failure                                   # 401
    return workflow.staff_assignments(db, cfg, user)     # 业务层返回


@app.post("/api/staff/schedule")                         # 负责人安排人手
def staff_schedule(req: StaffScheduleRequest, request: Request):  # 安排处理
    """负责人安排随访人手。入参：req，request。出参：统一响应。失败时：401/权限/对象不存在。"""
    user, failure = guard(request)                       # 守卫
    if failure:                                          # 未登录
        return failure                                   # 401
    return workflow.staff_schedule(db, cfg, user, req)   # 业务层返回
