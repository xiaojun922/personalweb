#!/bin/bash
# deploy-vps.sh：在 Ubuntu 云服务器上一键部署 FastAPI 系统（适合 Oracle Cloud 免费 ARM 实例）
# 用法：bash deploy-vps.sh
set -e

echo "=== 1. 安装依赖 ==="
sudo apt update
sudo apt install -y python3-pip python3-venv git

echo "=== 2. 克隆项目 ==="
cd ~
if [ ! -d personalweb ]; then
  git clone https://github.com/xiaojun922/personalweb.git
fi
cd ~/personalweb/docs/patient-monitoring-system

echo "=== 3. 创建 Python 虚拟环境 ==="
python3 -m venv venv
source venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt

echo "=== 4. 配置密钥 ==="
if [ ! -f .env ]; then
  cp .env.example .env
  echo "请执行：nano ~/personalweb/docs/patient-monitoring-system/.env"
  echo "把 HARNESS_API_KEY 改成你的模型密钥，保存后再继续。"
  exit 0
fi

echo "=== 5. 创建 systemd 服务（开机自启、崩溃自动重启） ==="
sudo tee /etc/systemd/system/patient-monitor.service > /dev/null <<EOF
[Unit]
Description=Patient Monitoring FastAPI
After=network.target

[Service]
Type=simple
User=$USER
WorkingDirectory=$HOME/personalweb/docs/patient-monitoring-system
ExecStart=$HOME/personalweb/docs/patient-monitoring-system/venv/bin/uvicorn app.api:app --host 0.0.0.0 --port 8765
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable patient-monitor
sudo systemctl restart patient-monitor

echo "=== 6. 部署完成 ==="
echo "请在云平台安全组/防火墙开放 TCP 8765 端口。"
echo "访问地址：http://服务器公网IP:8765"
echo "查看状态：sudo systemctl status patient-monitor"
echo "查看日志：sudo journalctl -u patient-monitor -f"
