import asyncio
from decimal import Decimal
from uuid import UUID

from app.db import Base
from app.models import AuditEvent, TriageDocument
from app.schemas import ExtractedDocumentData, Finding, Severity
from app.services.persistence import calculate_document_hash, save_triage
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool


def run_async(coroutine):
    """Executa uma função assíncrona em um teste síncrono."""
    return asyncio.run(coroutine)


def build_test_database():
    """Cria um banco SQLite isolado em memória para cada teste."""
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    session_factory = async_sessionmaker(
        bind=engine,
        expire_on_commit=False,
    )

    return engine, session_factory


def build_document_data() -> ExtractedDocumentData:
    return ExtractedDocumentData(
        document_type="NF-e (XML)",
        issuer_cnpj="11222333000181",
        issuer_name="Papelaria Exemplo LTDA",
        issue_date=None,
        total_amount=Decimal("249.90"),
        expense_category="Mercadorias / Insumos",
    )


def build_findings() -> list[Finding]:
    return [
        Finding(
            code="COMPETENCIA_DIVERGENTE",
            severity=Severity.WARNING,
            message="Competência divergente.",
        )
    ]


def test_calculate_document_hash_is_deterministic():
    content = b"documento de teste"

    first_hash = calculate_document_hash(content)
    second_hash = calculate_document_hash(content)

    assert first_hash == second_hash
    assert len(first_hash) == 64
    assert first_hash != calculate_document_hash(b"outro documento")


def test_save_triage_creates_document_and_audit_event():
    async def scenario():
        engine, session_factory = build_test_database()

        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)

        async with session_factory() as session:
            document, was_reused = await save_triage(
                session,
                content=b"xml-original",
                filename="documento.xml",
                status="APROVADO",
                extraction_method="xml_deterministico",
                data=build_document_data(),
                findings=[],
                recommended_action="Encaminhar para o ERP.",
            )

            assert isinstance(document.id, UUID)
            assert document.filename == "documento.xml"
            assert document.status == "APROVADO"
            assert was_reused is False

            stored_document = await session.get(
                TriageDocument,
                document.id,
            )
            stored_events = (await session.execute(AuditEvent.__table__.select())).all()

            assert stored_document is not None
            assert stored_document.idempotency_key == calculate_document_hash(b"xml-original")
            assert len(stored_events) == 1
            assert stored_events[0].event_type == "TRIAGEM_CONCLUIDA"

        await engine.dispose()

    run_async(scenario())


def test_save_triage_reuses_existing_document_and_records_audit_event():
    async def scenario():
        engine, session_factory = build_test_database()

        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)

        async with session_factory() as session:
            first_document, first_reused = await save_triage(
                session,
                content=b"xml-duplicado",
                filename="primeiro.xml",
                status="APROVADO",
                extraction_method="xml_deterministico",
                data=build_document_data(),
                findings=build_findings(),
                recommended_action="Encaminhar para o ERP.",
            )

            second_document, second_reused = await save_triage(
                session,
                content=b"xml-duplicado",
                filename="segundo.xml",
                status="APROVADO",
                extraction_method="xml_deterministico",
                data=build_document_data(),
                findings=build_findings(),
                recommended_action="Encaminhar para o ERP.",
            )

            assert first_reused is False
            assert second_reused is True
            assert second_document.id == first_document.id
            assert second_document.filename == "primeiro.xml"

            events = (await session.execute(AuditEvent.__table__.select().order_by(AuditEvent.created_at))).all()

            assert len(events) == 2
            assert events[0].event_type == "TRIAGEM_CONCLUIDA"
            assert events[1].event_type == "TRIAGEM_REUTILIZADA"
            assert events[1].document_id == first_document.id

        await engine.dispose()

    run_async(scenario())
