from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Form, Header
from sqlalchemy.orm import Session
from datetime import datetime
import uuid
import os

from app.database import get_db
from app.models import APIKey, User, Document, DocumentStatus
from app.utils.security import get_current_user
from app.utils.file_ops import save_upload_file
from app.tasks import process_document_task
from app.utils.audit import register_audit_log
from starlette.requests import Request

router = APIRouter(prefix="/integrations", tags=["Integrações & Webhooks"])

# --- GESTÃO DE CHAVES (No Frontend) ---

@router.post("/keys")
def create_api_key(label: str = Form(...), db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """ Gera um novo 'Certificado de Acesso' para uma pasta local """
    # Gera uma chave única estilo UUID
    new_key_str = f"intelli_{str(uuid.uuid4()).replace('-', '')}"
    
    api_key = APIKey(key=new_key_str, label=label, user_id=current_user.id)
    db.add(api_key)
    db.commit()
    return {"key": new_key_str, "label": label}

@router.get("/keys")
def list_my_keys(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    return db.query(APIKey).filter(APIKey.user_id == current_user.id, APIKey.is_active == True).all()

@router.delete("/keys/{key_id}")
def revoke_key(key_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    key = db.query(APIKey).filter(APIKey.id == key_id, APIKey.user_id == current_user.id).first()
    if key:
        db.delete(key)
        db.commit()
    return {"ok": True}

# --- WEBHOOK DE UPLOAD (O Script chama aqui) ---

async def verify_api_key(x_api_key: str = Header(...), db: Session = Depends(get_db)):
    """ Dependência que valida o 'Certificado' enviado no Header """
    key_entry = db.query(APIKey).filter(APIKey.key == x_api_key, APIKey.is_active == True).first()
    if not key_entry:
        raise HTTPException(status_code=401, detail="Certificado de acesso inválido ou revogado.")
    return key_entry.user # Retorna o usuário dono da chave

@router.post("/webhook/upload")
def webhook_upload_folder(
    request: Request,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    user: User = Depends(verify_api_key) # <--- Autenticação automática via Chave
):
    """ 
    Recebe arquivo da pasta monitorada.
    Já sabe quem é o usuário, a prefeitura e a secretaria pela chave.
    """
    if not file.filename.lower().endswith('.pdf'):
        raise HTTPException(400, "Apenas PDF.")

    if not user.tenant.is_active:
        raise HTTPException(403, "Prefeitura bloqueada.")

    # Título automático
    title = file.filename.replace(".pdf", "").replace("_", " ")

    new_doc = Document(
        title=title,
        doc_type="Importado via Pasta", # Marca especial
        file_path="", 
        status=DocumentStatus.PROCESSING,
        tenant_id=user.tenant_id,
        uploaded_by_id=user.id,
        department=user.department or "Geral" # Pega a secretaria do dono da chave
    )
    db.add(new_doc)
    db.commit()
    db.refresh(new_doc)
    
    try:
        saved_path = save_upload_file(file, user.tenant_id, new_doc.id)
        new_doc.file_path = saved_path
        db.commit()
        
        process_document_task.delay(new_doc.id, saved_path, user.tenant_id)
        
        # Auditoria
        register_audit_log(
            db, request,
            action="WEBHOOK_UPLOAD",
            resource_type="DOCUMENT",
            resource_id=str(new_doc.id),
            user=user,
            details=f"Arquivo importado automaticamente: {file.filename}"
        )
        
        return {"status": "received", "id": new_doc.id}
    except Exception as e:
        db.delete(new_doc)
        db.commit()
        raise HTTPException(500, str(e))