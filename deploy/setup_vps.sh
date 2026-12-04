#!/usr/bin/env bash
# ==============================================================================
# TerraPulse — One-Command Ubuntu VPS Production Installer
# Tuned for Ubuntu 22.04 / 24.04 LTS (4 vCPU / 12 GB RAM / 100+ GB SSD)
# ==============================================================================
set -euo pipefail

REPO_URL="${TERRAPULSE_REPO_URL:-https://github.com/nitdahiya/terrapulse.git}"
INSTALL_DIR="${TERRAPULSE_DIR:-/opt/terrapulse}"

echo "==> [1/4] Checking system packages & Docker..."
if ! command -v docker >/dev/null 2>&1; then
  sudo apt-get update
  sudo apt-get install -y ca-certificates curl gnupg git
  sudo apt-get install -y docker.io docker-compose-v2 || sudo apt-get install -y docker.io docker-compose-plugin
  sudo systemctl enable --now docker
else
  sudo apt-get update
  sudo apt-get install -y git curl
fi

echo "==> [2/4] Cloning / updating TerraPulse in ${INSTALL_DIR}..."
if [ -d "${INSTALL_DIR}/.git" ]; then
  sudo git -C "${INSTALL_DIR}" pull --ff-only
else
  sudo rm -rf "${INSTALL_DIR}"
  sudo git clone "${REPO_URL}" "${INSTALL_DIR}"
fi

echo "==> [3/4] Building & starting TerraPulse + Nginx containers..."
cd "${INSTALL_DIR}/deploy"
if sudo docker compose version >/dev/null 2>&1; then
  sudo docker compose up -d --build
else
  sudo docker-compose up -d --build
fi

# Open HTTP/HTTPS in UFW if UFW is active (always keep SSH allowed!)
if command -v ufw >/dev/null 2>&1 && sudo ufw status | grep -q "Status: active"; then
  echo "==> Allowing HTTP (80) & HTTPS (443) in UFW..."
  sudo ufw allow OpenSSH >/dev/null 2>&1 || sudo ufw allow 22/tcp >/dev/null 2>&1 || true
  sudo ufw allow 80/tcp >/dev/null 2>&1 || true
  sudo ufw allow 443/tcp >/dev/null 2>&1 || true
fi

echo "==> [4/4] Waiting for TerraPulse API health check..."
for i in $(seq 1 25); do
  if curl -fsS http://127.0.0.1/api/health >/dev/null 2>&1; then
    PUBLIC_IP="$(curl -4 -fsS --max-time 4 https://ifconfig.me || hostname -I | awk '{print $1}')"
    echo ""
    echo "=================================================================="
    echo " TerraPulse is LIVE!"
    echo " Dashboard URL : http://${PUBLIC_IP}"
    echo " Health Check  : http://${PUBLIC_IP}/api/health"
    echo "=================================================================="
    exit 0
  fi
  sleep 2
done

echo "ERROR: TerraPulse container did not become healthy in time. Logs:"
sudo docker logs terrapulse-api --tail 50 || true
exit 1
