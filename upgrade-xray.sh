#!/usr/bin/env bash
# Safely update Xray using the official XTLS installer.
set -Eeuo pipefail
umask 077

readonly INSTALLER_URL="https://raw.githubusercontent.com/XTLS/Xray-install/main/install-release.sh"
readonly INSTALLER_SHA256="91fd40e9b6f222b5819f3ba91f0bfb4bb8c4d425a7c0ffe9d8b155d25ed79609"
readonly XRAY_BIN="/usr/local/bin/xray"
readonly CONFIG="/etc/xray/config.json"
readonly SERVICE="/etc/systemd/system/xray.service"
readonly DROPIN="/etc/systemd/system/xray.service.d/10-donot_touch_single_conf.conf"

fail() {
    printf 'ERROR: %s\n' "$*" >&2
    exit 1
}

[[ "$EUID" -eq 0 ]] || fail "Jalankan sebagai root."
[[ -r /etc/os-release ]] || fail "/etc/os-release tidak ditemukan."
source /etc/os-release

[[ "$ID" == ubuntu ]] || fail "Hanya mendukung Ubuntu."
ubuntu_major="${VERSION_ID%%.*}"
[[ "$ubuntu_major" =~ ^[0-9]+$ ]] || fail "Versi Ubuntu tidak valid."
(( ubuntu_major >= 24 )) || fail "Ubuntu 24.04 atau lebih baru diperlukan."

for cmd in curl unzip sha256sum systemctl awk cp; do
    command -v "$cmd" >/dev/null 2>&1 || fail "Perintah tidak ditemukan: $cmd"
done

[[ -x "$XRAY_BIN" ]] || fail "Binary Xray tidak ditemukan."
[[ -f "$CONFIG" ]] || fail "Konfigurasi Xray tidak ditemukan."
[[ -f "$SERVICE" ]] || fail "Unit xray.service tidak ditemukan."
[[ -f "$DROPIN" ]] || fail "Drop-in Xray tidak ditemukan."
id xray >/dev/null 2>&1 || fail "User xray tidak ditemukan."
[[ "$(stat -c '%U:%G' "$CONFIG")" == "root:xray" ]] ||
    fail "Kepemilikan konfigurasi bukan root:xray."
[[ "$(stat -c '%a' "$CONFIG")" == "640" ]] ||
    fail "Izin konfigurasi bukan 640."
systemctl is-active --quiet xray ||
    fail "Xray harus aktif sebelum updater dijalankan."

printf '%s\n' "===== VALIDASI KONFIGURASI SAAT INI ====="
"$XRAY_BIN" run -test -config "$CONFIG" ||
    fail "Konfigurasi saat ini tidak valid."

backup="/root/xray-upgrade-backup-$(date -u +%Y%m%dT%H%M%SZ)"
mkdir -m 700 "$backup"

cp -a "$XRAY_BIN" "$backup/xray"
cp -a "$CONFIG" "$backup/config.json"
cp -a "$SERVICE" "$backup/xray.service"
cp -a "$DROPIN" "$backup/xray-dropin.conf"

config_hash="$(sha256sum "$CONFIG" | awk '{print $1}')"
service_hash="$(sha256sum "$SERVICE" | awk '{print $1}')"
dropin_hash="$(sha256sum "$DROPIN" | awk '{print $1}')"

rollback_needed=0

rollback() {
    local failed=0
    printf '%s\n' "===== PEMULIHAN BACKUP ====="

    cp -a "$backup/xray" "$XRAY_BIN" || failed=1
    cp -a "$backup/config.json" "$CONFIG" || failed=1
    cp -a "$backup/xray.service" "$SERVICE" || failed=1
    cp -a "$backup/xray-dropin.conf" "$DROPIN" || failed=1
    systemctl daemon-reload || failed=1

    if (( failed == 0 )); then
        rollback_needed=0
        printf 'Seluruh backup berhasil dipulihkan: %s\n' "$backup"
    else
        printf 'PEMULIHAN TIDAK LENGKAP. Backup tersedia: %s\n' "$backup" >&2
        return 1
    fi
}

on_exit() {
    local rc=$?
    trap - EXIT INT TERM

    if (( rc != 0 && rollback_needed == 1 )); then
        printf '%s\n' "Skrip gagal. Menjalankan pemulihan seluruh backup."
        rollback || printf '%s\n' "PERINGATAN: Pulihkan binary secara manual dari backup." >&2
    fi

    if [[ -n "${workdir:-}" && -d "$workdir" ]]; then
        rm -rf -- "$workdir"
    fi

    exit "$rc"
}

workdir="$(mktemp -d)"
trap on_exit EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

installer="$workdir/install-release.sh"

printf '%s\n' "===== MENGAMBIL INSTALLER RESMI ====="
curl --fail --location --retry 3 \
    --proto '=https' --tlsv1.2 \
    "$INSTALLER_URL" --output "$installer" ||
    fail "Gagal mengunduh installer resmi."

[[ -s "$installer" ]] || fail "Installer resmi kosong."
actual_installer_hash="$(sha256sum "$installer" | awk '{print $1}')"
[[ "$actual_installer_hash" == "$INSTALLER_SHA256" ]] ||
    fail "Checksum installer tidak cocok. Unduhan ditolak."
bash -n "$installer" || fail "Sintaks installer resmi tidak valid."

printf '%s\n' "===== MEMPERBARUI BINARY XRAY ====="
rollback_needed=1

if ! JSON_PATH="$workdir/isolated-config" bash "$installer" install \
    --no-update-service \
    --manually-restart-later \
    --without-geodata \
    --without-logfiles; then
    rollback
    fail "Installer gagal. Pemulihan backup telah dijalankan."
fi

printf '%s\n' "===== MEMERIKSA KONFIGURASI DAN SERVICE ====="

new_config_hash="$(sha256sum "$CONFIG" | awk '{print $1}')"
new_service_hash="$(sha256sum "$SERVICE" | awk '{print $1}')"
new_dropin_hash="$(sha256sum "$DROPIN" | awk '{print $1}')"

if [[ "$new_config_hash" != "$config_hash" ||
      "$new_service_hash" != "$service_hash" ||
      "$new_dropin_hash" != "$dropin_hash" ]]; then
    rollback
    fail "Konfigurasi atau unit service berubah. Backup dipulihkan."
fi

if ! "$XRAY_BIN" run -test -config "$CONFIG"; then
    rollback
    fail "Binary baru gagal memvalidasi konfigurasi. Backup dipulihkan."
fi

printf '%s\n' "===== HASIL UPDATE ====="
"$XRAY_BIN" version
printf '\n'
printf 'Backup: %s\n' "$backup"
printf '%s\n' "Konfigurasi dan unit service tidak berubah."
printf '%s\n' "Xray tidak direstart. Restart manual diperlukan agar proses memakai binary baru."
systemctl is-active xray
