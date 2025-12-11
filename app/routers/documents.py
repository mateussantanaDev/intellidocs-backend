from fastapi import APIRouter, UploadFile, File, Depends, HTTPException, Form, Request
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session
from sqlalchemy import text
from typing import Optional, List
from datetime import datetime
import os
import requests
import json
from pydantic import BaseModel

from app.database import get_db
from app.models import Document, DocumentPage ,DocumentStatus, User, UserRole
from app.utils.file_ops import save_upload_file, delete_document_files
from app.tasks import process_document_task
from app.utils.security import get_current_user
from app.utils.audit import register_audit_log
from app.utils.notifications import create_notification
from sentence_transformers import SentenceTransformer

router = APIRouter(prefix="/documents", tags=["Documents"])

# --- Inicialização do Modelo de Busca ---
print("Carregando modelo de Busca na API (Hugging Face)...")
try:
    search_model = SentenceTransformer('all-MiniLM-L6-v2')
except Exception as e:
    print(f"ERRO AO CARREGAR MODELO DE BUSCA: {e}")
    search_model = None

# --- Schemas ---
class ChatRequest(BaseModel):
    message: str

# --- ROTA AUXILIAR: TIPOS DE DOCUMENTOS (Para Filtros) ---
@router.get("/types", response_model=List[str])
def get_document_types(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """ Retorna lista única de tipos de documentos cadastrados para alimentar o filtro """
    query = db.query(Document.doc_type).filter(
        Document.tenant_id == current_user.tenant_id,
        Document.doc_type.isnot(None)
    )
    
    # Se não for Admin/Super Admin, filtra pelo departamento do usuário
    if current_user.role not in [UserRole.ADMIN, UserRole.SUPER_ADMIN]:
        if current_user.department:
            query = query.filter(Document.department == current_user.department)

    results = query.distinct().all()
    return sorted([r[0] for r in results if r[0]])

# --- ROTA: UPLOAD ---
@router.post("/upload")
def upload_document(
    request: Request, # <--- Parametro para Auditoria
    file: UploadFile = File(...),
    title: str = Form(...),
    current_user: User = Depends(get_current_user), 
    db: Session = Depends(get_db)
):
    if not file.filename.lower().endswith('.pdf'):
        raise HTTPException(status_code=400, detail="Apenas arquivos PDF são permitidos.")

    if not current_user.tenant.is_active:
        raise HTTPException(status_code=403, detail="Sua prefeitura está bloqueada.")

    new_doc = Document(
        title=title,
        doc_type="Aguardando Classificacao",
        file_path="", 
        status=DocumentStatus.PROCESSING,
        tenant_id=current_user.tenant_id,
        uploaded_by_id=current_user.id,
        department=current_user.department or "Geral"
    )
    db.add(new_doc)
    db.commit()
    db.refresh(new_doc)
    
    try:
        saved_path = save_upload_file(file, current_user.tenant_id, new_doc.id)
        new_doc.file_path = saved_path
        db.commit()
        
        process_document_task.delay(new_doc.id, saved_path, current_user.tenant_id)
        
        # --- AUDITORIA ---
        register_audit_log(
            db, request,
            action="UPLOAD",
            resource_type="DOCUMENT",
            resource_id=str(new_doc.id),
            user=current_user,
            details=f"Arquivo: {file.filename} | Título: {title}"
        )
        
        return {"message": "Upload realizado com sucesso!", "document_id": new_doc.id, "status": "processing"}
    except Exception as e:
        db.delete(new_doc)
        db.commit()
        raise HTTPException(status_code=500, detail=f"Falha no upload: {str(e)}")

# --- ROTA: BUSCA HÍBRIDA (SEMÂNTICA + TEXTO + FILTROS) ---
@router.get("/search")
def search_documents(
    query: str,
    limit: int = 15,
    doc_type: Optional[str] = None,
    department: Optional[str] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    try:
        if not search_model:
            raise HTTPException(500, "Modelo de busca não carregado.")

        query_vector = search_model.encode(query).tolist()
        query_wildcard = f"%{query}%"

        # Filtros de Segurança (Quem pode ver o quê)
        sql_filters = ""
        params = {
            "query_vector": str(query_vector), 
            "query_wildcard": query_wildcard,
            "tenant_id": current_user.tenant_id, 
            "limit": limit
        }

        # Se for Admin/Super Admin, pode filtrar por departamento se quiser
        if current_user.role in [UserRole.ADMIN, UserRole.SUPER_ADMIN]:
            if department and department != "Todos":
                sql_filters += " AND d.department = :department"
                params["department"] = department
        # Se for usuário comum, é forçado a ver só seu departamento
        else:
            if not current_user.department: return [] 
            sql_filters += " AND d.department = :fixed_department"
            params["fixed_department"] = current_user.department

        # Filtros Opcionais
        if doc_type and doc_type != "Todos":
            sql_filters += " AND d.doc_type = :doc_type"
            params["doc_type"] = doc_type
        if start_date:
            sql_filters += " AND d.created_at >= :start_date"
            params["start_date"] = datetime.strptime(start_date, "%Y-%m-%d")
        if end_date:
            sql_filters += " AND d.created_at <= :end_date"
            params["end_date"] = datetime.strptime(end_date, "%Y-%m-%d")

        sql_query = f"""
        SELECT 
            d.id as doc_id, dp.page_number, dp.image_path, dp.text_content, 
            d.title, d.doc_type, d.department, d.created_at, d.expiration_date,
            (dp.embedding <=> CAST(:query_vector AS vector)) as distance,
            (dp.text_content ILIKE :query_wildcard) as exact_match
        FROM document_pages dp
        JOIN documents d ON dp.document_id = d.id
        WHERE d.tenant_id = :tenant_id
          AND dp.embedding IS NOT NULL 
          {sql_filters}
        ORDER BY exact_match DESC, distance ASC
        LIMIT :limit
        """
        
        results = db.execute(text(sql_query), params).fetchall()
        
        response_data = []
        for row in results:
            raw_dist = getattr(row, 'distance', 1.0) or 1.0
            is_exact = getattr(row, 'exact_match', False)
            score = 100.0 if is_exact else round((1 - raw_dist) * 100, 2)
            
            response_data.append({
                "doc_id": getattr(row, 'doc_id', 0),
                "score": score,
                "document_title": getattr(row, 'title', 'Sem Titulo'),
                "doc_type": getattr(row, 'doc_type', 'Geral'),
                "department": getattr(row, 'department', 'Geral'),
                "page_number": getattr(row, 'page_number', 1),
                "preview_url": f"/static/{getattr(row, 'image_path', '')}", 
                "text_snippet": getattr(row, 'text_content', '')[:300] + "...",
                "created_at": str(getattr(row, 'created_at', '')),
                "expiration_date": str(getattr(row, 'expiration_date', '')) if getattr(row, 'expiration_date', None) else None
            })
            
        return response_data
    except Exception as e:
        print(f"ERRO CRÍTICO NA BUSCA: {e}")
        raise HTTPException(status_code=500, detail="Erro ao buscar.")

# --- ROTA: EXCLUSÃO (COM ATUALIZAÇÃO DE ESTATÍSTICAS E AUDITORIA) ---
@router.delete("/{doc_id}")
def delete_document(
    doc_id: int,
    request: Request, # <--- Parametro para Auditoria
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    # 1. Permissões
    if current_user.role not in [UserRole.SUPER_ADMIN, UserRole.ADMIN, UserRole.GESTOR]:
        raise HTTPException(status_code=403, detail="Apenas gestores e admins podem excluir.")
    
    doc = db.query(Document).filter(Document.id == doc_id).first()
    if not doc:
        raise HTTPException(status_code=404, detail="Documento não encontrado")
    
    # 2. Segurança de Dados (Isolamento)
    if current_user.role != UserRole.SUPER_ADMIN:
        if doc.tenant_id != current_user.tenant_id:
            raise HTTPException(status_code=403, detail="Acesso negado.")
        if current_user.role == UserRole.GESTOR and doc.department != current_user.department:
            raise HTTPException(status_code=403, detail="Você só pode apagar documentos da sua secretaria.")

    # 3. Atualizar estatísticas do usuário (Devolver páginas)
    if doc.uploaded_by_id:
        uploader = db.query(User).filter(User.id == doc.uploaded_by_id).first()
        if uploader:
            new_count = uploader.pages_scanned_count - doc.total_pages
            uploader.pages_scanned_count = max(0, new_count)
            db.add(uploader)

    # 4. Apagar arquivos e registro
    try:
        delete_document_files(doc.tenant_id, doc.id)
    except: pass # Se falhar arquivo, continua para o banco
    
    # --- AUDITORIA ---
    register_audit_log(
        db, request,
        action="DELETE",
        resource_type="DOCUMENT",
        resource_id=str(doc.id),
        user=current_user,
        details=f"Excluído '{doc.title}'"
    )

    db.delete(doc)
    db.commit()

    return {"message": "Documento excluído com sucesso"}

# --- ROTA: DOWNLOAD ---
@router.get("/download/{tenant_id}/{doc_id}/{page_num}")
def download_page(
    tenant_id: int, 
    doc_id: int, 
    page_num: int,
    request: Request, # <--- Parametro para Auditoria
    db: Session = Depends(get_db)
):
    filename = f"page_{page_num}.webp"
    file_path = f"media/{tenant_id}/{doc_id}/{filename}"
    if not os.path.exists(file_path): raise HTTPException(status_code=404, detail="Arquivo não encontrado")
    
    # --- AUDITORIA DE VISUALIZAÇÃO ---
    register_audit_log(
        db, request,
        action="VIEW_FILE",
        resource_type="DOCUMENT",
        resource_id=str(doc_id),
        details=f"Visualização da página {page_num}"
    )
    
    return FileResponse(path=file_path, filename=f"Doc_{doc_id}_Pag_{page_num}.webp", media_type="image/webp")

# --- ROTA: CHAT COM DOCUMENTO (RAG) ---
@router.post("/{doc_id}/chat")
def chat_document_context(
    doc_id: int,
    request_data: ChatRequest,
    request: Request, # <--- Parametro para Auditoria
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    api_key = os.getenv("GROQ_API_KEY")
    if not api_key: raise HTTPException(status_code=500, detail="Sem chave Groq.")
    
    # Verifica documento e permissão
    doc = db.query(Document).filter(Document.id == doc_id).first()
    if not doc: raise HTTPException(status_code=404, detail="Não encontrado.")
    
    if current_user.role != UserRole.SUPER_ADMIN:
        if doc.tenant_id != current_user.tenant_id: raise HTTPException(status_code=403, detail="Acesso negado.")
        if current_user.role not in [UserRole.ADMIN] and doc.department != current_user.department:
             raise HTTPException(status_code=403, detail="Acesso negado a este departamento.")

    if not search_model: raise HTTPException(500, "Modelo IA não carregado.")

    # --- AUDITORIA DE CHAT ---
    register_audit_log(
        db, request,
        action="AI_CHAT",
        resource_type="DOCUMENT",
        resource_id=str(doc.id),
        user=current_user,
        details=f"Pergunta: {request_data.message[:50]}..."
    )

    try:
        # Busca contexto no documento
        query_vector = search_model.encode(request_data.message).tolist()
        sql = """
        SELECT page_number, text_content 
        FROM document_pages 
        WHERE document_id = :doc_id AND embedding IS NOT NULL 
        ORDER BY (embedding <=> CAST(:qv AS vector)) ASC 
        LIMIT 5
        """
        results = db.execute(text(sql), {"doc_id": doc_id, "qv": str(query_vector)}).fetchall()
        
        context = ""
        for row in results: context += f"\n[Pág {row.page_number}]: {row.text_content[:800]}...\n"

        if not context.strip(): return {"reply": "Não encontrei texto legível neste documento."}

        system_prompt = "Você é um assistente jurídico. Responda baseando-se ESTRITAMENTE no contexto do documento."
        
        resp = requests.post(
            "https://api.groq.com/openai/v1/chat/completions",
            headers={"Authorization": f"Bearer {api_key}"},
            json={
                "model": "llama-3.1-8b-instant", # Modelo Atualizado
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": f"Contexto:\n{context}\n\nPergunta: {request_data.message}"}
                ],
                "temperature": 0.3
            },
            timeout=30
        )
        
        return {"reply": resp.json()['choices'][0]['message']['content']}
    except Exception as e:
        print(f"Erro Chat: {e}")
        return {"reply": "Erro ao processar pergunta com IA."}

# --- ROTA: VERIFICAÇÃO DE PRAZOS (CRON JOB) ---
@router.post("/check-deadlines")
def check_document_deadlines(
    db: Session = Depends(get_db),
    # Pode ser chamado por um cron externo ou pelo admin
    current_user: User = Depends(get_current_user) 
):
    """
    Verifica documentos vencendo nos próximos 30 dias e envia notificações.
    """
    today = datetime.utcnow()
    # Busca docs com data de validade futura, ainda não notificados
    docs = db.query(Document).filter(
        Document.expiration_date.isnot(None),
        Document.expiration_date > today,
        Document.status == DocumentStatus.COMPLETED,
        Document.alert_status == "pending"
    ).all()
    
    count = 0
    
    for doc in docs:
        days_left = (doc.expiration_date - today).days
        
        # Regra de Negócio: Avisar com 15 dias de antecedência
        if days_left <= 15:
            if doc.uploaded_by_id:
                create_notification(
                    db, 
                    doc.uploaded_by_id, 
                    "Documento Vencendo", 
                    f"O documento '{doc.title}' vence em {days_left} dias ({doc.expiration_date.strftime('%d/%m/%Y')}).", 
                    "warning"
                )
            
            doc.alert_status = "warning_sent"
            count += 1
            
    db.commit()
    return {"message": f"{count} alertas de vencimento gerados."}

# --- NOVA ROTA: METADADOS PARA HIGHLIGHT ---
@router.get("/{doc_id}/pages/{page_num}/metadata")
def get_page_metadata(
    doc_id: int, 
    page_num: int, 
    db: Session = Depends(get_db), 
    current_user: User = Depends(get_current_user)
):
    """ Retorna as coordenadas das palavras para o Highlight """
    doc = db.query(Document).filter(Document.id == doc_id).first()
    if not doc: raise HTTPException(404)
    
    # Segurança
    if current_user.role != "super_admin" and doc.tenant_id != current_user.tenant_id:
        raise HTTPException(403)

    page = db.query(DocumentPage).filter(
        DocumentPage.document_id == doc_id, 
        DocumentPage.page_number == page_num
    ).first()
    
    if not page: raise HTTPException(404, "Página não encontrada")
    
    # Retorna o JSON salvo (lista de palavras e caixas)
    return page.ocr_metadata or []