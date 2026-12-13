from __future__ import annotations

from datetime import date, datetime
from types import SimpleNamespace
from uuid import UUID

from app.db import get_session
from app.main import app
from fastapi.testclient import TestClient

DOCUMENT_ID = UUID("11111111-1111-1111-1111-111111111111")


def build_document():
    """Cria um modelo semelhante ao registro retornado pelo SQLAlchemy."""
    return SimpleNamespace(
        id=DOCUMENT_ID,
        filename="documento-teste.xml",
        document_type="NF-e (XML)",
        status="APROVADO",
        extraction_method="xml_deterministico",
        issuer_cnpj="11222333000181",
        issuer_name="Papelaria Exemplo LTDA",
        issue_date=datetime(2026, 12, 5),
        total_amount=249.90,
        findings=[
            {
                "code": "COMPETENCIA_DIVERGENTE",
                "severity": "ALERTA",
                "message": "Competência divergente.",
            }
        ],
        recommended_action="Encaminhar para o ERP.",
        created_at=datetime(2026, 12, 13, 10, 0, 0),
    )


class FakeScalarResult:
    def __init__(self, value):
        self.value = value

    def scalar_one(self):
        return self.value

    def scalar_one_or_none(self):
        return self.value


class FakeScalarsResult:
    def __init__(self, documents):
        self.documents = documents

    def scalars(self):
        return self

    def all(self):
        return self.documents


class FakeMappingsResult:
    def __init__(self, rows):
        self.rows = rows

    def mappings(self):
        return self

    def all(self):
        return self.rows


class FakeListSession:
    async def execute(self, statement):
        statement_text = str(statement).lower()

        if "count" in statement_text:
            return FakeScalarResult(1)

        return FakeScalarsResult([build_document()])


class FakeGetSession:
    async def execute(self, statement):
        return FakeScalarResult(build_document())


class FakeAnalyticsSession:
    async def execute(self, statement):
        statement_text = str(statement).lower()

        if "vw_triage_summary_by_status" in statement_text:
            return FakeMappingsResult(
                [
                    {
                        "status": "APROVADO",
                        "document_count": 3,
                        "total_amount": 749.70,
                        "average_amount": 249.90,
                        "last_processed_at": datetime(
                            2026,
                            12,
                            13,
                            10,
                            0,
                            0,
                        ),
                    }
                ]
            )

        if "vw_triage_monthly_volume" in statement_text:
            return FakeMappingsResult(
                [
                    {
                        "competence_month": date(2026, 12, 1),
                        "total_documents": 3,
                        "approved_documents": 2,
                        "manual_review_documents": 1,
                        "rejected_documents": 0,
                        "total_amount": 749.70,
                    }
                ]
            )

        if "vw_triage_issuer_quality" in statement_text:
            return FakeMappingsResult(
                [
                    {
                        "issuer_cnpj": "11222333000181",
                        "issuer_name": "Papelaria Exemplo LTDA",
                        "total_documents": 3,
                        "approved_documents": 2,
                        "manual_review_documents": 1,
                        "rejected_documents": 0,
                        "rejection_rate_percent": 0.0,
                        "total_amount": 749.70,
                    }
                ]
            )

        raise AssertionError(f"Consulta inesperada: {statement}")


def test_list_triage_documents_returns_items_and_applies_filters():
    app.dependency_overrides[get_session] = lambda: FakeListSession()

    try:
        with TestClient(app) as client:
            response = client.get(
                "/triage/documents",
                params={
                    "status": "APROVADO",
                    "issuer_cnpj": "11222333000181",
                    "limit": 1,
                    "offset": 0,
                },
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200

    body = response.json()

    assert body["total"] == 1
    assert body["limit"] == 1
    assert body["offset"] == 0
    assert len(body["items"]) == 1
    assert body["items"][0]["document_id"] == str(DOCUMENT_ID)
    assert body["items"][0]["status"] == "APROVADO"
    assert body["items"][0]["findings"][0]["code"] == "COMPETENCIA_DIVERGENTE"


def test_get_triage_document_returns_persisted_document():
    app.dependency_overrides[get_session] = lambda: FakeGetSession()

    try:
        with TestClient(app) as client:
            response = client.get(f"/triage/documents/{DOCUMENT_ID}")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200

    body = response.json()

    assert body["document_id"] == str(DOCUMENT_ID)
    assert body["filename"] == "documento-teste.xml"
    assert body["document_type"] == "NF-e (XML)"
    assert body["status"] == "APROVADO"
    assert body["issue_date"] == "2026-12-05"
    assert body["total_amount"] == 249.9


def test_analytics_summary_returns_status_metrics():
    app.dependency_overrides[get_session] = lambda: FakeAnalyticsSession()

    try:
        with TestClient(app) as client:
            response = client.get("/analytics/summary")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200

    body = response.json()

    assert len(body) == 1
    assert body[0]["status"] == "APROVADO"
    assert body[0]["document_count"] == 3
    assert body[0]["total_amount"] == 749.7
    assert body[0]["average_amount"] == 249.9


def test_analytics_monthly_volume_returns_month_metrics():
    app.dependency_overrides[get_session] = lambda: FakeAnalyticsSession()

    try:
        with TestClient(app) as client:
            response = client.get("/analytics/monthly-volume")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200

    body = response.json()

    assert len(body) == 1
    assert body[0]["competence_month"] == "2026-12-01"
    assert body[0]["total_documents"] == 3
    assert body[0]["approved_documents"] == 2
    assert body[0]["manual_review_documents"] == 1
    assert body[0]["rejected_documents"] == 0


def test_analytics_issuer_quality_returns_issuer_metrics():
    app.dependency_overrides[get_session] = lambda: FakeAnalyticsSession()

    try:
        with TestClient(app) as client:
            response = client.get("/analytics/issuer-quality")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200

    body = response.json()

    assert len(body) == 1
    assert body[0]["issuer_cnpj"] == "11222333000181"
    assert body[0]["issuer_name"] == "Papelaria Exemplo LTDA"
    assert body[0]["total_documents"] == 3
    assert body[0]["rejection_rate_percent"] == 0.0
