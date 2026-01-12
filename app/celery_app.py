from celery import Celery
from celery.schedules import crontab # Importante para horários
from app.config import settings

celery = Celery(
    "intellidocs_worker",
    broker=settings.CELERY_BROKER_URL,
    backend=settings.CELERY_RESULT_BACKEND,
    include=['app.tasks'] 
)

celery.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="America/Sao_Paulo", # Ajuste para seu fuso
    enable_utc=True,
)

# --- CRONOGRAMA DE AUTOMAÇÃO ---
celery.conf.beat_schedule = {
    'verificar-prazos-diariamente': {
        'task': 'app.tasks.check_deadlines_task', # Nome da função na tasks.py
        'schedule': crontab(hour=8, minute=0), # Todo dia às 08:00
    },
    'rodar-cobranca-mensal': {
        'task': 'app.tasks.run_billing_task',
        'schedule': crontab(day_of_month=1, hour=6, minute=0), # Dia 1 às 06:00
    },
}