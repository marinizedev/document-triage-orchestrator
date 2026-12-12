import re
from datetime import date
from typing import Optional
from app.schemas import ExtractedDocumentData, TriageStatus


def is_valid_cnpj(cnpj: Optional[str]) -> bool:
    if not cnpj:
        return False

    digits = re.sub(r"\D", "", cnpj)
    if len(digits) != 14 or len(set(digits)) == 1:
        return False

    def calc_digit(base: str, weights: list[int]) -> str:
        total = sum(int(d) * w for d, w in zip(base, weights))
        remainder = total % 11
        return "0" if remainder < 2 else str(11 - remainder)

    weights_1 = [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]
    weights_2 = [6] + weights_1

    d1 = calc_digit(digits[:12], weights_1)
    d2 = calc_digit(digits[:13], weights_2)

    return digits[-2:] == d1 + d2


def validate_document(
    data: ExtractedDocumentData,
    expected_competence: Optional[str] = None,  # Formato YYYY-MM
) -> tuple[TriageStatus, list[str], str]:
    issues: list[str] = []

    if not is_valid_cnpj(data.issuer_cnpj):
        issues.append("CNPJ do emissor ausente ou matematicamente inválido.")

    if data.total_amount is None or data.total_amount <= 0:
        issues.append("Valor total não identificado ou menor/igual a zero.")

    if data.issue_date is None:
        issues.append("Data de emissão não identificada no documento.")
    elif expected_competence:
        doc_competence = data.issue_date.strftime("%Y-%m")
                                                                                                                
        if doc_competence != expected_competence:
            issues.append(
                f"Competência divergente: documento emitido em {doc_competence}, esperado {expected_competence}."
            )

    if not issues:
        return (
            TriageStatus.APPROVED,
            [],
            "Encaminhar automaticamente para lançamento no ERP/sistema contábil.",
        )

    if len(issues) >= 3:
        return (
            TriageStatus.REJECTED,
            issues,
            "Notificar cliente automaticamente solicitando reenvio de documento legível.",
        )

    return (
        TriageStatus.MANUAL_REVIEW,
        issues,
        "Enviar para fila de conferência humana no Slack/Teams com os alertas destacados.",
    )
                                                                                                                                                                                                    