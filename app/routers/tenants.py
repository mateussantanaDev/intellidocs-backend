from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from typing import List, Optional
from pydantic import BaseModel
from app.database import get_db
from app.models import Tenant, User
from app.utils.security import get_super_admin

# --- SCHEMAS (Modelos de Entrada/Saída) ---
class TenantCreate(BaseModel):
    name: str
    cnpj: str
    plan_type: str = "basic"

class TenantResponse(TenantCreate):
    id: int
    is_active: bool
    
    class Config:
        from_attributes = True

# --- DEFINIÇÃO DO ROUTER ---
router = APIRouter(
    prefix="/tenants",
    tags=["Gestão de Prefeituras (Tenants)"],
    dependencies=[Depends(get_super_admin)] # Apenas Super Admin mexe aqui
)

# --- ROTAS ---

@router.get("/", response_model=List[TenantResponse])
def list_tenants(db: Session = Depends(get_db)):
    """ Lista todas as prefeituras/empresas cadastradas """
    return db.query(Tenant).all()

@router.post("/", response_model=TenantResponse)
def create_tenant(tenant: TenantCreate, db: Session = Depends(get_db)):
    """ Cria uma nova prefeitura/empresa """
    # Verifica duplicidade de CNPJ
    existing = db.query(Tenant).filter(Tenant.cnpj == tenant.cnpj).first()
    if existing:
        raise HTTPException(status_code=400, detail="CNPJ já cadastrado")
    
    new_tenant = Tenant(
        name=tenant.name,
        cnpj=tenant.cnpj,
        plan_type=tenant.plan_type,
        is_active=True
    )
    
    db.add(new_tenant)
    db.commit()
    db.refresh(new_tenant)
    return new_tenant