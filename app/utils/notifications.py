from sqlalchemy.orm import Session
from app.models import Notification, User

def create_notification(db: Session, user_id: int, title: str, message: str, type: str = "info"):
    """
    Cria uma notificação no banco de dados.
    """
    notif = Notification(
        user_id=user_id,
        title=title,
        message=message,
        type=type
    )
    db.add(notif)
    db.commit()
    
    # --- AQUI ENTRARIA O ENVIO DE EMAIL (MOCK) ---
    # Em produção, chamaríamos o Celery para enviar email assíncrono
    print(f"🔔 [NOTIFICAÇÃO] Para User {user_id}: {title} - {message}")
    
    return notif

def notify_tenant_users(db: Session, tenant_id: int, title: str, message: str, type: str = "info"):
    """
    Envia notificação para TODOS os usuários de uma prefeitura (ex: Bloqueio)
    """
    users = db.query(User).filter(User.tenant_id == tenant_id).all()
    for user in users:
        create_notification(db, user.id, title, message, type)