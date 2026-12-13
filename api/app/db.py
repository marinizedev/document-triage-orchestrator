from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator

from app.config import database_echo, database_url
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """Classe-base dos modelos persistidos."""


engine: AsyncEngine = create_async_engine(
    database_url(),
    echo=database_echo(),
    pool_pre_ping=True,
)

SessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
)

_tables_lock = asyncio.Lock()
_tables_ready = False


async def create_tables() -> None:
    """Cria as tabelas caso ainda não existam."""
    global _tables_ready

    if _tables_ready:
        return

    async with _tables_lock:
        if _tables_ready:
            return

        # Import local para evitar import circular:
        # models.py importa Base deste módulo.
        from app.models import AuditEvent, TriageDocument  # noqa: F401

        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)

        _tables_ready = True


async def get_session() -> AsyncGenerator[AsyncSession, None]:
    """Fornece uma sessão de banco para cada requisição."""
    await create_tables()

    async with SessionLocal() as session:
        yield session


async def check_database() -> bool:
    """Verifica se o banco está respondendo."""
    try:
        async with engine.connect() as connection:
            await connection.exec_driver_sql("SELECT 1")
        return True
    except Exception:
        return False


async def close_database() -> None:
    """Libera o pool de conexões durante o desligamento da API."""
    global _tables_ready

    await engine.dispose()
    _tables_ready = False
