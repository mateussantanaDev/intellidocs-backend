from celery import Celery
from app.config import settings

# Cria a instância do Celery
celery = Celery(
    "intellidocs_worker",
    broker=settings.CELERY_BROKER_URL,
    backend=settings.CELERY_RESULT_BACKEND,
    include=['app.tasks'] # Avisa onde estão as tarefas
)

# Configurações adicionais
celery.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
)