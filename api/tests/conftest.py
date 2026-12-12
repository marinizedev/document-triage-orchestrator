"""Fixtures compartilhadas: geradores de documentos e dublês de rede."""

from __future__ import annotations

import io
from typing import Any

import pytest
from app.main import app
from fastapi.testclient import TestClient
from reportlab.pdfgen import canvas


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    """Nenhum teste deve depender de chave de IA ou de autenticação configurada."""
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("API_KEY", raising=False)
    monkeypatch.delenv("MAX_UPLOAD_MB", raising=False)


@pytest.fixture
def client() -> TestClient:
    return TestClient(app, raise_server_exceptions=False)


# --------------------------------------------------------------------------- #
# Documentos
# --------------------------------------------------------------------------- #
def nfe_access_key(body_43: str = "3526121122233300018155001000000001100000001") -> str:
    """Calcula o DV (módulo 11) de uma chave de acesso a partir dos 43 primeiros dígitos."""
    assert len(body_43) == 43, "a base da chave deve ter 43 dígitos"

    weights: list[int] = []
    weight = 2
    for _ in range(43):
        weights.append(weight)
        weight = 2 if weight == 9 else weight + 1
    weights.reverse()

    total = sum(int(d) * w for d, w in zip(body_43, weights, strict=False))
    remainder = total % 11
    dv = 0 if remainder in (0, 1) else 11 - remainder
    return body_43 + str(dv)


def build_nfe_xml(
    *,
    cnpj: str = "11222333000181",
    name: str = "Papelaria Exemplo LTDA",
    dh_emi: str | None = "2026-12-05T10:00:00-03:00",
    v_nf: str | None = "249.90",
    access_key: str | None = None,
    namespaced: bool = False,
) -> bytes:
    attrs = f' Id="NFe{access_key}"' if access_key else ""
    ide = f"<ide><dhEmi>{dh_emi}</dhEmi></ide>" if dh_emi else "<ide/>"
    total = f"<total><ICMSTot><vNF>{v_nf}</vNF></ICMSTot></total>" if v_nf else ""
    emit = f"<emit><CNPJ>{cnpj}</CNPJ><xNome>{name}</xNome></emit>"
    ns = ' xmlns="http://www.portalfiscal.inf.br/nfe"' if namespaced else ""
    xml = (
        f'<?xml version="1.0" encoding="UTF-8"?>'
        f"<nfeProc{ns}><NFe><infNFe{attrs}>{ide}{emit}{total}</infNFe></NFe></nfeProc>"
    )
    return xml.encode("utf-8")


def build_pdf(pages: list[str]) -> bytes:
    """Gera um PDF com uma string de texto por página."""
    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer)
    for text in pages:
        if text:
            pdf.drawString(72, 720, text)
        pdf.showPage()
    pdf.save()
    return buffer.getvalue()


@pytest.fixture
def nfe_xml() -> bytes:
    return build_nfe_xml()


@pytest.fixture
def multi_page_pdf() -> bytes:
    # O CNPJ só aparece na primeira página: cobre o bug de leitura multipágina.
    return build_pdf(
        [
            "RECIBO DE PRESTACAO DE SERVICO - CNPJ: 11.222.333/0001-81",
            "Data de emissao: 05/12/2026",
            "TOTAL: R$ 1.250,00",
        ]
    )


# --------------------------------------------------------------------------- #
# Dublê do Gemini
# --------------------------------------------------------------------------- #
class FakeGeminiClient:
    """Substitui `httpx.AsyncClient` para exercitar o caminho de IA sem rede."""

    calls: list[dict[str, Any]] = []
    status_code: int = 200
    payload: dict[str, Any] | None = None

    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def post(self, url, headers=None, json=None):
        FakeGeminiClient.calls.append({"url": url, "headers": headers, "json": json})
        return _FakeResponse(FakeGeminiClient.status_code, FakeGeminiClient.payload)


class _FakeResponse:
    def __init__(self, status_code: int, payload: dict | None):
        self.status_code = status_code
        self._payload = payload or {}
        self.text = str(self._payload)

    def json(self) -> dict:
        return self._payload


@pytest.fixture
def fake_gemini(monkeypatch):
    FakeGeminiClient.calls = []
    FakeGeminiClient.status_code = 200
    FakeGeminiClient.payload = {
        "candidates": [
            {
                "content": {
                    "parts": [
                        {
                            "text": (
                                '{"document_type": "Recibo de Servico", '
                                '"issuer_cnpj": "11222333000181", '
                                '"issuer_name": "Studio Exemplo ME", '
                                '"document_key": null, '
                                '"issue_date": "2026-12-05", '
                                '"total_amount": 1250.00, '
                                '"expense_category": "Software"}'
                            )
                        }
                    ]
                }
            }
        ]
    }
    monkeypatch.setenv("GEMINI_API_KEY", "chave-de-teste")
    monkeypatch.setattr("app.services.extractor.httpx.AsyncClient", FakeGeminiClient)
    return FakeGeminiClient
