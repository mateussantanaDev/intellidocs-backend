from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from sqlalchemy import func, text
from pydantic import BaseModel
from typing import List, Optional
import os
import json
import requests
import re

from app.database import get_db
from app.models import Document, DocumentStatus, User, UserRole
from app.utils.security import get_current_user
from sentence_transformers import SentenceTransformer

router = APIRouter(prefix="/reports", tags=["BI & Analytics"])

_report_model = None

def get_report_model():
    global _report_model
    if _report_model is None:
        try:
            print("--- [Lazy Load] Carregando IA... ---")
            _report_model = SentenceTransformer('all-MiniLM-L6-v2')
        except Exception as e:
            print(f"ERRO CRÍTICO IA: {e}")
            raise HTTPException(status_code=500, detail="Falha na IA local.")
    return _report_model

class BIRequest(BaseModel):
    query: str
    doc_type: Optional[str] = None

@router.get("/stats")
def get_dashboard_stats(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    tenant_id = current_user.tenant_id
    target_department = None
    if current_user.role not in [UserRole.ADMIN, UserRole.SUPER_ADMIN]:
        target_department = current_user.department

    def filter_query(query):
        q = query.filter(Document.tenant_id == tenant_id)
        if target_department: q = q.filter(Document.department == target_department)
        return q

    total_docs = filter_query(db.query(Document).filter(Document.status == DocumentStatus.COMPLETED)).count()
    total_pages = filter_query(db.query(func.sum(Document.total_pages))).scalar() or 0
    storage_used_mb = total_pages * 0.5

    docs_by_type_q = filter_query(db.query(Document.doc_type, func.count(Document.id))).group_by(Document.doc_type)
    stats_type = [{"type": dt or "Geral", "count": ct} for dt, ct in docs_by_type_q.all()]

    recents = filter_query(db.query(Document)).order_by(Document.created_at.desc()).limit(5).all()
    
    # Lógica de atividade semanal (simplificada para manter foco no BI)
    weekly_activity = [] 

    return {
        "department_view": target_department or "Visão Geral",
        "total_documents": total_docs,
        "total_pages": total_pages,
        "storage_used_mb": storage_used_mb,
        "documents_by_type": stats_type,
        "recent_uploads": [{"title": d.title, "date": d.created_at, "type": d.doc_type} for d in recents],
        "weekly_activity": weekly_activity
    }

@router.post("/bi-analysis")
def generate_bi_data(request: BIRequest, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    api_key = os.getenv("GROQ_API_KEY")
    if not api_key: raise HTTPException(500, "Sem chave Groq.")

    model = get_report_model()
    target_department = None
    if current_user.role not in [UserRole.ADMIN, UserRole.SUPER_ADMIN]: target_department = current_user.department

    try:
        query_vector = model.encode(request.query).tolist()
        dept_sql = "AND d.department = :dept" if target_department else ""
        
        sql = f"""
        SELECT dp.text_content, d.title, d.created_at, d.doc_type
        FROM document_pages dp
        JOIN documents d ON dp.document_id = d.id
        WHERE d.tenant_id = :tid AND dp.embedding IS NOT NULL {dept_sql}
        ORDER BY (dp.embedding <=> CAST(:qv AS vector)) ASC LIMIT 25
        """
        
        params = {"tid": current_user.tenant_id, "qv": str(query_vector)}
        if target_department: params["dept"] = target_department

        results = db.execute(text(sql), params).fetchall()
    except Exception as e:
        print(f"Erro SQL: {e}")
        raise HTTPException(500, "Erro no banco.")

    if not results:
        # Retorna estrutura vazia compatível
        return {
            "report_title": "Sem dados",
            "executive_summary": "Não foram encontrados documentos suficientes.",
            "kpis": [],
            "chart_config": {"value1_label": "Dados", "value2_label": "Contagem"},
            "main_chart": [],
            "distribution_chart": [],
            "insights": [],
            "raw_data": []
        }

    context = ""
    for row in results:
        date_str = str(row.created_at).split(' ')[0]
        context += f"[Doc: {row.title} ({row.doc_type}) | Data: {date_str}] Conteúdo: {row.text_content[:600]}...\n"

    # --- PROMPT ENTERPRISE COM LEGENDAS DINÂMICAS ---
    system_prompt = """
    Você é um Cientista de Dados Sênior (BI).
    Extraia dados dos documentos para responder à pergunta do usuário.
    Responda APENAS JSON válido. Não use Markdown.
    
    Se encontrar valores monetários, extraia e some.
    Se encontrar datas, use para o eixo X do gráfico principal.
    
    ESTRUTURA OBRIGATÓRIA:
    {
      "report_title": "Título Profissional (Ex: Análise de Gastos)",
      "executive_summary": "Resumo executivo de 2 frases.",
      "kpis": [
        {"label": "KPI 1 (Ex: Total Gasto)", "value": "R$ 1.200,00", "trend": "+10%", "status": "positive|negative|neutral"}
      ],
      "chart_config": {
        "value1_label": "Nome da Série 1 (Ex: Valor Pago)",
        "value2_label": "Nome da Série 2 (Ex: Qtd Documentos)"
      },
      "main_chart": [
        {"label": "Jan", "value1": 100.0, "value2": 5} 
      ],
      "distribution_chart": [
         {"name": "Categoria", "value": 30}
      ],
      "insights": [
        "Insight 1",
        "Insight 2"
      ],
      "raw_data": [
        {"document": "Doc Nome", "date": "YYYY-MM-DD", "value": "R$ 100", "status": "Pago"}
      ]
    }
    """
    
    try:
        resp = requests.post(
            "https://api.groq.com/openai/v1/chat/completions",
            headers={"Authorization": f"Bearer {api_key}"},
            json={
                "model": "llama-3.1-8b-instant",
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": f"Pergunta: {request.query}\n\nDados:\n{context}"}
                ],
                "temperature": 0.1,
                "response_format": {"type": "json_object"}
            },
            timeout=60
        )
        
        content = resp.json()['choices'][0]['message']['content']
        clean = content.replace("```json", "").replace("```", "").strip()
        return json.loads(clean)

    except Exception as e:
        print(f"Erro BI: {e}")
        raise HTTPException(500, "Falha na geração de inteligência.")