"""Exercise v2 only against the disposable CI schema, local model and Redis."""
import contextlib
import http.client
import os
from pathlib import Path
import re
import secrets
import socket
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(ROOT))

from database import test_micro

HOST = "127.0.0.1"


def port():
    with socket.socket() as sock:
        sock.bind((HOST, 0))
        return str(sock.getsockname()[1])


@contextlib.contextmanager
def server(command, cwd, env, number, probe):
    with subprocess.Popen(command, cwd=cwd, env=env, stdout=subprocess.DEVNULL) as process:
        try:
            for _ in range(150):
                if process.poll() is not None:
                    raise RuntimeError(f"{cwd.name} exited before readiness")
                with contextlib.closing(http.client.HTTPConnection(HOST, number, timeout=1)) as conn:
                    try:
                        conn.request("GET", probe)
                        if conn.getresponse().status == 200:
                            break
                    except OSError:
                        pass
                time.sleep(0.2)
            else:
                raise TimeoutError(f"{cwd.name} did not become ready")
            yield
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()


def seed_micro(dsn, tmp):
    # The only writable target is a loopback fixture with the expected mock snapshot.
    match = re.fullmatch(r"root:([a-zA-Z0-9_-]+)@tcp\(127\.0\.0\.1:(\d+)\)/jiaoliu", dsn)
    if not match or os.environ.get("OPS_DISPOSABLE") != "1":
        raise ValueError("A disposable loopback MySQL fixture is required")
    mysql = ["mysql", "--no-defaults", "--host=" + HOST, "--port=" + match[2],
             "--user=root", "--default-character-set=utf8mb4", "jiaoliu"]
    env = {"PATH": os.environ["PATH"], "MYSQL_PWD": match[1]}
    check = """SELECT COUNT(*)=1 AND MIN(snapshot_date)='2026-12-07'
        AND MIN(manifest->>'$.mock')='true' FROM faculty_snapshots"""
    if subprocess.check_output(mysql + ["-NBe", check], env=env).strip() != b"1":
        raise ValueError("Missing CI seed. Refusing to write fixture data")
    test_micro.fixture(tmp)
    sid, rows = test_micro.load(tmp)
    test_micro.insert(mysql, sid, rows, env=env)
    test_micro.verify(mysql, sid, rows, env=env)


def main():
    addr = os.environ["TEST_REDIS_ADDR"]
    if not re.fullmatch(r"127\.0\.0\.1:\d+", addr):
        raise ValueError("Use a disposable loopback Redis")
    dsn = os.environ["TEST_MYSQL_DSN"]
    base = {k: os.environ[k] for k in ("PATH", "HOME", "LANG", "CHROME_BIN", "NODE_PATH") if k in os.environ}
    with tempfile.TemporaryDirectory() as dirname, contextlib.ExitStack() as stack:
        tmp = Path(dirname)
        seed_micro(dsn, tmp)
        executable = tmp / "server"
        subprocess.run(["go", "build", "-o", executable, "./cmd/server"], cwd=ROOT / "backend", check=True)
        ai = port()
        test_env = dict(base, APP_ENV="test", INTERNAL_API_TOKEN=secrets.token_hex(24),
                        V2_DISCIPLINES="cs,microelectronics,bio", AI_SERVICE_PORT=ai)
        stack.enter_context(server([sys.executable, "-B", "tests/offline_server.py"], ROOT / "ai",
                                   dict(test_env, PYTHONPATH=str(ROOT / "ai")), ai, "/healthz"))
        web = port()
        origin = f"http://{HOST}:{web}"
        # Reserve a separate logical database for browser quotas and rate counters.
        backend = dict(test_env, MYSQL_DSN=dsn, REDIS_ADDR=addr, REDIS_DB="1",
                       REDIS_PASSWORD=os.environ["TEST_REDIS_PASSWORD"],
                       BACKEND_HOST=HOST, BACKEND_PORT=web, AI_SERVICE_URL=f"http://{HOST}:{ai}",
                       LEGACY_API_ENABLED="false", AI_QUOTA_TIER1_DAILY="20",
                       APP_PUBLIC_ORIGIN=origin, ALLOWED_HOSTS=f"{HOST}:{web}", ALLOWED_ORIGINS=origin)
        stack.enter_context(server([executable], ROOT / "backend", backend, web, "/readyz"))
        with contextlib.closing(http.client.HTTPConnection(HOST, web, timeout=3)) as conn:
            conn.request("GET", "/api/v1/health")
            if conn.getresponse().status != 404:
                raise RuntimeError("Legacy API is still mounted")
        for script in ("v2-quota.cjs", "v2-smoke.cjs", "micro-smoke.cjs"):
            subprocess.run(["node", script], cwd=ROOT / "frontend", timeout=90, check=True,
                           env=dict(base, JL_LOCAL_MODEL="1", JL_TEST_URL=origin + "/"))


if __name__ == "__main__":
    main()
