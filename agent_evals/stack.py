"""Talking to the stack under test: HTTP as the demo user, SQL on the local database, and an
optional second backend instance with different settings (fault injection, model comparison)."""
import base64
import json
import os
import re
import subprocess
import time
from datetime import date, timedelta
from typing import Any, Dict, Optional

import requests
from passlib.hash import argon2

from . import config

_LOCAL_DB = re.compile(r"@(127\.0\.0\.1|localhost):\d+/")


def sql(query: str, write: bool = False) -> str:
    """Run SQL in the local database container. Read-only unless write=True."""
    if config.DB_NAME != "opera_expense_copy":
        raise SystemExit("Refusing to touch any database except the local copy opera_expense_copy.")
    script = ("BEGIN;\n" if write else "BEGIN READ ONLY;\n") + query.rstrip().rstrip(";") + ";\nCOMMIT;"
    out = subprocess.run(
        ["podman", "exec", "-i", config.DB_CONTAINER, "psql", "-U", config.DB_USER, "-d", config.DB_NAME,
         "-tA", "-v", "ON_ERROR_STOP=1", "-q"],
        input=script, capture_output=True, text=True, timeout=120)
    if out.returncode != 0:
        raise RuntimeError(f"SQL failed: {out.stderr.strip()[:300]}")
    return "\n".join(line for line in out.stdout.splitlines() if line not in ("BEGIN", "COMMIT"))


def rows(query: str) -> list:
    """Rows of a SELECT as dicts (the query must return one json object per row via row_to_json)."""
    text = sql(f"SELECT row_to_json(t) FROM ({query}) t")
    return [json.loads(line) for line in text.splitlines() if line.strip().startswith("{")]


def lit(value: Any) -> str:
    """A SQL string literal for a value the harness controls."""
    return "'" + str(value).replace("'", "''") + "'"


def env_file(path) -> Dict[str, str]:
    values = {}
    for line in path.read_text().splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip().strip("\"'")
    return values


def demo_credentials() -> Dict[str, str]:
    return env_file(config.ROOT / ".env")


class _Session(requests.Session):
    """Signs in again by itself when the access token expires during a long evaluation."""
    base = ""

    def request(self, method, url, **kwargs):
        response = super().request(method, url, **kwargs)
        if response.status_code in (401, 403) and getattr(self, "_relogin", True):
            self._relogin = False
            try:
                fresh = _sign_in(self.base, _Session)
                self.headers.update({k: fresh.headers[k] for k in ("x-app-token", "Authorization")})
            finally:
                self._relogin = True
            response = super().request(method, url, **kwargs)
        return response


def login(base: Optional[str] = None) -> requests.Session:
    """Sign in as the demo hub in-charge, exactly as the web app does."""
    return _sign_in(base or config.BASE_URL, _Session)


def _sign_in(base: str, session_class) -> requests.Session:
    creds = demo_credentials()
    user = creds["DEMO_USER"]
    header = base64.b64encode(json.dumps(
        {"app_version": "1.0", "website_url": "https://opera.bscxpress.com", "client": "web"}).encode()).decode()
    session = session_class()
    session.base = base
    token = session.get(f"{base}/v1/iam/app-token/fetch-app-token", headers={"data": header}, timeout=30).json()["token"]
    session.headers.update({"x-app-token": token, "originated_by": "opera_backend"})
    hashed = argon2.using(salt=user.encode(), memory_cost=16, time_cost=2, parallelism=1,
                          digest_size=16).hash(creds["DEMO_USER_PASSWORD"])
    body = session.post(f"{base}/v1/iam/token/login", timeout=60, json={
        "user_name": base64.b64encode(user.encode()).decode(), "password": hashed,
        "app_name": "Opera App", "client": "web"}).json()
    access = next((v for v in body.values() if isinstance(v, str) and v.startswith("eyJ")), None)
    if not access:
        raise SystemExit("Demo login failed. Is the local backend running?")
    session.headers["Authorization"] = f"Bearer {access}"
    return session


def agent_api(base: Optional[str] = None) -> str:
    return f"{base or config.BASE_URL}/v4/opera/expense-agent"


def demo_identity() -> str:
    user = demo_credentials()["DEMO_USER"]
    return sql(f"SELECT email FROM iam_users WHERE user_name = {lit(user)} LIMIT 1").strip()


def service_env() -> Dict[str, str]:
    """The settings run-demo.sh uses: bills stay in a local folder and the model key comes from the backend."""
    env = {**os.environ, **env_file(config.ROOT / ".env")}
    env.setdefault("EXPENSE_AGENT_LOCAL_STORAGE_DIR", str(config.ROOT / "local_bills"))
    if not env.get("GROQ_API_KEY"):
        backend_env = config.BACKEND_DIR / "src/app/environments" / f".env.{env.get('profile', 'dev').lower()}"
        env["GROQ_API_KEY"] = env_file(backend_env).get("GROQ_API_KEY", "")
    return env


class Instance:
    """A second agent service and backend on other ports with extra environment settings, using the
    same local database. Used to break things on purpose without touching the main stack."""

    def __init__(self, overrides: Dict[str, str], port: int = 8002):
        self.overrides, self.port, self.procs = overrides, port, []
        self.agent_port = port + 1000
        self.base = f"http://127.0.0.1:{port}/opera-services"

    def _start(self, command, cwd, env):
        self.procs.append(subprocess.Popen(
            command, cwd=str(cwd), env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))

    @staticmethod
    def _wait(url: str) -> bool:
        for _ in range(90):
            try:
                requests.get(url, timeout=2)
                return True
            except requests.RequestException:
                time.sleep(2)
        return False

    def __enter__(self):
        agent = f"http://127.0.0.1:{self.agent_port}"
        env = {**service_env(), "MCP_PORT": str(self.agent_port), "EXPENSE_AGENT_URL": agent,
               "EXPENSE_AGENT_MCP_URL": f"{agent}/mcp",
               "OPERA_BACKEND_URL": f"{self.base}/v4/opera/expense-agent/internal", **self.overrides}
        if not _LOCAL_DB.search(env.get("OPERA_DB_URL", "")):
            raise SystemExit("Refusing to start a test instance: OPERA_DB_URL is not a local database.")
        self._start([str(config.ROOT / ".venv/bin/python"), "server.py"], config.ROOT, env)
        self._start([config.BACKEND_PYTHON, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1",
                     "--port", str(self.port)], config.BACKEND_DIR / "src", env)
        if self._wait(f"{agent}/health") and self._wait(f"{self.base}/v1/iam/app-token/fetch-app-token"):
            return self
        self.__exit__()
        raise SystemExit("The test instance did not start.")

    def __exit__(self, *exc):
        for proc in self.procs:
            proc.terminate()
        for proc in self.procs:
            try:
                proc.wait(timeout=20)
            except subprocess.TimeoutExpired:
                proc.kill()


_TOKEN = re.compile(r"\{(today|month|last_month|this_month|this_year|last_month_year|year)([+-]\d+)?\}")


def resolve(value: Any, today: Optional[date] = None) -> Any:
    """Fill date placeholders such as {today-10} or {last_month} so cases never go stale."""
    today = today or date.today()
    if isinstance(value, dict):
        return {k: resolve(v, today) for k, v in value.items()}
    if isinstance(value, list):
        return [resolve(v, today) for v in value]
    if not isinstance(value, str):
        return value
    last = today.replace(day=1) - timedelta(days=1)

    def fill(match):
        name, offset = match.group(1), int(match.group(2) or 0)
        if name == "today":
            return (today + timedelta(days=offset)).isoformat()
        return str({"month": today.month, "this_month": today.month, "last_month": last.month,
                    "this_year": today.year, "year": today.year, "last_month_year": last.year}[name])

    filled = _TOKEN.sub(fill, value)
    # A placeholder that makes the whole value a number stays a number.
    return int(filled) if re.fullmatch(r"\d{1,4}", filled) and _TOKEN.fullmatch(value) else filled
