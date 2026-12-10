# -*- coding: utf-8 -*-
"""main.py：系统启动入口。

用法：
    python main.py api     启动 FastAPI 服务（默认 127.0.0.1:8765）
    python main.py verify  运行红线验证脚本
    python main.py demo    离线打印系统能力与演示账号
"""

import sys                                               # sys：读取命令行参数

from app.core import Config                              # 配置读取


def main():                                              # 主入口
    """命令行分发。入参：无（读取 sys.argv）。出参：无。失败时：未知命令打印用法并退出 1。"""
    cfg = Config()                                       # 加载配置（含 .env 密钥）
    command = sys.argv[1] if len(sys.argv) > 1 else "api"  # 默认启动 API
    if command == "api":                                 # 启动服务
        import uvicorn                                   # 局部导入，避免 verify 命令依赖服务端
        uvicorn.run(                                     # 启动 uvicorn
            "app.api:app",                               # FastAPI 应用路径
            host=str(cfg.get("system.host") or "127.0.0.1"),  # 只绑回环
            port=int(cfg.get("system.port") or 8765),    # 端口来自配置
            reload=False,                                # 生产式启动，不热重载
        )                                                # 启动完毕
        return                                           # 返回
    if command == "verify":                              # 验证脚本
        from tests.verify import main as verify_main     # 局部导入
        sys.exit(verify_main())                          # 以脚本退出码结束
    if command == "demo":                                # 离线演示信息
        print(f"系统：{cfg.get('system.name')}")         # 系统名
        print(f"Harness 模型：{cfg.get('harness_api.model')}（密钥来自 {cfg.get('harness_api.api_key_env')}）")  # 模型
        print("演示账号：head01（负责人，多一项人手安排）/ nurse01 / doctor01 / manager01 / admin01，口令：" + str(cfg.get("auth.demo_password")))  # 账号
        print("启动服务：python main.py api，然后浏览器打开 http://127.0.0.1:" + str(cfg.get("system.port")))  # 地址
        return                                           # 返回
    print("未知命令，可用：api / verify / demo")          # 用法提示
    sys.exit(1)                                          # 非零退出


if __name__ == "__main__":                               # 脚本直跑
    main()                                               # 执行入口
