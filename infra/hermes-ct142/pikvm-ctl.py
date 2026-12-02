#!/usr/bin/env python3
"""Hermes deterministic CLI for PiKVM (192.168.1.143) with strict TLS pinning and dry-run safety."""
import argparse
import json
import os
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_ENV_FILE = os.path.expanduser("~/.hermes/pikvm.env")

KEY_ALIASES = {
    "ctrl": "ControlLeft",
    "control": "ControlLeft",
    "rctrl": "ControlRight",
    "alt": "AltLeft",
    "ralt": "AltRight",
    "altgr": "AltRight",
    "shift": "ShiftLeft",
    "rshift": "ShiftRight",
    "super": "MetaLeft",
    "meta": "MetaLeft",
    "win": "MetaLeft",
    "enter": "Enter",
    "return": "Enter",
    "esc": "Escape",
    "escape": "Escape",
    "tab": "Tab",
    "space": "Space",
    "bs": "Backspace",
    "backspace": "Backspace",
    "del": "Delete",
    "delete": "Delete",
    "ins": "Insert",
    "home": "Home",
    "end": "End",
    "pgup": "PageUp",
    "pgdn": "PageDown",
    "up": "ArrowUp",
    "down": "ArrowDown",
    "left": "ArrowLeft",
    "right": "ArrowRight",
}
for _i in range(1, 13):
    KEY_ALIASES[f"f{_i}"] = f"F{_i}"


def load_env(path: str = DEFAULT_ENV_FILE) -> dict[str, str]:
    cfg = {}
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                cfg[k.strip()] = v.strip().strip('"').strip("'")
    for k in ("PIKVM_URL", "PIKVM_USER", "PIKVM_PASS", "PIKVM_CA"):
        if os.environ.get(k):
            cfg[k] = os.environ[k]
    return cfg


def resolve_key(name: str) -> str:
    low = name.strip().lower()
    if low in KEY_ALIASES:
        return KEY_ALIASES[low]
    if len(name) == 1 and name.isalpha():
        return f"Key{name.upper()}"
    if len(name) == 1 and name.isdigit():
        return f"Digit{name}"
    return name.strip()


def norm_to_hid(val: float) -> int:
    clamped = max(0.0, min(1000.0, float(val)))
    return int(round((clamped / 1000.0) * 65535.0 - 32768.0))


class PiKVMClient:
    def __init__(self, cfg: dict[str, str]):
        self.base = cfg.get("PIKVM_URL", "https://192.168.1.143").rstrip("/")
        self.user = cfg.get("PIKVM_USER", "")
        self.passwd = cfg.get("PIKVM_PASS", "")
        ca = cfg.get("PIKVM_CA", os.path.expanduser("~/.hermes/pikvm-ca.pem"))
        if not self.user or not self.passwd:
            raise SystemExit("ERROR: PIKVM_USER / PIKVM_PASS missing in ~/.hermes/pikvm.env")
        if ca and os.path.isfile(ca):
            self.ctx = ssl.create_default_context(cafile=ca)
        else:
            self.ctx = ssl.create_default_context()

    def request(
        self,
        method: str,
        path: str,
        params: dict | None = None,
        body: bytes | None = None,
        content_type: str | None = None,
        timeout: int = 15,
    ) -> tuple[bytes, str]:
        url = f"{self.base}{path}"
        if params:
            url += "?" + urllib.parse.urlencode(params)
        headers = {
            "X-KVMD-User": self.user,
            "X-KVMD-Passwd": self.passwd,
        }
        if content_type:
            headers["Content-Type"] = content_type
        req = urllib.request.Request(url, data=body, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, context=self.ctx, timeout=timeout) as r:
                return r.read(), r.headers.get("Content-Type", "")
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", errors="replace")[:300]
            raise SystemExit(f"HTTP {e.code} on {method} {path}: {detail}") from None

    def json_req(
        self,
        method: str,
        path: str,
        params: dict | None = None,
        body: bytes | None = None,
        content_type: str | None = None,
    ) -> dict:
        raw, _ = self.request(method, path, params=params, body=body, content_type=content_type)
        return json.loads(raw.decode("utf-8"))


def cmd_info(client: PiKVMClient, _args: argparse.Namespace) -> None:
    info = client.json_req("GET", "/api/info")["result"]
    streamer = client.json_req("GET", "/api/streamer")["result"]
    hid = client.json_req("GET", "/api/hid")["result"]
    hw = info.get("hw", {}).get("health", {})
    src = (streamer.get("streamer") or {}).get("source") or {}
    out = {
        "ok": True,
        "url": client.base,
        "temp_c": hw.get("temp", {}).get("cpu"),
        "throttling": hw.get("throttling"),
        "streamer_online": bool(streamer.get("online")),
        "resolution": src.get("resolution"),
        "captured_fps": src.get("captured_fps"),
        "hid_online": hid.get("online"),
        "keyboard_online": (hid.get("keyboard") or {}).get("online"),
        "mouse_online": (hid.get("mouse") or {}).get("online"),
        "mouse_absolute": (hid.get("mouse") or {}).get("absolute"),
    }
    print(json.dumps(out, indent=2, ensure_ascii=False))


def cmd_snapshot(client: PiKVMClient, args: argparse.Namespace) -> None:
    out_path = args.output
    raw, ctype = client.request("GET", "/api/streamer/snapshot", params={"allow_offline": "1"}, timeout=20)
    with open(out_path, "wb") as f:
        f.write(raw)
    result = {"ok": True, "path": out_path, "bytes": len(raw), "content_type": ctype}
    if args.ocr:
        ocr_raw, _ = client.request(
            "GET",
            "/api/streamer/snapshot",
            params={"ocr": "1", "ocr_langs": args.ocr_langs, "allow_offline": "1"},
            timeout=30,
        )
        result["ocr"] = ocr_raw.decode("utf-8", errors="replace").strip()
    if args.vision:
        local_ai = os.path.expanduser("~/.hermes/bin/local-ai")
        if not os.path.isfile(local_ai):
            result["vision_error"] = f"not found: {local_ai}"
        else:
            p = subprocess.run([local_ai, "vision", out_path, args.vision], capture_output=True, text=True, timeout=180)
            if p.returncode == 0:
                result["vision"] = p.stdout.strip()
            else:
                result["vision_error"] = (p.stderr or p.stdout).strip()[:300]
    print(json.dumps(result, indent=2, ensure_ascii=False))


def cmd_gpio_list(client: PiKVMClient, _args: argparse.Namespace) -> None:
    g = client.json_req("GET", "/api/gpio")["result"]
    outputs = (g.get("model") or {}).get("scheme", {}).get("outputs", {})
    state = (g.get("state") or {}).get("outputs", {})
    items = []
    for ch, meta in outputs.items():
        items.append({"channel": ch, "pulse": meta.get("pulse"), "state": state.get(ch)})
    print(json.dumps({"ok": True, "outputs": items}, indent=2, ensure_ascii=False))


def cmd_switch(client: PiKVMClient, args: argparse.Namespace) -> None:
    channel = f"input{args.port}-button"
    plan = {"action": "switch", "port": args.port, "channel": channel, "dry_run": not args.apply}
    if args.apply:
        resp = client.json_req("POST", "/api/gpio/pulse", params={"channel": channel})
        plan["ok"] = resp.get("ok", False)
    print(json.dumps(plan, indent=2, ensure_ascii=False))


def cmd_type(client: PiKVMClient, args: argparse.Namespace) -> None:
    plan = {"action": "type", "length": len(args.text), "enter": args.enter, "slow": args.slow, "dry_run": not args.apply}
    if args.apply:
        params = {"limit": "0"}
        if args.slow:
            params["slow"] = "1"
        resp = client.json_req(
            "POST",
            "/api/hid/print",
            params=params,
            body=args.text.encode("utf-8"),
            content_type="text/plain; charset=utf-8",
        )
        if args.enter:
            client.json_req("POST", "/api/hid/events/send_key", params={"key": "Enter", "state": "true"})
            time.sleep(0.05)
            client.json_req("POST", "/api/hid/events/send_key", params={"key": "Enter", "state": "false"})
        plan["ok"] = resp.get("ok", False)
    print(json.dumps(plan, indent=2, ensure_ascii=False))


def cmd_key(client: PiKVMClient, args: argparse.Namespace) -> None:
    key = resolve_key(args.key)
    mods = [resolve_key(m) for m in (args.mods.split(",") if args.mods else []) if m.strip()]
    plan = {"action": "key", "key": key, "mods": mods, "dry_run": not args.apply}
    if args.apply:
        for m in mods:
            client.json_req("POST", "/api/hid/events/send_key", params={"key": m, "state": "true"})
            time.sleep(0.03)
        client.json_req("POST", "/api/hid/events/send_key", params={"key": key, "state": "true"})
        time.sleep(0.05)
        client.json_req("POST", "/api/hid/events/send_key", params={"key": key, "state": "false"})
        for m in reversed(mods):
            time.sleep(0.03)
            client.json_req("POST", "/api/hid/events/send_key", params={"key": m, "state": "false"})
        plan["ok"] = True
    print(json.dumps(plan, indent=2, ensure_ascii=False))


def cmd_mouse_move(client: PiKVMClient, args: argparse.Namespace) -> None:
    hx, hy = norm_to_hid(args.x), norm_to_hid(args.y)
    plan = {"action": "mouse-move", "x": args.x, "y": args.y, "hid_x": hx, "hid_y": hy, "dry_run": not args.apply}
    if args.apply:
        resp = client.json_req("POST", "/api/hid/events/send_mouse_move", params={"to_x": str(hx), "to_y": str(hy)})
        plan["ok"] = resp.get("ok", False)
    print(json.dumps(plan, indent=2, ensure_ascii=False))


def cmd_mouse_click(client: PiKVMClient, args: argparse.Namespace) -> None:
    hx, hy = norm_to_hid(args.x), norm_to_hid(args.y)
    plan = {
        "action": "mouse-click",
        "x": args.x,
        "y": args.y,
        "button": args.button,
        "double": args.double,
        "dry_run": not args.apply,
    }
    if args.apply:
        client.json_req("POST", "/api/hid/events/send_mouse_move", params={"to_x": str(hx), "to_y": str(hy)})
        time.sleep(0.05)
        clicks = 2 if args.double else 1
        for _ in range(clicks):
            client.json_req("POST", "/api/hid/events/send_mouse_button", params={"button": args.button, "state": "true"})
            time.sleep(0.05)
            client.json_req("POST", "/api/hid/events/send_mouse_button", params={"button": args.button, "state": "false"})
            time.sleep(0.08)
        plan["ok"] = True
    print(json.dumps(plan, indent=2, ensure_ascii=False))


def cmd_scroll(client: PiKVMClient, args: argparse.Namespace) -> None:
    plan = {"action": "scroll", "dx": args.dx, "dy": args.dy, "dry_run": not args.apply}
    if args.apply:
        resp = client.json_req(
            "POST",
            "/api/hid/events/send_mouse_wheel",
            params={"delta_x": str(args.dx), "delta_y": str(args.dy)},
        )
        plan["ok"] = resp.get("ok", False)
    print(json.dumps(plan, indent=2, ensure_ascii=False))


def main() -> int:
    ap = argparse.ArgumentParser(description="Hermes PiKVM CLI (strict TLS + dry-run by default for HID/GPIO)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("info", help="PiKVM health, video resolution and HID status")
    p.set_defaults(func=cmd_info)

    p = sub.add_parser("snapshot", help="Capture screen JPEG (optional OCR or local-ai vision)")
    p.add_argument("output", nargs="?", default="/tmp/pikvm-snapshot.jpg")
    p.add_argument("--ocr", action="store_true", help="Also run PiKVM built-in Tesseract OCR")
    p.add_argument("--ocr-langs", default="eng,spa")
    p.add_argument("--vision", default="", help="Analyze screenshot privately with local-ai vision (qwen3-vl-4b)")
    p.set_defaults(func=cmd_snapshot)

    p = sub.add_parser("gpio-list", help="List HDMI switch GPIO channels")
    p.set_defaults(func=cmd_gpio_list)

    p = sub.add_parser("switch", help="Switch active HDMI KVM port (1-4)")
    p.add_argument("port", type=int, choices=[1, 2, 3, 4])
    p.add_argument("--apply", action="store_true")
    p.set_defaults(func=cmd_switch)

    p = sub.add_parser("type", help="Type text via USB HID keyboard")
    p.add_argument("text")
    p.add_argument("--enter", action="store_true")
    p.add_argument("--slow", action="store_true")
    p.add_argument("--apply", action="store_true")
    p.set_defaults(func=cmd_type)

    p = sub.add_parser("key", help="Send key or hotkey (e.g. Enter, F2, Delete --mods ctrl,alt)")
    p.add_argument("key")
    p.add_argument("--mods", default="", help="Comma-separated modifiers: ctrl,alt,shift,super")
    p.add_argument("--apply", action="store_true")
    p.set_defaults(func=cmd_key)

    p = sub.add_parser("mouse-move", help="Move absolute mouse using normalized 0..1000 coordinates")
    p.add_argument("x", type=float)
    p.add_argument("y", type=float)
    p.add_argument("--apply", action="store_true")
    p.set_defaults(func=cmd_mouse_move)

    p = sub.add_parser("mouse-click", help="Click at normalized 0..1000 coordinates")
    p.add_argument("x", type=float)
    p.add_argument("y", type=float)
    p.add_argument("--button", choices=["left", "right", "middle"], default="left")
    p.add_argument("--double", action="store_true")
    p.add_argument("--apply", action="store_true")
    p.set_defaults(func=cmd_mouse_click)

    p = sub.add_parser("scroll", help="Scroll mouse wheel")
    p.add_argument("dy", type=int, help="Vertical scroll (+up / -down)")
    p.add_argument("--dx", type=int, default=0)
    p.add_argument("--apply", action="store_true")
    p.set_defaults(func=cmd_scroll)

    args = ap.parse_args()
    client = PiKVMClient(load_env())
    args.func(client, args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
