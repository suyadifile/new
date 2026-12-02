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
