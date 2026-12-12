from datetime import date
from enum import Enum
from typing import Optional
from pydantic import BaseModel, Field


class TriageStatus(str, Enum):
    APPROVED = "APROVADO"
    MANUAL_REVIEW = "REVISAO_MANUAL"
    REJECTED = "REJEITADO"


class ExtractionMethod(str, Enum):
    XML_DETERMINISTIC = "xml_deterministico"
    PDF_GEMINI_AI = "pdf_gemini_ia"
    PDF_REGEX_FALLBACK = "pdf_regex_fallback"


class ExtractedDocumentData(BaseModel):
    document_type: str = Field(default="Desconhecido", description="Tipo do documento (NF-e, Recibo, etc.)")
    issuer_cnpj: Optional[str] = Field(default=None, description="CNPJ do emissor")
    issuer_name: Optional[str] = Field(default=None, description="Razão social ou nome do emissor")
    issue_date: Optional[date] = Field(default=None, description="Data de emissão")
    total_amount: Optional[float] = Field(default=None, description="Valor total do documento")
    expense_category: str = Field(default="Outros", description="Categoria sugerida para lançamento")


class TriageResponse(BaseModel):
    filename: str
    status: TriageStatus
    extraction_method: ExtractionMethod
    extracted_data: ExtractedDocumentData
    validation_issues: list[str] = Field(default_factory=list)
    recommended_action: str
                                                    