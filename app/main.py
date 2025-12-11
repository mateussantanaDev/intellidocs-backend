from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from app.config import settings
from app.database import engine
from app.models import Base

# Importando TODAS as rotas, incluindo a nova 'integrations'
from app.routers import (
    documents, 
    auth, 
    admin, 
    reports, 
    users, 
    departments, 
    public, 
    notifications, 
    audit, 
    integrations # <--- Nova rota de Webhooks/Sync
)

# --- Inicialização do Banco de Dados ---
def init_db():
    try:
        # 1. Ativa a extensão 'vector' no Postgres (Necessário para a IA)
        with engine.connect() as connection:
            connection.execute(text("CREATE EXTENSION IF NOT EXISTS vector;"))
            connection.commit()
        
        # 2. Cria as tabelas automaticamente
        Base.metadata.create_all(bind=engine)
        print("Banco de dados inicializado com sucesso.")
    except Exception as e:
        print(f"Erro ao inicializar banco de dados: {e}")

# Executa a inicialização
init_db()

# --- Configuração da Aplicação ---
app = FastAPI(
    title=settings.PROJECT_NAME,
    version=settings.PROJECT_VERSION,
    description="API Enterprise do IntelliDocs - Gestão Inteligente de Documentos"
)

# --- Configuração de CORS ---
origins = [
    "http://localhost:3000",      # Frontend Local
    "http://127.0.0.1:3000",
    "*"                           # Permite outros (útil para testes e scripts externos)
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# --- Servir Arquivos Estáticos (Imagens dos Documentos) ---
app.mount("/static", StaticFiles(directory="media"), name="static")

# --- Registro das Rotas (Endpoints) ---
app.include_router(auth.router)          # Login, Logout, Recuperação de Senha
app.include_router(admin.router)         # Super Admin (Prefeituras, Cobrança)
app.include_router(users.router)         # Gestão de Equipe
app.include_router(departments.router)   # Gestão de Secretarias
app.include_router(documents.router)     # Upload, Busca, Delete, Chat IA, Prazos
app.include_router(reports.router)       # Dashboard e BI
app.include_router(public.router)        # Links Públicos de Compartilhamento
app.include_router(notifications.router) # Sistema de Avisos
app.include_router(audit.router)         # Trilha de Auditoria e Logs
app.include_router(integrations.router)  # Webhooks e Chaves de API (Sync)

# --- Rota Raiz (Health Check) ---
@app.get("/")
def root():
    return {
        "system": "IntelliDocs API",
        "status": "Online",
        "version": settings.PROJECT_VERSION,
        "docs_url": "/docs"
    }