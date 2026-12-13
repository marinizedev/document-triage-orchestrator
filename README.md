# Document Triage Orchestrator

[![CI](https://github.com/marinizedev/document-triage-orchestrator/actions/workflows/ci.yml/badge.svg)](https://github.com/marinizedev/document-triage-orchestrator/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.12-blue)
![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-009688)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-16-336791)
![Docker](https://img.shields.io/badge/Docker-Compose-2496ED)
![Testes](https://img.shields.io/badge/testes-61%20passando-brightgreen)
![Cobertura](https://img.shields.io/badge/cobertura-91%25-brightgreen)

Sistema de automação para recepção, extração, validação e persistência de documentos fiscais e financeiros.

O projeto combina **FastAPI**, **PostgreSQL**, **SQLAlchemy**, **Docker**, **n8n**, regras determinísticas e inteligência artificial para transformar documentos não estruturados em decisões auditáveis.

---

## Visão geral

O sistema recebe XMLs de NF-e e PDFs, extrai os dados relevantes, valida regras fiscais e retorna uma decisão operacional:

- `APROVADO`;

- `REVISAO_MANUAL`;

- `REJEITADO`.

Cada documento processado pode ser persistido no PostgreSQL com:

- resultado da triagem;

- dados extraídos;

- achados de validação;

- método de extração;

- SHA-256 para idempotência;

- data de processamento;

- eventos de auditoria.

Além da API transacional, o projeto possui views SQL analíticas e endpoints para consulta de indicadores operacionais.

---

## Problema de negócio

Em rotinas contábeis e administrativas, documentos enviados por clientes frequentemente apresentam:

- CNPJ inválido;

- valor total ausente ou zerado;

- data de emissão inconsistente;

- competência divergente;

- XML malformado;

- PDF digitalizado sem camada de texto;

- documentos duplicados;

- formatos não suportados.

A conferência manual desses arquivos consome tempo e pode gerar falhas antes do lançamento no ERP.

O objetivo deste projeto é automatizar a primeira camada de análise, mantendo rastreabilidade e separando claramente:

1. documento válido;

1. documento inválido;

1. documento que precisa de revisão humana;

1. documento que já foi processado anteriormente.

---

## Arquitetura

```
┌──────────────────────┐
│      n8n / Cliente   │
└──────────┬───────────┘
           │
           │ POST /triage/document
           ▼
┌──────────────────────────────┐
│            FastAPI           │
│                              │
│  - limite de upload          │
│  - detecção por magic bytes  │
│  - request_id                │
│  - erros RFC 9457            │
└──────────────┬───────────────┘
               │
       ┌───────┴────────┐
       │                │
       ▼                ▼
┌─────────────┐  ┌──────────────┐
│ XML         │  │ PDF          │
│ determinís. │  │ pdfplumber   │
│ defusedxml  │  │              │
│ xmltodict   │  └──────┬───────┘
└──────┬──────┘         │
       │                ▼
       │         ┌──────────────┐
       │         │ Gemini IA    │
       │         │ saída        │
       │         │ estruturada  │
       │         └──────┬───────┘
       │                │
       │                ▼
       │         ┌──────────────┐
       │         │ Regex        │
       │         │ fallback     │
       │         └──────┬───────┘
       │                │
       └────────┬───────┘
                ▼
┌──────────────────────────────┐
│ Motor de regras              │
│                              │
│ - CNPJ                       │
│ - chave NF-e                 │
│ - valor                      │
│ - data                       │
│ - competência                │
│ - legibilidade               │
└──────────────┬───────────────┘
               ▼
┌──────────────────────────────┐
│ Decisão                      │
│                              │
│ APROVADO                     │
│ REVISAO_MANUAL               │
│ REJEITADO                    │
└──────────────┬───────────────┘
               ▼
┌──────────────────────────────┐
│ PostgreSQL                   │
│                              │
│ triage_documents             │
│ audit_events                 │
│ views analíticas             │
└──────────────────────────────┘
```

---

## Principais tecnologias

| Categoria | Tecnologia |
| --- | --- |
| API | FastAPI |
| Linguagem | Python 3.12 |
| Validação | Pydantic v2 |
| Banco transacional | PostgreSQL 16 |
| ORM | SQLAlchemy 2 |
| Driver assíncrono | asyncpg |
| Testes | Pytest, pytest-cov |
| Qualidade | Ruff |
| Containers | Docker Compose |
| Orquestração | n8n |
| XML | defusedxml, xmltodict |
| PDF | pdfplumber |
| IA | Google Gemini |
| Persistência local de testes | SQLite + aiosqlite |

---

## Fluxo de processamento

### XML

XMLs são processados de forma determinística:

```
XML
 ↓
Proteção contra XXE
 ↓
Parse com namespace
 ↓
Extração de campos fiscais
 ↓
Validação por regras
 ↓
Persistência
```

A IA não é usada para XML porque o formato é estruturado e pode ser interpretado de maneira determinística, auditável e sem custo de tokens.

### PDF

PDFs seguem uma estratégia híbrida:

```
PDF
 ↓
Extração de todas as páginas
 ↓
Gemini com resposta estruturada
 ↓
Fallback automático para regex
 ↓
Validação
 ↓
Persistência
```

Quando o PDF não possui camada de texto, o documento não é automaticamente rejeitado. Ele é encaminhado para `REVISAO_MANUAL` com o achado `DOCUMENTO_ILEGIVEL`.

---

## Motor de regras

Os achados possuem código estável, severidade e mensagem legível:

```json
{
  "code": "COMPETENCIA_DIVERGENTE",
  "severity": "ALERTA",
  "message": "Competência divergente: documento emitido em 2026-12, esperado 2026-11."
}
```

A política de decisão é baseada na severidade:

- qualquer achado `CRITICO` pode rejeitar o documento;

- somente alertas podem encaminhar para revisão manual;

- ausência de achados críticos permite aprovação;

- documento ilegível é tratado separadamente de documento inválido.

Exemplos de códigos:

```
CNPJ_INVALIDO
CHAVE_NFE_INVALIDA
VALOR_AUSENTE
DATA_EMISSAO_AUSENTE
COMPETENCIA_DIVERGENTE
DOCUMENTO_ILEGIVEL
DOCUMENTO_CORROMPIDO
FORMATO_NAO_SUPORTADO
```

---

## Persistência e idempotência

Cada documento processado recebe uma chave de idempotência baseada no SHA-256 do conteúdo original:

```
SHA-256(documento) → idempotency_key
```

Se o mesmo arquivo for enviado novamente:

- não é criada uma segunda linha em `triage_documents`;

- a triagem existente é reutilizada;

- um novo evento `TRIAGEM_REUTILIZADA` é registrado em `audit_events`.

Essa abordagem evita duplicações em cenários comuns de automação, como:

- reprocessamento do n8n;

- retry de requisição;

- timeout do cliente;

- envio duplicado pelo usuário;

- processamento concorrente.

---

## Auditoria

A tabela `audit_events` registra eventos operacionais persistentes.

Exemplos:

```
TRIAGEM_CONCLUIDA
TRIAGEM_REUTILIZADA
```

A diferença entre dados de negócio e auditoria é:

```
triage_documents
→ um registro por documento único

audit_events
→ vários eventos ao longo da vida do documento
```

Exemplo de evento:

```json
{
  "filename": "nfe_valida.xml",
  "idempotency_key": "a9d5bd8d...",
  "status": "APROVADO",
  "extraction_method": "xml_deterministico",
  "finding_codes": []
}
```

Logs continuam sendo enviados em JSON para stdout. O PostgreSQL guarda o histórico operacional necessário para consulta e auditoria; ele não substitui um coletor especializado de logs.

---

## Contrato da API

### `POST /triage/document`

Recebe `multipart/form-data` com:

- `file`: XML ou PDF;

- `expected_competence`: competência opcional no formato `YYYY-MM`.

Exemplo de resposta:

```json
{
  "document_id": "60b877dc-6040-4aaa-9f8c-eceaecf6fc82",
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

O campo `validation_issues` é mantido para compatibilidade com fluxos antigos do n8n.

### `GET /triage/documents`

Lista o histórico persistido com paginação e filtros.

Parâmetros:

```
status
issuer_cnpj
limit
offset
```

Exemplo:

```
GET /triage/documents?status=REJEITADO&limit=20&offset=0
```

### `GET /triage/documents/{document_id}`

Consulta uma triagem persistida pelo UUID.

Quando o documento não existe, retorna `404` com Problem Details:

```json
{
  "type": "https://api.document-triage/errors/documento_nao_encontrado",
  "title": "Documento não encontrado",
  "status": 404,
  "code": "DOCUMENTO_NAO_ENCONTRADO",
  "detail": "Nenhum documento foi encontrado para o ID informado.",
  "request_id": "4912b288f075"
}
```

### Endpoints analíticos

| Método | Endpoint | Origem |
| --- | --- | --- |
| `GET` | `/analytics/summary` | `vw_triage_summary_by_status` |
| `GET` | `/analytics/monthly-volume` | `vw_triage_monthly_volume` |
| `GET` | `/analytics/issuer-quality` | `vw_triage_issuer_quality` |

### Healthchecks e documentação

| Método | Endpoint | Descrição |
| --- | --- | --- |
| `GET` | `/health` | Verifica se a aplicação está viva |
| `GET` | `/ready` | Verifica a disponibilidade do PostgreSQL |
| `GET` | `/docs` | Swagger interativo da API |

---

## Tratamento de erros

As falhas esperadas seguem o padrão RFC 9457 — Problem Details.

| HTTP | Código | Situação |
| --- | --- | --- |
| 401 | `NAO_AUTORIZADO` | API key ausente ou inválida |
| 404 | `DOCUMENTO_NAO_ENCONTRADO` | UUID inexistente |
| 413 | `ARQUIVO_MUITO_GRANDE` | Upload acima do limite |
| 415 | `FORMATO_NAO_SUPORTADO` | Conteúdo não reconhecido como XML ou PDF |
| 422 | `ARQUIVO_VAZIO` | Arquivo sem conteúdo |
| 422 | `DOCUMENTO_CORROMPIDO` | XML malformado ou PDF ilegível |
| 422 | `XML_INSEGURO` | DTD ou entidade externa |
| 422 | `VALIDACAO_FALHOU` | Parâmetro fora do contrato |
| 422 | `EXTRACAO_FALHOU` | Falha esperada durante a extração |
| 500 | `ERRO_INTERNO` | Falha inesperada não prevista |

---

## Views analíticas

O arquivo `sql/analytics_views.sql` cria três views:

### `vw_triage_summary_by_status`

Resume:

- quantidade de documentos por status;

- valor total;

- valor médio;

- último processamento.

### `vw_triage_monthly_volume`

Resume:

- volume mensal;

- aprovados;

- rejeitados;

- revisão manual;

- valor total por mês.

### `vw_triage_issuer_quality`

Resume:

- quantidade por emissor;

- documentos aprovados;

- documentos rejeitados;

- taxa de rejeição;

- valor total por emissor.

Para aplicar as views:

```
Get-Content .\sql\analytics_views.sql -Raw |
    docker compose exec -T postgres psql -U triage -d triage
```

Para consultar:

```
docker compose exec postgres psql -U triage -d triage -c "SELECT * FROM vw_triage_summary_by_status;"
docker compose exec postgres psql -U triage -d triage -c "SELECT * FROM vw_triage_monthly_volume;"
docker compose exec postgres psql -U triage -d triage -c "SELECT * FROM vw_triage_issuer_quality;"
```

---

## Estrutura do repositório

```
document-triage-orchestrator/
├── api/
│   ├── app/
│   │   ├── main.py
│   │   ├── schemas.py
│   │   ├── config.py
│   │   ├── errors.py
│   │   ├── logging_config.py
│   │   ├── db.py
│   │   ├── models.py
│   │   ├── database_init.py
│   │   └── services/
│   │       ├── extractor.py
│   │       ├── validator.py
│   │       ├── persistence.py
│   │       └── audit.py
│   ├── tests/
│   │   ├── conftest.py
│   │   ├── test_api.py
│   │   ├── test_extractor.py
│   │   ├── test_validator.py
│   │   ├── test_triage.py
│   │   ├── test_persistence.py
│   │   └── test_history_and_analytics.py
│   ├── Dockerfile
│   ├── pyproject.toml
│   └── requirements*.txt
├── samples/
├── sql/
│   └── analytics_views.sql
├── workflows/
│   └── triage_workflow.json
├── .github/
│   └── workflows/
│       └── ci.yml
├── .env.example
├── .gitignore
├── docker-compose.yml
├── LICENSE
└── README.md
```

O arquivo local abaixo é ignorado pelo Git:

```
api/triage_test.db
```

Caches, ambientes virtuais, arquivos `.env` e artefatos de teste também são ignorados. O arquivo `.env.example` permanece versionado como referência de configuração.

---

## Como executar com Docker

### Requisitos

- Docker Desktop;

- Docker Compose v2.24 ou superior;

- Git.

Na raiz do projeto:

```
docker compose up --build -d
```

Verifique os serviços:

```
docker compose ps
```

O resultado esperado inclui:

```
triage-postgres    Up (healthy)
triage-api         Up (healthy)
n8n-orchestrator   Up (healthy)
```

Acesse:

```
API Swagger: http://localhost:8000/docs
API health:  http://localhost:8000/health
API ready:   http://localhost:8000/ready
n8n:         http://localhost:5678
```

Para visualizar logs:

```
docker compose logs -f triage-api
docker compose logs -f postgres
```

Para parar os containers preservando os dados:

```
docker compose down
```

Não use `docker compose down -v` sem necessidade, pois esse comando remove o volume do PostgreSQL.

---

## Execução local no Windows

Na raiz do projeto:

```
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r api\requirements-dev.txt
```

Entre na pasta da API:

```
cd api
```

Execute os testes:

```
python -m pytest --cov=app --cov-report=term-missing --cov-fail-under=90
```

Corrija automaticamente o estilo:

```
ruff check . --fix
ruff format .
```

Valide sem alterar arquivos:

```
ruff check .
ruff format --check .
```

---

## Variáveis de ambiente

| Variável | Padrão | Função |
| --- | --- | --- |
| `DATABASE_URL` | SQLite local | URL assíncrona do banco |
| `DATABASE_ECHO` | `false` | Exibe SQL gerado pelo SQLAlchemy |
| `GEMINI_API_KEY` | vazio | Ativa extração por IA em PDFs |
| `GEMINI_MODEL` | `gemini-2.5-flash` | Modelo usado na extração |
| `MAX_UPLOAD_MB` | `10` | Limite máximo de upload |
| `API_KEY` | vazio | Ativa autenticação por `X-API-Key` |
| `LOG_LEVEL` | `INFO` | Nível dos logs estruturados |

No Docker Compose, a aplicação utiliza:

```
postgresql+asyncpg://triage:triage@postgres:5432/triage
```

Fora do Docker, os testes usam:

```
sqlite+aiosqlite:///./triage_test.db
```

Na CI, o smoke test utiliza um SQLite temporário em `/tmp` e executa a API com um único worker Uvicorn.

---

## Testes e qualidade

A suíte possui **61 testes automatizados** e **91% de cobertura**.

Os testes cobrem:

- extração XML determinística;

- XML com namespace;

- proteção contra XXE;

- XML malformado;

- extração de PDF multipágina;

- PDF sem camada de texto;

- fallback por regex;

- falha do provedor de IA;

- validação de CNPJ;

- validação da chave de acesso da NF-e;

- competência inválida;

- arquivos vazios;

- formatos não suportados;

- limite de upload;

- respostas RFC 9457;

- criação de tabelas;

- cálculo de SHA-256;

- persistência de documentos;

- idempotência;

- eventos de auditoria;

- consulta de histórico;

- documento inexistente;

- filtros;

- paginação;

- resumo analítico por status;

- volume mensal;

- qualidade por emissor;

- serialização de valores monetários.

A CI do GitHub Actions executa:

1. lint com Ruff;

1. verificação de formatação;

1. testes com cobertura mínima de 90%;

1. build da imagem Docker;

1. smoke test do container com SQLite temporário e um worker Uvicorn.

### Executar localmente

```
cd api

python -m pytest --cov=app --cov-report=term-missing --cov-fail-under=90

ruff check .
ruff format --check .
```

---

## Decisões técnicas

### XML não passa por IA

XML é estruturado e deve ser processado deterministicamente. Isso reduz custo, latência e risco de interpretação incorreta.

### IA possui fallback

Falha de timeout, resposta inválida ou indisponibilidade do Gemini não interrompe automaticamente a triagem de PDFs textuais. O sistema utiliza regex como fallback.

### Documento ilegível não é documento inválido

Um PDF escaneado sem camada de texto não deve ser automaticamente rejeitado. Ele precisa de revisão humana.

### Severidade é melhor que quantidade de erros

Um único CNPJ inválido pode ser mais grave que vários alertas operacionais. Por isso, a decisão usa severidade e códigos estáveis.

### PostgreSQL é persistência de negócio

O PostgreSQL guarda documentos processados, resultados e auditoria.

Logs operacionais continuam sendo emitidos em JSON para stdout e podem ser encaminhados posteriormente para Loki, Datadog, CloudWatch ou outro coletor.

### Redis ainda não é necessário

Redis poderá ser adicionado futuramente para:

- fila de processamento assíncrono;

- cache;

- rate limiting;

- controle de jobs.

Ele não será utilizado como armazenamento principal de logs ou auditoria.

---

## Limitações atuais

- Não há OCR para PDFs digitalizados;

- o suporte XML está focado em NF-e;

- a criação inicial de tabelas usa `Base.metadata.create_all`;

- ainda não há migrações Alembic;

- o processamento é síncrono;

- documentos grandes ainda não são enviados para worker;

- o n8n está configurado principalmente para ambiente local;

- métricas Prometheus ainda não foram adicionadas;

- o dashboard analítico ainda será construído.

---

## Próximos passos

1. Adicionar migrações versionadas com Alembic;

1. criar dashboard operacional consumindo os endpoints analíticos;

1. criar benchmark entre extração determinística, Gemini e regex;

1. medir latência média, p95 e taxa de fallback da IA;

1. adicionar métricas Prometheus;

1. implementar OCR para PDFs digitalizados;

1. processar documentos assincronamente com `202 Accepted` e `job_id`;

1. introduzir Redis somente quando houver necessidade real de worker, cache ou rate limit;

1. criar uma camada analítica com dbt ou consultas materializadas.

---

## Licença

Este projeto está disponível sob a licença MIT.

---

## Autora

**Marinize Santana**: estudante de Análise e Desenvolvimento de Sistemas (ADS) e **Engenheira de Dados em formação**.

[![LinkedIn — Marinize Santana](https://img.shields.io/badge/LinkedIn-Marinize%20Santana-0A66C2?logo=linkedin&logoColor=white)](https://linkedin.com/in/marinize-santana-47bb2b372)
[![Portfólio — Marinize Santana](https://img.shields.io/badge/Portf%C3%B3lio-marinizesantana.com.br-5B4B8A?logo=googlechrome&logoColor=white)](https://marinizesantana.com.br)
