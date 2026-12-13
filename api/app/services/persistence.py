from __future__ import annotations

from datetime import datetime, time
from hashlib import sha256

from app.models import TriageDocument
from app.schemas import ExtractedDocumentData, Finding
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

        return existing, True

    await session.refresh(document)
    return document, False
