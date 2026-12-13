from datetime import date
from unittest.mock import patch
from uuid import UUID

from app.main import app
from app.schemas import ExtractedDocumentData, ExtractionMethod, TriageStatus
from app.services.validator import is_valid_cnpj, validate_document
from fastapi.testclient import TestClient

client = TestClient(app)


def test_cnpj_validation():
    assert is_valid_cnpj("11.222.333/0001-81") is True
    assert is_valid_cnpj("11222333000181") is True
    assert is_valid_cnpj("00000000000000") is False
    assert is_valid_cnpj("11222333000180") is False
    assert is_valid_cnpj(None) is False


def test_validate_document_approved():
    data = ExtractedDocumentData(
        document_type="NF-e (XML)",
        issuer_cnpj="11222333000181",
        issuer_name="Papelaria Exemplo LTDA",
        issue_date=date(2026, 12, 5),
        total_amount=249.90,
    )
    status, issues, _ = validate_document(data, expected_competence="2026-12")

    assert status == TriageStatus.APPROVED
    assert issues == []


def test_validate_document_manual_review():
    data = ExtractedDocumentData(
        document_type="NF-e (XML)",
        issuer_cnpj="11222333000181",
        issuer_name="Papelaria Exemplo LTDA",
        issue_date=date(2026, 11, 5),
        total_amount=249.90,
    )
    status, issues, _ = validate_document(data, expected_competence="2026-12")

    assert status == TriageStatus.MANUAL_REVIEW
    assert len(issues) == 1
    assert issues[0].code == "COMPETENCIA_DIVERGENTE"
    assert "2026-11" in issues[0].message


def test_validate_document_rejected():
    data = ExtractedDocumentData(
        document_type="NF-e (XML)",
        issuer_cnpj="00000000000000",
        issuer_name="Papelaria Exemplo LTDA",
        issue_date=date(2026, 10, 5),
        total_amount=0.0,
    )
    status, issues, _ = validate_document(data, expected_competence="2026-12")

    assert status == TriageStatus.REJECTED
    assert len(issues) == 3


def test_triage_endpoint_xml():
    xml = (
        b"<nfeProc><NFe><infNFe>"
        b"<ide><dhEmi>2026-12-05T10:00:00-03:00</dhEmi></ide>"
        b"<emit><CNPJ>11222333000181</CNPJ><xNome>Papelaria Exemplo</xNome></emit>"
        b"<total><ICMSTot><vNF>249.90</vNF></ICMSTot></total>"
        b"</infNFe></NFe></nfeProc>"
    )
    response = client.post(
        "/triage/document",
        files={"file": ("nota.xml", xml, "application/xml")},
        data={"expected_competence": "2026-12"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "APROVADO"
    assert body["extraction_method"] == ExtractionMethod.XML_DETERMINISTIC.value
    assert body["extracted_data"]["total_amount"] == 249.90


def test_triage_endpoint_pdf_regex_fallback(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    sample_text = "RECIBO\nCNPJ: 11.222.333/0001-81\nData: 05/12/2026\nTOTAL: R$ 1.250,00"

    with patch("app.services.extractor._extract_pdf_text", return_value=sample_text):
        response = client.post(
            "/triage/document",
            files={"file": ("recibo.pdf", b"%PDF-fake", "application/pdf")},
            data={"expected_competence": "2026-12"},
        )

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "APROVADO"
    assert body["extraction_method"] == ExtractionMethod.PDF_REGEX_FALLBACK.value
    assert body["extracted_data"]["total_amount"] == 1250.0


def test_triage_endpoint_rejects_unsupported_and_empty():
    unsupported = client.post(
        "/triage/document",
        files={"file": ("foto.png", b"123", "image/png")},
    )
    assert unsupported.status_code == 415
    empty = client.post(
        "/triage/document",
        files={"file": ("vazia.xml", b"", "application/xml")},
    )
    assert empty.status_code == 422
    assert empty.json()["code"] == "ARQUIVO_VAZIO"


def test_list_triage_documents_returns_paginated_response():
    response = client.get("/triage/documents")

    assert response.status_code == 200

    body = response.json()

    assert set(body) == {"items", "total", "limit", "offset"}
    assert isinstance(body["items"], list)
    assert isinstance(body["total"], int)
    assert body["limit"] == 20
    assert body["offset"] == 0


def test_list_triage_documents_filters_by_status():
    response = client.get("/triage/documents?status=APROVADO")

    assert response.status_code == 200

    body = response.json()

    assert body["total"] >= 0
    assert isinstance(body["items"], list)

    for item in body["items"]:
        assert item["status"] == "APROVADO"


def test_list_triage_documents_supports_pagination():
    response = client.get("/triage/documents?limit=1&offset=0")

    assert response.status_code == 200

    body = response.json()

    assert body["limit"] == 1
    assert body["offset"] == 0
    assert len(body["items"]) <= 1


def test_list_triage_documents_rejects_limit_above_maximum():
    response = client.get("/triage/documents?limit=101")

    assert response.status_code == 422
    assert response.json()["code"] == "VALIDACAO_FALHOU"


def test_get_triage_document_returns_404_for_unknown_id():
    document_id = UUID("00000000-0000-0000-0000-000000000000")

    response = client.get(f"/triage/documents/{document_id}")

    assert response.status_code == 404

    body = response.json()

    assert body["code"] == "DOCUMENTO_NAO_ENCONTRADO"
    assert body["status"] == 404
