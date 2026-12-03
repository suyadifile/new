#!/usr/bin/env bash
set -Eeuo pipefail
umask 077

readonly ROOT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
readonly XRAY_INSTALLER_URL="https://raw.githubusercontent.com/XTLS/Xray-install/main/install-release.sh"
readonly XRAY_INSTALLER_SHA256="91fd40e9b6f222b5819f3ba91f0bfb4bb8c4d425a7c0ffe9d8b155d25ed79609"
readonly SITE_NAME="sshws-xray"
readonly WORK_DIR="$(mktemp -d)"

INSTALL_STARTED=0
NGINX_WAS_ACTIVE=0
NGINX_WAS_ENABLED=0
WEBROOT_CREATED=0
MENU_INSTALLED=0

rollback() {
    local rc=$?

    if (( rc != 0 && INSTALL_STARTED == 1 )); then
        echo "INSTALASI GAGAL: menjalankan rollback..." >&2

        # Hentikan Xray hanya jika unit lokal hasil instalasi tersedia.
        if [[ -f /etc/systemd/system/xray.service ]]; then
            systemctl disable --now xray.service 2>/dev/null || true
        fi

        systemctl disable --now sshws-v2.service 2>/dev/null || true
        systemctl disable --now dropbear-ws-backend.service 2>/dev/null || true

        # Hapus panel hanya jika dipasang oleh proses installer ini.
        if (( MENU_INSTALLED == 1 )); then
            rm -f /usr/local/bin/menu
        fi
        # Hapus unit yang dibuat installer.
        rm -f /etc/systemd/system/sshws-v2.service
        rm -f /etc/systemd/system/dropbear-ws-backend.service
        rm -f /etc/systemd/system/xray.service
        rm -f /etc/systemd/system/xray@.service

        # Hapus konfigurasi dan file integrasi yang dibuat installer.
        rm -f /usr/local/etc/xray/config.json
        rmdir /usr/local/etc/xray 2>/dev/null || true

        rm -f /etc/nginx/sites-enabled/sshws-xray.conf
        rm -f /etc/nginx/sites-available/sshws-xray.conf
        rm -f /etc/letsencrypt/renewal-hooks/deploy/reload-nginx
        rm -f /usr/local/bin/ws-dropbear3-v2
        rm -f /usr/local/lib/sshws-v2/ws_proxy_common_v2.py
        rmdir /usr/local/lib/sshws-v2 2>/dev/null || true

        if [[ -n "${DOMAIN:-}" ]]; then
            rm -f "/root/sshws-xray-${DOMAIN}-credentials.json"
        fi

        systemctl daemon-reload 2>/dev/null || true

        if (( NGINX_WAS_ACTIVE == 1 )); then
            if nginx -t >/dev/null 2>&1; then
                systemctl reload nginx 2>/dev/null || true
            else
                echo "PERINGATAN: konfigurasi Nginx perlu diperiksa manual." >&2
            fi
        else
            systemctl stop nginx 2>/dev/null || true
            if (( NGINX_WAS_ENABLED == 0 )); then
                systemctl disable nginx 2>/dev/null || true
            fi
        fi
        if (( WEBROOT_CREATED == 1 )); then
            rmdir /var/www/letsencrypt 2>/dev/null || true
        fi

        echo "Rollback file dan unit layanan selesai." >&2
        echo "Paket, sertifikat, dan kunci Dropbear tidak dihapus otomatis." >&2
    fi

    rm -rf -- "$WORK_DIR"
    return "$rc"
}
trap rollback EXIT

fail() {
    echo "GAGAL: $*" >&2
    exit 1
}

[[ "$EUID" -eq 0 ]] || fail "Jalankan sebagai root."
[[ -f /etc/os-release ]] || fail "OS tidak dikenali."
. /etc/os-release
[[ "${ID:-}" == "ubuntu" ]] || fail "Hanya Ubuntu yang didukung."
[[ "${VERSION_ID:-0}" =~ ^[0-9]+\.[0-9]+$ ]] || fail "Versi Ubuntu tidak valid."
(( ${VERSION_ID%%.*} >= 24 )) || fail "Butuh Ubuntu 24.04 atau lebih baru."
[[ -d /run/systemd/system ]] || fail "Systemd tidak aktif."

for f in \
    "$ROOT_DIR/xray/generate.py" \
    "$ROOT_DIR/sshws/ws-dropbear3-v2" \
    "$ROOT_DIR/sshws/ws_proxy_common_v2.py" \
    "$ROOT_DIR/../menu/vps-menu.py"; do
    [[ -s "$f" ]] || fail "File sumber tidak ditemukan: $f"
done


[[ ! -e /usr/local/bin/menu ]] ||
    fail "Perintah /usr/local/bin/menu sudah ada. Tidak akan menimpanya."

for f in \
    "/etc/nginx/sites-available/${SITE_NAME}.conf" \
    "/etc/systemd/system/dropbear-ws-backend.service" \
    "/etc/systemd/system/sshws-v2.service"; do
    [[ ! -e "$f" ]] || fail "File sudah ada: $f. Tidak akan menimpanya."
done

[[ ! -e "/etc/nginx/sites-enabled/${SITE_NAME}.conf" ]] ||
    fail "Symlink Nginx sudah ada."

systemctl is-active --quiet dropbear &&
    fail "Layanan Dropbear yang sudah ada terdeteksi. Periksa VPS target."

for f in \
    "/etc/systemd/system/xray.service" \
    "/etc/systemd/system/xray@.service" \
    "/usr/lib/systemd/system/xray@.service" \
    "/usr/local/lib/systemd/system/xray@.service" \
    "/usr/lib/systemd/system/xray.service" \
    "/usr/local/lib/systemd/system/xray.service" \
    "/usr/local/etc/xray/config.json" \
    "/etc/letsencrypt/renewal-hooks/deploy/reload-nginx"; do
    [[ ! -e "$f" ]] || fail "Konfigurasi yang sudah ada terdeteksi: $f"
done

for port in 80 443 143 2082 14016 23456 25432 30300 24456 31234 33456 30310; do
    if ss -H -ltn "( sport = :$port )" 2>/dev/null | grep -q .; then
        fail "Port TCP $port sedang digunakan. Tidak ada layanan yang diubah."
    fi
done

read -r -p "Domain yang DNS A/AAAA-nya mengarah ke VPS ini: " DOMAIN
read -r -p "Email untuk sertifikat Let's Encrypt: " EMAIL

[[ "$DOMAIN" =~ ^([a-zA-Z0-9]([a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?\.)+[a-zA-Z]{2,}$ ]] ||
    fail "Format domain tidak valid."
[[ "$EMAIL" =~ ^[^[:space:]@]+@[^[:space:]@]+\.[^[:space:]@]+$ ]] ||
    fail "Format email tidak valid."

echo
echo "Target: $DOMAIN"
echo "OS: $PRETTY_NAME"
echo "Layanan: SSHWS + Xray + Nginx + TLS"
echo "Tidak mengubah port SSH utama atau aturan firewall."
echo
read -r -p "Ketik PASANG untuk melanjutkan pada VPS BARU: " CONFIRM
[[ "$CONFIRM" == "PASANG" ]] || fail "Dibatalkan."

systemctl is-active --quiet nginx && NGINX_WAS_ACTIVE=1 || true
systemctl is-enabled --quiet nginx && NGINX_WAS_ENABLED=1 || true
INSTALL_STARTED=1

echo "[1/8] Memasang dependensi..."


apt-get update
DEBIAN_FRONTEND=noninteractive apt-get install -y \
    ca-certificates curl nginx certbot python3 dropbear-bin unzip

echo "[2/8] Memverifikasi installer resmi Xray..."
curl -fsSL --retry 3 "$XRAY_INSTALLER_URL" \
    -o "$WORK_DIR/install-release.sh"
printf '%s  %s\n' "$XRAY_INSTALLER_SHA256" "$WORK_DIR/install-release.sh" |
    sha256sum -c - || fail "Checksum installer Xray tidak cocok."

echo "[3/8] Memasang Xray resmi..."
JSON_PATH="/usr/local/etc/xray" bash "$WORK_DIR/install-release.sh" \
    install --no-update-service --manually-restart-later \
    --without-geodata --without-logfiles

id xray >/dev/null 2>&1 || fail "Pengguna sistem xray tidak ditemukan."
[[ -x /usr/local/bin/xray ]] || fail "Binary Xray tidak ditemukan."

echo "[4/8] Membuat konfigurasi Xray dan Nginx..."
mkdir -p "$WORK_DIR/generated"
python3 "$ROOT_DIR/xray/generate.py" \
    --domain "$DOMAIN" \
    --out-dir "$WORK_DIR/generated"

install -d -o root -g xray -m 0750 /usr/local/etc/xray
install -o root -g xray -m 0640 \
    "$WORK_DIR/generated/config.json" \
    /usr/local/etc/xray/config.json

/usr/local/bin/xray run -test \
    -config /usr/local/etc/xray/config.json

echo "[5/8] Menerbitkan sertifikat TLS..."
if [[ ! -e /var/www/letsencrypt ]]; then
    WEBROOT_CREATED=1
fi
install -d -m 0755 /var/www/letsencrypt
cat > "/etc/nginx/sites-available/${SITE_NAME}.conf" <<EOF
server {
    listen 80;
    listen [::]:80;
    server_name ${DOMAIN};

    location ^~ /.well-known/acme-challenge/ {
        root /var/www/letsencrypt;
        default_type "text/plain";
    }

    location / {
        return 404;
    }
}
EOF

ln -s "/etc/nginx/sites-available/${SITE_NAME}.conf" \
    "/etc/nginx/sites-enabled/${SITE_NAME}.conf"

nginx -t
systemctl enable --now nginx
systemctl reload nginx

certbot certonly --non-interactive --agree-tos \
    --email "$EMAIL" \
    --webroot -w /var/www/letsencrypt \
    -d "$DOMAIN"

[[ -s "/etc/letsencrypt/live/${DOMAIN}/fullchain.pem" ]] ||
    fail "Sertifikat TLS tidak ditemukan."
[[ -s "/etc/letsencrypt/live/${DOMAIN}/privkey.pem" ]] ||
    fail "Private key TLS tidak ditemukan."

echo "[6/8] Memasang backend SSH dan wrapper WebSocket..."
install -d -o root -g root -m 0700 /etc/dropbear
install -d -o root -g root -m 0755 /usr/local/lib/sshws-v2

install -o root -g root -m 0644 \
    "$ROOT_DIR/sshws/ws_proxy_common_v2.py" \
    /usr/local/lib/sshws-v2/ws_proxy_common_v2.py

install -o root -g root -m 0755 \
    "$ROOT_DIR/sshws/ws-dropbear3-v2" \
    /usr/local/bin/ws-dropbear3-v2

python3 - <<'PY'
from pathlib import Path

p = Path("/usr/local/bin/ws-dropbear3-v2")
s = p.read_text()
old = "'listen_host': '0.0.0.0'"
new = "'listen_host': '127.0.0.1'"
if s.count(old) != 1:
    raise SystemExit("Konfigurasi listen wrapper tidak cocok.")
s = s.replace(old, new, 1)
p.write_text(s)
PY

cat > /etc/systemd/system/dropbear-ws-backend.service <<'EOF'
[Unit]
Description=Dedicated Dropbear backend for SSH WebSocket
After=network.target

[Service]
Type=simple
ExecStart=/usr/sbin/dropbear -F -E -p 127.0.0.1:143 -W 65536 -R
Restart=on-failure
RestartSec=3
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=full
ProtectHome=false
ReadWritePaths=/etc/dropbear

[Install]
WantedBy=multi-user.target
EOF

cat > /etc/systemd/system/sshws-v2.service <<'EOF'
[Unit]
Description=SSH WebSocket Proxy V2
After=network.target dropbear-ws-backend.service
Requires=dropbear-ws-backend.service

[Service]
Type=simple
User=root
Environment=PYTHONPATH=/usr/local/lib/sshws-v2
ExecStart=/usr/bin/python3 /usr/local/bin/ws-dropbear3-v2
Restart=on-failure
RestartSec=3
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=full
ProtectHome=true

[Install]
WantedBy=multi-user.target
EOF

echo "[7/8] Mengaktifkan layanan dan konfigurasi Nginx..."
install -o root -g root -m 0644 \
    "$WORK_DIR/generated/nginx.conf" \
    "/etc/nginx/sites-available/${SITE_NAME}.conf"

install -d -m 0755 /etc/letsencrypt/renewal-hooks/deploy
cat > /etc/letsencrypt/renewal-hooks/deploy/reload-nginx <<'EOF'
#!/bin/sh
nginx -t && systemctl reload nginx
EOF
chmod 0755 /etc/letsencrypt/renewal-hooks/deploy/reload-nginx

systemctl daemon-reload
systemctl enable --now dropbear-ws-backend.service
systemctl enable --now sshws-v2.service
systemctl enable --now xray.service

nginx -t
systemctl reload nginx

echo "[8/9] Memasang panel administrasi Xray..."
install -o root -g root -m 0755 \
    "$ROOT_DIR/../menu/vps-menu.py" /usr/local/bin/menu
MENU_INSTALLED=1

python3 -c 'import pathlib,sys; p=pathlib.Path(sys.argv[1]); compile(p.read_text(), str(p), "exec")' \
    /usr/local/bin/menu ||
    fail "Pemeriksaan sintaks panel terpasang gagal."

echo "[9/9] Menyimpan informasi konfigurasi..."
install -o root -g root -m 0600 \
    "$WORK_DIR/generated/credentials.json" \
    "/root/sshws-xray-${DOMAIN}-credentials.json"

echo
echo "===== STATUS LAYANAN ====="
systemctl --no-pager --full status \
    xray.service sshws-v2.service dropbear-ws-backend.service nginx.service

echo
echo "INSTALASI SELESAI."
echo "Domain: $DOMAIN"
echo "Informasi konfigurasi tersimpan di:"
echo "/root/sshws-xray-${DOMAIN}-credentials.json"
echo "Pastikan firewall/provider mengizinkan TCP 80 dan 443."
