# Document Triage Orchestrator

Pipeline automatizado de recepção, extração híbrida (determinística + IA) e triagem de documentos fiscais e financeiros, combinando **n8n**, **FastAPI** e **Docker**.

## Problema de Negócio

Em rotinas contábeis e de backoffice, documentos enviados por clientes (XMLs de NF-e, recibos e PDFs fora de padrão) frequentemente chegam com CNPJ inválido, valor zerado ou competência divergente. A conferência manual consome horas operacionais e abre margem para falhas silenciosas antes do lançamento no ERP.

Este projeto automatiza a triagem inicial de ponta a ponta:

1. **Orquestração (`n8n`):** recebe o documento, envia para a API interna via rede Docker e roteia o destino conforme o parecer da triagem.
2. **Extração Híbrida (`FastAPI`):**
   - **XML (NF-e):** leitura determinística via `xmltodict` (0% de alucinação e zero custo de token).
   - **PDF:** extração de texto via `pdfplumber` com estruturação e classificação via **Google Gemini API** (e *fallback* automático por Regex quando não há chave configurada).
3. **Validação Contábil (`validator.py`):** verifica dígitos verificadores do CNPJ, valor total positivo, data de emissão e aderência à competência (`YYYY-MM`).
4. **Decisão Automatizada:** classifica cada arquivo em `APROVADO`, `REVISAO_MANUAL` ou `REJEITADO` com o motivo exato.

## Arquitetura

```text
[n8n Workflow] ──► POST /triage/document (FastAPI)
                         │
                         ├──► .xml ──► Extração Determinística (xmltodict)
                         └──► .pdf ──► pdfplumber ──► Gemini AI (ou Regex Fallback)
                         │
                         ▼
               [Motor de Validação Fiscal]
                         │
        ┌────────────────┼────────────────┐
        ▼                ▼                ▼
   [APROVADO]    [REVISAO_MANUAL]    [REJEITADO]
  (ERP Contábil)   (Fila Humana)   (Reenvio Cliente)
```

## Estrutura do Repositório

```text
document-triage-orchestrator/
├── api/
│   ├── app/
│   │   ├── main.py               # Endpoints REST (/health e /triage/document)
│   │   ├── schemas.py            # Contratos de dados com Pydantic
│   │   └── services/
│   │       ├── extractor.py      # Extração híbrida (XML, Gemini AI e Regex)
│   │       └── validator.py      # Regras de validação fiscal e competência
│   ├── tests/
│   │   └── test_triage.py        # Suíte de testes automatizados (Pytest)
│   ├── Dockerfile
│   └── requirements.txt
├── samples/                      # XMLs fictícios para demonstração (válido e inválido)
├── workflows/
│   └── triage_workflow.json      # Fluxo do n8n exportado para versionamento
├── .env.example
└── docker-compose.yml
```

## Como Executar Localmente

### 1. Subir os containers
```bash
cp .env.example .env
docker compose up --build -d
```

- **Documentação interativa da API (Swagger):** `http://localhost:8000/docs`
- **Interface visual do n8n:** `http://localhost:5678`

*(Opcional)* Para ativar a extração por IA em PDFs, preencha `GEMINI_API_KEY` no arquivo `.env` e reinicie com `docker compose restart triage-api`.

### 2. Importar o fluxo no n8n
1. Acesse `http://localhost:5678` e crie um novo workflow.
2. No menu superior direito (`...`), selecione **Import from File** e escolha `workflows/triage_workflow.json`.
3. Clique em **Execute** para processar `samples/nfe_valida.xml` (ou altere no nó *Read/Write Files from Disk* para `/files/nfe_invalida.xml` para testar o fluxo de rejeição).

### 3. Rodar os testes automatizados
```bash
docker compose exec triage-api pytest tests -v
```
