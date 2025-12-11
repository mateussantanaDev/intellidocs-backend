from fastapi import APIRouter, Depends, HTTPException, Body, Request
from sqlalchemy.orm import Session
from typing import List, Optional
from pydantic import BaseModel
from datetime import datetime
from app.database import get_db
from app.models import Notification, User, Tenant
from app.utils.security import get_current_user, get_super_admin
from app.utils.notifications import create_notification
from app.utils.audit import register_audit_log

router = APIRouter(prefix="/notifications", tags=["Notificações"])

class NotificationResponse(BaseModel):
    id: int
    title: str
    message: str
    type: str
    is_read: bool
    created_at: datetime
    class Config: from_attributes = True

class SendNotificationRequest(BaseModel):
    title: str
    message: str
    type: str = "info"
    target_tenant_id: Optional[int] = None

@router.get("/", response_model=List[NotificationResponse])
def get_my_notifications(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    return db.query(Notification).filter(Notification.user_id == current_user.id).order_by(Notification.created_at.desc()).limit(20).all()

@router.patch("/{notif_id}/read")
def mark_as_read(notif_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    notif = db.query(Notification).filter(Notification.id == notif_id, Notification.user_id == current_user.id).first()
    if notif: notif.is_read = True; db.commit()
    return {"ok": True}

@router.post("/mark-all-read")
def mark_all_read(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    db.query(Notification).filter(Notification.user_id == current_user.id, Notification.is_read == False).update({"is_read": True})
    db.commit()
    return {"ok": True}

@router.post("/send")
def send_broadcast_notification(
    request: Request,
    req_data: SendNotificationRequest,
    db: Session = Depends(get_db),
    admin_user: User = Depends(get_super_admin)
):
    query = db.query(User)
    target_name = "TODOS"
    
    if req_data.target_tenant_id:
        tenant = db.query(Tenant).filter(Tenant.id == req_data.target_tenant_id).first()
        if not tenant: raise HTTPException(404, "Prefeitura não encontrada.")
        query = query.filter(User.tenant_id == req_data.target_tenant_id)
        target_name = tenant.name

    users = query.all()
    for user in users:
        create_notification(db, user.id, req_data.title, req_data.message, req_data.type)
    
    register_audit_log(db, request, action="SEND_BROADCAST", resource_type="NOTIFICATION", user=admin_user, details=f"Enviou '{req_data.title}' para {target_name} ({len(users)} users)")
    
    return {"message": f"Enviado para {len(users)} usuários."}