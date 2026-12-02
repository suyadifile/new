#!/usr/bin/env bash
# Upgrade Xray-core using the official XTLS installer on Ubuntu 24.04+.
set -Eeuo pipefail

readonly INSTALLER_URL="https://raw.githubusercontent.com/XTLS/Xray-install/main/install-release.sh"
readonly CONFIG_FILE="/etc/xray/config.json"

fail() {
  printf 'ERROR: %s\n' "$*" >&2
  exit 1
}

[[ "${EUID}" -eq 0 ]] || fail "Jalankan sebagai root: sudo bash upgrade-xray.sh"
[[ -r /etc/os-release ]] || fail "Tidak dapat membaca /etc/os-release."
# shellcheck source=/dev/null
source /etc/os-release
[[ "${ID:-}" == "ubuntu" ]] || fail "Skrip ini hanya untuk Ubuntu; terdeteksi: ${PRETTY_NAME:-unknown}."

ubuntu_major="${VERSION_ID%%.*}"
[[ "$ubuntu_major" =~ ^[0-9]+$ ]] || fail "VERSION_ID Ubuntu tidak valid: ${VERSION_ID:-kosong}."
(( ubuntu_major >= 24 )) || fail "Ubuntu 24.04 atau lebih baru diperlukan; terdeteksi ${VERSION_ID}."

command -v systemctl >/dev/null 2>&1 || fail "systemd/systemctl tidak ditemukan."

export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y --no-install-recommends ca-certificates curl

workdir="$(mktemp -d)"
trap 'rm -rf "$workdir"' EXIT
installer="$workdir/install-release.sh"
curl --fail --location --retry 3 --proto '=https' --tlsv1.2 "$INSTALLER_URL" --output "$installer"
[[ -s "$installer" ]] || fail "Installer resmi terunduh kosong."

# Simpan konfigurasi sebelum installer mengganti binary/service.
if [[ -f "$CONFIG_FILE" ]]; then
  backup="${CONFIG_FILE}.backup.$(date -u +%Y%m%dT%H%M%SZ)"
  cp -a -- "$CONFIG_FILE" "$backup"
  printf 'Cadangan konfigurasi dibuat: %s\n' "$backup"
fi

# Tanpa --version berarti gunakan rilis stable terbaru yang dipilih installer resmi.
bash "$installer" install -u www-data

if [[ -x /usr/local/bin/xray && -f "$CONFIG_FILE" ]]; then
  if ! /usr/local/bin/xray run -test -config "$CONFIG_FILE"; then
    fail "Konfigurasi tidak lolos validasi Xray baru. Cadangan konfigurasi dipertahankan; layanan tidak direstart."
  fi
fi

systemctl daemon-reload
if systemctl list-unit-files --type=service --no-legend | awk '{print $1}' | grep -Fxq 'xray.service'; then
  systemctl enable xray.service
  systemctl restart xray.service
  systemctl --no-pager --full status xray.service || true
else
  printf 'Xray terpasang, tetapi unit xray.service tidak ditemukan; periksa konfigurasi layanan secara manual.\n' >&2
fi

if command -v /usr/local/bin/xray >/dev/null 2>&1; then
  /usr/local/bin/xray version
elif command -v xray >/dev/null 2>&1; then
  xray version
else
  fail "Instalasi selesai tetapi executable Xray tidak ditemukan di PATH."
fi
