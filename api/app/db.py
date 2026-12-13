from __future__ import annotations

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


async def get_session() -> AsyncGenerator[AsyncSession, None]:
    """Fornece uma sessão de banco para cada requisição."""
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
    await engine.dispose()
