from __future__ import annotations

from typing import Any
from uuid import UUID

from app.models import AuditEvent
from sqlalchemy.ext.asyncio import AsyncSession


async def record_audit_event(
    session: AsyncSession,
    *,
    event_type: str,
    document_id: UUID | None,
    event_data: dict[str, Any],
) -> AuditEvent:
    """Adiciona um evento de auditoria à mesma transação da triagem."""
    event = AuditEvent(
        document_id=document_id,
        event_type=event_type,
        event_data=event_data,
    )

    session.add(event)
    return event
