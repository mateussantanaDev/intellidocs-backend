from fastapi import APIRouter, UploadFile, File, Depends, HTTPException, Form, Request
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session
from sqlalchemy import text
from typing import Optional, List
from datetime import datetime
import os
import shutil
import uuid
import requests
from app.utils.limits import check_limit
import json
from pydantic import BaseModel

# Imports do Projeto
from app.database import get_db
from app.models import Document, DocumentPage, DocumentStatus, User, UserRole
from app.utils.security import get_current_user
from app.utils.audit import register_audit_log
from app.utils.notifications import create_notification
from app.tasks import process_document_task

# Tenta carregar a IA (Busca Semântica)
# Nota: O modelo aqui é usado apenas para codificar a query do usuário na busca.
try:
    from sentence_transformers import SentenceTransformer
    print("Carregando modelo de Busca na API (Hugging Face)...")
    search_model = SentenceTransformer('all-MiniLM-L6-v2')
except Exception as e:
    print(f"AVISO: Modelo de busca não carregado (Modo somente texto). Erro: {e}")
    search_model = None

router = APIRouter(prefix="/documents", tags=["Documents"])

# --- Schemas ---
class ChatRequest(BaseModel):
    message: str

# --- ROTA AUXILIAR: TIPOS DE DOCUMENTOS (Para Filtros) ---
@router.get("/types", response_model=List[str])
def get_document_types(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """ Retorna lista única de tipos de documentos cadastrados para o filtro """
    query = db.query(Document.doc_type).filter(
        Document.tenant_id == current_user.tenant_id,
        Document.doc_type.isnot(None)
    )
    
    # Se não for Admin, filtra pelos docs da secretaria do usuário
    if current_user.role not in [UserRole.ADMIN, UserRole.SUPER_ADMIN]:
        if current_user.department:
            query = query.filter(Document.department == current_user.department)

    results = query.distinct().all()
    # Retorna lista limpa e ordenada
    return sorted([r[0] for r in results if r[0]])

# --- ROTA: UPLOAD (CORRIGIDA E ORGANIZADA) ---
@router.post("/upload")
def upload_document(
    request: Request,
    file: UploadFile = File(...),
    title: str = Form(...),
    doc_type: str = Form("Geral"),
    expiration_date: Optional[str] = Form(None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    # 1. Validação de Extensão
    if not file.filename.lower().endswith(('.pdf', '.png', '.jpg', '.jpeg')):
        raise HTTPException(status_code=400, detail="Apenas arquivos PDF ou Imagens são permitidos.")

    # 2. Validação de Bloqueio (SaaS)
    if current_user.tenant and not current_user.tenant.is_active:
        raise HTTPException(status_code=403, detail="Sua prefeitura está bloqueada.")

    # 3. Preparação do Registro (Para obter ID)
    user_department = current_user.department if current_user.department else "Geral"
    
    # Tratar Data de Validade
    dt_expiration = None
    if expiration_date:
        try:
            dt_expiration = datetime.strptime(expiration_date, "%Y-%m-%d")
        except:
            pass 

    new_doc = Document(
        title=title,
        filename=file.filename, # Nome temporário
        file_path="",           # Será atualizado após salvar
        file_size_bytes=0,
        doc_type=doc_type,
        expiration_date=dt_expiration,
        status=DocumentStatus.PENDING, 
        
        # Identificação
        tenant_id=current_user.tenant_id,
        uploaded_by_id=current_user.id,
        department=user_department # <--- Salva a secretaria do usuário
    )

    db.add(new_doc)
    db.commit()
    db.refresh(new_doc)

    # 4. Salvar Arquivo no Disco (Estrutura Organizada)
    # Caminho: media/{tenant_id}/{doc_id}/original_uuid.pdf
    doc_folder = f"media/{current_user.tenant_id}/{new_doc.id}"
    os.makedirs(doc_folder, exist_ok=True)
    
    file_ext = file.filename.split(".")[-1]
    safe_filename = f"original_{uuid.uuid4()}.{file_ext}"
    file_path = os.path.join(doc_folder, safe_filename)

    try:
        with open(file_path, "wb") as buffer:
            shutil.copyfileobj(file.file, buffer)
            
        # Atualiza o registro com o caminho real e tamanho
        new_doc.file_path = file_path
        new_doc.file_size_bytes = os.path.getsize(file_path)
        db.commit()
        
    except Exception as e:
        db.delete(new_doc)
        db.commit()
        raise HTTPException(status_code=500, detail=f"Erro ao salvar arquivo: {str(e)}")
    
    # 5. Disparar Celery (OCR + Vetorização)
    try:
        # Passamos apenas o ID, o worker busca o caminho no banco
        process_document_task.delay(new_doc.id)
    except Exception as e:
        print(f"Erro ao chamar Celery: {e}")
        # Não falhamos o request pois o arquivo já está salvo

    # 6. Auditoria
    register_audit_log(
        db, request,
        action="UPLOAD",
        resource_type="DOCUMENT",
        resource_id=str(new_doc.id),
        user=current_user,
        details=f"Arquivo: {file.filename} | Título: {title} | Setor: {user_department}"
    )
    
    return {"message": "Upload realizado com sucesso!", "document_id": new_doc.id, "status": "processing"}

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
        # Se o modelo não carregou, fazemos busca simples (fallback)
        if not search_model:
            print("Aviso: Busca vetorial desabilitada.")
            query_vector = [0.0] * 384 # Placeholder
        else:
            query_vector = search_model.encode(query).tolist()
            
        query_wildcard = f"%{query}%"

        # Filtros SQL Dinâmicos
        sql_filters = ""
        params = {
            "query_vector": str(query_vector), 
            "query_wildcard": query_wildcard,
            "tenant_id": current_user.tenant_id, 
            "limit": limit
        }

        # Lógica de Permissão de Visualização
        # Se for Admin/Super Admin -> Vê tudo ou filtra se quiser
        if current_user.role in [UserRole.ADMIN, UserRole.SUPER_ADMIN]:
            if department and department != "Todos":
                sql_filters += " AND d.department = :department"
                params["department"] = department
        # Se for usuário comum/Alimentador -> Vê APENAS sua secretaria
        else:
            if not current_user.department: return [] 
            sql_filters += " AND d.department = :fixed_department"
            params["fixed_department"] = current_user.department

        # Filtros de Atributos
        if doc_type and doc_type != "Todos":
            sql_filters += " AND d.doc_type = :doc_type"
            params["doc_type"] = doc_type
        if start_date:
            sql_filters += " AND d.created_at >= :start_date"
            params["start_date"] = datetime.strptime(start_date, "%Y-%m-%d")
        if end_date:
            sql_filters += " AND d.created_at <= :end_date"
            params["end_date"] = datetime.strptime(end_date, "%Y-%m-%d")

        # Query Híbrida (Vetor + Keyword)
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
            # Score fake se a busca vetorial estiver off
            score = 100.0 if is_exact else round((1 - raw_dist) * 100, 2)
            
            response_data.append({
                "doc_id": getattr(row, 'doc_id', 0),
                "score": score,
                "document_title": getattr(row, 'title', 'Sem Titulo'),
                "doc_type": getattr(row, 'doc_type', 'Geral'),
                "department": getattr(row, 'department', 'Geral'),
                "page_number": getattr(row, 'page_number', 1),
                # URL para download da página específica
                "preview_url": f"/documents/download/{current_user.tenant_id}/{getattr(row, 'doc_id', 0)}/{getattr(row, 'page_number', 1)}", 
                "text_snippet": getattr(row, 'text_content', '')[:300] + "...",
                "created_at": str(getattr(row, 'created_at', '')),
                "expiration_date": str(getattr(row, 'expiration_date', '')) if getattr(row, 'expiration_date', None) else None
            })
            
        return response_data
    except Exception as e:
        print(f"ERRO CRÍTICO NA BUSCA: {e}")
        raise HTTPException(status_code=500, detail="Erro ao buscar.")

# --- ROTA: EXCLUSÃO ---
@router.delete("/{doc_id}")
def delete_document(
    doc_id: int,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    # 1. Permissões
    if current_user.role not in [UserRole.SUPER_ADMIN, UserRole.ADMIN, UserRole.GESTOR]:
        raise HTTPException(status_code=403, detail="Você não tem permissão para excluir documentos.")
    
    doc = db.query(Document).filter(Document.id == doc_id).first()
    if not doc:
        raise HTTPException(status_code=404, detail="Documento não encontrado")
    
    # 2. Segurança de Isolamento
    if current_user.role != UserRole.SUPER_ADMIN:
        if doc.tenant_id != current_user.tenant_id:
            raise HTTPException(status_code=403, detail="Acesso negado.")
        
        # Gestor só apaga da sua própria secretaria
        if current_user.role == UserRole.GESTOR and doc.department != current_user.department:
            raise HTTPException(status_code=403, detail="Você só pode apagar documentos da sua secretaria.")

    # 3. Atualizar estatísticas (Crédito)
    if doc.uploaded_by_id:
        uploader = db.query(User).filter(User.id == doc.uploaded_by_id).first()
        if uploader:
            new_count = uploader.pages_scanned_count - doc.total_pages
            uploader.pages_scanned_count = max(0, new_count)
            db.add(uploader)

    # 4. Apagar arquivos físicos (Pasta inteira do documento)
    # Caminho base do documento (pasta pai do arquivo)
    doc_dir = os.path.dirname(doc.file_path)
    if os.path.exists(doc_dir):
        try:
            shutil.rmtree(doc_dir) # Remove a pasta com PDF e WebPs
        except Exception as e:
            print(f"Erro ao apagar pasta: {e}")
    
    # 5. Auditoria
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
    request: Request,
    db: Session = Depends(get_db)
):
    """ Serve a imagem da página (convertida para WebP) """
    filename = f"page_{page_num}.webp"
    # Caminho estruturado: media/tenant/doc/page_X.webp
    file_path = f"media/{tenant_id}/{doc_id}/{filename}"
    
    if not os.path.exists(file_path): 
        raise HTTPException(status_code=404, detail="Página não encontrada ou processamento pendente.")
    
    return FileResponse(path=file_path, filename=f"Doc_{doc_id}_Pag_{page_num}.webp", media_type="image/webp")

# --- ROTA: CHAT (RAG) ---
@router.post("/{doc_id}/chat")
def chat_document_context(
    doc_id: int,
    request_data: ChatRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    api_key = os.getenv("GROQ_API_KEY")
    if not api_key: raise HTTPException(status_code=500, detail="Configuração de IA (Groq) ausente.")
    
    # Verifica documento
    doc = db.query(Document).filter(Document.id == doc_id).first()
    if not doc: raise HTTPException(status_code=404, detail="Documento não encontrado.")
    
    # Segurança
    if current_user.role != UserRole.SUPER_ADMIN:
        if doc.tenant_id != current_user.tenant_id: raise HTTPException(status_code=403, detail="Acesso negado.")
        if current_user.role not in [UserRole.ADMIN] and doc.department != current_user.department:
             raise HTTPException(status_code=403, detail="Acesso restrito à sua secretaria.")

    if not search_model: raise HTTPException(500, "Modelo de indexação offline.")

    # Auditoria
    register_audit_log(
        db, request,
        action="AI_CHAT",
        resource_type="DOCUMENT",
        resource_id=str(doc.id),
        user=current_user,
        details=f"Pergunta IA: {request_data.message[:50]}..."
    )

    try:
        # 1. Busca contexto (Vetor)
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

        if not context.strip(): return {"reply": "O documento parece vazio ou ilegível para a IA."}

        # 2. Chama LLM (Groq)
        system_prompt = "Você é um assistente jurídico experiente. Responda à pergunta do usuário baseando-se ESTRITAMENTE no contexto do documento fornecido abaixo. Se a resposta não estiver no texto, diga que não encontrou."
        
        resp = requests.post(
            "https://api.groq.com/openai/v1/chat/completions",
            headers={"Authorization": f"Bearer {api_key}"},
            json={
                "model": "llama-3.1-8b-instant",
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": f"Contexto do Documento:\n{context}\n\nPergunta do Usuário: {request_data.message}"}
                ],
                "temperature": 0.3
            },
            timeout=30
        )
        
        if resp.status_code != 200:
            return {"reply": f"Erro na IA externa: {resp.text}"}

        return {"reply": resp.json()['choices'][0]['message']['content']}
    except Exception as e:
        print(f"Erro Chat: {e}")
        return {"reply": "Ocorreu um erro ao processar sua pergunta."}

# --- ROTA: HIGHLIGHT (METADADOS DE OCR) ---
@router.get("/{doc_id}/pages/{page_num}/metadata")
def get_page_metadata(
    doc_id: int, 
    page_num: int, 
    db: Session = Depends(get_db), 
    current_user: User = Depends(get_current_user)
):
    """ Retorna as coordenadas das palavras (BBox) para o Highlight no Frontend """
    doc = db.query(Document).filter(Document.id == doc_id).first()
    if not doc: raise HTTPException(404)
    
    # Segurança Básica
    if current_user.role != "super_admin" and doc.tenant_id != current_user.tenant_id:
        raise HTTPException(403)

    page = db.query(DocumentPage).filter(
        DocumentPage.document_id == doc_id, 
        DocumentPage.page_number == page_num
    ).first()
    
    if not page: raise HTTPException(404, "Página não encontrada")
    
    # Retorna o JSON salvo (lista de palavras e caixas)
    return page.ocr_metadata or []