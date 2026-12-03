#!/usr/bin/env python3
import json, os, sys, uuid, secrets, shutil, tempfile, subprocess, urllib.parse, base64, re
from pathlib import Path

CFG = Path("/usr/local/etc/xray/config.json")
XRAY = "/usr/local/bin/xray"
SERVICE = "xray"
def detect_domain():
    candidates = set()
    nginx_dir = Path("/etc/nginx/sites-enabled")

    if nginx_dir.is_dir():
        for conf in sorted(nginx_dir.iterdir()):
            if not conf.is_file():
                continue
            try:
                content = conf.read_text(errors="ignore")
            except OSError:
                continue

            for match in re.finditer(
                r"(?m)^\s*server_name\s+([^;]+);", content
            ):
                for host in match.group(1).split():
                    host = host.strip().lower()
                    if (
                        host not in ("_", "localhost")
                        and "*" not in host
                        and re.fullmatch(
                            r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?",
                            host
                        )
                    ):
                        candidates.add(host)

    if len(candidates) == 1:
        return next(iter(candidates))

    if not candidates:
        raise RuntimeError(
            "Domain tidak ditemukan pada konfigurasi Nginx aktif."
        )

    raise RuntimeError(
        "Terdapat beberapa domain Nginx. "
        "Tentukan satu domain layanan Xray terlebih dahulu: "
        + ", ".join(sorted(candidates))
    )


DOMAIN = detect_domain()
PORT = 443
BACKUP = Path("/var/backups/xray-menu")
BACKUP.mkdir(parents=True, exist_ok=True, mode=0o700)
os.chmod(BACKUP, 0o700)

PROTOS = {
    "1": ("vless", "ws", "VLESS WS"),
    "2": ("vless", "grpc", "VLESS gRPC"),
    "3": ("vmess", "ws", "VMess WS"),
    "4": ("vmess", "grpc", "VMess gRPC"),
    "5": ("trojan", "ws", "Trojan WS"),
    "6": ("trojan", "grpc", "Trojan gRPC"),
    "7": ("shadowsocks", "ws", "Shadowsocks WS"),
    "8": ("shadowsocks", "grpc", "Shadowsocks gRPC"),
}

def load():
    with CFG.open() as f:
        return json.load(f)

def inbound_list(data):
    return [(i, x) for i, x in enumerate(data.get("inbounds", []))
            if x.get("protocol") in ("vless","vmess","trojan","shadowsocks")]

def find_inbound(data, proto, net):
    for i, x in inbound_list(data):
        if x.get("protocol") == proto and x.get("streamSettings", {}).get("network") == net:
            return i, x
    raise ValueError("Inbound tidak ditemukan")

def ident(c, index=1):
    return c.get("email") or f"Akun lama #{index}"

def save(data):
    old = CFG.read_bytes()
    tmp = None
    gid = __import__("grp").getgrnam("xray").gr_gid

    try:
        fd, tmp = tempfile.mkstemp(
            prefix="xray-menu-", suffix=".json", dir=str(CFG.parent)
        )
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())

        os.chmod(tmp, 0o640)
        os.chown(tmp, 0, gid)

        test = subprocess.run(
            [XRAY, "run", "-test", "-config", tmp],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
        )
        if test.returncode:
            raise RuntimeError("Validasi Xray gagal:\n" + test.stdout[-2500:])

        stamp = __import__("datetime").datetime.now().strftime("%Y%m%d-%H%M%S")
        bfd, backup_file = tempfile.mkstemp(
            prefix=f"config-{stamp}-", suffix=".json", dir=str(BACKUP)
        )
        with os.fdopen(bfd, "wb") as f:
            f.write(old)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(backup_file, 0o600)

        os.replace(tmp, CFG)
        tmp = None

        result = subprocess.run(["systemctl", "restart", SERVICE])
        if result.returncode != 0:
            raise RuntimeError("Restart Xray gagal")

    except Exception as original_error:
        # Pulihkan hanya jika konfigurasi baru sudah sempat dipasang.
        if tmp is None:
            restore_tmp = None
            try:
                fd, restore_tmp = tempfile.mkstemp(
                    prefix="xray-rollback-", suffix=".json", dir=str(CFG.parent)
                )
                with os.fdopen(fd, "wb") as f:
                    f.write(old)
                    f.flush()
                    os.fsync(f.fileno())
                os.chmod(restore_tmp, 0o640)
                os.chown(restore_tmp, 0, gid)
                os.replace(restore_tmp, CFG)
                restore_tmp = None

                restored = subprocess.run(["systemctl", "restart", SERVICE])
                if restored.returncode != 0:
                    raise RuntimeError("Restart konfigurasi lama gagal")
            except Exception as rollback_error:
                raise RuntimeError(
                    f"{original_error}; rollback juga gagal: {rollback_error}"
                ) from rollback_error
            finally:
                if restore_tmp and os.path.exists(restore_tmp):
                    os.unlink(restore_tmp)
        raise
    finally:
        if tmp and os.path.exists(tmp):
            os.unlink(tmp)

def client_value(proto):
    if proto in ("vless", "vmess"):
        c = {"id": str(uuid.uuid4())}
        if proto == "vmess":
            c.update({"alterId": 0, "security": "auto"})
        return c
    if proto == "trojan":
        return {"password": secrets.token_urlsafe(18)}
    return {"password": secrets.token_urlsafe(18)}

def link(proto, net, client, tag):
    ss = {"network": net, "security": "tls"}
    name = urllib.parse.quote(tag)
    if net == "ws":
        path = {
            "vless": "/vless", "vmess": "/vmess",
            "trojan": "/trojan-ws", "shadowsocks": "/ss-ws"
        }[proto]
        ss["path"] = path
        ss["host"] = DOMAIN
    else:
        ss["serviceName"] = {
            "vless": "vless-grpc", "vmess": "vmess-grpc",
            "trojan": "trojan-grpc", "shadowsocks": "ss-grpc"
        }[proto]
        ss["mode"] = "gun"
    if proto == "vless":
        q = urllib.parse.urlencode({"encryption":"none","security":"tls",
            "type":net, "host":DOMAIN if net=="ws" else "",
            "path":ss.get("path",""), "serviceName":ss.get("serviceName",""),
            "sni":DOMAIN, "fp":"chrome"})
        return f"vless://{client['id']}@{DOMAIN}:{PORT}?{q}#{name}"
    if proto == "trojan":
        q = urllib.parse.urlencode({"security":"tls","type":net,
            "host":DOMAIN if net=="ws" else "", "path":ss.get("path",""),
            "serviceName":ss.get("serviceName",""),"sni":DOMAIN})
        return f"trojan://{client['password']}@{DOMAIN}:{PORT}?{q}#{name}"
    if proto == "vmess":
        obj = {"v":"2","ps":tag,"add":DOMAIN,"port":str(PORT),
               "id":client["id"],"aid":"0","scy":"auto","net":net,
               "type":"none","host":DOMAIN if net=="ws" else "",
               "path":ss.get("path","") if net=="ws" else ss.get("serviceName",""),
               "tls":"tls","sni":DOMAIN}
        return "vmess://" + base64.b64encode(json.dumps(obj).encode()).decode()
    return "Shadowsocks: metode aes-128-gcm; detail URI perlu disesuaikan dengan format password inbound."

def account_key(proto, net, client):
    import hashlib
    identity = client.get("id") or client.get("password") or client.get("email", "")
    raw = f"{proto}|{net}|{identity}".encode()
    return hashlib.sha256(raw).hexdigest()

def metadata_read():
    path = Path("/var/lib/xray-menu/accounts.json")
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise RuntimeError(
            f"Metadata akun tidak dapat dibaca: {exc}"
        ) from exc
    if not isinstance(data, dict):
        raise RuntimeError("Format metadata akun tidak valid.")
    return data


def metadata_write(data):
    directory = Path("/var/lib/xray-menu")
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(directory, 0o700)

    fd, temp = tempfile.mkstemp(
        prefix="accounts-", suffix=".tmp", dir=str(directory)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.chmod(temp, 0o600)
        os.replace(temp, directory / "accounts.json")
    finally:
        if os.path.exists(temp):
            os.unlink(temp)

def display_account_metadata(proto, net, client):
    from datetime import datetime
    data = metadata_read()
    item = data.get(account_key(proto, net, client))
    print("-" * 58)
    print("DATA AKUN")
    if not item:
        print("LIMIT IP          : Belum ditentukan")
        print("LIMIT BANDWIDTH   : Belum ditentukan")
        print("TANGGAL DIBUAT    : Belum ditentukan")
        print("MASA AKTIF        : Belum ditentukan")
        print("TANGGAL EXPIRED   : Belum ditentukan")
        print("STATUS            : Tidak diketahui (akun lama)")
        return

    now = datetime.now().astimezone()
    expires = datetime.fromisoformat(item["expires_at"])
    created = datetime.fromisoformat(item["created_at"])
    status = "EXPIRED" if now >= expires else "AKTIF"

    ip = item["limit_ip"]
    bw = item["limit_bandwidth_gb"]
    print(f"LIMIT IP          : {'Tanpa batas' if ip == 0 else str(ip) + ' IP'}")
    print(f"LIMIT BANDWIDTH   : {'Tanpa batas' if bw == 0 else str(bw) + ' GB'}")
    print("TANGGAL DIBUAT    :", created.strftime("%d-%m-%Y %H:%M:%S %Z"))
    print(f"MASA AKTIF        : {item['duration_days']} hari")
    print("TANGGAL EXPIRED   :", expires.strftime("%d-%m-%Y %H:%M:%S %Z"))
    print("STATUS            :", status)

def show():
    d = load()
    groups = [
        ("vless", "VLESS"),
        ("vmess", "VMESS"),
        ("trojan", "TROJAN"),
        ("shadowsocks", "SHADOWSOCKS"),
    ]
    transports = [("ws", "WebSocket"), ("grpc", "gRPC")]

    rows = []
    records = []
    total = 0

    print("\n" + "=" * 58)
    print("                    DAFTAR AKUN XRAY")
    print("=" * 58)
    print(f"{'PROTOKOL':<15} {'KONEKSI':<15} {'JUMLAH':>8}")
    print("-" * 58)

    for proto, label in groups:
        for net, net_label in transports:
            try:
                _, inbound = find_inbound(d, proto, net)
                clients = inbound.get("settings", {}).get("clients", [])
            except ValueError:
                inbound = {}
                clients = []

            amount = len(clients)
            total += amount
            rows.append((label, net_label, amount))

            for index, client in enumerate(clients, 1):
                records.append({
                    "proto": proto,
                    "label": label,
                    "net": net,
                    "net_label": net_label,
                    "client": client,
                    "index": index,
                    "inbound": inbound,
                })

    for label, net_label, amount in rows:
        print(f"{label:<15} {net_label:<15} {amount:>8}")

    print("-" * 58)
    print(f"{'TOTAL DATA AKUN':<30} {total:>8}")
    print("=" * 58)

    if not records:
        print("Belum ada akun terdaftar.")
        return

    print("\nPILIH AKUN UNTUK MELIHAT DETAIL")
    print("-" * 58)

    for number, item in enumerate(records, 1):
        name = ident(item["client"], item["index"])
        print(f"{number:>2}. {item['label']:<12} {item['net_label']:<11} | {name}")

    print("-" * 58)
    choice = input("Pilih nomor akun (0 untuk kembali): ").strip()

    if choice == "0":
        return

    try:
        selected = records[int(choice) - 1]
    except (ValueError, IndexError):
        print("Pilihan tidak valid.")
        return

    proto = selected["proto"]
    net = selected["net"]
    client = selected["client"]
    inbound = selected["inbound"]
    name = ident(client, selected["index"])

    print("\n" + "=" * 58)
    print("                    DETAIL AKUN")
    print("=" * 58)
    print(f"NAMA AKUN    : {name}")
    print(f"PROTOKOL     : {selected['label']}")
    print(f"KONEKSI      : {selected['net_label']}")
    print(f"SERVER       : {DOMAIN}")
    print(f"PORT         : {PORT}")
    print(f"NETWORK      : {net.upper()}")

    if proto in ("vless", "vmess"):
        print(f"UUID         : {client.get('id', 'Tidak tersedia')}")
    else:
        print(f"PASSWORD     : {client.get('password', 'Tidak tersedia')}")

    if proto == "shadowsocks":
        method = inbound.get("settings", {}).get("method", "Tidak diketahui")
        print(f"METHOD       : {method}")
        print("LINK         : Format link SS belum tersedia di menu.")
    else:
        print("-" * 58)
        print("LINK KONFIGURASI:")
        print(link(proto, net, client, name))

    print("=" * 58)


def add():
    C = {
        "reset": "\033[0m",
        "cyan": "\033[96m",
        "green": "\033[92m",
        "yellow": "\033[93m",
        "red": "\033[91m",
        "white": "\033[97m",
        "dim": "\033[90m",
        "bold": "\033[1m",
    }

    def title(text):
        print(f"\n{C['cyan']}{C['bold']}{'=' * 58}")
        print(f"  {text}")
        print(f"{'=' * 58}{C['reset']}")

    def section(text):
        print(f"\n{C['yellow']}{C['bold']}  [{text}]{C['reset']}")

    title("BUAT AKUN XRAY")
    print(f"  {C['dim']}Pengaturan akun dan masa aktif layanan{C['reset']}")

    section("PILIH PROTOKOL")
    print(f"  {C['white']}01  VLESS WebSocket       02  VLESS gRPC")
    print(f"  03  VMess WebSocket       04  VMess gRPC")
    print(f"  05  Trojan WebSocket      06  Trojan gRPC")
    print(f"  07  Shadowsocks WS        08  Shadowsocks gRPC{C['reset']}")
    print("  00  Kembali ke menu utama")
    print(f"  {C['dim']}{'-' * 58}{C['reset']}")

    choice = input("  Pilih protokol [0-8] : ").strip()
    if choice == "0":
        print("  Kembali ke menu utama.")
        return
    if choice not in PROTOS:
        print(f"\n  {C['red']}Pilihan protokol tidak valid.{C['reset']}")
        return

    proto, net, label = PROTOS[choice]

    section("IDENTITAS AKUN")
    username = input("  Nama akun            : ").strip()
    if not username or len(username) > 64:
        print(f"  {C['red']}Nama akun tidak valid.{C['reset']}")
        return

    d = load()
    _, inbound = find_inbound(d, proto, net)
    clients = inbound.setdefault("settings", {}).setdefault("clients", [])
    if any(c.get("email") == username for c in clients):
        print(f"  {C['red']}Nama akun sudah digunakan pada protokol ini.{C['reset']}")
        return

    section("BATAS PENGGUNAAN")
    try:
        limit_ip = int(input("  Limit IP [0 = bebas]  : ").strip())
        limit_bw = int(input("  Bandwidth GB [0 = bebas] : ").strip())
        duration = int(input("  Masa aktif (hari)     : ").strip())

        if limit_ip < 0 or limit_bw < 0 or duration < 1:
            raise ValueError
    except ValueError:
        print(f"\n  {C['red']}Input tidak valid. Periksa kembali angka yang dimasukkan.{C['reset']}")
        return

    from datetime import datetime, timedelta

    now = datetime.now().astimezone()
    expires = now + timedelta(days=duration)

    section("KONFIRMASI PEMBUATAN")
    print(f"  Nama akun          : {C['white']}{username}{C['reset']}")
    print(f"  Protokol           : {label}")
    print(f"  Koneksi            : {net.upper()}")
    print(f"  Limit IP           : {'Tanpa batas' if limit_ip == 0 else str(limit_ip) + ' IP'}")
    print(f"  Bandwidth          : {'Tanpa batas' if limit_bw == 0 else str(limit_bw) + ' GB'}")
    print(f"  Masa aktif         : {duration} hari")
    print(f"  Dibuat             : {now.strftime('%d-%m-%Y %H:%M:%S %Z')}")
    print(f"  Expired            : {expires.strftime('%d-%m-%Y %H:%M:%S %Z')}")
    print(f"  {C['dim']}{'-' * 58}{C['reset']}")

    confirm = input(f"  Buat akun sekarang? [Y/T] : ").strip().lower()
    if confirm not in ("y", "ya"):
        print(f"\n  {C['yellow']}Pembuatan akun dibatalkan.{C['reset']}")
        return

    c = client_value(proto)
    c["email"] = username
    key = account_key(proto, net, c)

    metadata_before = metadata_read()
    metadata = dict(metadata_before)
    metadata[key] = {
        "name": username,
        "protocol": proto,
        "network": net,
        "limit_ip": limit_ip,
        "limit_bandwidth_gb": limit_bw,
        "duration_days": duration,
        "created_at": now.isoformat(),
        "expires_at": expires.isoformat()
    }
    clients.append(c)

    metadata_saved = False
    try:
        metadata_write(metadata)
        metadata_saved = True
        save(d)
    except Exception as e:
        if metadata_saved:
            try:
                metadata_write(metadata_before)
            except Exception as rollback_error:
                print(f"  PERINGATAN: Metadata perlu diperiksa: {rollback_error}")
        print(f"\n  {C['red']}GAGAL MEMBUAT AKUN: {e}{C['reset']}")
        return

    title("AKUN BERHASIL DIBUAT")
    print(f"  Nama akun          : {username}")
    print(f"  Protokol           : {label}")
    print(f"  Limit IP           : {'Tanpa batas' if limit_ip == 0 else str(limit_ip) + ' IP'}")
    print(f"  Bandwidth          : {'Tanpa batas' if limit_bw == 0 else str(limit_bw) + ' GB'}")
    print(f"  Masa aktif         : {duration} hari")
    print(f"  Tanggal expired    : {expires.strftime('%d-%m-%Y %H:%M:%S %Z')}")
    print(f"  {C['dim']}{'-' * 58}{C['reset']}")
    print(f"  ID/Password        : {c.get('id', c.get('password'))}")
    if proto == "shadowsocks":
        print("  Link               : Format link SS belum tersedia di menu.")
    else:
        print(f"  Link               : {link(proto, net, c, username)}")
    print(f"\n  {C['green']}Akun siap digunakan.{C['reset']}")
def delete():
    C = {
        "reset": "\033[0m",
        "cyan": "\033[96m",
        "green": "\033[92m",
        "yellow": "\033[93m",
        "red": "\033[91m",
        "white": "\033[97m",
        "dim": "\033[90m",
        "bold": "\033[1m",
    }

    def title(text):
        print(f"\n{C['cyan']}{C['bold']}{'=' * 58}")
        print(f"  {text}")
        print(f"{'=' * 58}{C['reset']}")

    title("HAPUS AKUN XRAY")
    print(f"  {C['dim']}Pilih akun yang ingin dihapus dari server{C['reset']}")

    d = load()
    entries = []

    for i, x in inbound_list(d):
        net = x.get("streamSettings", {}).get("network", "?")
        proto = x.get("protocol", "?")
        for j, c in enumerate(x.get("settings", {}).get("clients", [])):
            entries.append((i, j, x, c, net, proto, j + 1))

    if not entries:
        print(f"\n  {C['yellow']}Belum ada akun yang tersedia.{C['reset']}")
        return

    print(f"\n{C['yellow']}{C['bold']}  [DAFTAR AKUN]{C['reset']}")
    print(f"  {C['dim']}{'-' * 58}{C['reset']}")
    print(f"  {'NO':<5}{'PROTOKOL':<19}{'KONEKSI':<10}NAMA AKUN")
    print(f"  {C['dim']}{'-' * 58}{C['reset']}")

    for n, (_, _, x, c, net, proto, account_no) in enumerate(entries, 1):
        name = ident(c, account_no)
        print(f"  {n:<5}{proto.upper():<19}{net.upper():<10}{name}")

    print(f"  {C['dim']}{'-' * 58}{C['reset']}")
    print("  00  Kembali ke menu utama")

    try:
        choice = input("\n  Pilih nomor akun [0-batal] : ").strip()
        if choice == "0":
            print(f"  {C['yellow']}Kembali ke menu utama.{C['reset']}")
            return

        n = int(choice)
        if n < 1 or n > len(entries):
            raise ValueError

        i, j, x, c, net, proto, account_no = entries[n - 1]
    except (ValueError, IndexError):
        print(f"\n  {C['red']}Pilihan tidak valid.{C['reset']}")
        return

    username = ident(c, account_no)

    title("KONFIRMASI HAPUS AKUN")
    print(f"  Nama akun          : {username}")
    print(f"  Protokol           : {proto.upper()}")
    print(f"  Koneksi            : {net.upper()}")
    print(f"  {C['dim']}{'-' * 58}{C['reset']}")
    print(f"  {C['red']}PERINGATAN: Akun akan dihapus dari konfigurasi Xray.{C['reset']}")
    print("  Metadata akun juga akan dibersihkan.")

    confirm = input("\n  Ketik HAPUS untuk melanjutkan : ").strip()
    if confirm != "HAPUS":
        print(f"\n  {C['yellow']}Penghapusan dibatalkan.{C['reset']}")
        return

    key = account_key(proto, net, c)
    metadata_before = metadata_read()
    metadata = dict(metadata_before)
    metadata.pop(key, None)
    del d["inbounds"][i]["settings"]["clients"][j]

    metadata_saved = False
    try:
        metadata_write(metadata)
        metadata_saved = True
        save(d)
        print(f"\n  {C['green']}{C['bold']}AKUN BERHASIL DIHAPUS{C['reset']}")
        print(f"  Nama akun : {username}")
        print(f"  Protokol  : {proto.upper()}")
    except Exception as e:
        if metadata_saved:
            try:
                metadata_write(metadata_before)
            except Exception as rollback_error:
                print(f"  PERINGATAN: Metadata perlu diperiksa: {rollback_error}")
        print(f"\n  {C['red']}GAGAL MENGHAPUS AKUN: {e}{C['reset']}")


def read_os():
    info = {}
    try:
        for line in open("/etc/os-release"):
            if "=" in line:
                k, v = line.rstrip().split("=", 1)
                info[k] = v.strip('"')
    except OSError:
        pass
    return info.get("PRETTY_NAME", "Linux")

def cpu_usage():
    import time
    def sample():
        vals = list(map(int, open("/proc/stat").readline().split()[1:]))
        return sum(vals), vals[3] + vals[4]
    a = sample()
    time.sleep(0.15)
    b = sample()
    total = b[0] - a[0]
    idle = b[1] - a[1]
    return 0 if total <= 0 else round((1 - idle / total) * 100, 1)

def ram_usage():
    m = {}
    for line in open("/proc/meminfo"):
        k, v = line.split(":", 1)
        m[k] = int(v.strip().split()[0])
    total = m.get("MemTotal", 0)
    avail = m.get("MemAvailable", 0)
    used = total - avail
    return used, total, round(used / total * 100, 1) if total else 0

def human_kb(kb):
    return f"{kb / 1024 / 1024:.2f} GB" if kb >= 1024*1024 else f"{kb / 1024:.0f} MB"

def service_status(name):
    r = subprocess.run(
        ["systemctl", "is-active", name],
        capture_output=True, text=True
    )
    return r.stdout.strip() or "unknown"

def dashboard():
    import platform
    colors = get_theme_colors()
    R, C, G, Y, W, D, B = (colors[k] for k in ("R", "C", "G", "Y", "W", "D", "B"))

    osname = read_os()
    kernel = platform.release()
    arch = platform.machine()
    uptime = int(float(open("/proc/uptime").read().split()[0]))
    days, rem = divmod(uptime, 86400)
    hours, rem = divmod(rem, 3600)
    mins = rem // 60

    cpu = cpu_usage()
    used, total, rp = ram_usage()
    disk = shutil.disk_usage("/")
    dp = round(disk.used / disk.total * 100, 1)
    xray = service_status("xray")
    nginx = service_status("nginx")

    d = load()
    counts = {}
    for _, inbound in inbound_list(d):
        key = inbound.get("protocol", "?").upper()
        counts[key] = counts.get(key, 0) + len(
            inbound.get("settings", {}).get("clients", [])
        )

    def status(value):
        return f"{G}● ONLINE{R}" if value == "active" else f"{Y}● {value.upper()}{R}"

    def bar(value, width=20):
        filled = max(0, min(width, round(value * width / 100)))
        return f"{G}{'█' * filled}{D}{'░' * (width-filled)}{R}"

    os.system("clear")
    print(f"{C}╔══════════════════════════════════════════════════════════════╗")
    print(f"║{W}{B}                 XRAY • VPS CONTROL PANEL                 {C}║")
    print(f"╠══════════════════════════════════════════════════════════════╣{R}")
    print(f"  {W}SERVER OVERVIEW{R}       {D}Domain: {DOMAIN}{R}")
    print(f"  OS       : {osname}")
    print(f"  Kernel   : {kernel}  |  Arch: {arch}")
    print(f"  Uptime   : {days}d {hours}h {mins}m")
    print(f"{C}╟──────────────────────────────────────────────────────────────╢{R}")
    print(f"  {W}SYSTEM RESOURCE{R}")
    print(f"  CPU      : {bar(cpu)} {cpu:>5}%")
    print(f"  RAM      : {bar(rp)} {human_kb(used)}/{human_kb(total)} ({rp}%)")
    print(f"  DISK /   : {bar(dp)} {disk.used//(1024**3)}G/{disk.total//(1024**3)}G ({dp}%)")
    print(f"{C}╟──────────────────────────────────────────────────────────────╢{R}")
    print(f"  {W}SERVICE STATUS{R}")
    print(f"  XRAY     : {status(xray)}")
    print(f"  NGINX    : {status(nginx)}")
    print(f"{C}╟──────────────────────────────────────────────────────────────╢{R}")
    print(f"  {W}XRAY ACCOUNTS{R}")
    print("  " + "   ".join(f"{k}: {v}" for k, v in sorted(counts.items())))
    MENU_WIDTH = 62
    print(f"{C}╠{'═' * MENU_WIDTH}╣{R}")
    print(f"{C}║{R}{'MAIN MENU':^{MENU_WIDTH}}{C}║{R}")
    print(f"{C}╠{'═' * MENU_WIDTH}╣{R}")

    menu_rows = [
        "  [1] Kelola Akun                 [4] Restart Layanan",
        "  [2] Tema Tampilan               [5] Reboot VPS",
        "  [3] Update Sistem               [6] System Tools",
        "",
        "  [0] Keluar",
    ]

    for item in menu_rows:
        print(f"{C}║{R}{item:<{MENU_WIDTH}}{C}║{R}")

    print(f"{C}╚{'═' * MENU_WIDTH}╝{R}")




THEME_FILE = Path("/var/lib/xray-menu/theme.json")
THEMES = {
    "1": ("Ocean Blue", {"R":"\033[0m","C":"\033[96m","G":"\033[92m","Y":"\033[93m","W":"\033[97m","D":"\033[90m","B":"\033[1m"}),
    "2": ("Emerald", {"R":"\033[0m","C":"\033[92m","G":"\033[92m","Y":"\033[93m","W":"\033[97m","D":"\033[90m","B":"\033[1m"}),
    "3": ("Purple Night", {"R":"\033[0m","C":"\033[95m","G":"\033[96m","Y":"\033[93m","W":"\033[97m","D":"\033[90m","B":"\033[1m"}),
    "4": ("Classic Green", {"R":"\033[0m","C":"\033[92m","G":"\033[92m","Y":"\033[93m","W":"\033[97m","D":"\033[90m","B":"\033[1m"}),
}

def get_theme_colors():
    try:
        key = json.loads(THEME_FILE.read_text()).get("theme", "1")
    except (OSError, ValueError, AttributeError):
        key = "1"
    return THEMES.get(key, THEMES["1"])[1]

def theme_menu():
    C = "\033[96m"
    G = "\033[92m"
    W = "\033[97m"
    Y = "\033[93m"
    R = "\033[0m"
    D = "\033[90m"
    WIDTH = 62

    THEME_FILE.parent.mkdir(parents=True, exist_ok=True)
    try:
        current = json.loads(THEME_FILE.read_text()).get("theme", "1")
    except (OSError, ValueError, AttributeError):
        current = "1"

    os.system("clear")
    print(f"{C}╔{'═' * WIDTH}╗{R}")
    print(f"{C}║{R}{W}{'PENGATURAN TEMA TAMPILAN':^{WIDTH}}{R}{C}║{R}")
    print(f"{C}║{R}{D}{'Pilih warna tampilan terminal':^{WIDTH}}{R}{C}║{R}")
    print(f"{C}╠{'═' * WIDTH}╣{R}")

    for key, (name, _) in THEMES.items():
        if key == current:
            text = f"  [{key}] {name}   <<< TEMA AKTIF"
            color = G
        else:
            text = f"  [{key}] {name}"
            color = W
        print(f"{C}║{R}{color}{text:<{WIDTH}}{R}{C}║{R}")

    print(f"{C}╠{'═' * WIDTH}╣{R}")
    print(f"{C}║{R}{Y}{'  [0] Kembali ke Menu Utama':<{WIDTH}}{R}{C}║{R}")
    print(f"{C}╚{'═' * WIDTH}╝{R}")

    choice = input(f"{G}  Pilih tema {R}{C}» {R}").strip()
    if choice == "0":
        return
    if choice not in THEMES:
        print("\\nPilihan tidak valid.")
        input("Tekan Enter untuk kembali...")
        return

    tmp = THEME_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps({"theme": choice}) + "\\n")
    os.chmod(tmp, 0o600)
    os.replace(tmp, THEME_FILE)
    print(f"\\n{G}Tema berhasil disimpan: {THEMES[choice][0]}{R}")
    input("Tekan Enter untuk kembali ke Menu Utama...")


def account_menu():
    C = "\033[96m"
    G = "\033[92m"
    W = "\033[97m"
    R = "\033[0m"
    D = "\033[90m"
    WIDTH = 62

    def frame(text="", color=W):
        print(f"{C}║{R}{color}{text:<{WIDTH}}{R}{C}║{R}")

    while True:
        os.system("clear")
        print(f"{C}╔{'═' * WIDTH}╗{R}")
        print(f"{C}║{R}{W}{'MANAJEMEN AKUN XRAY':^{WIDTH}}{R}{C}║{R}")
        print(f"{C}║{R}{D}{'Kelola akun dan layanan koneksi':^{WIDTH}}{R}{C}║{R}")
        print(f"{C}╠{'═' * WIDTH}╣{R}")
        frame("  [1] Lihat Akun                    [3] Hapus Akun", G)
        frame("  [2] Tambah Akun                   [4] Status Layanan", G)
        frame()
        frame("  [0] Kembali ke Menu Utama", W)
        print(f"{C}╚{'═' * WIDTH}╝{R}")

        c = input(f"{G}  Pilih menu {R}{C}» {R}").strip()
        if c == "1":
            show()
        elif c == "2":
            add()
        elif c == "3":
            delete()
        elif c == "4":
            service_info()
        elif c == "0":
            return
        else:
            print("\nPilihan tidak valid.")
        if c != "0":
            input("\nTekan Enter untuk kembali ke Kelola Akun...")


def service_info():
    import re
    print("\n=== STATUS LAYANAN SERVER ===")
    for name in ("xray", "nginx"):
        state = service_status(name)
        print(f"  {name.upper():<8}: {'BERJALAN' if state == 'active' else 'TIDAK AKTIF'}")
    result = subprocess.run([XRAY, "version"], capture_output=True, text=True)
    first = result.stdout.splitlines()[0] if result.stdout else "-"
    match = re.search(r"Xray\s+([0-9.]+)", first)
    print("  Versi Xray:", match.group(1) if match else first)
    print("\n  PORT KONEKSI")
    try:
        for item in load().get("inbounds", []):
            net = item.get("streamSettings", {}).get("network", "-")
            print(f"  {item.get('tag','-'):<22} {net:<8} {item.get('port','-')}")
    except Exception as exc:
        print("  Gagal membaca konfigurasi:", exc)
    print("  HTTPS Nginx             443")

def restart_menu():
    while True:
        print("\n=== RESTART LAYANAN ===")
        print("  1. Restart Xray")
        print("  2. Restart Nginx")
        print("  3. Restart Xray dan Nginx")
        print("  0. Kembali")
        c = input("Pilih: ").strip()
        services = {"1":["xray"], "2":["nginx"], "3":["xray","nginx"]}
        if c == "0":
            return
        if c not in services:
            print("Pilihan tidak valid.")
            continue
        for name in services[c]:
            result = subprocess.run(["systemctl", "restart", name])
            state = service_status(name)
            print(f"{name}: {'BERHASIL' if result.returncode == 0 and state == 'active' else 'GAGAL'}")
        input("Tekan Enter untuk kembali...")

def update_menu():
    print("\n=== UPDATE SISTEM ===")
    print("Belum diaktifkan.")
    print("Repository dan mekanisme rollback perlu diverifikasi dahulu.")
    input("Tekan Enter untuk kembali...")

def reboot_menu():
    print("\nPERINGATAN: VPS akan reboot dan koneksi terputus.")
    if input("Ketik REBOOT untuk konfirmasi: ").strip() == "REBOOT":
        subprocess.Popen(["systemctl", "reboot"])
    else:
        print("Reboot dibatalkan.")
        input("Tekan Enter untuk kembali...")

def system_tools():
    C = "\033[96m"
    G = "\033[92m"
    W = "\033[97m"
    Y = "\033[93m"
    R = "\033[0m"
    D = "\033[90m"
    WIDTH = 62

    while True:
        os.system("clear")
        print(f"{C}╔{'═' * WIDTH}╗{R}")
        print(f"{C}║{R}{W}{'SYSTEM TOOLS':^{WIDTH}}{R}{C}║{R}")
        print(f"{C}║{R}{D}{'Informasi dan pemantauan server':^{WIDTH}}{R}{C}║{R}")
        print(f"{C}╠{'═' * WIDTH}╣{R}")
        print(f"{C}║{R}{G}{'  [1] Informasi OS dan Kernel':<{WIDTH}}{R}{C}║{R}")
        print(f"{C}║{R}{G}{'  [2] Penggunaan Disk dan RAM':<{WIDTH}}{R}{C}║{R}")
        print(f"{C}║{R}{G}{'  [3] Status Xray dan Nginx':<{WIDTH}}{R}{C}║{R}")
        print(f"{C}║{R}{G}{'  [4] Uptime Server':<{WIDTH}}{R}{C}║{R}")
        print(f"{C}╠{'═' * WIDTH}╣{R}")
        print(f"{C}║{R}{Y}{'  [0] Kembali ke Menu Utama':<{WIDTH}}{R}{C}║{R}")
        print(f"{C}╚{'═' * WIDTH}╝{R}")

        c = input(f"{G}  Pilih menu {R}{C}» {R}").strip()
        if c == "0":
            return
        elif c == "1":
            print("\\n" + "=" * 24 + " INFORMASI SISTEM " + "=" * 24)
            subprocess.run([
                "bash", "-c",
                "cat /etc/os-release | head -5; uname -a; hostname"
            ])
        elif c == "2":
            print("\\n========== PENGGUNAAN DISK ==========")
            subprocess.run(["df", "-h", "/"])
            print("\\n========== PENGGUNAAN RAM ==========")
            subprocess.run(["free", "-h"])
        elif c == "3":
            print("\\n========== STATUS LAYANAN ==========")
            for name in ("xray", "nginx"):
                state = service_status(name)
                status = "BERJALAN" if state == "active" else "TIDAK AKTIF"
                print(f"  {name.upper():<8}: {status}")
        elif c == "4":
            print("\\n========== UPTIME SERVER ==========")
            subprocess.run(["uptime", "-p"])
        else:
            print("\\nPilihan tidak valid.")
            input("Tekan Enter untuk melanjutkan...")
            continue

        input("\\nTekan Enter untuk kembali ke System Tools...")



def main():
    if os.geteuid() != 0:
        print("Jalankan sebagai root.")
        return
    while True:
        try:
            dashboard()
            c = input("  Pilih menu » ").strip()
            if c == "1":
                account_menu()
            elif c == "2":
                theme_menu()
                input("Tekan Enter untuk kembali...")
            elif c == "3":
                update_menu()
            elif c == "4":
                restart_menu()
            elif c == "5":
                reboot_menu()
            elif c == "6":
                system_tools()
            elif c == "0":
                print("Sampai jumpa.")
                break
            else:
                print("Pilihan tidak dikenal.")
                input("Tekan Enter...")
        except (KeyboardInterrupt, EOFError):
            print("\nMenu ditutup.")
            break

if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        print("\\nMenu ditutup.")
