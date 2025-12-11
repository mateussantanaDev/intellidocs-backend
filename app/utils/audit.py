from fastapi import Request
from sqlalchemy.orm import Session
from app.models import AuditLog, User

def register_audit_log(
    db: Session,
    request: Request,
    action: str,
    resource_type: str,
    resource_id: str = None,
    details: str = None,
    user: User = None
):
    """
    Grava uma ação crítica no banco de dados para auditoria.
    """
    try:
        # Tenta pegar IP real mesmo atrás de proxy
        ip = request.headers.get("x-forwarded-for")
        if not ip:
            ip = request.client.host
            
        user_agent = request.headers.get("user-agent", "unknown")

        log = AuditLog(
            user_id=user.id if user else None,
            user_email=user.email if user else "Anonymous/System",
            tenant_id=user.tenant_id if user else None,
            action=action.upper(),
            resource_type=resource_type.upper(),
            resource_id=str(resource_id) if resource_id else None,
            details=details,
            ip_address=ip,
            user_agent=user_agent
        )
        db.add(log)
        db.commit()
    except Exception as e:
        print(f"ERRO DE AUDITORIA: Falha ao gravar log: {e}")