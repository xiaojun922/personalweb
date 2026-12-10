# -*- coding: utf-8 -*-
"""models.py：FastAPI 请求体 Pydantic 模型——所有入参先校验再进业务层。

字段口径来自服务端严格约束：确认人/接手人必须具名（f12/f23），交接六要素缺一不可（f23）。
"""

from typing import Any, Dict, Optional                   # typing：类型标注

from pydantic import BaseModel, Field                    # pydantic：请求体校验


class LoginRequest(BaseModel):                           # 登录请求
    """登录请求。入参：username 用户名，password 口令。出参：校验后的模型。失败时：缺字段自动 422。"""
    username: str = Field(..., min_length=1, max_length=64)  # 用户名非空
    password: str = Field(..., min_length=1, max_length=128)  # 口令非空


class MonitorSubmitRequest(BaseModel):                   # 监测上报请求
    """患者情况上报。入参：patient_id 患者编号，statement 陈述原文，体征字段可选。出参：校验后的模型。失败时：缺字段 422。"""
    patient_id: str = Field(..., min_length=1, max_length=32)  # 患者编号
    statement: str = Field(..., min_length=1, max_length=2000)  # 患者/家属陈述原文
    pain_score: Optional[str] = Field(default="", max_length=16)  # 疼痛评分（自述）
    temperature: Optional[str] = Field(default="", max_length=16)  # 体温（自述）
    heart_rate: Optional[str] = Field(default="", max_length=16)  # 心率（自述）


class ConfirmRequest(BaseModel):                         # 草稿确认请求
    """护士具名确认草稿。入参：draft_id 草稿号，confirmer 确认人姓名。出参：校验后的模型。失败时：空确认人 422。"""
    draft_id: str = Field(..., min_length=1, max_length=64)  # 草稿编号
    confirmer: str = Field(..., min_length=1, max_length=64)  # 具名确认人，禁止空串


class OverrideRequest(BaseModel):                        # 专科覆盖请求
    """专科医生覆盖记录（只追加新版本）。入参：record_id 原记录号，confirmer 医生姓名，fields 修订字段。出参：模型。失败时：422。"""
    record_id: str = Field(..., min_length=1, max_length=64)  # 被覆盖的记录编号
    confirmer: str = Field(..., min_length=1, max_length=64)  # 具名确认人
    fields: Dict[str, Any] = Field(..., min_length=1)    # 修订字段，至少一项


class HandoffRequest(BaseModel):                         # 交接发起请求
    """发起交接（六要素齐全才受理）。入参：task_id 与六要素字段。出参：模型。失败时：缺字段 422。"""
    task_id: str = Field(..., min_length=1, max_length=64)  # 任务编号
    batch: str = Field(..., min_length=1, max_length=64)  # 出院批次
    authorization: str = Field(..., min_length=1, max_length=64)  # 授权状态
    questionnaire: str = Field(..., min_length=1, max_length=128)  # 专科问卷
    nurse_record: str = Field(..., min_length=1, max_length=128)  # 护士确认记录
    current_version: str = Field(..., min_length=1, max_length=64)  # 当前版本
    unresolved: str = Field(..., min_length=1, max_length=512)  # 未解决事项
    submitter: str = Field(..., min_length=1, max_length=64)  # 发起人（具名）


class HandoffAcceptRequest(BaseModel):                   # 交接确认请求
    """接手人具名确认。入参：handoff_id 交接号，receiver 接手人。出参：模型。失败时：空接手人 422。"""
    handoff_id: str = Field(..., min_length=1, max_length=64)  # 交接编号
    receiver: str = Field(..., min_length=1, max_length=64)  # 具名接手人


class ConsultRequest(BaseModel):                         # 咨询请求
    """智能咨询。入参：patient_id 患者编号，question 咨询问题。出参：模型。失败时：422。"""
    patient_id: str = Field(..., min_length=1, max_length=32)  # 患者编号
    question: str = Field(..., min_length=1, max_length=1500)  # 问题文本


class AlertHandleRequest(BaseModel):                     # 红旗处置请求
    """红旗人工处置。入参：alert_id 告警号，reviewer 复核人，note 处置说明。出参：模型。失败时：422。"""
    alert_id: str = Field(..., min_length=1, max_length=64)  # 告警编号
    reviewer: str = Field(..., min_length=1, max_length=64)  # 具名复核人
    note: str = Field(default="", max_length=1000)         # 处置说明


class StaffScheduleRequest(BaseModel):                   # 人手安排请求
    """负责人安排随访人手。入参：patient_id 患者，staff_username 医护账号，shift 班次，note 备注。出参：模型。失败时：422。"""
    patient_id: str = Field(..., min_length=1, max_length=32)  # 患者编号
    staff_username: str = Field(..., min_length=1, max_length=64)  # 被安排医护账号
    shift: str = Field(..., min_length=1, max_length=64)  # 班次/日期
    note: str = Field(default="", max_length=500)         # 安排说明
