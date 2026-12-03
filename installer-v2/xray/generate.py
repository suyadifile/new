#!/usr/bin/env python3
import argparse
import ipaddress
import json
import re
import secrets
import tempfile
import uuid
from pathlib import Path

PORTS = {
    "vless_ws": 14016,
    "vmess_ws": 23456,
    "trojan_ws": 25432,
    "shadowsocks_ws": 30300,
    "vless_grpc": 24456,
    "vmess_grpc": 31234,
    "trojan_grpc": 33456,
    "shadowsocks_grpc": 30310,
}

PATHS = {
    "vless_ws": "/vless",
    "vmess_ws": "/vmess",
    "trojan_ws": "/trojan-ws",
    "shadowsocks_ws": "/ss-ws",
    "vless_grpc": "/vless-grpc",
    "vmess_grpc": "/vmess-grpc",
    "trojan_grpc": "/trojan-grpc",
    "shadowsocks_grpc": "/ss-grpc",
}

def valid_domain(value):
    value = value.strip().lower().rstrip(".")
    if not value or len(value) > 253 or "/" in value or ":" in value:
        raise ValueError("Domain tidak valid")
    try:
        ipaddress.ip_address(value)
        raise ValueError("Gunakan nama domain, bukan alamat IP")
    except ValueError as exc:
        if str(exc) == "Gunakan nama domain, bukan alamat IP":
            raise
    labels = value.split(".")
    if len(labels) < 2:
        raise ValueError("Domain harus memiliki minimal dua label")
    if any(not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", x)
           for x in labels):
        raise ValueError("Format domain tidak valid")
    return value

def generate(domain, outdir):
    domain = valid_domain(domain)
    outdir = Path(outdir)
    outdir.mkdir(parents=True, exist_ok=True)

    users = {
        "vless": str(uuid.uuid4()),
        "vmess": str(uuid.uuid4()),
        "trojan": secrets.token_urlsafe(24),
        "shadowsocks": secrets.token_urlsafe(24),
    }
    ss_method = "aes-128-gcm"
    # Generate a random 16-byte password for AES-128-GCM.
    import base64
    ss_password = base64.b64encode(secrets.token_bytes(16)).decode()

    inbounds = []

    def add_vless(name, network, port):
        stream = {"network": network, "security": "none"}
        if network == "ws":
            stream["wsSettings"] = {"path": PATHS[name]}
        else:
            stream["grpcSettings"] = {
                "serviceName": PATHS[name].lstrip("/"),
                "multiMode": False,
            }
        inbounds.append({
            "tag": name,
            "listen": "127.0.0.1",
            "port": port,
            "protocol": "vless",
            "settings": {
                "clients": [{"id": users["vless"]}],
                "decryption": "none",
            },
            "streamSettings": stream,
        })

    def add_vmess(name, network, port):
        stream = {"network": network, "security": "none"}
        if network == "ws":
            stream["wsSettings"] = {"path": PATHS[name]}
        else:
            stream["grpcSettings"] = {
                "serviceName": PATHS[name].lstrip("/"),
                "multiMode": False,
            }
        inbounds.append({
            "tag": name,
            "listen": "127.0.0.1",
            "port": port,
            "protocol": "vmess",
            "settings": {
                "clients": [{
                    "id": users["vmess"],
                    "alterId": 0,
                    "security": "auto",
                }]
            },
            "streamSettings": stream,
        })

    def add_trojan(name, network, port):
        stream = {"network": network, "security": "none"}
        if network == "ws":
            stream["wsSettings"] = {"path": PATHS[name]}
        else:
            stream["grpcSettings"] = {
                "serviceName": PATHS[name].lstrip("/"),
                "multiMode": False,
            }
        inbounds.append({
            "tag": name,
            "listen": "127.0.0.1",
            "port": port,
            "protocol": "trojan",
            "settings": {"clients": [{"password": users["trojan"]}]},
            "streamSettings": stream,
        })

    def add_ss(name, network, port):
        stream = {"network": network, "security": "none"}
        if network == "ws":
            stream["wsSettings"] = {"path": PATHS[name]}
        else:
            stream["grpcSettings"] = {
                "serviceName": PATHS[name].lstrip("/"),
                "multiMode": False,
            }
        inbounds.append({
            "tag": name,
            "listen": "127.0.0.1",
            "port": port,
            "protocol": "shadowsocks",
            "settings": {
                "method": ss_method,
                "password": ss_password,
                "network": "tcp,udp",
            },
            "streamSettings": stream,
        })

    add_vless("vless_ws", "ws", PORTS["vless_ws"])
    add_vmess("vmess_ws", "ws", PORTS["vmess_ws"])
    add_trojan("trojan_ws", "ws", PORTS["trojan_ws"])
    add_ss("shadowsocks_ws", "ws", PORTS["shadowsocks_ws"])
    add_vless("vless_grpc", "grpc", PORTS["vless_grpc"])
    add_vmess("vmess_grpc", "grpc", PORTS["vmess_grpc"])
    add_trojan("trojan_grpc", "grpc", PORTS["trojan_grpc"])
    add_ss("shadowsocks_grpc", "grpc", PORTS["shadowsocks_grpc"])

    config = {
        "log": {"loglevel": "warning"},
        "inbounds": inbounds,
        "outbounds": [
            {"tag": "direct", "protocol": "freedom"},
            {"tag": "blocked", "protocol": "blackhole"},
        ],
        "routing": {
            "domainStrategy": "AsIs",
            "rules": [{
                "type": "field",
                "ip": [
                    "10.0.0.0/8",
                    "172.16.0.0/12",
                    "192.168.0.0/16",
                    "127.0.0.0/8",
                    "169.254.0.0/16",
                    "::1/128",
                    "fc00::/7",
                    "fe80::/10",
                ],
                "outboundTag": "blocked",
            }],
        },
    }

    nginx = f"""server {{
    listen 80;
    server_name {domain};

    location ^~ /.well-known/acme-challenge/ {{
        root /var/www/letsencrypt;
        default_type text/plain;
    }}

    location / {{
        return 301 https://$host$request_uri;
    }}
}}

server {{
    listen 443 ssl http2;
    server_name {domain};

    ssl_certificate /etc/letsencrypt/live/{domain}/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/{domain}/privkey.pem;
    ssl_protocols TLSv1.2 TLSv1.3;
    ssl_session_cache shared:TLS:10m;
    ssl_session_timeout 1d;
    server_tokens off;

    location = /ssh {{
        proxy_pass http://127.0.0.1:2082;
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_set_header Host $host;
        proxy_set_header X-Real-Host 127.0.0.1:143;
        proxy_read_timeout 3600s;
    }}

    location = /vless {{
        proxy_pass http://127.0.0.1:{PORTS["vless_ws"]};
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_set_header Host $host;
        proxy_read_timeout 3600s;
    }}

    location = /vmess {{
        proxy_pass http://127.0.0.1:{PORTS["vmess_ws"]};
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_set_header Host $host;
        proxy_read_timeout 3600s;
    }}

    location = /trojan-ws {{
        proxy_pass http://127.0.0.1:{PORTS["trojan_ws"]};
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_set_header Host $host;
        proxy_read_timeout 3600s;
    }}

    location = /ss-ws {{
        proxy_pass http://127.0.0.1:{PORTS["shadowsocks_ws"]};
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_set_header Host $host;
        proxy_read_timeout 3600s;
    }}

    location ^~ /vless-grpc {{
        if ($content_type !~ "application/grpc") {{ return 404; }}
        grpc_pass grpc://127.0.0.1:{PORTS["vless_grpc"]};
        grpc_set_header Host $host;
        grpc_read_timeout 3600s;
        grpc_send_timeout 3600s;
    }}

    location ^~ /vmess-grpc {{
        if ($content_type !~ "application/grpc") {{ return 404; }}
        grpc_pass grpc://127.0.0.1:{PORTS["vmess_grpc"]};
        grpc_set_header Host $host;
        grpc_read_timeout 3600s;
        grpc_send_timeout 3600s;
    }}

    location ^~ /trojan-grpc {{
        if ($content_type !~ "application/grpc") {{ return 404; }}
        grpc_pass grpc://127.0.0.1:{PORTS["trojan_grpc"]};
        grpc_set_header Host $host;
        grpc_read_timeout 3600s;
        grpc_send_timeout 3600s;
    }}

    location ^~ /ss-grpc {{
        if ($content_type !~ "application/grpc") {{ return 404; }}
        grpc_pass grpc://127.0.0.1:{PORTS["shadowsocks_grpc"]};
        grpc_set_header Host $host;
        grpc_read_timeout 3600s;
        grpc_send_timeout 3600s;
    }}
}}
"""

    credentials = {
        "domain": domain,
        "tls": True,
        "sshws": {"path": "/ssh", "port": 443},
        "xray": {
            "vless": {"uuid": users["vless"]},
            "vmess": {"uuid": users["vmess"], "alterId": 0},
            "trojan": {"password": users["trojan"]},
            "shadowsocks": {"method": ss_method, "password": ss_password},
            "ports": PORTS,
            "paths": PATHS,
        },
    }

    (outdir / "config.json").write_text(
        json.dumps(config, indent=2) + "\n", encoding="utf-8"
    )
    (outdir / "nginx.conf").write_text(nginx, encoding="utf-8")
    (outdir / "credentials.json").write_text(
        json.dumps(credentials, indent=2) + "\n", encoding="utf-8"
    )
    (outdir / "credentials.json").chmod(0o600)
    (outdir / "config.json").chmod(0o640)
    (outdir / "nginx.conf").chmod(0o644)

def self_test():
    with tempfile.TemporaryDirectory() as tmp:
        generate("example.com", tmp)
        base = Path(tmp)
        cfg = json.loads((base / "config.json").read_text())
        creds = json.loads((base / "credentials.json").read_text())
        assert len(cfg["inbounds"]) == 8
        assert len({x["port"] for x in cfg["inbounds"]}) == 8
        assert all(x["listen"] == "127.0.0.1" for x in cfg["inbounds"])
        assert len({x["tag"] for x in cfg["inbounds"]}) == 8
        assert creds["domain"] == "example.com"
        nginx_text = (base / "nginx.conf").read_text()
        assert "location = /ssh" in nginx_text
        assert "proxy_set_header X-Real-Host 127.0.0.1:143;" in nginx_text
        for path in ("/vless", "/vmess", "/trojan-ws", "/ss-ws"):
            assert f"location = {path}" in nginx_text
        for path in ("/vless-grpc", "/vmess-grpc", "/trojan-grpc", "/ss-grpc"):
            assert f"location ^~ {path}" in nginx_text
        assert nginx_text.count("grpc_pass grpc://") == 4
        assert "geoip:private" not in json.dumps(cfg)
        assert "10.0.0.0/8" in json.dumps(cfg)
        assert "fc00::/7" in json.dumps(cfg)
        assert all(x["protocol"] in {"vless", "vmess", "trojan", "shadowsocks"}
                   for x in cfg["inbounds"])
        assert all(x["settings"].get("method") == "aes-128-gcm"
                   for x in cfg["inbounds"] if x["protocol"] == "shadowsocks")
    print("SELF-TEST PASS: 8 inbound, port unik, bind loopback, Nginx WS/gRPC")

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--domain")
    parser.add_argument("--out-dir")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        self_test()
    elif args.domain and args.out_dir:
        generate(args.domain, args.out_dir)
    else:
        parser.error("Gunakan --self-test atau --domain DOMAIN --out-dir DIREKTORI")
