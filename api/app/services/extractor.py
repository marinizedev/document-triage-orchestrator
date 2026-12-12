import io
import json
import os
import re
from datetime import datetime
from typing import Optional

import httpx
import pdfplumber
import xmltodict

from app.schemas import ExtractedDocumentData, ExtractionMethod


def extract_from_xml(file_bytes: bytes) -> tuple[ExtractedDocumentData, ExtractionMethod]:
        parsed = xmltodict.parse(file_bytes)
        nfe_proc = parsed.get("nfeProc", parsed)
        inf_nfe = nfe_proc.get("NFe", {}).get("infNFe", {})

        emit = inf_nfe.get("emit", {})
        ide = inf_nfe.get("ide", {})
        total = inf_nfe.get("total", {}).get("ICMSTot", {})

        raw_date = ide.get("dhEmi") or ide.get("dEmi")
        parsed_date = None
        if raw_date:
                try:
                        parsed_date = datetime.fromisoformat(raw_date[:10]).date()
                except ValueError:
                        parsed_date = None

        raw_val = total.get("vNF")
        total_amount = float(raw_val) if raw_val else None

        data = ExtractedDocumentData(
                document_type="NF-e (XML)",
                issuer_cnpj=emit.get("CNPJ"),
                issuer_name=emit.get("xNome"),
                issue_date=parsed_date,
                total_amount=total_amount,
                expense_category="Mercadorias / Insumos",
        )
        return data, ExtractionMethod.XML_DETERMINISTIC


def _extract_pdf_text(file_bytes: bytes) -> str:
        text_chunks: list[str] = []
        with pdfplumber.open(io.BytesIO(file_bytes)) as pdf:
                for page in pdf.pages:
                        page_text = page.extract_text()
                if page_text:
                        text_chunks.append(page_text)
                return "\n".join(text_chunks).strip()


def _fallback_regex_extraction(text: str) -> ExtractedDocumentData:
        cnpj_match = re.search(r"\d{2}\.?\d{3}\.?\d{3}/?\d{4}-?\d{2}", text)
        date_match = re.search(r"(\d{2}/\d{2}/\d{4}|\d{4}-\d{2}-\d{2})", text)
        amount_match = re.search(r"(?:R\$|TOTAL|VALOR)\s*:?\s*(\d{1,3}(?:\.\d{3})*,\d{2})", text, re.IGNORECASE)

        parsed_date = None
        if date_match:
                raw_d = date_match.group(1)
        for fmt in ("%d/%m/%Y", "%Y-%m-%d"):
                try:
                        parsed_date = datetime.strptime(raw_d, fmt).date()
                        break
                except ValueError:
                        continue

        total_amount = None
        if amount_match:
                clean_val = amount_match.group(1).replace(".", "").replace(",", ".")
                total_amount = float(clean_val)

        return ExtractedDocumentData(
                document_type="Documento PDF (Regex)",
                issuer_cnpj=cnpj_match.group(0) if cnpj_match else None,
                issuer_name=None,
                issue_date=parsed_date,
                total_amount=total_amount,
                expense_category="Serviços / Despesas Gerais",
        )


async def _gemini_ai_extraction(text: str, api_key: str) -> Optional[ExtractedDocumentData]:
        url = f"https://googleapis.com{api_key}"
        prompt = (
                "Extraia os dados fiscais do texto abaixo e responda APENAS com um JSON válido "
                "contendo exatamente as chaves: document_type, issuer_cnpj (apenas dígitos ou formatado), "
                "issuer_name, issue_date (formato YYYY-MM-DD ou null), total_amount (float ou null), "
                "expense_category (ex: Software, Alimentação, Transporte, Serviços, Outros).\n\n"
                f"Texto do documento:\n{text[:4000]}"
        )

        payload = {
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {"responseMimeType": "application/json"},
        }

        async with httpx.AsyncClient(timeout=15.0) as client:
                response = await client.post(url, json=payload)
                if response.status_code != 200:
                        return None

                result = response.json()
                raw_json = result["candidates"][0]["content"]["parts"][0]["text"]
                parsed = json.loads(raw_json)
                return ExtractedDocumentData(**parsed)


async def extract_from_pdf(file_bytes: bytes) -> tuple[ExtractedDocumentData, ExtractionMethod]:
        text = _extract_pdf_text(file_bytes)
        key = os.getenv("GEMINI_API_KEY", "").strip()

        if key and text:
                ai_data = await _gemini_ai_extraction(text, key)
                if ai_data:
                        return ai_data, ExtractionMethod.PDF_GEMINI_AI

        return _fallback_regex_extraction(text), ExtractionMethod.PDF_REGEX_FALLBACK