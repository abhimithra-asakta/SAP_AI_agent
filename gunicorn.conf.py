"""Gunicorn settings. Gunicorn needs Linux, so on Windows it runs in Docker (docker compose up)."""
import os
from urllib.parse import urlsplit, urlunsplit

from dotenv import find_dotenv, load_dotenv

bind = os.environ.get("BIND", "0.0.0.0:8000")
worker_class = "uvicorn_worker.UvicornWorker"
# Keep this at 1: conversations live in the process's memory (MemorySaver in agent/graph.py), so with more
# workers a follow-up could reach one that never saw the chat. Questions still run in parallel, on threads.
workers = 1
timeout = 180                    # the search and voice models load before the worker is ready
graceful_timeout = 60            # let answers in progress finish on shutdown
accesslog = "-"

# In a container "localhost" is the container itself: point the database URL at the host machine instead.
load_dotenv(find_dotenv(usecwd=True))
_host = os.environ.get("DB_HOST_OVERRIDE")
_url = urlsplit(os.environ.get("DATABASE_URL", ""))
if _host and _url.hostname in ("localhost", "127.0.0.1", "::1"):
    _login = _url.netloc.rpartition("@")[0]
    _netloc = f"{_login}@{_host}" if _login else _host
    os.environ["DATABASE_URL"] = urlunsplit(_url._replace(netloc=f"{_netloc}:{_url.port or 5432}"))
