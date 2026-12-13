from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from uuid import UUID

from pydantic import BaseModel, Field, field_serializer


class TriageStatus(str, Enum):
    APPROVED = "APROVADO"
    MANUAL_REVIEW = "REVISAO_MANUAL"
    REJECTED = "REJEITADO"


class Severity(str, Enum):
    CRITICAL = "CRITICO"
    WARNING = "ALERTA"
    INFO = "INFO"


class ExtractionMethod(str, Enum):
    XML_DETERMINISTIC = "xml_deterministico"
    PDF_GEMINI_AI = "pdf_gemini_ia"
    PDF_REGEX_FALLBACK = "pdf_regex_fallback"
    PDF_NO_TEXT = "pdf_sem_texto"


class ExtractedDocumentData(BaseModel):
    document_type: str = Field(default="Desconhecido", description="Tipo do documento (NF-e, Recibo, etc.)")
    issuer_cnpj: str | None = Field(default=None, description="CNPJ do emissor")
    issuer_name: str | None = Field(default=None, description="Razão social ou nome do emissor")
    document_key: str | None = Field(
        default=None,
        description="Chave de acesso da NF-e (44 dígitos), quando presente no documento",
    )
    issue_date: date | None = Field(default=None, description="Data de emissão")
    total_amount: Decimal | None = Field(default=None, description="Valor total do documento")
    expense_category: str = Field(default="Outros", description="Categoria sugerida para lançamento")

    @field_serializer("total_amount")
    def _serialize_amount(self, value: Decimal | None) -> float | None:
        """Mantém o valor como número no JSON, sem arredondamento binário interno."""
        return None if value is None else float(value)


class Finding(BaseModel):
    """Achado de validação: código estável + severidade + mensagem legível."""

    code: str
    severity: Severity
    message: str


class TriageResponse(BaseModel):
    document_id: UUID | None = None
    filename: str
    status: TriageStatus
    extraction_method: ExtractionMethod
    extracted_data: ExtractedDocumentData
    findings: list[Finding] = Field(default_factory=list)
    validation_issues: list[str] = Field(
        default_factory=list,
        description="Mensagens legíveis dos achados (mantido para compatibilidade com o n8n)",
    )
    recommended_action: str


class TriageHistoryResponse(BaseModel):
    """Representação de uma triagem recuperada do PostgreSQL."""

    document_id: UUID
    filename: str
    document_type: str
    status: TriageStatus
    extraction_method: ExtractionMethod
    issuer_cnpj: str | None = None
    issuer_name: str | None = None
    issue_date: date | None = None
    total_amount: Decimal | None = None
    findings: list[Finding] = Field(default_factory=list)
    recommended_action: str
    created_at: datetime

    @field_serializer("total_amount")
    def _serialize_amount(self, value: Decimal | None) -> float | None:
        """Mantém o valor monetário como número na resposta JSON."""
        return None if value is None else float(value)


class TriageListResponse(BaseModel):
    """Resposta paginada do histórico de triagens."""

    items: list[TriageHistoryResponse] = Field(default_factory=list)
    total: int
    limit: int
    offset: int


class StatusSummaryResponse(BaseModel):
    """Resumo das triagens agrupadas por status."""

    status: TriageStatus
    document_count: int
    total_amount: float
    average_amount: float
    last_processed_at: datetime | None = None


class MonthlyVolumeResponse(BaseModel):
    """Volume mensal de documentos processados."""

    competence_month: date
    total_documents: int
    approved_documents: int
    manual_review_documents: int
    rejected_documents: int
    total_amount: float


class IssuerQualityResponse(BaseModel):
    """Indicadores de qualidade por emissor."""

    issuer_cnpj: str
    issuer_name: str
    total_documents: int
    approved_documents: int
    manual_review_documents: int
    rejected_documents: int
    rejection_rate_percent: float
    total_amount: float
