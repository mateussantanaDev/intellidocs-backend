from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from typing import List, Optional
from pydantic import BaseModel
from datetime import datetime, timedelta

from app.database import get_db
from app.models import AuditLog, User, UserRole
from app.utils.security import get_current_user

router = APIRouter(prefix="/audit", tags=["Auditoria"])

class AuditLogResponse(BaseModel):
    id: int
    user_email: str
    action: str
    resource_type: str
    resource_id: Optional[str]
    details: Optional[str]
    ip_address: str
    created_at: datetime
    class Config: from_attributes = True

@router.get("/", response_model=List[AuditLogResponse])
def get_audit_logs(
    limit: int = 100,
    action: Optional[str] = None,
    user_id: Optional[int] = None,
    start_date: Optional[str] = None, # Formato YYYY-MM-DD
    end_date: Optional[str] = None,   # Formato YYYY-MM-DD
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    if current_user.role not in [UserRole.SUPER_ADMIN, UserRole.ADMIN, UserRole.GESTOR]: 
        raise HTTPException(403, "Acesso negado.")

    query = db.query(AuditLog)

    # 1. Segurança: Filtra pela prefeitura do usuário (se não for Super Admin)
    if current_user.role != UserRole.SUPER_ADMIN:
        query = query.filter(AuditLog.tenant_id == current_user.tenant_id)

    # 2. Filtros Dinâmicos
    if action and action != "Todos":
        query = query.filter(AuditLog.action == action)
        
    if user_id:
        query = query.filter(AuditLog.user_id == user_id)
        
    if start_date:
        try:
            # Começo do dia (00:00:00)
            s_date = datetime.strptime(start_date, "%Y-%m-%d")
            query = query.filter(AuditLog.created_at >= s_date)
        except: pass

    if end_date:
        try:
            # Final do dia (23:59:59)
            e_date = datetime.strptime(end_date, "%Y-%m-%d") + timedelta(days=1) - timedelta(seconds=1)
            query = query.filter(AuditLog.created_at <= e_date)
        except: pass

    return query.order_by(AuditLog.created_at.desc()).limit(limit).all()