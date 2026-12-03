# New

Kumpulan skrip administrasi server berbasis Shell dan Python. Skrip-skrip dapat mengubah paket, layanan, konfigurasi jaringan, firewall, dan berkas sistem.

> **Peringatan:** Tinjau skrip dan berkas yang diunduh sebelum menjalankannya. Uji terlebih dahulu di VM atau lingkungan sementara, siapkan cadangan, dan pastikan Anda memiliki akses konsol jika perubahan jaringan memutus koneksi.

## SSH + Xray WebSocket — One Click Installer

Installer otomatis SSH dan Xray WebSocket untuk Ubuntu 24.04 atau lebih baru.

### Tentang Script

Script ini mempermudah instalasi layanan SSH + Xray WebSocket pada VPS. Tujuannya menyediakan VPN pribadi agar pengguna dapat mengakses internet melalui server VPS dengan koneksi yang lebih terlindungi.

### Protokol yang Didukung

- **VLESS** — protokol ringan dan modern.
- **VMess** — protokol komunikasi untuk Xray.
- **Trojan** — protokol koneksi yang dirancang menyerupai lalu lintas HTTPS.

Ketiga protokol mendukung WebSocket (WS) dan gRPC.

### Fitur

- Instalasi SSH WebSocket dan Xray Core.
- VLESS, VMess, dan Trojan.
- Transport WebSocket dan gRPC.
- Nginx dan SSL/TLS Let's Encrypt.
- Pembuatan konfigurasi dan kredensial otomatis.
- Panel administrasi melalui perintah `menu`.
- Pemeriksaan awal dan rollback jika instalasi gagal.

### Instalasi Sekali Klik

Jalankan sebagai root pada VPS Ubuntu 24.04 atau lebih baru:

```bash
apt update && apt upgrade -y &&
apt install -y git curl wget bzip2 gzip coreutils screen &&
git clone https://github.com/suyadifile/new.git &&
cd new &&
chmod +x setup.sh &&
./setup.sh
```

## Upgrade Xray di Ubuntu 24.04+

Skrip lama `install/ins-xray.sh` mematok Xray-core ke versi `1.5.6` dan melakukan banyak konfigurasi server lain. Untuk memperbarui **Xray-core saja** pada Ubuntu 24.04 atau lebih baru, gunakan skrip baru di root repositori:

```bash
sudo bash upgrade-xray.sh
```

Skrip memeriksa OS dan hak akses, mengambil installer dari repositori resmi [XTLS/Xray-install](https://github.com/XTLS/Xray-install), mencadangkan `/etc/xray/config.json` jika ada, lalu meminta installer resmi memasang rilis stable terbaru. Skrip menguji konfigurasi yang ada sebelum me-restart `xray.service`; bila validasi gagal, layanan tidak direstart dan cadangan konfigurasi tetap tersedia.

Sebelum menjalankan, tinjau isi `upgrade-xray.sh` dan installer upstream. Pastikan port, reverse proxy, sertifikat, serta konfigurasi layanan Anda sudah dicadangkan. Skrip ini tidak meng-upgrade Ubuntu, Trojan-Go, Nginx, atau komponen lain, dan tidak mengubah konfigurasi Xray secara otomatis.

## Struktur repositori

- `install/`, `menu/`, `sshws/`, `hm/`: skrip dan konfigurasi layanan.
- `setup.sh`, `tools.sh`: installer dan pengelola dependensi.
- `speedtest_cli.py`: utilitas Python.
- `upgrade-xray.sh`: upgrade Xray-core untuk Ubuntu 24.04+.
- `versi`: nomor versi proyek.

## Panel Administrasi Xray

Panel administrasi Python tersedia di `menu/vps-menu.py`. Panel ini dipasang otomatis oleh installer VPS baru sebagai perintah `menu`.

### Persyaratan
- Ubuntu dengan systemd.
- Xray di `/usr/local/bin/xray`.
- Konfigurasi Xray di `/usr/local/etc/xray/config.json`.
- Nginx dengan konfigurasi domain pada `sites-enabled`.

### Pemasangan manual

Panel ditujukan untuk VPS yang sudah menjalankan Xray dan Nginx. Tinjau kode terlebih dahulu, lalu jalankan sebagai root:

    if [ -f /usr/local/bin/menu ]; then cp -a /usr/local/bin/menu /usr/local/bin/menu.backup; fi
    install -o root -g root -m 755 menu/vps-menu.py /usr/local/bin/menu
    python3 -m py_compile /usr/local/bin/menu

Jalankan panel dengan perintah `menu`.

Untuk rollback jika cadangan tersedia, jalankan sebagai root: `cp -a /usr/local/bin/menu.backup /usr/local/bin/menu`. Jika belum ada cadangan, pulihkan menu dari sumber instalasi sebelumnya.

Panel menyediakan pengelolaan akun Xray, tema tampilan, informasi sistem, dan kontrol layanan. Domain dibaca dari konfigurasi Nginx.

**Catatan:** Proses pemasangan panel tidak mengubah konfigurasi Xray atau Nginx. Namun, tindakan tambah dan hapus akun mengubah konfigurasi Xray serta me-restart layanan. Fitur Update Sistem masih belum diaktifkan. Tinjau kode dan siapkan cadangan sebelum menggunakan panel pada server produksi.

## Dokumentasi Port dan Koneksi

### Port publik
| Port | Protokol | Fungsi |
|---|---|---|
| TCP 80 | HTTP | Validasi sertifikat Let's Encrypt dan pengalihan ke HTTPS |
| TCP 443 | HTTPS | Pintu masuk utama HTTPS, WebSocket, dan gRPC |
| Port SSH utama | SSH | Akses administrasi VPS; tidak diubah installer |

### Port internal
| Port | Layanan | Fungsi |
|---|---|---|
| 143 | Dropbear | Backend SSH, hanya loopback `127.0.0.1` |
| 2082 | SSH WebSocket | Backend WebSocket SSH, hanya loopback `127.0.0.1` |
| 14016 | VLESS WS | Backend Xray, diproksikan Nginx |
| 23456 | VMess WS | Backend Xray, diproksikan Nginx |
| 25432 | Trojan WS | Backend Xray, diproksikan Nginx |
| 24456 | VLESS gRPC | Backend Xray, diproksikan Nginx |
| 31234 | VMess gRPC | Backend Xray, diproksikan Nginx |
| 33456 | Trojan gRPC | Backend Xray, diproksikan Nginx |

Seluruh inbound Xray hanya mendengarkan pada `127.0.0.1`. Port backend tersebut tidak perlu dan tidak boleh dibuka langsung ke internet. Koneksi klien masuk melalui Nginx pada TCP 443.

**Catatan firewall:** Izinkan TCP 80 dan 443 serta pertahankan port SSH administrasi yang sedang digunakan. Installer tidak mengubah port SSH utama atau aturan firewall VPS.
