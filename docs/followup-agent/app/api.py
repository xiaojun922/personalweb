# -*- coding: utf-8 -*-
"""api.py：本地 HTTP API——FastAPI 实现（用户已确认引入）；所有接口返回统一结构 {"ok","data","error"}。"""

from fastapi import FastAPI                          # 引入 FastAPI 框架（用户明确确认，替代原标准库 http.server）
from fastapi.responses import JSONResponse           # 引入 JSONResponse 用于自定义响应体（保持统一结构）
from pydantic import BaseModel                       # 引入 BaseModel 定义请求体模型（FastAPI 的参数校验核心）
from typing import Optional                          # 引入 Optional 声明可空字段
import uvicorn                                       # 引入 uvicorn 作为 ASGI 服务器（FastAPI 的运行载体）

app = FastAPI(                                       # 创建应用实例
    title="出院随访与患者协作智能体",                 # 文档标题（自动展示在 /docs 页面）
    description="阶段0 离线骨架：HIS 只读快照、红旗拦截、预填-确认-交接状态机",  # 文档描述
    version="0.1.0",                                 # 版本号
)

_CFG = None                                          # 配置实例（启动时由 serve() 注入，全局只读）
_ADAPTER = None                                      # HIS 只读适配器（启动时注入）
_TASKS = {}                                          # 任务表：task_id -> FollowupTask（演示用内存存储，重启清空）

# ---------- 请求体模型（Pydantic 会自动校验：字段缺失/类型不对会返回 422 并说明原因） ----------

class FollowupReq(BaseModel):                        # POST /followup 的请求体模型
    """创建随访任务的请求体。入参：patient_id 患者编号、statement 患者陈述原文。失败时：字段缺失由 FastAPI 自动返回 422。"""
    patient_id: str                                  # 患者编号（必填）
    statement: str = ""                              # 患者陈述（可空，空则只建任务不预填）

class ConfirmReq(BaseModel):                         # POST /confirm 的请求体模型
    """护士确认入库的请求体。入参：task_id 任务号、nurse 确认人姓名（必须具名）。失败时：缺失自动 422。"""
    task_id: str                                     # 任务号（必填）
    nurse: str                                       # 确认护士姓名（必填，匿名会被业务层拒绝）

class HandoffSubmitReq(BaseModel):                   # POST /handoff/submit 的请求体模型
    """发起交接的请求体。入参：task_id、role 发起角色（默认 nurse）、package 交接六要素包。失败时：缺 task_id 自动 422。"""
    task_id: str                                     # 任务号（必填）
    role: str = "nurse"                              # 发起角色（默认护士）
    package: Optional[dict] = None                   # 交接六要素（业务层逐项校验）

class HandoffAcceptReq(BaseModel):                   # POST /handoff/accept 的请求体模型
    """接手确认的请求体。入参：task_id、receiver 接手人姓名（必须具名才闭环）。失败时：缺失自动 422。"""
    task_id: str                                     # 任务号（必填）
    receiver: str                                    # 接手人姓名（必填）

class NoAnswerReq(BaseModel):                        # POST /no_answer 的请求体模型
    """记录未接通的请求体。入参：task_id。失败时：缺失自动 422。"""
    task_id: str                                     # 任务号（必填）

class AgentRunReq(BaseModel):                        # POST /agent/run 的请求体模型
    """启动智能体 harness 循环的请求体。入参：instruction 任务指令。失败时：缺失自动 422。"""
    instruction: str                                 # 给智能体的中文任务指令（必填）

# ---------- 业务依赖（取任务 / 取快照），复用原标准库版本的校验逻辑 ----------

def _ok(data) -> dict:                               # 统一成功结构工厂
    """构造统一成功响应。入参：data 业务数据。出参：{"ok": True, "data": ..., "error": None}。失败时：无。"""
    return {"ok": True, "data": data, "error": None}  # 返回统一结构

def _fail(code: str, msg: str, status: int = 200) -> JSONResponse:  # 统一失败结构工厂
    """构造统一失败响应。入参：code 错误码、msg 中文说明、status HTTP 状态码（默认 200，业务失败与 HTTP 成功分离）。出参：JSONResponse。失败时：无。"""
    # 为什么统一 200 + ok=false：让调用方只看统一结构里的 error 字段判断业务成败，HTTP 状态码只表达传输层问题
    return JSONResponse(status_code=status, content={"ok": False, "data": None, "error": {"code": code, "msg": msg}})  # 返回统一失败结构

def _get_task(task_id: str):                         # 按任务号取任务
    """取任务对象。入参：task_id 任务号。出参：FollowupTask 或 None。失败时：不存在返回 None，由调用方返回 404。"""
    return _TASKS.get(task_id)                       # 从内存任务表取（演示口径）

# ---------- 路由：GET ----------

@app.get("/health")                                  # 健康检查路由
def health():
    """健康检查。入参：无。出参：统一结构，含当前运行模式。失败时：无。"""
    mode = "demo" if _CFG.get("system.demo_mode") else "restricted"  # 按配置判断模式
    return _ok({"status": "up", "mode": mode})       # 返回存活状态与模式

@app.get("/patients")                                # 患者快照路由
def patients():
    """获取 HIS 患者快照（只读、带版本与 stale 标记）。入参：无。出参：统一结构。失败时：透传适配器错误。"""
    snap = _ADAPTER.fetch_patients()                 # 拉取快照（适配器内部带版本/过期标记）
    return snap                                      # 原样返回（已是统一结构）

@app.get("/record/{task_id}")                        # 查看任务记录路由（参数直接写在路径里，FastAPI 自动注入）
def record(task_id: str):
    """查看任务的版本化记录（只读视图）。入参：task_id 路径参数。出参：统一结构。失败时：任务不存在返回 404。"""
    task = _get_task(task_id)                        # 取任务
    if task is None:                                 # 任务不存在
        return _fail("TASK_NOT_FOUND", "任务不存在", 404)  # 返回 404 统一结构
    return _ok({"status": task.status, "records": task.records, "handoff": task.handoff, "no_answer_count": task.no_answer_count})  # 返回只读视图

# ---------- 路由：POST ----------

@app.post("/followup")                               # 创建随访并筛查预填
def create_followup(req: FollowupReq):
    """创建随访任务并做红旗筛查+预填。入参：req 请求体（patient_id 必填）。出参：统一结构。失败时：快照过期/患者不存在/红旗命中均返回统一错误。"""
    snap = _ADAPTER.fetch_patients()                 # 拉取患者快照
    if not snap["ok"]:                               # 快照不可用
        return snap                                  # 透传失败结构
    try:                                             # 新鲜度校验可能抛 ValueError
        _ADAPTER.assert_fresh(snap["data"])          # 过期数据拦截（f34：超期快照禁止预填）
    except ValueError as e:                          # 数据确实过期
        return _fail("STALE_SNAPSHOT", str(e))       # 拒绝并给出中文原因
    patient = next((p for p in snap["data"]["patients"] if p["patient_id"] == req.patient_id), None)  # 在名单中找患者
    if patient is None:                              # 患者不在今日名单
        return _fail("PATIENT_NOT_FOUND", f"名单中不存在患者 {req.patient_id}", 404)  # 明确报错
    task_id = f"T-{patient['patient_id']}-{len(_TASKS) + 1:03d}"  # 生成任务号（演示口径）
    from .workflow import FollowupTask               # 局部导入避免循环依赖
    task = FollowupTask(_CFG, patient)               # 创建任务对象
    _TASKS[task_id] = task                           # 入内存任务表
    result = task.screen(req.statement)              # 红旗筛查 + AI/规则预填
    result.setdefault("data", {})                    # 保证 data 字段存在
    result["data"]["task_id"] = task_id              # 附加任务号方便后续调用
    return result                                    # 返回筛查/预填结果

@app.post("/confirm")                                # 护士确认入库
def confirm(req: ConfirmReq):
    """护士具名确认预填结果。入参：req（task_id、nurse 必填）。出参：统一结构。失败时：任务不存在 404；匿名确认由业务层拒绝。"""
    task = _get_task(req.task_id)                    # 取任务
    if task is None:                                 # 任务不存在
        return _fail("TASK_NOT_FOUND", "任务不存在", 404)  # 统一 404
    return task.confirm(req.nurse)                   # 转调业务方法（内部含具名校验）

@app.post("/handoff/submit")                         # 发起交接
def handoff_submit(req: HandoffSubmitReq):
    """发起交接（六要素校验）。入参：req（task_id 必填）。出参：统一结构。失败时：缺要素返回 HANDOFF_INCOMPLETE。"""
    task = _get_task(req.task_id)                    # 取任务
    if task is None:                                 # 任务不存在
        return _fail("TASK_NOT_FOUND", "任务不存在", 404)  # 统一 404
    return task.submit_handoff(req.role, req.package or {})  # 转调业务方法（内部逐项校验六要素）

@app.post("/handoff/accept")                         # 接手人确认
def handoff_accept(req: HandoffAcceptReq):
    """接手人具名确认、交接闭环。入参：req（task_id、receiver 必填）。出参：统一结构。失败时：未登记交接会返回统一错误。"""
    task = _get_task(req.task_id)                    # 取任务
    if task is None:                                 # 任务不存在
        return _fail("TASK_NOT_FOUND", "任务不存在", 404)  # 统一 404
    return task.accept_handoff(req.receiver)         # 转调业务方法（具名才闭环）

@app.post("/no_answer")                              # 记录一次未接通
def no_answer(req: NoAnswerReq):
    """记录一次未接通并返回处置建议。入参：req（task_id 必填）。出参：统一结构。失败时：任务不存在 404。"""
    task = _get_task(req.task_id)                    # 取任务
    if task is None:                                 # 任务不存在
        return _fail("TASK_NOT_FOUND", "任务不存在", 404)  # 统一 404
    return task.mark_no_answer()                     # 转调业务方法（计数+建议）

@app.post("/agent/run")                              # 智能体 harness 循环入口
def agent_run(req: AgentRunReq):
    """启动受限智能体循环（模型提议动作 → 白名单校验 → 执行 → 观察回喂）。入参：req（instruction 必填）。出参：统一结构，data 含 summary/tasks/trace/requires。失败时：模型不可用返回 MODEL_UNAVAILABLE。"""
    from .harness import AgentHarness                # 局部导入 harness（依赖 llm 节的 ollama 配置）
    h = AgentHarness(_CFG, _ADAPTER)                 # 创建 harness 实例（每次运行隔离状态）
    result = h.run(req.instruction)                  # 跑主循环（内部含全部红线卡点与留痕）
    if not result["ok"]:                             # 模型层失败
        return _fail(result["error"]["code"], result["error"]["msg"])  # 统一失败结构
    return _ok(result["data"])                       # 返回循环结果（trace 全程可审计）

def serve(cfg):                                      # 启动服务
    """启动 FastAPI 服务。入参：cfg 配置实例。出参：无（阻塞运行）。失败时：端口占用抛 OSError。"""
    global _CFG, _ADAPTER                            # 声明修改模块级全局变量
    _CFG = cfg                                       # 注入配置
    from .his import HisReadonlyAdapter              # 局部导入只读适配器
    _ADAPTER = HisReadonlyAdapter(cfg)               # 创建并注入适配器
    host = cfg.get("system.api_host") or "127.0.0.1"  # 监听地址（默认只绑回环）
    port = int(cfg.get("system.api_port") or 8710)   # 监听端口
    # 为什么卡：只绑 127.0.0.1，患者演示数据不暴露给局域网；真实部署的网络边界必须等合规确认后再放开
    print(f"[api] FastAPI 已启动：http://{host}:{port}（交互文档 http://{host}:{port}/docs，Ctrl+C 退出）")  # 打印启动信息
    uvicorn.run(app, host=host, port=port, log_level="warning")  # 用 uvicorn 阻塞运行（log_level 收敛访问日志）
