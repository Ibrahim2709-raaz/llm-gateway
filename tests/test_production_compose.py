from pathlib import Path

import yaml

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def test_small_server_compose_exposes_only_https_proxy() -> None:
    config = yaml.safe_load((PROJECT_ROOT / "compose.production.yaml").read_text())
    services = config["services"]

    assert services["caddy"]["ports"] == ["80:80", "443:443", "443:443/udp"]
    assert all("ports" not in services[name] for name in services if name != "caddy")
    assert services["grafana"]["environment"]["GF_AUTH_ANONYMOUS_ENABLED"] == "false"
    assert services["gateway"]["env_file"][0]["path"] == ".env.production"


def test_domain_proxy_keeps_operations_behind_authentication() -> None:
    caddyfile = (PROJECT_ROOT / "deploy" / "Caddyfile").read_text()

    assert "{$PORTAL_DOMAIN}" in caddyfile
    assert "{$API_DOMAIN}" in caddyfile
    assert "{$OPS_DOMAIN}" in caddyfile
    assert "basic_auth" in caddyfile
    assert "reverse_proxy grafana:3000" in caddyfile
