-- Views analíticas do Document Triage Orchestrator.
-- Podem ser recriadas com segurança durante o desenvolvimento.

CREATE OR REPLACE VIEW vw_triage_summary_by_status AS
SELECT
    status,
    COUNT(*) AS document_count,
    COALESCE(SUM(total_amount), 0) AS total_amount,
    COALESCE(AVG(total_amount), 0) AS average_amount,
    MAX(created_at) AS last_processed_at
FROM triage_documents
GROUP BY status
ORDER BY status;


CREATE OR REPLACE VIEW vw_triage_monthly_volume AS
SELECT
    DATE_TRUNC('month', created_at)::date AS competence_month,
    COUNT(*) AS total_documents,
    COUNT(*) FILTER (
        WHERE status = 'APROVADO'
    ) AS approved_documents,
    COUNT(*) FILTER (
        WHERE status = 'REVISAO_MANUAL'
    ) AS manual_review_documents,
    COUNT(*) FILTER (
        WHERE status = 'REJEITADO'
    ) AS rejected_documents,
    COALESCE(SUM(total_amount), 0) AS total_amount
FROM triage_documents
GROUP BY DATE_TRUNC('month', created_at)::date
ORDER BY competence_month;


CREATE OR REPLACE VIEW vw_triage_issuer_quality AS
SELECT
    COALESCE(issuer_cnpj, 'NAO_INFORMADO') AS issuer_cnpj,
    COALESCE(issuer_name, 'Não informado') AS issuer_name,
    COUNT(*) AS total_documents,
    COUNT(*) FILTER (
        WHERE status = 'APROVADO'
    ) AS approved_documents,
    COUNT(*) FILTER (
        WHERE status = 'REVISAO_MANUAL'
    ) AS manual_review_documents,
    COUNT(*) FILTER (
        WHERE status = 'REJEITADO'
    ) AS rejected_documents,
    ROUND(
        100.0 * COUNT(*) FILTER (
            WHERE status = 'REJEITADO'
        ) / NULLIF(COUNT(*), 0),
        2
    ) AS rejection_rate_percent,
    COALESCE(SUM(total_amount), 0) AS total_amount
FROM triage_documents
GROUP BY
    COALESCE(issuer_cnpj, 'NAO_INFORMADO'),
    COALESCE(issuer_name, 'Não informado')
ORDER BY rejected_documents DESC, total_documents DESC;