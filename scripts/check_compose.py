"""Check Compose service boundaries without starting containers or printing secrets."""

import json
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# Release archives place the application beside scripts/.
if (ROOT / "src/compose.yaml").is_file():
    ROOT = ROOT / "src"


def render(files, expected, *, env_file=".env.example", profile=None, **settings):
    command = ["docker", "compose", "--env-file", env_file]
    for path in files:
        command.extend(["-f", path])
    if profile:
        command.extend(["--profile", profile])
    env = {k: os.environ[k] for k in ("PATH", "HOME", "DOCKER_CONFIG") if k in os.environ}
    result = subprocess.check_output(
        [*command, "config", "--format", "json"], cwd=ROOT, env={**env, **settings}
    )
    model = json.loads(result)
    assert set(model["services"]) == set(expected.split()), files
    for name, target in (("nginx", "public"), ("gateway", "admin")):
        if name in model["services"]:
            build = model["services"][name]["build"]
            assert build["dockerfile"] == "nginx/Dockerfile" and build["target"] == target, files
    return model


def published(model):
    return {
        (name, port["host_ip"], str(port["published"]))
        for name, service in model["services"].items()
        for port in service.get("ports", [])
    }


def assert_subjects(model, expected):
    envs = {k: v["environment"] for k, v in model["services"].items()}
    for name in ("backend", "ai"):
        assert envs[name]["V2_DISCIPLINES"].split(",") == expected
    assert envs["data-update"]["FACULTY_SCHEDULE_SUBJECTS"].split(",") == expected
    specs = json.loads((ROOT / "backend/internal/subjects/subjects.json").read_bytes())
    for spec in specs:
        prefix = spec["prefix"]
        assert envs["ai"][prefix + "_VECTOR_SYNC_ENABLED"] == str(spec["vectorDefault"]).lower()
        if spec["id"] != "cs":
            for suffix in ("_MYSQL_USER", "_MYSQL_PASSWORD"):
                assert prefix + suffix in envs["data-update"]


def main():
    stack = "backend ai data-update nginx"
    local = render(["compose.yaml"], stack + " mysql redis")
    assert_subjects(local, ["cs", "math", "microelectronics", "bio"])
    assert published(local) == {("nginx", "127.0.0.1", "8080")}
    assert set(local["services"]["backend"]["depends_on"]) == {"mysql", "redis"}
    dev = render(["compose.dev.yaml"], "mysql redis")
    collector = render(["compose.dev.yaml"], "mysql redis data-update", profile="collect")
    assert collector["services"]["data-update"]["command"] == ["status"]
    assert dev["services"]["mysql"]["volumes"] == local["services"]["mysql"]["volumes"]
    assert dev["volumes"]["mysql_data"]["name"] != local["volumes"]["mysql_data"]["name"]
    assert dev["networks"]["jiaoliu_net"]["name"] != local["networks"]["jiaoliu_net"]["name"]
    assert dev["name"] == "jiaoliu-dev" and dev["name"] != local["name"]
    assert published(dev) == {("mysql", "127.0.0.1", "3307"), ("redis", "127.0.0.1", "6379")}
    render(
        ["compose.yaml", "compose.mail.yaml"], stack + " mysql redis mail-worker mailpit",
        profile="capture", MAIL_DSN="test", MAIL_KEYS="test",
    )
    admin = render(
        ["compose.admin.yaml", "compose.admin.local.yaml"], "admin gateway sessions",
        env_file=".env.admin.example", SESSION_PASSWORD="test", ADMIN_KEY="test", MAIL_KEYS="test",
    )
    assert published(admin) == {("gateway", "127.0.0.1", "8081")}
    app = render(
        ["compose.app.yaml", "compose.mail.yaml", "deploy/app.yaml"], stack + " mail-worker",
        env_file="deploy/app.env.example", JWT_SECRET="test", INTERNAL_API_TOKEN="test",
        REDIS_PASSWORD="test", AI_MYSQL_PASSWORD="test", IMPORT_MYSQL_PASSWORD="test",
    )
    assert_subjects(app, ["cs", "math"])
    assert app["services"]["backend"]["environment"]["LEGACY_API_ENABLED"] == "false"
    assert published(app) == {("nginx", "192.0.2.10", "443")}
    ops = render(
        ["compose.admin.yaml", "deploy/admin.yaml"], "admin gateway",
        env_file="deploy/admin.env.example", ADMIN_KEY="test",
    )
    assert published(ops) == {("gateway", "10.8.0.1", "443")}
    assert ops["services"]["admin"]["environment"]["ADMIN_REDIS_URL"].startswith("rediss://")
    assert "application" not in ops["networks"]


if __name__ == "__main__":
    main()
