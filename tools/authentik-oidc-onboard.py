#!/usr/bin/env python3
"""Deterministic Authentik OIDC Provider & Application Onboard/Offboard CLI (CT 147)."""
import argparse
import base64
import json
import re
import subprocess
import sys

SSH_KEY = "/home/<TU_USUARIO>/.ssh/proxmox_homelab_ed25519"
URANO_IP = "192.168.1.221"
AUTHENTIK_CTID = 147
AUTHENTIK_CONTAINER = "authentik-rehearsal-server-1"
AUTHENTIK_BASE = "https://auth.<TU_DOMINIO>"

SLUG_RX = re.compile(r"^[a-z0-9][a-z0-9-]{1,40}$")
URI_RX = re.compile(r"^https://[a-zA-Z0-9.-]+(/[a-zA-Z0-9._~:/?#\[\]@!$&'()*+,;=%-]*)?$")


def ssh_urano(cmd: str, timeout: int = 60) -> str:
    r = subprocess.run(
        [
            "ssh", "-i", SSH_KEY, "-o", "IdentitiesOnly=yes",
            "-o", "BatchMode=yes", "-o", "ConnectTimeout=6",
            f"root@{URANO_IP}", cmd,
        ],
        capture_output=True, text=True, timeout=timeout,
    )
    if r.returncode != 0:
        raise RuntimeError(f"urano rc={r.returncode}: {(r.stderr or r.stdout).strip()[:250]}")
    return r.stdout


def ak_run(py_code: str) -> dict:
    b64 = base64.b64encode(py_code.encode("utf-8")).decode("ascii")
    out = ssh_urano(
        f"pct exec {AUTHENTIK_CTID} -- docker exec {AUTHENTIK_CONTAINER} "
        f"ak shell -c 'import base64; exec(base64.b64decode(\"{b64}\").decode())'",
        timeout=90,
    )
    for line in reversed(out.splitlines()):
        if line.startswith("OIDC_RESULT_JSON:"):
            return json.loads(line.split("OIDC_RESULT_JSON:", 1)[1])
    raise RuntimeError(f"No OIDC_RESULT_JSON marker in Authentik output: {out[-300:]}")


def main() -> int:
    ap = argparse.ArgumentParser(description="Deterministic Authentik OIDC Onboard/Offboard")
    ap.add_argument("action", choices=["onboard", "offboard", "list"])
    ap.add_argument("--slug", default="", help="Application slug, e.g. mealie")
    ap.add_argument("--name", default="", help="Display name, e.g. Mealie")
    ap.add_argument("--redirect-uri", action="append", default=[], help="Allowed OIDC redirect URI (repeatable)")
    ap.add_argument("--launch-url", default="", help="Optional launch URL in Authentik portal")
    ap.add_argument("--client-type", choices=["confidential", "public"], default="confidential")
    ap.add_argument("--apply", action="store_true", help="Apply live in CT 147 (default is safe --dry-run)")
    args = ap.parse_args()

    if args.action == "list":
        res = ak_run("""
import json
from authentik.core.models import Application
from authentik.providers.oauth2.models import OAuth2Provider
apps = []
for a in Application.objects.all().order_by("slug"):
    prov = a.get_provider()
    is_oidc = isinstance(prov, OAuth2Provider)
    apps.append({
        "slug": a.slug,
        "name": a.name,
        "launch_url": a.meta_launch_url,
        "provider_type": "oidc" if is_oidc else (type(prov).__name__ if prov else "none"),
        "client_id": prov.client_id if is_oidc else None,
    })
print("OIDC_RESULT_JSON:" + json.dumps({"ok": True, "count": len(apps), "applications": apps}))
""")
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0

    if not SLUG_RX.match(args.slug):
        ap.error(f"Invalid --slug: {args.slug}")

    discovery_url = f"{AUTHENTIK_BASE}/application/o/{args.slug}/.well-known/openid-configuration"

    if args.action == "onboard":
        if not args.redirect_uri:
            ap.error("At least one --redirect-uri is required for onboard")
        for u in args.redirect_uri:
            if not URI_RX.match(u):
                ap.error(f"Invalid --redirect-uri (must be https://...): {u}")
        display_name = args.name.strip() or args.slug.replace("-", " ").title()
        launch_url = args.launch_url.strip() or ("/".join(args.redirect_uri[0].split("/")[:3]))
        plan = {
            "mode": "applied" if args.apply else "dry-run",
            "action": "onboard",
            "slug": args.slug,
            "name": display_name,
            "provider_name": f"{args.slug}-homelab-oidc",
            "client_type": args.client_type,
            "redirect_uris": args.redirect_uri,
            "launch_url": launch_url,
            "discovery_url": discovery_url,
            "authorization_flow": "default-provider-authorization-implicit-consent",
            "invalidation_flow": "default-provider-invalidation-flow",
            "signing_cert": "authentik Self-signed Certificate",
            "scopes": ["openid", "profile", "email"],
        }
        if not args.apply:
            print(json.dumps(plan, indent=2, ensure_ascii=False))
            return 0

        payload = json.dumps(plan)
        res = ak_run(f"""
import json, secrets
from authentik.core.models import Application
from authentik.crypto.models import CertificateKeyPair
from authentik.flows.models import Flow
from authentik.providers.oauth2.models import OAuth2Provider, RedirectURI, RedirectURIMatchingMode, ScopeMapping

spec = json.loads({payload!r})
authz_flow = Flow.objects.get(slug=spec["authorization_flow"])
inval_flow = Flow.objects.get(slug=spec["invalidation_flow"])
cert = CertificateKeyPair.objects.get(name=spec["signing_cert"])
scopes = list(ScopeMapping.objects.filter(managed__in=[
    "goauthentik.io/providers/oauth2/scope-openid",
    "goauthentik.io/providers/oauth2/scope-profile",
    "goauthentik.io/providers/oauth2/scope-email",
]))

prov, created = OAuth2Provider.objects.get_or_create(
    name=spec["provider_name"],
    defaults={{
        "authorization_flow": authz_flow,
        "invalidation_flow": inval_flow,
        "client_type": spec["client_type"],
        "signing_key": cert,
        "sub_mode": "hashed_user_id",
        "include_claims_in_id_token": True,
    }},
)
prov.authorization_flow = authz_flow
prov.invalidation_flow = inval_flow
prov.client_type = spec["client_type"]
prov.signing_key = cert
prov.redirect_uris = [RedirectURI(RedirectURIMatchingMode.STRICT, u) for u in spec["redirect_uris"]]
prov.save()
prov.property_mappings.set(scopes)

app, app_created = Application.objects.update_or_create(
    slug=spec["slug"],
    defaults={{
        "name": spec["name"],
        "provider": prov,
        "meta_launch_url": spec["launch_url"],
        "policy_engine_mode": "any",
    }},
)
print("OIDC_RESULT_JSON:" + json.dumps({{
    "ok": True,
    "provider_created": created,
    "app_created": app_created,
    "slug": app.slug,
    "discovery_url": spec["discovery_url"],
    "client_id": prov.client_id,
    "client_secret": prov.client_secret if spec["client_type"] == "confidential" else "",
    "env_template": {{
        "OIDC_ISSUER_URL": spec["discovery_url"].replace("/.well-known/openid-configuration", "/"),
        "OIDC_DISCOVERY_URL": spec["discovery_url"],
        "OIDC_CLIENT_ID": prov.client_id,
        "OIDC_CLIENT_SECRET": prov.client_secret if spec["client_type"] == "confidential" else "",
    }},
}}))
""")
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0

    # offboard
    plan = {"mode": "applied" if args.apply else "dry-run", "action": "offboard", "slug": args.slug, "provider_name": f"{args.slug}-homelab-oidc"}
    if not args.apply:
        print(json.dumps(plan, indent=2, ensure_ascii=False))
        return 0

    payload = json.dumps(plan)
    res = ak_run(f"""
import json
from authentik.core.models import Application
from authentik.providers.oauth2.models import OAuth2Provider

spec = json.loads({payload!r})
app_del, _ = Application.objects.filter(slug=spec["slug"]).delete()
prov_del, _ = OAuth2Provider.objects.filter(name=spec["provider_name"]).delete()
print("OIDC_RESULT_JSON:" + json.dumps({{"ok": True, "slug": spec["slug"], "app_deleted": app_del, "provider_deleted": prov_del}}))
""")
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
