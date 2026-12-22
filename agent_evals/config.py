"""All settings come from environment variables; nothing here is a secret."""
import json
import os
from pathlib import Path

PKG = Path(__file__).resolve().parent
ROOT = PKG.parent  # opera-expense-mcp


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, default)


# The stack under test. Offline evals create claims, so only a local stack is accepted.
BASE_URL = env("EVAL_BASE_URL", "http://127.0.0.1:8001/opera-services").rstrip("/")
DB_CONTAINER = env("EVAL_DB_CONTAINER", "opera-expense-db")
DB_NAME = env("EVAL_DB_NAME", "opera_expense_copy")
DB_USER = env("EVAL_DB_USER", "postgres")
BACKEND_DIR = Path(env("OPERA_BACKEND_DIR", str(ROOT.parent / "opera-backend")))
BACKEND_PYTHON = env("EVAL_BACKEND_PYTHON", str(BACKEND_DIR / ".python310" / "bin" / "python"))

DATASET_VERSION = env("EVAL_DATASET_VERSION", "v1")
DATASETS = PKG / "datasets"
RESULTS = PKG / "results"
BASELINES = PKG / "baselines"
THRESHOLDS = Path(env("EVAL_THRESHOLDS", str(PKG / "thresholds.json")))

# Pacing for the model provider's per-minute token limit.
PACE_SECONDS = float(env("EVAL_PACE_SECONDS", "12"))
RETRY_WAIT_SECONDS = float(env("EVAL_RETRY_WAIT_SECONDS", "45"))
MAX_INFRA_RETRIES = int(env("EVAL_MAX_INFRA_RETRIES", "3"))

# LLM-as-judge: off unless a key is supplied. Any OpenAI-compatible endpoint works.
JUDGE_URL = env("JUDGE_BASE_URL", "https://api.groq.com/openai/v1/chat/completions")
JUDGE_MODEL = env("JUDGE_MODEL", "openai/gpt-oss-120b")
JUDGE_KEY = env("JUDGE_API_KEY")

# Online evaluation.
ONLINE_SAMPLE_RATE = float(env("EVAL_ONLINE_SAMPLE_RATE", "0.25"))
ONLINE_RETENTION_DAYS = int(env("EVAL_ONLINE_RETENTION_DAYS", "30"))


def pricing() -> dict:
    """USD per million tokens, {model: [input, output]}. Empty unless configured: no guessed prices."""
    path = Path(env("EVAL_PRICING", str(PKG / "pricing.json")))
    return json.loads(path.read_text()) if path.exists() else {}


def require_local() -> None:
    if not any(host in BASE_URL for host in ("://127.0.0.1", "://localhost", "://[::1]")):
        raise SystemExit(f"Refusing to run: EVAL_BASE_URL must be a local stack, got {BASE_URL}")
