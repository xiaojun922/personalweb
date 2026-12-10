# 部署为长期固定网址

本系统是 FastAPI 后端 + 静态前端，不能只部署纯静态页面。要获得**固定不变、任何电脑都能访问**的网址，需要部署到云平台。仓库已准备好一键部署配置。

## 方案 A：Render（推荐，免费层即有固定地址）

1. 打开 <https://render.com>，用 GitHub 账号登录。
2. 点击 **New + → Blueprint**，选择仓库 `xiaojun922/personalweb`，分支 `main`。
3. 在 **Blueprint 文件路径**处手动填写：`docs/patient-monitoring-system/render.yaml`（文件在子目录，需手动指定；配置里已设置 `rootDir: docs/patient-monitoring-system`）。
4. 在环境变量中填写 `HARNESS_API_KEY`（你之前提供的 `sk-e01ed42ee12e4bbd90099f49dc2c575b`），**不要**把密钥写进仓库。
5. 部署完成后得到固定地址：`https://patient-monitoring-system.onrender.com`（或 Render 分配的子域名）。
6. 首次访问会触发冷启动，等待几十秒属正常现象。

## 方案 B：Fly.io

```bash
# 安装 flyctl 并登录后
cd docs/patient-monitoring-system
fly launch --no-deploy
fly secrets set HARNESS_API_KEY=你的密钥
fly deploy
```

固定地址：`https://patient-monitoring-system.fly.dev`

## 方案 C：自有云服务器

```bash
git clone https://github.com/xiaojun922/personalweb.git
cd personalweb/docs/patient-monitoring-system
cp .env.example .env          # 填入 HARNESS_API_KEY
docker build -t patient-monitor .
docker run -d -p 8765:8765 --env-file .env patient-monitor
```

前面加 Nginx 反向代理并绑定自己的域名，即可得到完全自主的固定网址。

## 安全提醒

- 仓库中只有 `.env.example`，**真实密钥必须在云平台环境变量中配置**。
- 不要把 `.env` 提交到 GitHub；公开仓库中的密钥会被立即盗用。
- 患者数据目前是合成演示数据，正式使用前需替换为受控数据源并补全权限与审计。
