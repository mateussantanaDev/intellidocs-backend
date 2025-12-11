from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session
from jose import jwt, JWTError
from app.database import get_db
from app.models import Document, DocumentPage
from app.config import settings
from app.utils.security import get_current_user, create_share_token
from app.models import User
from app.utils.audit import register_audit_log

router = APIRouter(prefix="/public", tags=["Acesso Público"])

@router.post("/share/{doc_id}")
def generate_share_link(doc_id: int, request: Request, hours: int = 24, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    doc = db.query(Document).filter(Document.id == doc_id).first()
    if not doc or (current_user.role != "super_admin" and doc.tenant_id != current_user.tenant_id): raise HTTPException(404)
        
    token = create_share_token(doc.id, hours)
    register_audit_log(db, request, action="SHARE_CREATE", resource_type="DOCUMENT", resource_id=str(doc.id), user=current_user, details=f"Link {hours}h")
    return {"token": token, "url_path": f"/view/{token}"}

@router.get("/view/{token}")
def view_shared_document(token: str, request: Request, db: Session = Depends(get_db)):
    try:
        payload = jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
        if payload.get("type") != "share_token": raise Exception()
        doc_id = payload.get("sub")
    except: raise HTTPException(401, "Link inválido")
        
    doc = db.query(Document).filter(Document.id == doc_id).first()
    if not doc: raise HTTPException(404)
    
    pages = db.query(DocumentPage).filter(DocumentPage.document_id == doc.id).order_by(DocumentPage.page_number).all()
    register_audit_log(db, request, action="PUBLIC_VIEW", resource_type="DOCUMENT", resource_id=str(doc.id), details="Via Link")

    return {"title": doc.title, "type": doc.doc_type, "created_at": doc.created_at, "total_pages": doc.total_pages, "pages": [{"page_number": p.page_number, "image_url": f"/static/{p.image_path}", "text": p.text_content} for p in pages]}