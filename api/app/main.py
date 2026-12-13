from __future__ import annotations

import time
import uuid

from app.config import max_upload_bytes, service_api_key
from app.database_init import create_tables
from app.db import check_database, close_database
from app.errors import (
    DocumentTriageError,
    EmptyFile,
    FileTooLarge,
    Unauthorized,
    UnexpectedExtractionError,
    UnsupportedFileType,
)
from app.logging_config import configure_logging, get_logger, request_id_ctx
from app.schemas import TriageResponse
from app.services.extractor import detect_kind, extract_from_pdf, extract_from_xml
from app.services.validator import validate_document
from fastapi import Depends, FastAPI, File, Form, Header, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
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

    log.info(
        "triage_completed",
        extra={
            "extra_fields": {
                "filename": filename,
                "kind": kind,
                "status": status.value,
                "extraction_method": method.value,
                "finding_codes": [f.code for f in findings],
            }
        },
    )

    return TriageResponse(
        filename=filename,
        status=status,
        extraction_method=method,
        extracted_data=data,
        findings=findings,
        validation_issues=[f.message for f in findings],
        recommended_action=action,
    )
