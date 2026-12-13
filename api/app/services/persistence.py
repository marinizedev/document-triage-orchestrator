from __future__ import annotations

from datetime import datetime, time
from hashlib import sha256

from app.models import TriageDocument
from app.schemas import ExtractedDocumentData, Finding
from app.services.audit import record_audit_event
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession


def calculate_document_hash(content: bytes) -> str:
    """Calcula o SHA-256 do conteúdo original do documento."""
    return sha256(content).hexdigest()


async def save_triage(
    session: AsyncSession,
    *,
    content: bytes,
    filename: str,
    status: str,
    extraction_method: str,
    data: ExtractedDocumentData,
    findings: list[Finding],
    recommended_action: str,
) -> tuple[TriageDocument, bool]:
    """Salva uma triagem e informa se o registro já existia.

    Retorna:
        (registro, was_reused)

    `was_reused=True` significa que o mesmo arquivo já havia sido processado.
    """
    idempotency_key = calculate_document_hash(content)

    existing_result = await session.execute(
        select(TriageDocument).where(
            TriageDocument.idempotency_key == idempotency_key,
        )
    )
    existing = existing_result.scalar_one_or_none()

    if existing is not None:
        await record_audit_event(
            session,
            event_type="TRIAGEM_REUTILIZADA",
            document_id=existing.id,
            event_data={
                "filename": filename,
                "idempotency_key": idempotency_key,
                "status": existing.status,
                "reason": "documento_ja_processado",
            },
        )
        await session.commit()

        return existing, True

    issue_datetime = None
    if data.issue_date is not None:
        issue_datetime = datetime.combine(data.issue_date, time.min)

    document = TriageDocument(
        idempotency_key=idempotency_key,
        filename=filename,
        document_type=data.document_type,
        status=status,
        extraction_method=extraction_method,
        issuer_cnpj=data.issuer_cnpj,
        issuer_name=data.issuer_name,
        issue_date=issue_datetime,
        total_amount=data.total_amount,
        findings=[finding.model_dump(mode="json") for finding in findings],
        recommended_action=recommended_action,
    )

    session.add(document)

    await session.flush()

    await record_audit_event(
        session,
        event_type="TRIAGEM_CONCLUIDA",
        document_id=document.id,
        event_data={
            "filename": filename,
            "idempotency_key": idempotency_key,
            "status": status,
            "extraction_method": extraction_method,
            "finding_codes": [finding.code for finding in findings],
        },
    )

    try:
        await session.commit()
    except IntegrityError:
        # Duas requisições simultâneas podem tentar salvar o mesmo hash.
        # Nesse caso, a restrição UNIQUE do banco protege a idempotência.
        await session.rollback()

        existing_result = await session.execute(
            select(TriageDocument).where(
                TriageDocument.idempotency_key == idempotency_key,
            )
        )
        existing = existing_result.scalar_one()

        await record_audit_event(
            session,
            event_type="TRIAGEM_REUTILIZADA",
            document_id=existing.id,
            event_data={
                "filename": filename,
                "idempotency_key": idempotency_key,
                "status": existing.status,
                "reason": "concorrencia_idempotente",
            },
        )
        await session.commit()

        return existing, True

    await session.refresh(document)
    return document, False
