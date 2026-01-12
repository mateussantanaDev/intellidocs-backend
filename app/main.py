from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from app.config import settings
from app.database import engine, Base
import os

# --- Importação de Rotas ---
from app.routers import (
    auth, users, documents, reports, admin, 
    departments, public, notifications, audit, 
    integrations, tenants
)

# --- Inicialização do Banco de Dados ---
def init_db():
    try:
        with engine.connect() as connection:
            connection.execute(text("CREATE EXTENSION IF NOT EXISTS vector;"))
            connection.commit()
        Base.metadata.create_all(bind=engine)
        print("✅ Banco de dados inicializado com sucesso.")
    except Exception as e:
        print(f"❌ Erro ao inicializar banco de dados: {e}")

init_db()

# --- Configuração da Aplicação ---
app = FastAPI(
    title=settings.PROJECT_NAME,
    version=settings.PROJECT_VERSION,
    description="API Enterprise do IntelliDocs"
)

# --- CONFIGURAÇÃO DE CORS (MODO ROBUSTO) ---
# Em vez de Regex, listamos explicitamente quem pode acessar.
# Isso garante que allow_credentials=True funcione sem travar no navegador.

origins = [
    "http://localhost",
    "http://localhost:3000",      # Next.js Local
    "http://127.0.0.1:3000",      # Next.js Local (IP)
    "http://localhost:1420",      # Tauri Dev
    "tauri://localhost",          # Tauri App (Windows/Linux)
    "https://tauri.localhost",    # Tauri App (macOS)
    "http://149.56.128.99",       # IP da VPS
    "http://149.56.128.99:3000",  # Frontend na VPS
    # Adicione aqui o domínio final quando tiver (ex: https://sistema.synko.dev)
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,        # Lista Explicita > Regex
    allow_credentials=True,       # Essencial para o Login funcionar
    allow_methods=["*"],
    allow_headers=["*"],
)

# --- Servir Arquivos Estáticos ---
os.makedirs("media", exist_ok=True)
app.mount("/static", StaticFiles(directory="media"), name="static")

# --- Registro das Rotas ---
app.include_router(auth.router)
app.include_router(users.router)
app.include_router(documents.router)
app.include_router(reports.router)
app.include_router(admin.router)
app.include_router(departments.router)
app.include_router(public.router)
app.include_router(notifications.router)
app.include_router(audit.router)
app.include_router(integrations.router)
app.include_router(tenants.router)

@app.get("/")
def root():
    return {
        "system": "IntelliDocs API",
        "status": "Online",
        "version": settings.PROJECT_VERSION,
        "docs_url": "/docs"
    }