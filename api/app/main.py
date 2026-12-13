from __future__ import annotations

import time
import uuid
from uuid import UUID

from app.config import max_upload_bytes, service_api_key
from app.database_init import create_tables
from app.db import check_database, close_database, get_session
from app.errors import (
    DocumentNotFound,
    DocumentTriageError,
    EmptyFile,
    FileTooLarge,
    Unauthorized,
    UnexpectedExtractionError,
    UnsupportedFileType,
)
from app.logging_config import configure_logging, get_logger, request_id_ctx
from app.schemas import (
    Finding,
    IssuerQualityResponse,
    MonthlyVolumeResponse,
    StatusSummaryResponse,
    TriageHistoryResponse,
    TriageListResponse,
    TriageResponse,
    TriageStatus,
)
from app.services.extractor import detect_kind, extract_from_pdf, extract_from_xml
from app.services.persistence import save_triage
from app.services.validator import validate_document
from fastapi import Depends, FastAPI, File, Form, Header, Query, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import Request

APP_VERSION = "1.1.0"
COMPETENCE_PATTERN = r"^\d{4}-(0[1-9]|1[0-2])$"

configure_logging()
log = get_logger("triage.api")

app = FastAPI(
    title="Document Triage Orchestrator API",
    description=(
        "API de extração híbrida (determinística + IA) e validação fiscal para " "orquestração de documentos."
    ),
    version=APP_VERSION,
)


@app.on_event("startup")
async def startup_event() -> None:
    """Inicializa a estrutura mínima do banco ao subir a API."""
    await create_tables()
    log.info("database_initialized")


@app.on_event("shutdown")
async def shutdown_event() -> None:
    """Libera as conexões do banco ao desligar a API."""
    await close_database()
    log.info("database_closed")


# --------------------------------------------------------------------------- #
# Infra transversal
# --------------------------------------------------------------------------- #
def _problem(
    request: Request,
    status: int,
    code: str,
    title: str,
    detail: str,
    errors: list | None = None,
) -> JSONResponse:
    """Resposta no padrão RFC 9457 (Problem Details)."""
    body = {
        "type": f"https://api.document-triage/errors/{code.lower()}",
        "title": title,
        "status": status,
        "code": code,
        "detail": detail,
        "request_id": getattr(request.state, "request_id", None),
    }
    if errors:
        body["errors"] = errors
    return JSONResponse(status_code=status, content=body, media_type="application/problem+json")


@app.middleware("http")
async def request_context(request: Request, call_next):
    request_id = request.headers.get("X-Request-ID") or uuid.uuid4().hex[:12]
    request.state.request_id = request_id
    token = request_id_ctx.set(request_id)
    started = time.perf_counter()
    try:
        response = await call_next(request)
    finally:
        elapsed_ms = round((time.perf_counter() - started) * 1000, 1)
        log.info(
            "request_finished",
            extra={
                "extra_fields": {
                    "method": request.method,
                    "path": request.url.path,
                    "duration_ms": elapsed_ms,
                }
            },
        )
        request_id_ctx.reset(token)
    response.headers["X-Request-ID"] = request_id
    return response


@app.exception_handler(DocumentTriageError)
async def handle_domain_error(request: Request, exc: DocumentTriageError) -> JSONResponse:
    log.warning(
        "domain_error",
        extra={"extra_fields": {"code": exc.code, "detail": exc.detail}},
    )
    return _problem(request, exc.http_status, exc.code, exc.title, exc.detail)


@app.exception_handler(RequestValidationError)
async def handle_validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    return _problem(
        request,
        422,
        "VALIDACAO_FALHOU",
        "Dados de entrada inválidos",
        "Um ou mais parâmetros não atendem ao contrato da API.",
        errors=exc.errors(),
    )


@app.exception_handler(Exception)
async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
    log.exception("unhandled_error")
    return _problem(
        request,
        500,
        "ERRO_INTERNO",
        "Erro interno ao processar o documento",
        "Falha inesperada. Use o request_id para localizar o evento nos logs.",
    )


async def require_api_key(x_api_key: str | None = Header(default=None)) -> None:
    """Autentica o chamador quando `API_KEY` está configurada (off por padrão)."""
    expected = service_api_key()
    if expected and x_api_key != expected:
        raise Unauthorized("Informe a chave de serviço no cabeçalho X-API-Key.")


def document_to_history_response(document) -> TriageHistoryResponse:
    """Converte o modelo SQLAlchemy em resposta pública da API."""
    return TriageHistoryResponse(
        document_id=document.id,
        filename=document.filename,
        document_type=document.document_type,
        status=document.status,
        extraction_method=document.extraction_method,
        issuer_cnpj=document.issuer_cnpj,
        issuer_name=document.issuer_name,
        issue_date=document.issue_date.date() if document.issue_date is not None else None,
        total_amount=document.total_amount,
        findings=[Finding.model_validate(item) for item in document.findings],
        recommended_action=document.recommended_action,
        created_at=document.created_at,
    )


# --------------------------------------------------------------------------- #
# Endpoints
# --------------------------------------------------------------------------- #
@app.get("/health", summary="Liveness probe")
def health_check() -> dict:
    return {"status": "ok", "service": "triage-api", "version": APP_VERSION}


@app.get("/ready", summary="Readiness probe")
async def readiness_check() -> dict:
    """Verifica se a API e o PostgreSQL estão prontos."""
    database_ready = await check_database()

    if not database_ready:
        return {
            "status": "not_ready",
            "dependencies": {
                "postgres": "unavailable",
            },
        }

    return {
        "status": "ready",
        "dependencies": {
            "postgres": "available",
        },
    }


@app.post(
    "/triage/document",
    response_model=TriageResponse,
    summary="Classifica um documento fiscal (XML de NF-e ou PDF)",
    responses={
        401: {"description": "Chave de serviço ausente ou inválida"},
        413: {"description": "Arquivo maior que o limite configurado"},
        415: {"description": "Conteúdo não reconhecido como XML ou PDF"},
        422: {"description": "Documento ilegível ou entrada inválida"},
    },
)
async def triage_document(
    file: UploadFile = File(...),
    expected_competence: str | None = Form(
        default=None,
        description="Competência esperada no formato YYYY-MM",
        pattern=COMPETENCE_PATTERN,
    ),
    _: None = Depends(require_api_key),
    session: AsyncSession = Depends(get_session),
) -> TriageResponse:
    filename = file.filename or "documento_sem_nome"
    limit = max_upload_bytes()

    # Lê no máximo limit+1 bytes: o suficiente para detectar excesso sem
    # carregar um arquivo gigante na memória.
    content = await file.read(limit + 1)
    if not content:
        raise EmptyFile("O arquivo enviado está vazio.")
    if len(content) > limit:
        raise FileTooLarge(f"O arquivo excede o limite de {limit // (1024 * 1024)} MB.")
    kind = detect_kind(content)
    if kind is None:
        raise UnsupportedFileType("Conteúdo não reconhecido como XML ou PDF. Verifique o arquivo enviado.")

    try:
        if kind == "xml":
            data, method, readable = extract_from_xml(content)
        else:
            data, method, readable = await extract_from_pdf(content)
    except DocumentTriageError:
        raise
    except Exception as exc:
        log.exception("extraction_failed")
        raise UnexpectedExtractionError(f"Falha na extração: {type(exc).__name__}") from exc

    status, findings, action = validate_document(data, expected_competence, readable)

    persisted_document, was_reused = await save_triage(
        session,
        content=content,
        filename=filename,
        status=status.value,
        extraction_method=method.value,
        data=data,
        findings=findings,
        recommended_action=action,
    )

    log.info(
        "triage_completed",
        extra={
            "extra_fields": {
                "filename": filename,
                "kind": kind,
                "status": status.value,
                "extraction_method": method.value,
                "finding_codes": [f.code for f in findings],
                "document_id": str(persisted_document.id),
                "was_reused": was_reused,
                "event_type": "TRIAGEM_REUTILIZADA" if was_reused else "TRIAGEM_CONCLUIDA",
            }
        },
    )

    return TriageResponse(
        document_id=persisted_document.id,
        filename=filename,
        status=status,
        extraction_method=method,
        extracted_data=data,
        findings=findings,
        validation_issues=[f.message for f in findings],
        recommended_action=action,
    )


@app.get(
    "/analytics/summary",
    response_model=list[StatusSummaryResponse],
    summary="Consulta o resumo analítico por status",
)
async def analytics_summary(
    session: AsyncSession = Depends(get_session),
) -> list[StatusSummaryResponse]:
    """Retorna quantidade e valores agrupados por status."""
    result = await session.execute(
        text(
            """
            SELECT
                status,
                document_count,
                total_amount,
                average_amount,
                last_processed_at
            FROM vw_triage_summary_by_status
            ORDER BY status
            """
        )
    )

    return [StatusSummaryResponse.model_validate(dict(row)) for row in result.mappings().all()]


@app.get(
    "/analytics/monthly-volume",
    response_model=list[MonthlyVolumeResponse],
    summary="Consulta o volume mensal de triagens",
)
async def analytics_monthly_volume(
    session: AsyncSession = Depends(get_session),
) -> list[MonthlyVolumeResponse]:
    """Retorna o volume processado agrupado por mês."""
    result = await session.execute(
        text(
            """
            SELECT
                competence_month,
                total_documents,
                approved_documents,
                manual_review_documents,
                rejected_documents,
                total_amount
            FROM vw_triage_monthly_volume
            ORDER BY competence_month
            """
        )
    )

    return [MonthlyVolumeResponse.model_validate(dict(row)) for row in result.mappings().all()]


@app.get(
    "/analytics/issuer-quality",
    response_model=list[IssuerQualityResponse],
    summary="Consulta indicadores de qualidade por emissor",
)
async def analytics_issuer_quality(
    session: AsyncSession = Depends(get_session),
) -> list[IssuerQualityResponse]:
    """Retorna rejeições e volume agrupados por emissor."""
    result = await session.execute(
        text(
            """
            SELECT
                issuer_cnpj,
                issuer_name,
                total_documents,
                approved_documents,
                manual_review_documents,
                rejected_documents,
                rejection_rate_percent,
                total_amount
            FROM vw_triage_issuer_quality
            ORDER BY rejected_documents DESC, total_documents DESC
            """
        )
    )

    return [IssuerQualityResponse.model_validate(dict(row)) for row in result.mappings().all()]


@app.get(
    "/triage/documents",
    response_model=TriageListResponse,
    summary="Lista o histórico de triagens",
)
async def list_triage_documents(
    status: TriageStatus | None = Query(
        default=None,
        description="Filtra pelo status da triagem.",
    ),
    issuer_cnpj: str | None = Query(
        default=None,
        min_length=14,
        max_length=14,
        description="Filtra pelo CNPJ do emissor, apenas números.",
    ),
    limit: int = Query(
        default=20,
        ge=1,
        le=100,
        description="Quantidade máxima de registros retornados.",
    ),
    offset: int = Query(
        default=0,
        ge=0,
        description="Quantidade de registros ignorados.",
    ),
    session: AsyncSession = Depends(get_session),
) -> TriageListResponse:
    """Lista triagens com filtros e paginação."""
    from app.models import TriageDocument

    filters = []

    if status is not None:
        filters.append(TriageDocument.status == status.value)

    if issuer_cnpj is not None:
        filters.append(TriageDocument.issuer_cnpj == issuer_cnpj)

    total_query = select(func.count()).select_from(TriageDocument)

    if filters:
        total_query = total_query.where(*filters)

    total_result = await session.execute(total_query)
    total = total_result.scalar_one()

    documents_query = (
        select(TriageDocument).where(*filters).order_by(TriageDocument.created_at.desc()).offset(offset).limit(limit)
    )

    documents_result = await session.execute(documents_query)
    documents = documents_result.scalars().all()

    return TriageListResponse(
        items=[document_to_history_response(document) for document in documents],
        total=total,
        limit=limit,
        offset=offset,
    )


@app.get(
    "/triage/documents/{document_id}",
    response_model=TriageHistoryResponse,
    summary="Consulta uma triagem persistida",
)
async def get_triage_document(
    document_id: UUID,
    session: AsyncSession = Depends(get_session),
) -> TriageHistoryResponse:
    """Recupera uma triagem salva no PostgreSQL pelo seu identificador."""
    from app.models import TriageDocument

    result = await session.execute(
        select(TriageDocument).where(
            TriageDocument.id == document_id,
        )
    )
    document = result.scalar_one_or_none()

    if document is None:
        raise DocumentNotFound(f"Nenhum documento foi encontrado para o ID {document_id}.")

    return document_to_history_response(document)
