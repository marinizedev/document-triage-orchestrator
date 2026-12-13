# Document Triage Orchestrator

[![CI](https://github.com/marinizedev/document-triage-orchestrator/actions/workflows/ci.yml/badge.svg)](https://github.com/marinizedev/document-triage-orchestrator/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.12-blue)
![Testes](https://img.shields.io/badge/testes-79%20passando-brightgreen)
![Cobertura](https://img.shields.io/badge/cobertura-98%25-brightgreen)

Pipeline automatizado de recepção, extração híbrida (determinística + IA) e triagem de documentos fiscais e financeiros, combinando **n8n**, **FastAPI** e **Docker**.

## Problema de negócio

Em rotinas contábeis e de backoffice, documentos enviados por clientes (XMLs de NF-e, recibos e PDFs fora de padrão) frequentemente chegam com CNPJ inválido, valor zerado ou competência divergente. A conferência manual consome horas operacionais e abre margem para falhas silenciosas antes do lançamento no ERP.

Este projeto automatiza a triagem inicial de ponta a ponta:

1. **Orquestração (`n8n`):** recebe o documento, envia para a API interna via rede Docker e roteia o destino conforme o parecer da triagem.
2. **Extração híbrida (`FastAPI`):**
   - **XML (NF-e):** leitura determinística via `xmltodict` + `defusedxml` (0% de alucinação e zero custo de token).
   - **PDF:** extração de texto via `pdfplumber` com estruturação por **Google Gemini** (saída estruturada por *schema*) e *fallback* automático por regex em qualquer falha.
3. **Motor de regras (`validator.py`):** CNPJ (dígito verificador), chave de acesso da NF-e (módulo 11), valor total, data de emissão e aderência à competência (`YYYY-MM`).
4. **Decisão por severidade:** cada achado tem um **código estável** (`CNPJ_INVALIDO`, `COMPETENCIA_DIVERGENTE`...) e uma severidade. Qualquer achado `CRITICO` rejeita; só alertas vão para revisão humana.

## Arquitetura

```text
[n8n Workflow] ──► POST /triage/document (FastAPI)
                         │
                         ├──► .xml ──► XML determinístico (defusedxml + xmltodict)
                         └──► .pdf ──► pdfplumber ──► Gemini (saída estruturada)
                                                        └──► regex (fallback)
                         │
                         ▼
               [Motor de regras com severidade]
                         │
        ┌────────────────┼────────────────┐
        ▼                ▼                ▼
   [APROVADO]    [REVISAO_MANUAL]    [REJEITADO]
  (ERP Contábil)   (Fila Humana)   (Reenvio Cliente)
```

## Contrato da API

### `POST /triage/document`

`multipart/form-data` com `file` (XML ou PDF) e `expected_competence` opcional (`YYYY-MM`).

```json
{
  "filename": "nfe_valida.xml",
  "status": "APROVADO",
  "extraction_method": "xml_deterministico",
  "extracted_data": {
    "document_type": "NF-e (XML)",
    "issuer_cnpj": "11222333000181",
    "issuer_name": "Papelaria Exemplo LTDA",
    "document_key": "35261211222333000181550010000000011000000018",
    "issue_date": "2026-12-05",
    "total_amount": 249.9,
    "expense_category": "Mercadorias / Insumos"
  },
  "findings": [],
  "validation_issues": [],
  "recommended_action": "Encaminhar automaticamente para lançamento no ERP/sistema contábil."
}
```

Quando algo não fecha, o `findings` explica **o quê** e **quão grave é**:

```json
{
  "status": "REVISAO_MANUAL",
  "findings": [
    {
      "code": "COMPETENCIA_DIVERGENTE",
      "severity": "ALERTA",
      "message": "Competência divergente: documento emitido em 2026-12, esperado 2026-11."
    }
  ]
}
```

> `validation_issues` continua sendo devolvido com as mensagens em texto para não quebrar o fluxo do n8n que já consome esse campo.

### Erros

Toda falha esperada segue o padrão **RFC 9457 (Problem Details)** — nunca um 500 mudo:

| Status | `code` | Quando acontece |
|--------|--------|-----------------|
| 401 | `NAO_AUTORIZADO` | `API_KEY` configurada e cabeçalho `X-API-Key` ausente/errado |
| 413 | `ARQUIVO_MUITO_GRANDE` | Upload acima de `MAX_UPLOAD_MB` |
| 415 | `FORMATO_NAO_SUPORTADO` | Conteúdo não é XML nem PDF (detectado por *magic bytes*) |
| 422 | `ARQUIVO_VAZIO` | Arquivo com 0 byte |
| 422 | `DOCUMENTO_CORROMPIDO` | XML malformado ou PDF ilegível |
| 422 | `XML_INSEGURO` | XML com DTD/entidade externa (XXE) |
| 422 | `VALIDACAO_FALHOU` | Parâmetro fora do contrato (ex.: competência `dezembro`) |
| 422 | `EXTRACAO_FALHOU` | Falha inesperada na extração |

```json
{
  "type": "https://api.document-triage/errors/arquivo_vazio",
  "title": "O arquivo enviado está vazio",
  "status": 422,
  "code": "ARQUIVO_VAZIO",
  "detail": "O arquivo enviado está vazio.",
  "request_id": "3f9a1c7b2d4e"
}
```

### Outros endpoints

- `GET /health` — liveness.
- `GET /ready` — readiness (aqui entram as dependências externas, como o Postgres).
- `GET /docs` — Swagger gerado automaticamente.

## Decisões de projeto

**XML nunca passa por IA.** Parser é determinístico, gratuito e auditável; IA só entra onde o formato é livre. O custo de token fica restrito ao caso que realmente precisa dele.

**Falha da IA não é falha da triagem.** Timeout, erro HTTP ou JSON inválido do provedor caem silenciosamente para o regex — o documento continua sendo triado. O erro fica registrado no log com `request_id`.

**"Não consegui ler" é diferente de "está errado".** PDF sem camada de texto (digitalização) não é rejeitado por campos vazios: vira `REVISAO_MANUAL` com o código `DOCUMENTO_ILEGIVEL`. Rejeitar o que não foi lido seria um falso positivo.

**Severidade em vez de contagem.** A regra antiga (`3 ou mais problemas = rejeitar`) dava o mesmo peso a um CNPJ inválido e a um alerta cosmético. Hoje um único achado crítico já rejeita, e a política é uma tabela legível — fácil de mover para configuração externa quando o negócio pedir.

**Valor monetário em `Decimal`.** `float` arredonda de forma binária; documento fiscal não admite centavo perdido.

## Estrutura do repositório

```text
document-triage-orchestrator/
├── api/
│   ├── app/
│   │   ├── main.py               # Endpoints, middleware de request_id, handlers RFC 9457
│   │   ├── schemas.py            # Contratos (Pydantic v2)
│   │   ├── config.py             # Configuração lida do ambiente
│   │   ├── errors.py             # Erros de domínio com código estável
│   │   ├── logging_config.py     # Logs estruturados em JSON
│   │   └── services/
│   │       ├── extractor.py      # Extração híbrida (XML, Gemini, regex)
│   │       └── validator.py      # Motor de regras com severidade
│   ├── tests/                    # 79 testes (unitários + integração)
│   ├── Dockerfile                # Multi-stage: runtime e dev
│   ├── pyproject.toml            # Ruff + Pytest
│   └── requirements*.txt
├── samples/                      # Documentos fictícios para demonstração
├── workflows/
│   └── triage_workflow.json      # Fluxo do n8n versionado
├── .github/workflows/ci.yml      # Lint, testes, build e smoke test
├── .env.example
└── docker-compose.yml
```

## Como executar

Requisitos: Docker e Docker Compose **2.24+**.

```bash
cp .env.example .env
docker compose up --build -d
```

- Swagger da API: `http://localhost:8000/docs`
- Interface do n8n: `http://localhost:5678`

O `triage-api` sobe com *healthcheck*, e o n8n só inicia quando a API está saudável (`condition: service_healthy`).

Para ativar a extração por IA em PDFs, preencha `GEMINI_API_KEY` no `.env` e rode `docker compose restart triage-api`. Sem chave, o sistema funciona normalmente usando regex.

### Importar o fluxo no n8n

1. Acesse `http://localhost:5678` e crie um novo workflow.
2. Menu `...` → **Import from File** → `workflows/triage_workflow.json`.
3. Clique em **Execute** para processar `samples/nfe_valida.xml`; troque para `/files/nfe_invalida.xml` para ver o caminho de rejeição.

### Testes

```bash
# dentro do container
docker compose exec triage-api pytest

# ou localmente
cd api
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
pytest --cov=app --cov-report=term-missing
```

A suíte cobre os caminhos que quebram na vida real: PDF multipágina, PDF sem texto, PDF corrompido, XML malformado, XML com entidade externa (XXE), XML com namespace da Portalfiscal, competência inválida, arquivo acima do limite e IA indisponível.

### Lint e formato

```bash
cd api
ruff check . && ruff format --check .
```

## Variáveis de ambiente

| Variável | Padrão | Função |
|----------|--------|--------|
| `GEMINI_API_KEY` | vazio | Liga a extração por IA em PDFs |
| `GEMINI_MODEL` | `gemini-2.5-flash` | Modelo usado na extração estruturada |
| `MAX_UPLOAD_MB` | `10` | Limite de upload (413 acima) |
| `API_KEY` | vazio | Exige `X-API-Key` na triagem (vazio = desligado) |
| `LOG_LEVEL` | `INFO` | Nível dos logs JSON |

## Limitações conhecidas

- **Sem OCR:** PDF digitalizado vai para revisão humana em vez de ser lido.
- **Só NF-e em XML:** NFS-e, CT-e e MDF-e têm *layouts* próprios e ainda não são suportados.
- **Sem persistência:** o resultado existe apenas na resposta HTTP (o histórico e a deduplicação entram com o Postgres).
- **Processamento síncrono:** o parsing roda dentro da requisição; documentos grandes vão para fila na próxima etapa.
- **n8n sem autenticação própria:** adequado para ambiente local, não para exposição pública.

## Próximos passos

1. Postgres + Alembic: histórico, `audit_log` e idempotência por SHA-256 da chave de acesso.
2. Fila (Redis + worker) e API assíncrona com `202 + job_id`.
3. Métricas Prometheus e `/ready` checando o banco.
4. Benchmark determinístico × IA: acurácia de campos, latência p95 e custo por documento.
