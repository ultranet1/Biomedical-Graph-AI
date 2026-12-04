import os
from pathlib import Path

env = os.environ.get
BASE_DIR = Path(__file__).resolve().parent.parent

DEBUG = env("DJANGO_DEBUG", "false").lower() in ("1", "true", "yes")
SECRET_KEY = env("DJANGO_SECRET_KEY") or ("dev-only-key" if DEBUG else None)
if not SECRET_KEY:
    raise RuntimeError("Set DJANGO_SECRET_KEY (setup.sh writes one to .env)")

ALLOWED_HOSTS = [h.strip() for h in env("DJANGO_ALLOWED_HOSTS", "").split(",") if h.strip()]
ALLOWED_HOSTS += ["localhost", "127.0.0.1", "backend"]  # healthcheck and nginx

INSTALLED_APPS = ["clinical"]
MIDDLEWARE = ["django.middleware.security.SecurityMiddleware", "django.middleware.common.CommonMiddleware"]
ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
DATABASES = {}  # everything lives in Neo4j
USE_TZ = True

NEO4J = {
    "URI": env("NEO4J_URI", "bolt://localhost:7687"),
    "USERNAME": env("NEO4J_USERNAME", "neo4j"),
    "PASSWORD": env("NEO4J_PASSWORD", ""),
    "DATABASE": env("NEO4J_DATABASE", "neo4j"),
}

LLM = {
    "BASE_URL": env("LLM_BASE_URL", "http://localhost:11434"),
    "MODEL": env("LLM_MODEL", "qwen2.5:3b"),  # empty = answer straight from the graph
    "TEMPERATURE": float(env("LLM_TEMPERATURE", "0.1")),
    "NUM_CTX": int(env("LLM_NUM_CTX", "8192")),
    "TIMEOUT": int(env("LLM_TIMEOUT", "180")),
    "MAX_ANSWER_TOKENS": int(env("LLM_MAX_ANSWER_TOKENS", "700")),
}

AGENT = {
    "MAX_STEPS": int(env("AGENT_MAX_STEPS", "3")),
    "HISTORY_TURNS": int(env("AGENT_HISTORY_TURNS", "4")),
    "MAX_MESSAGE_CHARS": 2000,
}

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {"handlers": ["console"], "level": env("LOG_LEVEL", "INFO")},
    "loggers": {"neo4j": {"level": "WARNING"}},
}
