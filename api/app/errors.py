"""Erros de domínio da triagem.

Cada erro carrega um `code` estável (vai para o log, para o painel e para o ERP)
e um status HTTP próprio. A conversão para RFC 9457 (Problem Details) acontece
em `app.main`, para que o serviço de extração não precise conhecer HTTP.
"""

from __future__ import annotations


class DocumentTriageError(Exception):
    """Base para todo erro esperado (previsível) do fluxo de triagem."""

    code: str = "ERRO_DESCONHECIDO"
    http_status: int = 500
    title: str = "Erro ao processar documento"

    def __init__(self, detail: str, *, code: str | None = None) -> None:
        super().__init__(detail)
        self.detail = detail
        if code:
            self.code = code


class UnsupportedFileType(DocumentTriageError):
    code = "FORMATO_NAO_SUPORTADO"
    http_status = 415
    title = "Formato de arquivo não suportado"


class FileTooLarge(DocumentTriageError):
    code = "ARQUIVO_MUITO_GRANDE"
    http_status = 413
    title = "Arquivo excede o limite de tamanho"


class EmptyFile(DocumentTriageError):
    code = "ARQUIVO_VAZIO"
    http_status = 422
    title = "O arquivo enviado está vazio"


class CorruptedDocument(DocumentTriageError):
    code = "DOCUMENTO_CORROMPIDO"
    http_status = 422
    title = "Não foi possível ler o documento"


class UnsafeXml(DocumentTriageError):
    code = "XML_INSEGURO"
    http_status = 422
    title = "O XML enviado contém construções não permitidas"


class UnexpectedExtractionError(DocumentTriageError):
    code = "EXTRACAO_FALHOU"
    http_status = 422
    title = "Falha inesperada na extração"


class Unauthorized(DocumentTriageError):
    code = "NAO_AUTORIZADO"
    http_status = 401
    title = "Credencial ausente ou inválida"


class DocumentNotFound(DocumentTriageError):
    code = "DOCUMENTO_NAO_ENCONTRADO"
    http_status = 404
    title = "Documento não encontrado"
