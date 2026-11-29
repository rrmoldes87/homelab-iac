#!/usr/bin/env python3
"""Ensure every HTTP router in Traefik dynamic.yaml applies baseline security-headers and rate-limit."""
import pathlib
import sys
import yaml

DEFAULT_MWS = [
    "security-headers",
    "rate-limit",
]

def harden(path: pathlib.Path) -> list[str]:
    data = yaml.safe_load(path.read_text())
    changed = []
    for name, cfg in data.get("http", {}).get("routers", {}).items():
        if not cfg.get("middlewares"):
            cfg["middlewares"] = list(DEFAULT_MWS)
            changed.append(name)
    if changed:
        path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True))
    return changed

if __name__ == "__main__":
    target = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "/opt/traefik/dynamic.yaml")
    updated = harden(target)
    print(f"HARDENED: {len(updated)} routers")
