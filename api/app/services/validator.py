"""Motor de regras da triagem.

A política deixou de ser `len(issues) >= 3` (contagem) e passou a ser
severidade: qualquer achado CRÍTICO rejeita; só alertas vão para revisão.
Cada achado tem um código estável, que pode ser consumido pelo n8n, pelo ERP
e pelo painel sem depender do texto da mensagem.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass

from app.schemas import ExtractedDocumentData, Finding, Severity, TriageStatus

CNPJ_WEIGHTS_1 = [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]


def is_valid_cnpj(cnpj: str | None) -> bool:
    if not cnpj:
        return False

    digits = re.sub(r"\D", "", str(cnpj))
    if len(digits) != 14 or len(set(digits)) == 1:
        return False

    def calc_digit(base: str, weights: list[int]) -> str:
        total = sum(int(d) * w for d, w in zip(base, weights, strict=False))
        remainder = total % 11
        return "0" if remainder < 2 else str(11 - remainder)

    weights_2 = [6] + CNPJ_WEIGHTS_1
    d1 = calc_digit(digits[:12], CNPJ_WEIGHTS_1)
    d2 = calc_digit(digits[:13], weights_2)

    return digits[-2:] == d1 + d2


def is_valid_nfe_access_key(key: str | None) -> bool:
    """Valida o dígito verificador (módulo 11) da chave de acesso da NF-e."""
    if not key:
        return False

    digits = re.sub(r"\D", "", str(key))
    if len(digits) != 44 or len(set(digits)) == 1:
        return False

    weights: list[int] = []
    weight = 2
    for _ in range(43):
        weights.append(weight)
        weight = 2 if weight == 9 else weight + 1
    weights.reverse()

    total = sum(int(d) * w for d, w in zip(digits[:43], weights, strict=False))
    remainder = total % 11
    dv = 0 if remainder in (0, 1) else 11 - remainder
    return int(digits[43]) == dv


@dataclass(frozen=True)
class Context:
    expected_competence: str | None = None
    readable: bool = True


@dataclass(frozen=True)
class Rule:
    code: str
    severity: Severity
    message: str
    violated: Callable[[ExtractedDocumentData, Context], bool]


RULES: tuple[Rule, ...] = (
    Rule(
        "DOCUMENTO_ILEGIVEL",
        Severity.WARNING,
        "Documento sem camada de texto (provável digitalização); campos não puderam ser lidos.",
        lambda d, c: not c.readable,
    ),
    Rule(
        "CNPJ_INVALIDO",
        Severity.CRITICAL,
        "CNPJ do emissor ausente ou matematicamente inválido.",
        lambda d, c: c.readable and not is_valid_cnpj(d.issuer_cnpj),
    ),
    Rule(
        "VALOR_INVALIDO",
        Severity.CRITICAL,
        "Valor total não identificado ou menor/igual a zero.",
        lambda d, c: c.readable and (d.total_amount is None or d.total_amount <= 0),
    ),
    Rule(
        "DATA_AUSENTE",
        Severity.CRITICAL,
        "Data de emissão não identificada no documento.",
        lambda d, c: c.readable and d.issue_date is None,
    ),
    Rule(
        "COMPETENCIA_DIVERGENTE",
        Severity.WARNING,
        "Competência do documento difere da competência esperada.",
        lambda d, c: bool(
            c.readable
            and c.expected_competence
            and d.issue_date
            and d.issue_date.strftime("%Y-%m") != c.expected_competence
        ),
    ),
    Rule(
        "CHAVE_ACESSO_INVALIDA",
        Severity.WARNING,
        "Chave de acesso da NF-e presente, mas com dígito verificador inválido.",
        lambda d, c: c.readable and bool(d.document_key) and not is_valid_nfe_access_key(d.document_key),
    ),
)


def evaluate(
    data: ExtractedDocumentData, expected_competence: str | None = None, readable: bool = True
) -> list[Finding]:
    """Roda todas as regras e devolve os achados, na ordem em que falharam."""
    context = Context(expected_competence=expected_competence, readable=readable)
    findings: list[Finding] = []
    for rule in RULES:
        if rule.violated(data, context):
            message = rule.message
            if rule.code == "COMPETENCIA_DIVERGENTE" and data.issue_date:
                message = (
                    f"Competência divergente: documento emitido em "
                    f"{data.issue_date.strftime('%Y-%m')}, esperado {expected_competence}."
                )
            findings.append(Finding(code=rule.code, severity=rule.severity, message=message))
    return findings


def decide(findings: list[Finding]) -> TriageStatus:
    """Matriz de decisão: crítico rejeita; alerta revisa; silêncio aprova."""
    if any(f.severity is Severity.CRITICAL for f in findings):
        return TriageStatus.REJECTED
    if any(f.severity is Severity.WARNING for f in findings):
        return TriageStatus.MANUAL_REVIEW
    return TriageStatus.APPROVED


RECOMMENDED_ACTIONS: dict[TriageStatus, str] = {
    TriageStatus.APPROVED: "Encaminhar automaticamente para lançamento no ERP/sistema contábil.",
    TriageStatus.MANUAL_REVIEW: "Enviar para fila de conferência humana com os alertas destacados.",
    TriageStatus.REJECTED: "Notificar o cliente solicitando correção ou reenvio do documento.",
}


def validate_document(
    data: ExtractedDocumentData,
    expected_competence: str | None = None,
    readable: bool = True,
) -> tuple[TriageStatus, list[Finding], str]:
    """Compatibilidade: devolve status, achados e ação recomendada em uma chamada."""
    findings = evaluate(data, expected_competence, readable)
    status = decide(findings)
    return status, findings, RECOMMENDED_ACTIONS[status]
