#!/usr/bin/env bash
# ==============================================================================
# TerraPulse — One-Command Ubuntu VPS Production Installer (Conflict-Safe)
# Tuned for Ubuntu 22.04 / 24.04 LTS (4 vCPU / 12 GB RAM / 100+ GB SSD)
# ==============================================================================
set -euo pipefail

REPO_URL="${TERRAPULSE_REPO_URL:-https://github.com/nitdahiya/terrapulse.git}"
INSTALL_DIR="${TERRAPULSE_DIR:-/opt/terrapulse}"

echo "==> [1/5] Checking system packages & Docker..."
if ! command -v docker >/dev/null 2>&1; then
  sudo apt-get update
  sudo apt-get install -y ca-certificates curl gnupg git iproute2
  sudo apt-get install -y docker.io docker-compose-v2 || sudo apt-get install -y docker.io docker-compose-plugin
  sudo systemctl enable --now docker
else
  sudo apt-get update
  sudo apt-get install -y git curl iproute2
fi

echo "==> [2/5] Updating TerraPulse repository in ${INSTALL_DIR}..."
if [ -d "${INSTALL_DIR}/.git" ]; then
  # Stop any legacy containers (including old terrapulse-nginx) before freeing ports
  if [ -f "${INSTALL_DIR}/deploy/docker-compose.yml" ]; then
    (cd "${INSTALL_DIR}/deploy" && (sudo docker compose down --remove-orphans 2>/dev/null || sudo docker-compose down --remove-orphans 2>/dev/null || true))
  fi
  sudo docker rm -f terrapulse-nginx terrapulse-api >/dev/null 2>&1 || true
  sudo git -C "${INSTALL_DIR}" fetch origin main
  sudo git -C "${INSTALL_DIR}" reset --hard origin/main
else
  sudo docker rm -f terrapulse-nginx terrapulse-api >/dev/null 2>&1 || true
  sudo rm -rf "${INSTALL_DIR}"
  sudo git clone "${REPO_URL}" "${INSTALL_DIR}"
fi

port_is_in_use() {
  local p="$1"
  sudo ss -H -tln "sport = :${p}" 2>/dev/null | grep -q .
}

echo "==> [3/5] Detecting free host port & checking existing VPS gateway..."
CHOSEN_PORT="${TERRAPULSE_PORT:-}"
PORT_80_BUSY=0

if [ -z "${CHOSEN_PORT}" ]; then
  if ! port_is_in_use 80; then
    CHOSEN_PORT=80
    echo "    Port 80 is free -> binding TerraPulse directly to port 80."
  else
    PORT_80_BUSY=1
    echo "    [Notice] Port 80 is already occupied by another service/gateway on this VPS:"
    sudo ss -tlnp 'sport = :80' || true
    for candidate in 8080 8085 8086 8087 8088 8090; do
      if ! port_is_in_use "${candidate}"; then
        CHOSEN_PORT="${candidate}"
        break
      fi
    done
    if [ -z "${CHOSEN_PORT}" ]; then
      echo "ERROR: Could not find a free port in 8080..8090. Set TERRAPULSE_PORT=<port> and re-run."
      exit 1
    fi
    echo "    Selected conflict-free host port: ${CHOSEN_PORT}"
  fi
fi

sudo tee "${INSTALL_DIR}/deploy/.env" >/dev/null <<EOF
TERRAPULSE_BIND=0.0.0.0
TERRAPULSE_PORT=${CHOSEN_PORT}
EOF

echo "==> [4/5] Building & starting TerraPulse container on port ${CHOSEN_PORT}..."
cd "${INSTALL_DIR}/deploy"
if sudo docker compose version >/dev/null 2>&1; then
  sudo docker compose up -d --build --force-recreate
else
  sudo docker-compose up -d --build --force-recreate
fi

# Open selected port in UFW if active (always keep SSH allowed!)
if command -v ufw >/dev/null 2>&1 && sudo ufw status | grep -q "Status: active"; then
  echo "==> Allowing port ${CHOSEN_PORT}/tcp in UFW..."
  sudo ufw allow OpenSSH >/dev/null 2>&1 || sudo ufw allow 22/tcp >/dev/null 2>&1 || true
  sudo ufw allow "${CHOSEN_PORT}/tcp" >/dev/null 2>&1 || true
fi

echo "==> [5/5] Waiting for container health & HTTP 200 verification..."
for i in $(seq 1 30); do
  STATUS="$(sudo docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' terrapulse-api 2>/dev/null || echo 'starting')"
  if curl -fsS "http://127.0.0.1:${CHOSEN_PORT}/api/health" >/dev/null 2>&1; then
    if [ "${STATUS}" = "healthy" ] || [ "${i}" -ge 8 ]; then
      PUBLIC_IP="$(curl -4 -fsS --max-time 4 https://ifconfig.me || hostname -I | awk '{print $1}')"
      DOCKER_GW="$(ip -4 addr show docker0 2>/dev/null | awk '/inet / {split($2,a,"/"); print a[1]; exit}' || echo '172.17.0.1')"
      if [ "${CHOSEN_PORT}" = "80" ]; then
        LIVE_URL="http://${PUBLIC_IP}"
      else
        LIVE_URL="http://${PUBLIC_IP}:${CHOSEN_PORT}"
      fi
      echo ""
      echo "========================================================================"
      echo " TerraPulse is HEALTHY and LIVE!"
      echo " Direct Dashboard URL : ${LIVE_URL}"
      echo " Health Check URL     : ${LIVE_URL}/api/health"
      echo "------------------------------------------------------------------------"
      if [ "${PORT_80_BUSY}" = "1" ]; then
        echo " NOTE: Port 80 on your VPS belongs to another web server / gateway."
        echo "  - To open TerraPulse directly, use: ${LIVE_URL}"
        echo "    (Ensure TCP port ${CHOSEN_PORT} is allowed in your VPS provider firewall)"
        echo "  - Or to route a domain via your existing gateway on port 80/443:"
        echo "      * Host Nginx / Caddy / Apache upstream : http://127.0.0.1:${CHOSEN_PORT}"
        echo "      * Dockerized Gateway (NPM/Coolify/Traefik) upstream : http://${DOCKER_GW}:${CHOSEN_PORT}"
      fi
      echo "========================================================================"
      exit 0
    fi
  fi
  sleep 2
done

echo "ERROR: TerraPulse container did not become healthy in time. Container status & logs:"
sudo docker ps -a --filter "name=terrapulse" || true
sudo docker logs terrapulse-api --tail 80 || true
exit 1
