#!/usr/bin/env python3
"""Renew router.<TU_DOMINIO> via acme.sh (Cloudflare DNS-01) and push full chain to OPNsense WebGUI without reboot."""
import base64
import hashlib
import http.client
import json
import os
import re
import socket
import ssl
import subprocess
import sys
import urllib.request

CERT_UUID = "6b385f34-48ab-4f88-a23d-652359842b40"
DOMAIN = "router.<TU_DOMINIO>"
CERT_DIR = f"/root/.acme.sh/{DOMAIN}_ecc"
CF_ENV = "/etc/homelab-certs/cloudflare.env"
OPN_ENV = "/home/<TU_USUARIO>/.config/homelab-credentials/opnsense-api.env"


def load_env(path: str) -> dict:
    out = {}
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip().strip("\"'")
    return out


def all_pems(path: str) -> list:
    txt = open(path, "r", encoding="utf-8").read()
    pems = [m.strip() for m in re.findall(r"-----BEGIN CERTIFICATE-----.*?-----END CERTIFICATE-----", txt, re.S)]
    if not pems:
        raise ValueError(f"No PEM certs found in {path}")
    return pems


def local_leaf_fp(cert_path: str) -> str:
    out = subprocess.check_output(
        ["openssl", "x509", "-in", cert_path, "-noout", "-fingerprint", "-sha256"],
        text=True,
    )
    return out.strip().split("=", 1)[1].replace(":", "").upper()


def remote_ok_and_fp(host: str, port: int = 443):
    strict_ok = False
    try:
        ctx = ssl.create_default_context()
        with socket.create_connection((host, port), timeout=10) as sock:
            with ctx.wrap_socket(sock, server_hostname=host) as ssock:
                der = ssock.getpeercert(binary_form=True)
                strict_ok = True
                return strict_ok, hashlib.sha256(der).hexdigest().upper()
    except Exception:
        pass
    ctx = ssl._create_unverified_context()
    with socket.create_connection((host, port), timeout=10) as sock:
        with ctx.wrap_socket(sock, server_hostname=host) as ssock:
            der = ssock.getpeercert(binary_form=True)
            return strict_ok, hashlib.sha256(der).hexdigest().upper()


def renew_acme():
    env = os.environ.copy()
    env.update(load_env(CF_ENV))
    res = subprocess.run(
        ["/root/.acme.sh/acme.sh", "--renew", "-d", DOMAIN, "--ecc", "--dnssleep", "15"],
        env=env,
        capture_output=True,
        text=True,
    )
    if res.returncode not in (0, 2):
        raise RuntimeError(f"acme.sh renew failed ({res.returncode}):\n{res.stdout}\n{res.stderr}")
    return res.returncode == 0


def opn_api(path: str, auth_hdr: str, method: str = "GET", body=None, verify: bool = False):
    ctx = ssl.create_default_context() if verify else ssl._create_unverified_context()
    data = json.dumps(body).encode("utf-8") if body is not None else (b"{}" if method == "POST" else None)
    headers = {"Authorization": f"Basic {auth_hdr}"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(f"https://{DOMAIN}/api/{path}", data=data, method=method, headers=headers)
    with urllib.request.urlopen(req, context=ctx, timeout=20) as r:
        return json.loads(r.read().decode("utf-8"))


def ensure_ca_chain(ca_pems: list, auth_hdr: str) -> str:
    """Import intermediate CAs top-down linking caref so OPNsense serves the full chain."""
    parent_ref = ""
    for ca_pem in reversed(ca_pems):
        ca_b64 = base64.b64encode(ca_pem.encode("utf-8")).decode("ascii")
        subj = subprocess.check_output(["openssl", "x509", "-noout", "-subject"], input=ca_pem, text=True).strip()
        cn = subj.split("CN = ")[-1][:40]
        descr = f"Let's Encrypt Chain ({cn})"
        existing = opn_api("trust/ca/search", auth_hdr, verify=False).get("rows", [])
        match = next((r for r in existing if (r.get("crt") or "").strip() == ca_b64), None)
        if match:
            if (match.get("caref") or "") != parent_ref:
                opn_api(
                    f"trust/ca/set/{match['uuid']}",
                    auth_hdr,
                    method="POST",
                    body={"ca": {"action": "existing", "descr": descr, "caref": parent_ref, "crt_payload": ca_pem}},
                    verify=False,
                )
            parent_ref = match["refid"]
        else:
            res = opn_api(
                "trust/ca/add",
                auth_hdr,
                method="POST",
                body={"ca": {"action": "existing", "descr": descr, "caref": parent_ref, "crt_payload": ca_pem}},
                verify=False,
            )
            if res.get("result") != "saved":
                raise RuntimeError(f"Failed to import CA {cn}: {res}")
            rows = opn_api("trust/ca/search", auth_hdr, verify=False).get("rows", [])
            parent_ref = next(r["refid"] for r in rows if r.get("uuid") == res.get("uuid"))
        print(f"[cert-sync] CA '{cn}' -> refid={parent_ref}", flush=True)
    return parent_ref


def main():
    force = "--force" in sys.argv
    renewed = renew_acme()
    leaf_path = os.path.join(CERT_DIR, f"{DOMAIN}.cer")
    ca_path = os.path.join(CERT_DIR, "ca.cer")
    key_path = os.path.join(CERT_DIR, f"{DOMAIN}.key")

    lfp = local_leaf_fp(leaf_path)
    strict_ok, rfp = remote_ok_and_fp(DOMAIN)
    print(f"[cert-sync] local={lfp[:16]} remote={rfp[:16]} strict_tls={strict_ok} renewed={renewed}", flush=True)

    if not force and strict_ok and lfp == rfp:
        print("[cert-sync] OPNsense WebGUI already serves valid full-chain Let's Encrypt cert.")
        return

    opn = load_env(OPN_ENV)
    auth_hdr = base64.b64encode(f"{opn['key']}:{opn['secret']}".encode()).decode()

    crt_pem = all_pems(leaf_path)[0]
    ca_pems = all_pems(ca_path)
    prv_pem = open(key_path, "r", encoding="utf-8").read().strip()

    caref = ensure_ca_chain(ca_pems, auth_hdr)

    payload = {
        "cert": {
            "action": "import",
            "descr": "Web GUI TLS certificate (ACME router.<TU_DOMINIO>)",
            "caref": caref,
            "crt_payload": crt_pem,
            "prv_payload": prv_pem,
        }
    }
    res = opn_api(f"trust/cert/set/{CERT_UUID}", auth_hdr, method="POST", body=payload, verify=False)
    print("[cert-sync] trust/cert/set:", res, flush=True)
    if res.get("result") != "saved":
        raise RuntimeError(f"OPNsense rejected certificate update: {res}")


    pin_file = "/home/<TU_USUARIO>/.config/homelab-monitoring/opnsense.sha256"
    if os.path.isdir(os.path.dirname(pin_file)):
        with open(pin_file, "w", encoding="utf-8") as pf:
            pf.write(lfp.lower() + "\n")
        try:
            import pwd
            u = pwd.getpwnam("<TU_USUARIO>")
            os.chown(pin_file, u.pw_uid, u.pw_gid)
            os.chmod(pin_file, 0o600)
        except Exception:
            pass

    # Reload ONLY webgui daemon (lighttpd closes the connection on reload — expected!)
    try:
        restarted = opn_api("core/service/restart/webgui", auth_hdr, method="POST", body={}, verify=False)
        print("[cert-sync] webgui reload:", restarted, flush=True)
    except (http.client.RemoteDisconnected, ConnectionResetError, ssl.SSLError):
        print("[cert-sync] webgui reloaded (connection reset as expected during lighttpd reload)", flush=True)


if __name__ == "__main__":
    main()
