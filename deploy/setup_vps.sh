#!/usr/bin/env bash
# ==============================================================================
# TerraPulse — One-Command Ubuntu VPS Production Installer (Conflict & SSL Safe)
# Tuned for Ubuntu 22.04 / 24.04 LTS (4 vCPU / 12 GB RAM / 100+ GB SSD)
# ==============================================================================
set -euo pipefail

REPO_URL="${TERRAPULSE_REPO_URL:-https://github.com/nitdahiya/terrapulse.git}"
INSTALL_DIR="${TERRAPULSE_DIR:-/opt/terrapulse}"

if [ "$(id -u)" -eq 0 ]; then
  SUDO=""
else
  SUDO="sudo"
fi

echo "==> [1/5] Checking system packages & Docker..."
if ! command -v docker >/dev/null 2>&1; then
  ${SUDO} apt-get update
  ${SUDO} env DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=a apt-get install -y ca-certificates curl gnupg git iproute2
  ${SUDO} env DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=a apt-get install -y docker.io docker-compose-v2 || \
    ${SUDO} env DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=a apt-get install -y docker.io docker-compose-plugin
  ${SUDO} systemctl enable --now docker
else
  ${SUDO} apt-get update
  ${SUDO} env DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=a apt-get install -y git curl iproute2 ca-certificates
fi

echo "==> [2/5] Cleaning legacy containers & updating TerraPulse in ${INSTALL_DIR}..."
if [ -f "${INSTALL_DIR}/deploy/docker-compose.yml" ]; then
  (cd "${INSTALL_DIR}/deploy" && (${SUDO} docker compose down --remove-orphans >/dev/null 2>&1 || ${SUDO} docker-compose down --remove-orphans >/dev/null 2>&1 || true))
fi
# Stop/remove any terrapulse* containers started from any directory (e.g. ~/terrapulse or /opt/terrapulse)
EXISTING_CONTAINERS="$(${SUDO} docker ps -aq --filter "name=terrapulse" 2>/dev/null || true)"
if [ -n "${EXISTING_CONTAINERS}" ]; then
  # shellcheck disable=SC2086
  ${SUDO} docker rm -f ${EXISTING_CONTAINERS} >/dev/null 2>&1 || true
fi

if [ -d "${INSTALL_DIR}/.git" ]; then
  ${SUDO} git -C "${INSTALL_DIR}" fetch origin main
  ${SUDO} git -C "${INSTALL_DIR}" reset --hard origin/main
else
  ${SUDO} rm -rf "${INSTALL_DIR}"
  ${SUDO} git clone "${REPO_URL}" "${INSTALL_DIR}"
fi

# SIGPIPE-safe port check (avoids grep -q exit 141 under set -o pipefail)
port_is_in_use() {
  local p="$1"
  local out
  out="$(${SUDO} ss -H -tln "sport = :${p}" 2>/dev/null || true)"
  [ -n "${out}" ]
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
    ${SUDO} ss -tlnp 'sport = :80' || true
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

${SUDO} tee "${INSTALL_DIR}/deploy/.env" >/dev/null <<EOF
TERRAPULSE_BIND=0.0.0.0
TERRAPULSE_PORT=${CHOSEN_PORT}
EOF

echo "==> [4/5] Building & starting TerraPulse container on port ${CHOSEN_PORT}..."
cd "${INSTALL_DIR}/deploy"
if ${SUDO} docker compose version >/dev/null 2>&1; then
  ${SUDO} docker compose up -d --build --force-recreate --remove-orphans
else
  ${SUDO} docker-compose up -d --build --force-recreate --remove-orphans
fi

# Open selected port in UFW if active (SIGPIPE-safe check; always keep SSH allowed!)
if command -v ufw >/dev/null 2>&1; then
  UFW_STATE="$(${SUDO} ufw status 2>/dev/null || true)"
  if [[ "${UFW_STATE}" == *"Status: active"* ]]; then
    echo "==> Allowing port ${CHOSEN_PORT}/tcp in UFW..."
    ${SUDO} ufw allow OpenSSH >/dev/null 2>&1 || ${SUDO} ufw allow 22/tcp >/dev/null 2>&1 || true
    ${SUDO} ufw allow "${CHOSEN_PORT}/tcp" >/dev/null 2>&1 || true
  fi
fi

echo "==> [5/5] Verifying container health & GDAL HTTPS satellite COG access..."
for i in $(seq 1 35); do
  if curl -fsS "http://127.0.0.1:${CHOSEN_PORT}/health" >/dev/null 2>&1 && \
     curl -fsS "http://127.0.0.1:${CHOSEN_PORT}/api/health" >/dev/null 2>&1; then
    SELFCHK="$(curl -fsS --max-time 20 "http://127.0.0.1:${CHOSEN_PORT}/api/selfcheck" 2>&1 || true)"
    PUBLIC_IP="$(curl -4 -fsS --max-time 4 https://ifconfig.me 2>/dev/null || hostname -I | awk '{print $1}')"
    DOCKER_GW="$(ip -4 addr show docker0 2>/dev/null | awk '/inet / {split($2,a,"/"); print a[1]}' | head -n 1 || true)"
    [ -z "${DOCKER_GW}" ] && DOCKER_GW="172.17.0.1"

    if [ "${CHOSEN_PORT}" = "80" ]; then
      LIVE_URL="http://${PUBLIC_IP}"
    else
      LIVE_URL="http://${PUBLIC_IP}:${CHOSEN_PORT}"
    fi

    echo ""
    echo "========================================================================"
    echo " TerraPulse is HEALTHY and LIVE!"
    echo " Direct Dashboard URL : ${LIVE_URL}"
    echo " Health Check URLs    : ${LIVE_URL}/health  (& /api/health)"
    echo " GDAL/STAC Self-Check : ${SELFCHK}"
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
  sleep 2
done

echo "ERROR: TerraPulse container did not become healthy in time. Container status & logs:"
${SUDO} docker ps -a --filter "name=terrapulse" || true
${SUDO} docker logs terrapulse-api --tail 80 || true
exit 1
