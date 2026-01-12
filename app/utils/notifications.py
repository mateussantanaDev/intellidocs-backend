from fastapi_mail import FastMail, MessageSchema, ConnectionConfig, MessageType
from sqlalchemy.orm import Session
from app.models import Notification
import os
from dotenv import load_dotenv

load_dotenv()

# Configuração SMTP (Gmail)
conf = ConnectionConfig(
    MAIL_USERNAME=os.getenv("MAIL_USERNAME"),
    MAIL_PASSWORD=os.getenv("MAIL_PASSWORD"),
    MAIL_FROM=os.getenv("MAIL_FROM"),
    MAIL_PORT=587,
    MAIL_SERVER="smtp.gmail.com",
    MAIL_STARTTLS=True,
    MAIL_SSL_TLS=False,
    USE_CREDENTIALS=True,
    VALIDATE_CERTS=True
)

async def send_email_async(subject: str, email_to: str, body: str):
    message = MessageSchema(
        subject=subject,
        recipients=[email_to],
        body=body,
        subtype=MessageType.html
    )
    fm = FastMail(conf)
    try:
        await fm.send_message(message)
        print(f"📧 Email enviado para {email_to}")
    except Exception as e:
        print(f"❌ Erro ao enviar email: {e}")

def create_notification(db: Session, user_id: int, title: str, message: str, type: str = "info"):
    # 1. Salva no Banco (Sininho do sistema)
    notif = Notification(user_id=user_id, title=title, message=message, type=type)
    db.add(notif)
    db.commit()
    
    # 2. Tenta enviar Email Real (se o usuário tiver email configurado)
    # Nota: Como create_notification geralmente é síncrona dentro da rota, 
    # o ideal é chamar isso via Celery task. Por enquanto, faremos um print.
    # Para ativar real, chame a task do Celery aqui.
    print(f"🔔 Notificação Salva: {title}")
    return notif