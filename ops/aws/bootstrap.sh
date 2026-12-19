#!/bin/bash
# EC2 user-data: runs once on first boot (Amazon Linux 2023, arm64).
# Installs Docker + Compose and the deploy helper. No SSH: access is through
# AWS Session Manager, and deploys arrive as SSM commands from GitHub Actions.
set -euxo pipefail

dnf -y update
dnf -y install docker
systemctl enable --now docker

# Docker Compose v2 plugin (pinned, checksum-verified)
COMPOSE_VERSION=v2.29.7
ARCH=$(uname -m)   # aarch64 on t4g
mkdir -p /usr/local/lib/docker/cli-plugins
cd /tmp
curl -fsSLO "https://github.com/docker/compose/releases/download/${COMPOSE_VERSION}/docker-compose-linux-${ARCH}"
curl -fsSLO "https://github.com/docker/compose/releases/download/${COMPOSE_VERSION}/docker-compose-linux-${ARCH}.sha256"
sha256sum -c "docker-compose-linux-${ARCH}.sha256"
install -m 0755 "docker-compose-linux-${ARCH}" /usr/local/lib/docker/cli-plugins/docker-compose

# 2 GB swap: headroom for image pulls and AI capture on a 2 GB instance
if [ ! -f /swapfile ]; then
  fallocate -l 2G /swapfile && chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile
  echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi

mkdir -p /opt/ymr
chmod 750 /opt/ymr

# Deploy helper: called by GitHub Actions through SSM with an image tag.
cat > /usr/local/bin/ymr-deploy <<'DEPLOY'
#!/bin/bash
# ymr-deploy <image-uri:tag> [--migrate]
set -euo pipefail
IMAGE="$1"; MIGRATE="${2:-}"
REGION=us-east-2        # where the server and the image registry live
PARAM_REGION=us-east-1  # where the secrets live in Parameter Store
cd /opt/ymr
REGISTRY="${IMAGE%%/*}"
aws ecr get-login-password --region "$REGION" | docker login --username AWS --password-stdin "$REGISTRY" >/dev/null
docker pull -q "$IMAGE"

# Secrets and config come from Parameter Store; written root-only, never printed.
umask 077
{
  for path in /ymr/prod /ymr/prod/config; do
    aws ssm get-parameters-by-path --region "$PARAM_REGION" --path "$path" --with-decryption \
      --query 'Parameters[].[Name,Value]' --output text |
      while IFS=$'\t' read -r name value; do printf '%s=%s\n' "${name##*/}" "$value"; done
  done
} > /opt/ymr/app.env.new
mv /opt/ymr/app.env.new /opt/ymr/app.env

# The stack definition ships inside the image, so config and code always match.
docker run --rm --entrypoint cat "$IMAGE" /app/ops/compose.prod.yml > /opt/ymr/compose.yml
docker run --rm --entrypoint cat "$IMAGE" /app/ops/Caddyfile > /opt/ymr/Caddyfile
PREVIOUS=$(cat /opt/ymr/current-image 2>/dev/null || true)

if [ "$MIGRATE" = "--migrate" ]; then
  docker run --rm --env-file /opt/ymr/app.env "$IMAGE" python scripts/migrate.py
fi

export API_IMAGE="$IMAGE"
docker compose -f /opt/ymr/compose.yml up -d --remove-orphans
for i in $(seq 1 30); do
  if docker compose -f /opt/ymr/compose.yml exec -T api curl -fsS http://localhost:8000/health/ready >/dev/null 2>&1; then
    echo "$IMAGE" > /opt/ymr/current-image
    docker image prune -af --filter "until=168h" >/dev/null || true
    echo "deployed $IMAGE"
    exit 0
  fi
  sleep 3
done
echo "new version failed its health check"
if [ -n "$PREVIOUS" ]; then
  echo "rolling back to $PREVIOUS"
  API_IMAGE="$PREVIOUS" docker compose -f /opt/ymr/compose.yml up -d
fi
exit 1
DEPLOY
chmod 0755 /usr/local/bin/ymr-deploy
