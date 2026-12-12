"""Extração híbrida: determinística para XML, PDF textual e IA para PDF livre.

Princípios:
- XML é lido por parser (nunca por IA): 0% de alucinação e custo zero de token.
- PDF com camada de texto tenta IA estruturada e cai para regex em qualquer falha.
- PDF sem camada de texto (digitalização) não inventa dados: devolve `readable=False`
  para que a validação encaminhe o documento à revisão humana.
"""

from __future__ import annotations

import io
import json
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx
import pdfplumber
import xmltodict
from app.config import gemini_api_key, gemini_model
from app.errors import CorruptedDocument, UnsafeXml
from app.logging_config import get_logger
from app.schemas import ExtractedDocumentData, ExtractionMethod
from defusedxml import ElementTree as SafeET
from defusedxml.common import DefusedXmlException

log = get_logger(__name__)

GEMINI_ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
GEMINI_TIMEOUT_SECONDS = 20.0

PDF_MAGIC = b"%PDF-"

# Regex de apoio para o fallback determinístico de PDF.
CNPJ_RE = re.compile(r"\d{2}\.?\d{3}\.?\d{3}/?\d{4}-?\d{2}")
DATE_RE = re.compile(r"\b(\d{2}/\d{2}/\d{4}|\d{4}-\d{2}-\d{2})\b")
AMOUNT_RE = re.compile(
    r"(?:R\$|TOTAL|VALOR(?:\s+TOTAL)?)\s*:?\s*(\d{1,3}(?:\.\d{3})*,\d{2}|\d+\.\d{2})",
    re.IGNORECASE,
)
NFE_KEY_RE = re.compile(r"\b(\d{44})\b")

DATE_FORMATS = ("%d/%m/%Y", "%Y-%m-%d")


# --------------------------------------------------------------------------- #
# Detecção de tipo (por conteúdo, não por extensão)
# --------------------------------------------------------------------------- #
def detect_kind(content: bytes) -> str | None:
    """Retorna 'pdf', 'xml' ou None. Olha o conteúdo, não o nome do arquivo."""
    head = content.lstrip()[:8]
    if head.startswith(PDF_MAGIC):
        return "pdf"
    if head.startswith(b"<?xml") or head.startswith(b"<"):
        return "xml"
    return None


# --------------------------------------------------------------------------- #
# XML (NF-e)
# --------------------------------------------------------------------------- #
def _local(tag: Any) -> Any:
    """Remove prefixo de namespace ("ns0:emit" -> "emit")."""
    if isinstance(tag, str):
        return tag.split(":")[-1]
    return tag


def _clean(obj: Any) -> Any:
    """Normaliza dicionários aninhados: remove prefixos e desembrulha listas de 1 item."""
    if isinstance(obj, dict):
        cleaned: dict[str, Any] = {}
        for key, value in obj.items():
            clean_key = _local(key)
            clean_value = _clean(value)
            # xmltodict devolve lista quando há elementos repetidos.
            if isinstance(clean_value, list) and len(clean_value) == 1:
                clean_value = clean_value[0]
            cleaned[clean_key] = clean_value
        return cleaned
    if isinstance(obj, list):
        return [_clean(item) for item in obj]
    return obj


def _parse_date(raw: Any) -> date | None:
    if not raw:
        return None
    text = str(raw).strip()
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date()
    except ValueError:
        pass
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(text[:10], fmt).date()
        except ValueError:
            continue
    return None


def _to_decimal(raw: Any) -> Decimal | None:
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    if "," in text and "." in text:
        # Formato brasileiro: 1.250,00
        text = text.replace(".", "").replace(",", ".")
    elif "," in text:
        text = text.replace(",", ".")
    try:
        return Decimal(text)
    except (InvalidOperation, ValueError):
        return None


def extract_from_xml(file_bytes: bytes) -> tuple[ExtractedDocumentData, ExtractionMethod, bool]:
    # defusedxml barra DTD, entidades externas e expansão de entidades
    # antes de qualquer conversão para dicionário.
    try:
        SafeET.fromstring(file_bytes)
    except DefusedXmlException as exc:
        raise UnsafeXml(f"XML recusado por segurança: {type(exc).__name__}") from exc
    except Exception as exc:  # XML malformado
        raise CorruptedDocument(f"XML inválido: {exc}") from exc

    try:
        parsed = xmltodict.parse(
            file_bytes,
            disable_entities=True,
            process_namespaces=True,
            namespace_separator=":",
        )
    except Exception as exc:
        raise CorruptedDocument(f"XML inválido: {exc}") from exc

    root = _clean(parsed)
    nfe_proc = root.get("nfeProc", root)
    inf_nfe = (nfe_proc.get("NFe") or {}).get("infNFe") or {}

    emit = inf_nfe.get("emit") or {}
    ide = inf_nfe.get("ide") or {}
    total = (inf_nfe.get("total") or {}).get("ICMSTot") or {}

    # A chave de acesso costuma vir no atributo Id ("NFe443..."): xmltodict
    # prefixa atributos com "@".
    raw_key = inf_nfe.get("@Id") or inf_nfe.get("Id") or inf_nfe.get("chNFe")
    document_key = None
    if raw_key:
        digits = re.sub(r"\D", "", str(raw_key))
        document_key = digits if len(digits) == 44 else None

    data = ExtractedDocumentData(
        document_type="NF-e (XML)",
        issuer_cnpj=emit.get("CNPJ") or emit.get("CPF"),
        issuer_name=emit.get("xNome"),
        document_key=document_key,
        issue_date=_parse_date(ide.get("dhEmi") or ide.get("dEmi")),
        total_amount=_to_decimal(total.get("vNF")),
        expense_category="Mercadorias / Insumos",
    )
    return data, ExtractionMethod.XML_DETERMINISTIC, True


# --------------------------------------------------------------------------- #
# PDF
# --------------------------------------------------------------------------- #
def _extract_pdf_text(file_bytes: bytes) -> str:
    """Concatena o texto de TODAS as páginas (antes só a última era lida)."""
    chunks: list[str] = []
    try:
        with pdfplumber.open(io.BytesIO(file_bytes)) as pdf:
            for page in pdf.pages:
                page_text = page.extract_text()
                if page_text:
                    chunks.append(page_text)
    except Exception as exc:
        raise CorruptedDocument(f"PDF ilegível: {exc}") from exc
    return "\n".join(chunks).strip()


def _regex_extraction(text: str) -> ExtractedDocumentData:
    cnpj_match = CNPJ_RE.search(text)
    date_match = DATE_RE.search(text)
    amount_match = AMOUNT_RE.search(text)
    key_match = NFE_KEY_RE.search(text)

    parsed_date: date | None = None
    if date_match:
        for fmt in DATE_FORMATS:
            try:
                parsed_date = datetime.strptime(date_match.group(1), fmt).date()
                break
            except ValueError:
                continue

    return ExtractedDocumentData(
        document_type="Documento PDF (Regex)",
        issuer_cnpj=cnpj_match.group(0) if cnpj_match else None,
        issuer_name=None,
        document_key=key_match.group(1) if key_match else None,
        issue_date=parsed_date,
        total_amount=_to_decimal(amount_match.group(1)) if amount_match else None,
        expense_category="Serviços / Despesas Gerais",
    )


RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "document_type": {"type": "STRING"},
        "issuer_cnpj": {"type": "STRING", "nullable": True},
        "issuer_name": {"type": "STRING", "nullable": True},
        "document_key": {"type": "STRING", "nullable": True},
        "issue_date": {"type": "STRING", "nullable": True},
        "total_amount": {"type": "NUMBER", "nullable": True},
        "expense_category": {"type": "STRING"},
    },
    "required": [
        "document_type",
        "issuer_cnpj",
        "issuer_name",
        "issue_date",
        "total_amount",
        "expense_category",
    ],
}

PROMPT_TEMPLATE = """Você extrai dados de documentos fiscais brasileiros.
Regras:
- Responda apenas com os campos do schema, sem texto adicional.
- Não invente valores: se um campo não estiver no documento, use null.
- issue_date deve estar em YYYY-MM-DD; total_amount em reais, como número.
- issuer_cnpj deve conter apenas dígitos.

Texto do documento:
{text}
"""


async def _gemini_extraction(text: str, api_key: str) -> ExtractedDocumentData | None:
    """Chama o Gemini com saída estruturada. Qualquer falha retorna None (fallback)."""
    url = GEMINI_ENDPOINT.format(model=gemini_model())
    payload = {
        "contents": [{"parts": [{"text": PROMPT_TEMPLATE.format(text=text[:8000])}]}],
        "generationConfig": {
            "responseMimeType": "application/json",
            "responseSchema": RESPONSE_SCHEMA,
            "temperature": 0,
        },
    }

    try:
        async with httpx.AsyncClient(timeout=GEMINI_TIMEOUT_SECONDS) as client:
            response = await client.post(
                url,
                headers={"x-goog-api-key": api_key},
                json=payload,
            )
        if response.status_code != 200:
            log.warning(
                "gemini_http_error",
                extra={"extra_fields": {"status": response.status_code, "body": response.text[:300]}},
            )
            return None

        body = response.json()
        raw_json = body["candidates"][0]["content"]["parts"][0]["text"]
        parsed = json.loads(raw_json)
        return ExtractedDocumentData(
            document_type=parsed.get("document_type") or "Documento PDF",
            issuer_cnpj=parsed.get("issuer_cnpj"),
            issuer_name=parsed.get("issuer_name"),
            document_key=parsed.get("document_key"),
            issue_date=_parse_date(parsed.get("issue_date")),
            total_amount=_to_decimal(parsed.get("total_amount")),
            expense_category=parsed.get("expense_category") or "Outros",
        )
    except (httpx.HTTPError, KeyError, IndexError, ValueError, TypeError) as exc:
        log.warning(
            "gemini_extraction_failed",
            extra={"extra_fields": {"error": f"{type(exc).__name__}: {exc}"}},
        )
        return None


async def extract_from_pdf(file_bytes: bytes) -> tuple[ExtractedDocumentData, ExtractionMethod, bool]:
    text = _extract_pdf_text(file_bytes)

    if not text:
        # Digitalização sem camada de texto: não há o que extrair com segurança.
        log.info("pdf_without_text_layer")
        return (
            ExtractedDocumentData(document_type="PDF sem camada de texto"),
            ExtractionMethod.PDF_NO_TEXT,
            False,
        )

    api_key = gemini_api_key()
    if api_key:
        ai_data = await _gemini_extraction(text, api_key)
        if ai_data:
            return ai_data, ExtractionMethod.PDF_GEMINI_AI, True

    return _regex_extraction(text), ExtractionMethod.PDF_REGEX_FALLBACK, True
