from datetime import date
from decimal import Decimal

import pytest
from app.schemas import ExtractedDocumentData, Severity, TriageStatus
from app.services.validator import (
    decide,
    evaluate,
    is_valid_cnpj,
    is_valid_nfe_access_key,
    validate_document,
)
from tests.conftest import nfe_access_key


def _data(**overrides) -> ExtractedDocumentData:
    base = {
        "document_type": "NF-e (XML)",
        "issuer_cnpj": "11222333000181",
        "issuer_name": "Papelaria Exemplo LTDA",
        "issue_date": date(2026, 12, 5),
        "total_amount": Decimal("249.90"),
    }
    base.update(overrides)
    return ExtractedDocumentData(**base)


# --------------------------------------------------------------------------- #
# Validadores de documento
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "cnpj",
    ["11.222.333/0001-81", "11222333000181"],
)
def test_cnpj_valido(cnpj):
    assert is_valid_cnpj(cnpj) is True


@pytest.mark.parametrize(
    "cnpj",
    [None, "", "00000000000000", "11222333000180", "123", "11.222.333/0001-8"],
)
def test_cnpj_invalido(cnpj):
    assert is_valid_cnpj(cnpj) is False


def test_chave_de_acesso_valida():
    key = nfe_access_key()
    assert is_valid_nfe_access_key(key) is True
    # A mesma chave com o DV trocado deve falhar.
    wrong_dv = key[:-1] + str((int(key[-1]) + 1) % 10)
    assert is_valid_nfe_access_key(wrong_dv) is False


@pytest.mark.parametrize("key", [None, "", "123", "0" * 44])
def test_chave_de_acesso_invalida(key):
    assert is_valid_nfe_access_key(key) is False


# --------------------------------------------------------------------------- #
# Matriz de decisão
# --------------------------------------------------------------------------- #
def test_documento_perfeito_e_aprovado():
    status, findings, action = validate_document(_data(), expected_competence="2026-12")
    assert status is TriageStatus.APPROVED
    assert findings == []
    assert "ERP" in action


def test_alerta_isolado_vai_para_revisao():
    status, findings, action = validate_document(_data(), expected_competence="2026-11")
    assert status is TriageStatus.MANUAL_REVIEW
    assert [f.code for f in findings] == ["COMPETENCIA_DIVERGENTE"]
    assert findings[0].severity is Severity.WARNING
    assert "2026-12" in findings[0].message and "2026-11" in findings[0].message
    assert "conferência humana" in action


def test_achado_critico_rejeita_mesmo_sendo_um_so():
    """Antes bastava ter menos de 3 problemas para virar revisão; agora não."""
    status, findings, _ = validate_document(_data(issuer_cnpj="00000000000000"))
    assert status is TriageStatus.REJECTED
    assert len(findings) == 1
    assert findings[0].code == "CNPJ_INVALIDO"


def test_valor_zerado_e_data_ausente_sao_criticos():
    findings = evaluate(_data(total_amount=Decimal("0"), issue_date=None))
    codes = {f.code for f in findings}
    assert codes == {"VALOR_INVALIDO", "DATA_AUSENTE"}
    assert all(f.severity is Severity.CRITICAL for f in findings)


def test_chave_de_acesso_invalida_apenas_alerta():
    status, findings, _ = validate_document(_data(document_key="1" * 44))
    assert status is TriageStatus.MANUAL_REVIEW
    assert findings[0].code == "CHAVE_ACESSO_INVALIDA"


def test_documento_ilegivel_nao_rejeita_nem_acusa_campos_vazios():
    """'Não sabemos ler' não é o mesmo que 'está errado'."""
    data = ExtractedDocumentData(document_type="PDF sem camada de texto")
    status, findings, action = validate_document(data, expected_competence="2026-12", readable=False)
    assert status is TriageStatus.MANUAL_REVIEW
    assert [f.code for f in findings] == ["DOCUMENTO_ILEGIVEL"]
    assert "conferência humana" in action


def test_decide_sem_achados_aprova():
    assert decide([]) is TriageStatus.APPROVED
