from typing import Optional
from fastapi import FastAPI, File, Form, HTTPException, UploadFile

from app.schemas import TriageResponse
from app.services.extractor import extract_from_pdf, extract_from_xml
from app.services.validator import validate_document

app = FastAPI(
    title="Document Triage Orchestrator API",
    description="API de extração híbrida (Determinística + IA) e validação fiscal para orquestração de documentos.",
    version="1.0.0",
)


@app.get("/health")
def health_check():
    return {"status": "ok", "service": "triage-api"}


@app.post("/triage/document", response_model=TriageResponse)
async def triage_document(
    file: UploadFile = File(...),
    expected_competence: Optional[str] = Form(default=None, description="Competência esperada no formato YYYY-MM"),
):
    filename = file.filename or "documento_sem_nome"
    lower_name = filename.lower()

    if not (lower_name.endswith(".xml") or lower_name.endswith(".pdf")):
        raise HTTPException(
            status_code=400,
            detail="Formato não suportado. Envie um arquivo .xml (NF-e) ou .pdf.",
        )

    file_bytes = await file.read()
    if not file_bytes:
        raise HTTPException(status_code=400, detail="O arquivo enviado está vazio.")

    if lower_name.endswith(".xml"):
        extracted_data, method = extract_from_xml(file_bytes)
    else:
        extracted_data, method = await extract_from_pdf(file_bytes)

    status, issues, action = validate_document(extracted_data, expected_competence)

    return TriageResponse(
        filename=filename,
        status=status,
        extraction_method=method,
        extracted_data=extracted_data,
        validation_issues=issues,
        recommended_action=action,
    )
                                                                                            