#!/usr/bin/env bash
# ModelMeter VPS setup — Ubuntu 24.04, Option A (no Docker). Idempotent.
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive

echo "== packages =="
apt-get update -qq
apt-get install -y -qq postgresql python3-venv python3-pip git curl >/dev/null
systemctl enable --now postgresql

echo "== secrets (generated once) =="
mkdir -p /etc/modelmeter
SECRETS=/etc/modelmeter/secrets
NEW_SECRETS=0
if [ ! -f "$SECRETS" ]; then
  umask 077
  cat > "$SECRETS" <<EOF
db_pass=$(openssl rand -hex 16)
ingest_key=$(openssl rand -hex 24)
site_user=sviktor75
site_pass=$(openssl rand -hex 10)
auth_secret=$(openssl rand -hex 32)
EOF
  NEW_SECRETS=1
fi
grep -q '^site_user=' "$SECRETS" || { umask 077; echo "site_user=sviktor75" >> "$SECRETS"; }
for k in site_pass auth_secret; do
  grep -q "^$k=" "$SECRETS" || { umask 077; echo "$k=$(openssl rand -hex 16)" >> "$SECRETS"; }
done
DB_PASS=$(grep -oP '(?<=^db_pass=).*' "$SECRETS")
INGEST_KEY=$(grep -oP '(?<=^ingest_key=).*' "$SECRETS")
SITE_USER=$(grep -oP '(?<=^site_user=).*' "$SECRETS")
SITE_PASS=$(grep -oP '(?<=^site_pass=).*' "$SECRETS")
AUTH_SECRET=$(grep -oP '(?<=^auth_secret=).*' "$SECRETS")

echo "== database =="
sudo -u postgres psql -tAc "SELECT 1 FROM pg_roles WHERE rolname='modelmeter'" \
  | grep -q 1 || sudo -u postgres psql -c "CREATE USER modelmeter WITH PASSWORD '$DB_PASS'"
sudo -u postgres psql -tAc "SELECT 1 FROM pg_database WHERE datname='modelmeter'" \
  | grep -q 1 || sudo -u postgres psql -c "CREATE DATABASE modelmeter OWNER modelmeter"

# providers sometimes set umask 077 — app tree must be readable by service user
umask 022

echo "== service user + repo =="
id -u modelmeter >/dev/null 2>&1 || useradd -r -s /usr/sbin/nologin modelmeter
if [ -d /opt/modelmeter/.git ]; then
  git -C /opt/modelmeter pull --ff-only
else
  git clone https://github.com/sviktor75/modelmeter /opt/modelmeter
fi

echo "== python env =="
python3 -m venv /opt/modelmeter/.venv
/opt/modelmeter/.venv/bin/pip install -q -U pip
/opt/modelmeter/.venv/bin/pip install -q -e /opt/modelmeter/api

echo "== env file =="
cat > /etc/modelmeter-api.env <<EOF
DATABASE_URL=postgresql+psycopg://modelmeter:$DB_PASS@127.0.0.1:5432/modelmeter
MM_KEYS=sviktor75:$INGEST_KEY
MM_USERS=$SITE_USER:$SITE_PASS
MM_AUTH_SECRET=$AUTH_SECRET
MM_STATIC_DIR=/opt/modelmeter/api/static
EOF
chmod 640 /etc/modelmeter-api.env
chown root:modelmeter /etc/modelmeter-api.env

echo "== systemd =="
cat > /etc/systemd/system/modelmeter-api.service <<'EOF'
[Unit]
Description=ModelMeter API
After=network.target postgresql.service

[Service]
EnvironmentFile=/etc/modelmeter-api.env
ExecStart=/opt/modelmeter/.venv/bin/uvicorn modelmeter_api.main:app --host 0.0.0.0 --port 8080 --app-dir /opt/modelmeter/api
Restart=always
RestartSec=3
User=modelmeter
NoNewPrivileges=true

[Install]
WantedBy=multi-user.target
EOF
chmod -R a+rX /opt/modelmeter
systemctl daemon-reload
systemctl enable --now modelmeter-api
systemctl restart modelmeter-api
sleep 2
systemctl --no-pager -l status modelmeter-api | head -6

echo "== nightly backup cron =="
cat > /etc/cron.d/modelmeter <<EOF
15 3 * * * root PGPASSWORD=$DB_PASS pg_dump -h 127.0.0.1 -U modelmeter modelmeter | gzip > /root/mm-backup-\$(date +\%F).sql.gz; ls -t /root/mm-backup-*.sql.gz 2>/dev/null | tail -n +8 | xargs -r rm -f
EOF
chmod 644 /etc/cron.d/modelmeter

echo
echo "== health =="
curl -sf localhost:8080/healthz && echo
echo
echo "INGEST_KEY=$INGEST_KEY"
echo "API: http://$(hostname -I | awk '{print $1}'):8080"
if [ "$NEW_SECRETS" = "1" ]; then
  echo
  echo "SITE LOGIN (first run only, change later in /etc/modelmeter/secrets):"
  echo "  user: $SITE_USER"
  echo "  pass: $SITE_PASS"
fi
