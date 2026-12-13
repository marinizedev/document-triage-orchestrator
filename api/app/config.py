"""Configuração lida do ambiente a cada chamada.

Ler no momento do uso (em vez de congelar na importação) permite que os testes
alterem o ambiente com `monkeypatch` sem recarregar módulos.
"""

from __future__ import annotations

import os

DEFAULT_MAX_UPLOAD_MB = 10
DEFAULT_GEMINI_MODEL = "gemini-2.5-flash"


def _int_env(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    return value if value > 0 else default


def max_upload_bytes() -> int:
    return _int_env("MAX_UPLOAD_MB", DEFAULT_MAX_UPLOAD_MB) * 1024 * 1024


def gemini_api_key() -> str:
    return os.getenv("GEMINI_API_KEY", "").strip()


def gemini_model() -> str:
    return os.getenv("GEMINI_MODEL", "").strip() or DEFAULT_GEMINI_MODEL


def service_api_key() -> str:
    """Chave que o n8n deve enviar em `X-API-Key`. Vazia = autenticação desligada."""
    return os.getenv("API_KEY", "").strip()


def database_url() -> str:
    """Retorna a URL assíncrona do PostgreSQL.

    Em desenvolvimento local, o SQLite pode ser usado nos testes quando
    DATABASE_URL não estiver configurada.
    """
    return os.getenv(
        "DATABASE_URL",
        "sqlite+aiosqlite:///./triage_test.db",
    )


def database_echo() -> bool:
    """Ativa o log SQL quando DATABASE_ECHO=true."""
    return os.getenv("DATABASE_ECHO", "false").lower() == "true"
