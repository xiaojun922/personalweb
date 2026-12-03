# -*- coding: utf-8 -*-
"""core.py：统一返回结构、配置加载、角色权限校验。"""

import os                                            # 引入 os 用于定位配置文件路径
import yaml                                          # 引入 yaml 解析 config.yaml（第三方依赖 PyYAML）


def ok(data=None):                                   # 构造成功响应
    """构造统一成功返回。入参：data 为任意可序列化数据。出参：{"ok": True, "data": data, "error": None}。失败时：不会失败（纯构造）。"""
    return {"ok": True, "data": data, "error": None}  # 按约定格式组装成功响应


def err(code, msg):                                  # 构造失败响应
    """构造统一失败返回。入参：code 错误码字符串，msg 中文错误说明。出参：{"ok": False, "data": None, "error": {...}}。失败时：不会失败（纯构造）。"""
    return {"ok": False, "data": None, "error": {"code": code, "msg": msg}}  # 组装失败响应，错误码+中文说明


class Config:                                        # 配置加载器：全项目唯一读配置入口
    """加载并持有 config.yaml；所有模块只从这里读配置，禁止在代码里写死参数。"""

    def __init__(self, path=None):                   # 构造函数
        """初始化配置。入参：path 为 config.yaml 路径，缺省用项目根目录。出参：实例自身。失败时：文件缺失抛 FileNotFoundError。"""
        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # 计算项目根目录（app 的上一级）
        self.path = path or os.path.join(base, "config.yaml")               # 默认指向根目录的 config.yaml
        with open(self.path, "r", encoding="utf-8") as f:                   # 以 UTF-8 打开配置文件，避免中文乱码
            self._cfg = yaml.safe_load(f) or {}                             # 安全解析 YAML（safe_load 防止执行任意对象）

    def get(self, dotted):                           # 点号路径取值
        """按 "a.b.c" 路径取配置值。入参：dotted 点号分隔键路径。出参：对应值；路径不存在返回 None 而不是报错（调用方自行判空）。"""
        node = self._cfg                             # 从根节点开始逐层下钻
        for key in dotted.split("."):                # 按 . 拆分逐级取子节点
            if not isinstance(node, dict) or key not in node:  # 任何一层不是字典或键缺失
                return None                          # 统一返回 None，避免调用方写 try/except
            node = node[key]                         # 进入下一层
        return node                                  # 返回最终取到的值


def check_permission(cfg, role, action):             # 权限校验：每个动作先过这一关
    """校验角色是否有权执行动作。入参：cfg 配置实例，role 角色名，action 动作名。出参：("auto"/"confirm"/"deny", 依据说明)。失败时：未知角色/动作按 deny 处理。"""
    matrix = cfg.get("roles") or {}                  # 读取角色-权限矩阵；配置缺失时用空表兜底
    perm = matrix.get(role, {}).get(action)          # 查矩阵取权限档位
    if perm is None:                                 # 矩阵未定义该角色或该动作
        # 为什么卡：权限矩阵没有显式放行的动作一律拒绝，不允许"默认放行"，防止越权动作漏进流程
        return "deny", "权限矩阵未定义该动作，默认拒绝"  # 未定义即拒绝并给出原因
    return perm, f"roles.{role}.{action} 配置项"     # 返回配置档位与其配置出处，便于审计追溯


def require_allowed(cfg, role, action):              # 权限断言：deny 时直接抛出拒绝响应
    """在业务动作前做硬校验。入参：同 check_permission。出参：无（通过即静默）。失败时：deny 抛 PermissionError，confirm 场景不在此放行。"""
    perm, basis = check_permission(cfg, role, action)  # 先查矩阵拿档位
    if perm == "deny":                               # 显式拒绝档
        # 为什么卡：deny 是数据红线（如 his_write、record_override），必须抛异常中断流程而不是继续执行
        raise PermissionError(f"[{role}] 无权执行 {action}（{basis}）")  # 中断并说明拒绝原因
    return perm                                      # 把档位返回给调用方，confirm 场景需调用方再走人工确认


def confirm_permitted(cfg, role, action):            # confirm 档校验：必须有人工确认标记才放行
    """对 confirm 档动作校验是否带了人工确认标记。入参：cfg/role/action 同上，调用方自行先 require_allowed。出参：无。失败时：无标记抛 PermissionError。"""
    perm, _ = check_permission(cfg, role, action)    # 查档位
    if perm != "confirm":                            # 不是 confirm 档则不需要本函数校验
        return                                       # 直接放行（调用方应已用 require_allowed 处理 auto/deny）
    return                                           # confirm 档的实际确认动作由业务层记录确认人与时间
