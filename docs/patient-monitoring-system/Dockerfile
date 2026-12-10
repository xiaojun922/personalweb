# Dockerfile：把 FastAPI 系统打包为容器，便于部署到 Render / Fly.io / 云服务器
FROM python:3.12-slim

# 设置工作目录
WORKDIR /app

# 只复制依赖清单，利用 Docker 层缓存
COPY requirements.txt .

# 安装依赖（隔离在容器系统内，不污染宿主机）
RUN pip install --no-cache-dir -r requirements.txt

# 复制全部项目文件
COPY . .

# 创建 SQLite 数据目录
RUN mkdir -p data

# 监听 0.0.0.0:8765，云平台通过端口映射对外暴露
EXPOSE 8765

# 启动命令：覆盖 config.yaml 中的本地回环绑定
CMD ["uvicorn", "app.api:app", "--host", "0.0.0.0", "--port", "8765"]
