from tests.conftest import build_nfe_xml, build_pdf


def _post(client, content: bytes, filename: str, competence: str | None = None, **kwargs):
    data = {"expected_competence": competence} if competence else {}
    return client.post(
        "/triage/document",
        files={"file": (filename, content, "application/octet-stream")},
        data=data,
        **kwargs,
    )


# --------------------------------------------------------------------------- #
# Caminho feliz
# --------------------------------------------------------------------------- #
def test_xml_valido_e_aprovado(client, nfe_xml):
    response = _post(client, nfe_xml, "nota.xml", "2026-12")
    assert response.status_code == 200

    body = response.json()
    assert body["status"] == "APROVADO"
    assert body["extraction_method"] == "xml_deterministico"
    assert body["extracted_data"]["total_amount"] == 249.90
    assert body["findings"] == []
    assert body["validation_issues"] == []


def test_pdf_com_texto_e_triado_por_regex(client, multi_page_pdf):
    """Cobre o cenário que antes retornava 500 por causa da leitura multipágina."""
    response = _post(client, multi_page_pdf, "recibo.pdf", "2026-12")
    assert response.status_code == 200

    body = response.json()
    assert body["extraction_method"] == "pdf_regex_fallback"
    assert body["extracted_data"]["issuer_cnpj"] == "11.222.333/0001-81"
    assert body["extracted_data"]["total_amount"] == 1250.0
    assert body["status"] == "APROVADO"


def test_pdf_sem_texto_vai_para_revisao_e_nao_para_500(client):
    response = _post(client, build_pdf([""]), "digitalizado.pdf")
    assert response.status_code == 200

    body = response.json()
    assert body["status"] == "REVISAO_MANUAL"
    assert body["extraction_method"] == "pdf_sem_texto"
    assert body["findings"][0]["code"] == "DOCUMENTO_ILEGIVEL"
    assert body["findings"][0]["severity"] == "ALERTA"


def test_xml_invalido_e_rejeitado_com_codigo_estavel(client):
    response = _post(client, build_nfe_xml(cnpj="00000000000000", v_nf="0"), "ruim.xml", "2026-12")
    body = response.json()

    assert body["status"] == "REJEITADO"
    assert {f["code"] for f in body["findings"]} == {"CNPJ_INVALIDO", "VALOR_INVALIDO"}
    assert all(f["severity"] == "CRITICO" for f in body["findings"])


def test_competencia_divergente_vai_para_revisao(client, nfe_xml):
    body = _post(client, nfe_xml, "nota.xml", "2026-11").json()
    assert body["status"] == "REVISAO_MANUAL"
    assert body["findings"][0]["code"] == "COMPETENCIA_DIVERGENTE"


# --------------------------------------------------------------------------- #
# Caminhos de erro (antes: 500 sem corpo)
# --------------------------------------------------------------------------- #
def test_formato_nao_suportado_retorna_415(client):
    response = _post(client, b"\x89PNG\r\n\x1a\n", "foto.png")
    assert response.status_code == 415
    assert response.json()["code"] == "FORMATO_NAO_SUPORTADO"


def test_arquivo_vazio_retorna_422(client):
    response = _post(client, b"", "vazia.xml")
    assert response.status_code == 422
    assert response.json()["code"] == "ARQUIVO_VAZIO"


def test_xml_malformado_retorna_422(client):
    response = _post(client, b"<nfeProc><NFe>", "ruim.xml")
    assert response.status_code == 422
    assert response.json()["code"] == "DOCUMENTO_CORROMPIDO"


def test_pdf_corrompido_retorna_422(client):
    response = _post(client, b"%PDF-1.4 lixo", "quebrado.pdf")
    assert response.status_code == 422
    assert response.json()["code"] == "DOCUMENTO_CORROMPIDO"


def test_xml_com_entidade_externa_retorna_422(client):
    xxe = (
        b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY e SYSTEM "file:///etc/passwd">]>'
        b"<nfeProc><NFe><infNFe><emit><xNome>&e;</xNome></emit></infNFe></NFe></nfeProc>"
    )
    response = _post(client, xxe, "xxe.xml")
    assert response.status_code == 422
    assert response.json()["code"] == "XML_INSEGURO"


def test_competencia_fora_do_padrao_retorna_422(client, nfe_xml):
    response = _post(client, nfe_xml, "nota.xml", "dezembro")
    assert response.status_code == 422
    body = response.json()
    assert body["code"] == "VALIDACAO_FALHOU"
    assert body["errors"]


def test_arquivo_acima_do_limite_retorna_413(client, monkeypatch):
    monkeypatch.setenv("MAX_UPLOAD_MB", "1")
    grande = b"%PDF-1.4" + b"0" * (1024 * 1024)
    response = _post(client, grande, "gigante.pdf")
    assert response.status_code == 413
    assert response.json()["code"] == "ARQUIVO_MUITO_GRANDE"


# --------------------------------------------------------------------------- #
# Contrato e infraestrutura
# --------------------------------------------------------------------------- #
def test_erros_seguem_rfc_9457(client):
    response = _post(client, b"", "vazia.xml")
    assert response.headers["content-type"].startswith("application/problem+json")

    body = response.json()
    for campo in ("type", "title", "status", "code", "detail", "request_id"):
        assert campo in body


def test_request_id_e_propagado_e_devolvido(client, nfe_xml):
    response = client.post(
        "/triage/document",
        files={"file": ("nota.xml", nfe_xml, "application/xml")},
        headers={"X-Request-ID": "teste-123"},
    )
    assert response.headers["X-Request-ID"] == "teste-123"


def test_validation_issues_continua_para_quem_ja_consome(client):
    """Compatibilidade: o n8n atual lê `validation_issues`, que segue existindo."""
    body = _post(client, build_nfe_xml(v_nf="0"), "ruim.xml").json()
    assert body["validation_issues"]
    assert body["validation_issues"][0] == body["findings"][0]["message"]


def test_autenticacao_desligada_por_padrao(client, nfe_xml):
    assert _post(client, nfe_xml, "nota.xml").status_code == 200


def test_autenticacao_ativa_bloqueia_sem_chave(client, nfe_xml, monkeypatch):
    monkeypatch.setenv("API_KEY", "segredo")
    response = _post(client, nfe_xml, "nota.xml")
    assert response.status_code == 401
    assert response.json()["code"] == "NAO_AUTORIZADO"


def test_autenticacao_ativa_aceita_chave_correta(client, nfe_xml, monkeypatch):
    monkeypatch.setenv("API_KEY", "segredo")
    response = _post(client, nfe_xml, "nota.xml", headers={"X-API-Key": "segredo"})
    assert response.status_code == 200


def test_health_e_ready(client):
    assert client.get("/health").json()["status"] == "ok"
    assert client.get("/ready").json()["status"] == "ready"


def test_limite_invalido_no_ambiente_usa_o_padrao(client, nfe_xml, monkeypatch):
    monkeypatch.setenv("MAX_UPLOAD_MB", "dez")
    from app.config import max_upload_bytes

    assert max_upload_bytes() == 10 * 1024 * 1024
    assert _post(client, nfe_xml, "nota.xml").status_code == 200


def test_erro_inesperado_vira_500_padronizado_e_nao_quebra_o_contrato(client, nfe_xml, monkeypatch):
    def explode(_content):
        raise RuntimeError("falha simulada no parser")

    monkeypatch.setattr("app.main.extract_from_xml", explode)
    response = _post(client, nfe_xml, "nota.xml")

    assert response.status_code == 422
    body = response.json()
    assert body["code"] == "EXTRACAO_FALHOU"
    assert body["request_id"]
