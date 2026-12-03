# New

Kumpulan skrip administrasi server berbasis Shell dan Python. Skrip-skrip dapat mengubah paket, layanan, konfigurasi jaringan, firewall, dan berkas sistem.

> **Peringatan:** Tinjau skrip dan berkas yang diunduh sebelum menjalankannya. Uji terlebih dahulu di VM atau lingkungan sementara, siapkan cadangan, dan pastikan Anda memiliki akses konsol jika perubahan jaringan memutus koneksi.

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

Panel administrasi Python tersedia di `menu/vps-menu.py`. Panel ini terpisah dari installer VPS baru dan tidak dijalankan secara otomatis.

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
