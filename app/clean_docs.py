from app.database import SessionLocal
from app.models import Document, DocumentPage, User
from sqlalchemy import text
import shutil
import os

MEDIA_ROOT = "/app/media"

def clean_all_documents():
    db = SessionLocal()
    
    print("--- INICIANDO LIMPEZA TOTAL DE DOCUMENTOS ---")
    
    # 1. Apagar arquivos físicos
    # Apaga tudo dentro de media/ exceto a pasta em si
    try:
        for tenant_folder in os.listdir(MEDIA_ROOT):
            folder_path = os.path.join(MEDIA_ROOT, tenant_folder)
            if os.path.isdir(folder_path):
                shutil.rmtree(folder_path)
        print("✅ Arquivos físicos removidos.")
    except Exception as e:
        print(f"⚠️ Erro ao limpar arquivos: {e}")

    # 2. Zerar contadores dos usuários
    users = db.query(User).all()
    for u in users:
        u.pages_scanned_count = 0
    db.commit()
    print("✅ Contadores de produtividade zerados.")

    # 3. Apagar dados do banco (Truncate é mais rápido e reseta IDs)
    # O CASCADE vai apagar document_pages automaticamente
    try:
        db.execute(text("TRUNCATE TABLE documents RESTART IDENTITY CASCADE;"))
        db.commit()
        print("✅ Tabela de documentos limpa.")
    except Exception as e:
        print(f"❌ Erro no banco: {e}")
        db.rollback()
    
    db.close()
    print("--- LIMPEZA CONCLUÍDA! SEU DASHBOARD DEVE ESTAR ZERADO ---")

if __name__ == "__main__":
    clean_all_documents()