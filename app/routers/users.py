from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from pydantic import BaseModel, EmailStr
from typing import List, Optional
from app.database import get_db
from app.models import User, UserRole
from app.utils.security import get_current_user, get_password_hash

router = APIRouter(prefix="/users", tags=["Gestão de Equipe"])

class UserCreate(BaseModel):
    full_name: str
    email: EmailStr
    password: str
    role: UserRole
    department: str = "Geral" # Será ignorado se quem cria for Gestor

class UserResponse(BaseModel):
    id: int
    full_name: str
    email: str
    role: UserRole
    department: str
    pages_scanned_count: int
    class Config: from_attributes = True

def get_tenant_admin(current_user: User = Depends(get_current_user)):
    # Permite Admins e Gestores criarem usuários
    if current_user.role not in [UserRole.ADMIN, UserRole.SUPER_ADMIN, UserRole.GESTOR]:
        raise HTTPException(status_code=403, detail="Acesso negado para gestão de equipe.")
    return current_user

@router.get("/", response_model=List[UserResponse])
def list_my_users(db: Session = Depends(get_db), current_user: User = Depends(get_tenant_admin)):
    query = db.query(User).filter(User.tenant_id == current_user.tenant_id)
    
    # Se for Gestor, vê apenas sua equipe
    if current_user.role == UserRole.GESTOR:
        query = query.filter(User.department == current_user.department)
        
    return query.all()

@router.post("/", status_code=201)
def create_user(
    user_data: UserCreate, 
    db: Session = Depends(get_db), 
    current_user: User = Depends(get_tenant_admin)
):
    if db.query(User).filter(User.email == user_data.email).first():
        raise HTTPException(status_code=400, detail="Email já cadastrado.")

    # --- LÓGICA DE ATRIBUIÇÃO AUTOMÁTICA ---
    target_department = user_data.department
    
    # Se quem está criando é um GESTOR, forçamos o departamento dele
    if current_user.role == UserRole.GESTOR:
        target_department = current_user.department
        # Segurança extra: Gestor não pode criar outro Admin/Gestor, apenas operacionais
        if user_data.role in [UserRole.ADMIN, UserRole.SUPER_ADMIN, UserRole.GESTOR]:
             raise HTTPException(status_code=403, detail="Gestores só podem criar Consultores ou Alimentadores.")
    # ---------------------------------------

    new_user = User(
        email=user_data.email,
        hashed_password=get_password_hash(user_data.password),
        full_name=user_data.full_name,
        role=user_data.role,
        department=target_department, # <--- Usa a lógica acima
        tenant_id=current_user.tenant_id,
        must_change_password=True
    )
    
    db.add(new_user)
    db.commit()
    db.refresh(new_user)
    
    return new_user

@router.delete("/{user_id}")
def delete_user(user_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_tenant_admin)):
    query = db.query(User).filter(User.id == user_id, User.tenant_id == current_user.tenant_id)
    
    # Gestor só apaga da sua equipe
    if current_user.role == UserRole.GESTOR:
        query = query.filter(User.department == current_user.department)
        
    user_to_delete = query.first()
    
    if not user_to_delete: raise HTTPException(404, "Usuário não encontrado ou acesso negado.")
    if user_to_delete.id == current_user.id: raise HTTPException(400, "Não pode se excluir.")

    db.delete(user_to_delete)
    db.commit()
    return {"message": "Removido"}