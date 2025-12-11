from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from pydantic import BaseModel, EmailStr
from typing import List
from app.database import get_db
from app.models import Department, User, UserRole
from app.utils.security import get_current_user, get_password_hash

router = APIRouter(prefix="/departments", tags=["Secretarias"])

# --- Schema Atualizado ---
class DeptCreate(BaseModel):
    name: str              # Nome da Secretaria (ex: Saúde)
    responsible_name: str  # Nome do Secretário
    email: EmailStr        # Login
    password: str          # Senha inicial

class DeptResponse(BaseModel):
    id: int
    name: str
    class Config:
        from_attributes = True

@router.get("/", response_model=List[DeptResponse])
def list_departments(
    db: Session = Depends(get_db), 
    current_user: User = Depends(get_current_user)
):
    """ Lista secretarias da prefeitura do usuário logado """
    return db.query(Department).filter(Department.tenant_id == current_user.tenant_id).all()

@router.post("/", response_model=DeptResponse)
def create_department(
    dept_data: DeptCreate, 
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """ Cria a Secretaria E o Usuário Gestor dela automaticamente """
    
    # 1. Permissão
    if current_user.role not in [UserRole.ADMIN, UserRole.SUPER_ADMIN]:
        raise HTTPException(status_code=403, detail="Apenas administradores podem criar secretarias.")
    
    # 2. Verifica se Secretaria já existe
    if db.query(Department).filter(Department.tenant_id == current_user.tenant_id, Department.name == dept_data.name).first():
        raise HTTPException(status_code=400, detail="Secretaria já existe.")

    # 3. Verifica se Email já existe
    if db.query(User).filter(User.email == dept_data.email).first():
        raise HTTPException(status_code=400, detail="Email do responsável já cadastrado.")

    # 4. Cria a Secretaria
    new_dept = Department(name=dept_data.name, tenant_id=current_user.tenant_id)
    db.add(new_dept)
    db.commit()
    db.refresh(new_dept)

    # 5. Cria o Usuário Gestor vinculado a essa secretaria
    new_manager = User(
        email=dept_data.email,
        hashed_password=get_password_hash(dept_data.password),
        full_name=dept_data.responsible_name,
        role=UserRole.GESTOR, # Nível Gestor tem acesso total à secretaria
        department=new_dept.name, # VINCULO IMPORTANTE: Isso filtra os documentos
        tenant_id=current_user.tenant_id,
        must_change_password=True
    )
    db.add(new_manager)
    db.commit()

    return new_dept

@router.delete("/{dept_id}")
def delete_department(
    dept_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    if current_user.role not in [UserRole.ADMIN, UserRole.SUPER_ADMIN]:
        raise HTTPException(status_code=403, detail="Acesso negado.")
        
    dept = db.query(Department).filter(Department.id == dept_id, Department.tenant_id == current_user.tenant_id).first()
    if not dept:
        raise HTTPException(status_code=404, detail="Secretaria não encontrada.")
    
    # Opcional: Apagar usuários vinculados a essa secretaria
    # db.query(User).filter(User.department == dept.name, User.tenant_id == current_user.tenant_id).delete()
    
    db.delete(dept)
    db.commit()
    return {"message": "Secretaria removida"}