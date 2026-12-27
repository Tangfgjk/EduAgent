"""Exercise the production Compose network with disposable state and local images only."""

import argparse
from pathlib import Path
import secrets
import subprocess
import tempfile

import httpx
import yaml

ROOT = Path(__file__).resolve().parents[1]
DEPLOY = ROOT / "deploy/wenjin"


def run(image):
    name = "wenjin-qa-" + secrets.token_hex(5)
    config = yaml.safe_load((DEPLOY / "compose.production.yaml").read_text("utf8"))
    config["name"] = name
    services = config["services"]
    app, gateway, pg = (services[k] for k in ("app", "mcp-gateway", "postgres"))
    for svc in services.values():
        svc.pop("env_file")
        svc["restart"] = "no"
        svc.setdefault("healthcheck", {})["interval"] = "4s"
    pg["volumes"] = ["postgres_data:/var/lib/postgresql/data"]
    pg["environment"] = {"POSTGRES_PASSWORD": secrets.token_hex(24), "POSTGRES_DB": "wenjin"}
    app["env_file"] = str(DEPLOY / "app.env.example")
    app["environment"] = {"WENJIN_VERSION_CHECK_ENABLED": "false"}
    app["ports"] = ["127.0.0.1::8791"]
    app["networks"] = ["private", "sandbox"]
    config["networks"]["sandbox"] = {"internal": False}
    app["volumes"] = ["frontend_cache:/opt/guiziwenjin/web/.next/standalone/.next/cache"]
    app["tmpfs"].append("/opt/guiziwenjin/data:uid=10001,gid=10001,size=256m")
    gateway["volumes"] = []
    gateway["tmpfs"].append("/opt/guiziwenjin/data/system/mcp-oauth:uid=10001,gid=10001,size=16m")
    gateway["environment"].update(
        WENJIN_MCP_ISSUER="https://learn.example.org", WENJIN_MCP_STATE_KEY=secrets.token_hex(32)
    )
    for svc in (app, gateway):
        svc["image"] = image
        for path in ("wenjin", "wenjin_cli", "deploy/wenjin/container_entrypoint.py"):
            svc["volumes"].append(
                dict(
                    type="bind",
                    source=str(ROOT / path),
                    target=f"/opt/guiziwenjin/{path}",
                    read_only=True,
                )
            )
    app["command"] = ["python", "deploy/wenjin/container_entrypoint.py"]
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "compose.yaml"
        path.write_text(yaml.safe_dump(config), encoding="utf8")

        def compose(*args, capture=False):
            return subprocess.run(
                ["docker", "compose", "-p", name, "-f", str(path), "--profile", "mcp", *args],
                check=True,
                text=True,
                capture_output=capture,
            ).stdout

        try:
            compose("up", "--pull", "never", "--wait", "--wait-timeout", "110")
            addr = compose("port", "app", "8791", capture=True).strip()
            assert addr.startswith("127.0.0.1:")
            with httpx.Client(base_url="http://" + addr, trust_env=False) as client:
                for route in ("/healthz", "/readyz"):
                    response = client.get(route)
                    assert response.status_code == 200 and response.json()["persistent"]
                headers = {"Host": "learn.example.org"}
                assert (
                    client.get(
                        "/.well-known/oauth-authorization-server", headers=headers
                    ).status_code
                    == 200
                )
                assert client.post("/mcp", headers=headers).status_code == 401
                compose("pause", "app")
                try:
                    assert client.get("/readyz").status_code == 503
                    assert client.get("/healthz").status_code == 200
                finally:
                    compose("unpause", "app")
                assert client.get("/readyz").status_code == 200
                print("PASS: isolated gateway, OAuth discovery, upstream unavailable and recovery")
        except Exception:
            compose("logs", "--tail", "18", "app", "mcp-gateway")
            raise
        finally:
            compose("down", "-v", "--timeout", "5")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", default="guiziwenjin:v26-mcp")
    run(parser.parse_args().image)
