from __future__ import annotations

from app.db import Base, engine
from app.models import TriageDocument  # noqa: F401


async def create_tables() -> None:
    """Cria as tabelas caso ainda não existam.

    Em produção, o ideal é substituir isso por Alembic.
    Nesta primeira etapa, usamos create_all para manter o projeto simples.
    """
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
