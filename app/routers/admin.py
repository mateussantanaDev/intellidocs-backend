from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from sqlalchemy import func
from pydantic import BaseModel
from typing import List, Optional
from datetime import datetime, timedelta
from app.database import get_db
from app.models import Tenant, User, UserRole, Document, Department
from app.utils.security import get_super_admin, get_password_hash

router = APIRouter(prefix="/admin", tags=["Super Admin"])

# --- SCHEMAS (Modelos de Dados) ---

class TenantCreateRequest(BaseModel):
    name: str
    cnpj: str
    plan_type: str = "basic"
    plan_value: float = 0.0
    next_billing_date: Optional[str] = None

class TenantUpdateRequest(BaseModel):
    plan_type: Optional[str] = None
    is_active: Optional[bool] = None
    # Permitir update genérico
    plan_value: Optional[float] = None
    payment_status: Optional[str] = None
    renew_subscription: Optional[bool] = None

# Sub-schemas para o Detalhes
class DeptStat(BaseModel):
    name: str
    doc_count: int
    page_count: int
    storage_mb: float

class UserStat(BaseModel):
    id: int
    name: str
    email: str
    role: str
    department: str

class TenantDetailsResponse(BaseModel):
    id: int
    name: str
    cnpj: str
    plan_type: str
    is_active: bool
    # Campos Financeiros
    plan_value: Optional[float] = 0.0
    next_billing_date: Optional[datetime] = None
    payment_status: Optional[str] = "em_dia"
    # Campos Calculados
    total_docs: int
    total_pages: int
    total_storage_gb: float
    departments: List[DeptStat]
    users: List[UserStat]

class BillingRunResponse(BaseModel):
    processed: int
    blocked_count: int
    warnings_sent: int
    details: List[str]

# --- ROTAS ---

@router.post("/tenants", status_code=201)
def create_tenant(
    tenant_data: TenantCreateRequest, 
    db: Session = Depends(get_db),
    admin_user = Depends(get_super_admin)
):
    clean_cnpj = tenant_data.cnpj.replace(".", "").replace("/", "").replace("-", "").strip()
    if db.query(Tenant).filter(Tenant.cnpj == tenant_data.cnpj).first():
        raise HTTPException(status_code=400, detail="CNPJ já cadastrado")
    
    # Define vencimento padrão (30 dias) se não informado
    billing_date = datetime.utcnow() + timedelta(days=30)
    if tenant_data.next_billing_date:
        try:
            billing_date = datetime.strptime(tenant_data.next_billing_date, "%Y-%m-%d")
        except: pass

    new_tenant = Tenant(
        name=tenant_data.name,
        cnpj=tenant_data.cnpj,
        plan_type=tenant_data.plan_type,
        plan_value=tenant_data.plan_value,
        next_billing_date=billing_date,
        payment_status="em_dia",
        is_active=True
    )
    db.add(new_tenant)
    db.commit()
    db.refresh(new_tenant)

    # Cria Admin
    admin_email = f"{clean_cnpj}@intellidocs.admin"
    new_admin = User(
        email=admin_email,
        hashed_password=get_password_hash(clean_cnpj),
        full_name=f"Admin {tenant_data.name}",
        role=UserRole.ADMIN,
        tenant_id=new_tenant.id,
        department="Gestão",
        must_change_password=True
    )
    db.add(new_admin)
    db.commit()

    return {"message": "Prefeitura criada", "tenant_id": new_tenant.id, "generated_login": clean_cnpj}

@router.get("/tenants")
def list_tenants(db: Session = Depends(get_db), admin_user = Depends(get_super_admin)):
    return db.query(Tenant).all()

# --- ROTA DE DETALHES (RAIO-X) ---
@router.get("/tenants/{tenant_id}/details", response_model=TenantDetailsResponse)
def get_tenant_details(
    tenant_id: int,
    db: Session = Depends(get_db),
    admin_user = Depends(get_super_admin)
):
    tenant = db.query(Tenant).filter(Tenant.id == tenant_id).first()
    if not tenant: raise HTTPException(404, "Prefeitura não encontrada")

    # 1. Totais Gerais
    total_docs = db.query(Document).filter(Document.tenant_id == tenant_id).count()
    total_pages = db.query(func.sum(Document.total_pages)).filter(Document.tenant_id == tenant_id).scalar() or 0
    total_storage_gb = round((total_pages * 0.5) / 1024, 4) 

    # 2. Estatísticas por Secretaria
    departments = db.query(Department).filter(Department.tenant_id == tenant_id).all()
    
    stats_query = db.query(
        Document.department,
        func.count(Document.id),
        func.sum(Document.total_pages)
    ).filter(Document.tenant_id == tenant_id).group_by(Document.department).all()
    
    stats_map = {row[0]: (row[1], row[2] or 0) for row in stats_query}

    dept_stats_list = []
    
    # Processa Departamentos Cadastrados
    for d in departments:
        d_count, d_pages = stats_map.get(d.name, (0, 0))
        dept_stats_list.append({
            "name": d.name,
            "doc_count": d_count,
            "page_count": d_pages,
            "storage_mb": round(d_pages * 0.5, 2)
        })
    
    # Adiciona docs sem secretaria ou com nome antigo
    for dept_name, (d_count, d_pages) in stats_map.items():
        if not any(d.name == dept_name for d in departments):
            dept_stats_list.append({
                "name": dept_name or "Geral/Outros",
                "doc_count": d_count,
                "page_count": d_pages,
                "storage_mb": round(d_pages * 0.5, 2)
            })

    # 3. Lista de Usuários
    users = db.query(User).filter(User.tenant_id == tenant_id).all()
    user_list = [{
        "id": u.id,
        "name": u.full_name,
        "email": u.email,
        "role": u.role,
        "department": u.department or "-"
    } for u in users]

    return {
        "id": tenant.id,
        "name": tenant.name,
        "cnpj": tenant.cnpj,
        "plan_type": tenant.plan_type,
        "is_active": tenant.is_active,
        # Dados Financeiros
        "plan_value": tenant.plan_value,
        "next_billing_date": tenant.next_billing_date,
        "payment_status": tenant.payment_status,
        # Dados Calculados
        "total_docs": total_docs,
        "total_pages": total_pages,
        "total_storage_gb": total_storage_gb,
        "departments": dept_stats_list,
        "users": user_list
    }

@router.post("/billing/run", response_model=BillingRunResponse)
def run_billing_cycle(db: Session = Depends(get_db), admin_user = Depends(get_super_admin)):
    today = datetime.utcnow()
    tenants = db.query(Tenant).filter(Tenant.is_active == True).all()
    
    blocked = 0
    warnings = 0
    logs = []

    for t in tenants:
        if not t.next_billing_date: continue
        days_overdue = (today - t.next_billing_date).days

        if days_overdue > 5:
            t.is_active = False
            t.payment_status = "bloqueado_inadimplencia"
            blocked += 1
            logs.append(f"BLOQUEADO: {t.name}")
        elif days_overdue > 0:
            t.payment_status = "atrasado"
            warnings += 1
            logs.append(f"ATRASO: {t.name}")
        else:
            t.payment_status = "em_dia"

    db.commit()
    return {"processed": len(tenants), "blocked_count": blocked, "warnings_sent": warnings, "details": logs}

@router.patch("/tenants/{tenant_id}")
def update_tenant_status(
    tenant_id: int, 
    update_data: TenantUpdateRequest,
    db: Session = Depends(get_db),
    admin_user = Depends(get_super_admin)
):
    tenant = db.query(Tenant).filter(Tenant.id == tenant_id).first()
    if not tenant: raise HTTPException(404, "Não encontrado")

    if update_data.is_active is not None: tenant.is_active = update_data.is_active
    if update_data.plan_type is not None: tenant.plan_type = update_data.plan_type
    
    # Lógica de renovação
    if update_data.renew_subscription:
        tenant.next_billing_date = datetime.utcnow() + timedelta(days=30)
        tenant.payment_status = "em_dia"
        tenant.is_active = True

    db.commit()
    return {"message": "Atualizado"}

@router.delete("/tenants/{tenant_id}")
def delete_tenant(tenant_id: int, db: Session = Depends(get_db), admin_user = Depends(get_super_admin)):
    tenant = db.query(Tenant).filter(Tenant.id == tenant_id).first()
    if not tenant: raise HTTPException(404, "Não encontrado")
    db.delete(tenant)
    db.commit()
    return {"message": "Excluído"}