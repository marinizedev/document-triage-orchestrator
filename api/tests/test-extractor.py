import asyncio
from decimal import Decimal

import pytest
from app.errors import CorruptedDocument, UnsafeXml
from app.schemas import ExtractionMethod
from app.services.extractor import (
    _extract_pdf_text,
    _regex_extraction,
    detect_kind,
    extract_from_pdf,
    extract_from_xml,
)
from tests.conftest import build_nfe_xml, build_pdf, nfe_access_key


# --------------------------------------------------------------------------- #
# Detecção por conteúdo
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "content, expected",
    [
        (b"%PDF-1.7 conteudo", "pdf"),
        (b"   %PDF-1.4", "pdf"),
        (b'<?xml version="1.0"?><a/>', "xml"),
        (b"<nfeProc><NFe/></nfeProc>", "xml"),
        (b"\x89PNG\r\n\x1a\n", None),
        (b"texto qualquer", None),
    ],
)
def test_detect_kind_usa_conteudo_e_nao_extensao(content, expected):
    assert detect_kind(content) == expected


# --------------------------------------------------------------------------- #
# XML
# --------------------------------------------------------------------------- #
def test_extracao_xml_completa():
    data, method, readable = extract_from_xml(build_nfe_xml())
    assert method is ExtractionMethod.XML_DETERMINISTIC
    assert readable is True
    assert data.issuer_cnpj == "11222333000181"
    assert data.issuer_name == "Papelaria Exemplo LTDA"
    assert str(data.total_amount) == "249.90"
    assert data.issue_date.isoformat() == "2026-12-05"


def test_extracao_xml_com_namespace_da_portalfiscal():
    """NF-e real sempre vem com xmlns; sem tratamento, os campos ficam invisíveis."""
    data, _, _ = extract_from_xml(build_nfe_xml(namespaced=True))
    assert data.issuer_cnpj == "11222333000181"
    assert str(data.total_amount) == "249.90"


def test_extracao_xml_pega_chave_de_acesso_do_atributo_id():
    key = nfe_access_key()
    data, _, _ = extract_from_xml(build_nfe_xml(access_key=key))
    assert data.document_key == key


def test_extracao_xml_valor_com_formato_brasileiro():
    data, _, _ = extract_from_xml(build_nfe_xml(v_nf="1.250,00"))
    assert str(data.total_amount) == "1250.00"


def test_xml_com_dtd_e_entidade_externa_e_recusado():
    """XXE: a defesa precisa ser explícita, não um acidente do parser."""
    xxe = (
        b'<?xml version="1.0"?>'
        b'<!DOCTYPE x [<!ENTITY e SYSTEM "file:///etc/passwd">]>'
        b"<nfeProc><NFe><infNFe><emit><xNome>&e;</xNome></emit></infNFe></NFe></nfeProc>"
    )
    with pytest.raises(UnsafeXml):
        extract_from_xml(xxe)


def test_xml_malformado_gera_erro_de_dominio():
    with pytest.raises(CorruptedDocument):
        extract_from_xml(b"<nfeProc><NFe>")


def test_xml_sem_campos_nao_quebra():
    data, _, _ = extract_from_xml(b"<foo/>")
    assert data.issuer_cnpj is None
    assert data.total_amount is None


# --------------------------------------------------------------------------- #
# PDF
# --------------------------------------------------------------------------- #
def test_texto_de_pdf_multipagina_nao_perde_paginas():
    """Regressão: o `if page_text` ficava fora do laço e só a última página era lida."""
    pdf = build_pdf(["CNPJ: 11.222.333/0001-81", "Data: 05/12/2026", "TOTAL: R$ 1.250,00"])
    text = _extract_pdf_text(pdf)
    assert "11.222.333/0001-81" in text
    assert "05/12/2026" in text
    assert "1.250,00" in text


def test_regex_extrai_campos_do_pdf():
    data = _regex_extraction("RECIBO\nCNPJ: 11.222.333/0001-81\nData: 05/12/2026\nTOTAL: R$ 1.250,00")
    assert data.issuer_cnpj == "11.222.333/0001-81"
    assert data.issue_date.isoformat() == "2026-12-05"
    assert str(data.total_amount) == "1250.00"


def test_regex_sem_data_nao_levanta_excecao():
    """Regressão: `raw_d` era usado sem atribuição e derrubava a API com 500."""
    data = _regex_extraction("Documento sem data nenhuma, total R$ 10,00")
    assert data.issue_date is None
    assert str(data.total_amount) == "10.00"


def test_pdf_sem_camada_de_texto_nao_inventa_dados():
    pdf = build_pdf([""])
    data, method, readable = asyncio.run(extract_from_pdf(pdf))
    assert method is ExtractionMethod.PDF_NO_TEXT
    assert readable is False
    assert data.issuer_cnpj is None


def test_pdf_corrompido_gera_erro_de_dominio():
    with pytest.raises(CorruptedDocument):
        asyncio.run(extract_from_pdf(b"%PDF-1.4 isto nao e um pdf"))


# --------------------------------------------------------------------------- #
# IA (Gemini)
# --------------------------------------------------------------------------- #
def test_ia_usa_endpoint_correto_e_cabecalho_de_chave(fake_gemini):
    pdf = build_pdf(["RECIBO - Studio Exemplo ME - TOTAL: R$ 1.250,00"])
    data, method, _ = asyncio.run(extract_from_pdf(pdf))

    assert method is ExtractionMethod.PDF_GEMINI_AI
    assert data.issuer_name == "Studio Exemplo ME"
    assert data.total_amount == Decimal("1250")

    call = fake_gemini.calls[0]
    assert call["url"] == (
        "https://generativelanguage.googleapis.com/v1beta/models/" "gemini-2.5-flash:generateContent"
    )
    assert call["headers"]["x-goog-api-key"] == "chave-de-teste"
    assert call["json"]["generationConfig"]["responseSchema"]["type"] == "OBJECT"


def test_ia_com_erro_http_cai_para_regex(fake_gemini):
    fake_gemini.status_code = 500
    pdf = build_pdf(["RECIBO - CNPJ: 11.222.333/0001-81 - TOTAL: R$ 1.250,00"])
    data, method, readable = asyncio.run(extract_from_pdf(pdf))

    assert method is ExtractionMethod.PDF_REGEX_FALLBACK
    assert readable is True
    assert data.issuer_cnpj == "11.222.333/0001-81"


def test_ia_com_resposta_invalida_cai_para_regex(fake_gemini):
    fake_gemini.payload = {"candidates": []}
    pdf = build_pdf(["RECIBO - CNPJ: 11.222.333/0001-81"])
    _, method, _ = asyncio.run(extract_from_pdf(pdf))
    assert method is ExtractionMethod.PDF_REGEX_FALLBACK


def test_modelo_da_ia_e_configuravel(fake_gemini, monkeypatch):
    monkeypatch.setenv("GEMINI_MODEL", "gemini-experimental")
    asyncio.run(extract_from_pdf(build_pdf(["TOTAL: R$ 10,00"])))
    assert "gemini-experimental" in fake_gemini.calls[0]["url"]


# --------------------------------------------------------------------------- #
# Utilitários de normalização
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "raw, expected",
    [
        ("2026-12-05T10:00:00-03:00", "2026-12-05"),
        ("2026-12-05T13:00:00Z", "2026-12-05"),
        ("05/12/2026", "2026-12-05"),
        ("2026-12-05", "2026-12-05"),
        ("data invalida", None),
        (None, None),
    ],
)
def test_parse_date_aceita_formatos_do_mundo_real(raw, expected):
    from app.services.extractor import _parse_date

    parsed = _parse_date(raw)
    assert (parsed.isoformat() if parsed else None) == expected


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("249.90", "249.90"),
        ("1.250,00", "1250.00"),
        ("1250,00", "1250.00"),
        (249.9, "249.9"),
        ("", None),
        ("valor ilegivel", None),
        (None, None),
    ],
)
def test_to_decimal_normaliza_valores_monetarios(raw, expected):
    from app.services.extractor import _to_decimal

    parsed = _to_decimal(raw)
    assert (str(parsed) if parsed is not None else None) == expected


def test_clean_desembrulha_listas_e_prefixos_de_namespace():
    from app.services.extractor import _clean

    raw = {"ns0:emit": [{"ns0:CNPJ": "11222333000181"}], "itens": [{"n": 1}, {"n": 2}]}
    assert _clean(raw) == {"emit": {"CNPJ": "11222333000181"}, "itens": [{"n": 1}, {"n": 2}]}


def test_valor_ilegivel_nao_derruba_a_extracao():
    data, _, _ = extract_from_xml(build_nfe_xml(v_nf="indefinido"))
    assert data.total_amount is None


def test_chave_com_tamanho_errado_e_ignorada():
    data, _, _ = extract_from_xml(build_nfe_xml(access_key="123"))
    assert data.document_key is None
