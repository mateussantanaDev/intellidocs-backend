from datetime import timedelta
from typing import Any
from fastapi import APIRouter, Depends, HTTPException, status, Body, Request
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy.orm import Session
import redis
import random
import string
from jose import jwt, JWTError

# Imports Internos
from app.database import get_db
from app.models import User, Document
from app.config import settings
from app.utils.security import (
    verify_password, 
    create_access_token, 
    get_password_hash, 
    create_reset_token, 
    get_current_user,
    ACCESS_TOKEN_EXPIRE_MINUTES
)
# Certifique-se de que o arquivo app/utils/audit.py existe para usar isso:
from app.utils.audit import register_audit_log 

router = APIRouter(prefix="/auth", tags=["Auth"])

# Conexão com Redis (Usando host 'redis' do Docker Network)
redis_client = redis.Redis(host='redis', port=6379, db=0, decode_responses=True)

# --- ROTA DE LOGIN ---
@router.post("/login")
def login(
    request: Request, 
    form_data: OAuth2PasswordRequestForm = Depends(), 
    db: Session = Depends(get_db)
):
    """
    Realiza o login, verifica credenciais (Email ou CNPJ), checa bloqueios e gera JWT.
    """
    # 1. Limpa o input (remove espaços, pontos, traços do CNPJ)
    raw_username = form_data.username.strip()
    clean_username = raw_username.replace(".", "").replace("-", "").replace("/", "")
    
    password = form_data.password.strip()
    
    print(f"--- Tentativa de Login: {raw_username} ---")

    # 2. Busca Inteligente: Tenta pelo email exato OU pelo padrão de CNPJ
    # Isso permite logar digitando "12.345.678/0001-90"
    user = db.query(User).filter(
        (User.email == raw_username) | 
        (User.email == f"{clean_username}@intellidocs.admin")
    ).first()
    
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, 
            detail="Credenciais inválidas."
        )
    
    # 3. Validação de Senha (Tenta a normal e a limpa para CNPJ)
    clean_password = password.replace(".", "").replace("-", "").replace("/", "")
    
    password_valid = verify_password(password, user.hashed_password)
    if not password_valid:
        # Tenta validar caso o usuário tenha digitado a senha com pontuação mas cadastrado sem
        password_valid = verify_password(clean_password, user.hashed_password)
    
    if not password_valid:
        print(f"Falha de senha para {user.email}")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, 
            detail="Credenciais inválidas."
        )
    
    # 4. Validação de Status (SaaS e Bloqueio)
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Usuário inativo ou bloqueado."
        )

    # Verifica se a Prefeitura está ativa (Inadimplência)
    if user.tenant and not user.tenant.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, 
            detail="Acesso da prefeitura bloqueado. Contate o administrador."
        )
    
    # Verifica Expiração de Conta (Visitantes)
    from datetime import datetime
    if user.account_expiration and user.account_expiration < datetime.utcnow():
         raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Sua conta temporária expirou."
        )

    # 5. Gera Token JWT
    access_token_expires = timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    
    access_token = create_access_token(
        data={
            "sub": user.email,
            "id": str(user.id),
            "role": user.role, # <--- CORREÇÃO: Removido .value pois user.role já é string
            "tenant_id": user.tenant_id
        },
        expires_delta=access_token_expires
    )
    
    # --- REGISTRO DE AUDITORIA ---
    try:
        register_audit_log(
            db, request,
            action="LOGIN",
            resource_type="AUTH",
            user=user,
            details="Login realizado com sucesso via API/Web"
        )
    except Exception as e:
        print(f"Erro ao registrar auditoria: {e}")
    # -----------------------------
    
    return {
        "access_token": access_token, 
        "token_type": "bearer",
        "role": user.role,
        "user_name": user.full_name,
        "must_change_password": user.must_change_password,
        "tenant_id": user.tenant_id
    }

# --- PERFIL DO USUÁRIO (ME) ---
@router.get("/me")
def get_user_profile(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """ Retorna dados detalhados do usuário logado + estatísticas de produção """
    
    # Calcula quantos documentos esse usuário enviou
    docs_count = db.query(Document).filter(
        Document.uploaded_by_id == current_user.id
    ).count()
    
    tenant_name = current_user.tenant.name if current_user.tenant else "Sistema"

    return {
        "id": current_user.id,
        "full_name": current_user.full_name,
        "email": current_user.email,
        "role": current_user.role,
        "department": current_user.department or "Geral",
        "tenant_name": tenant_name,
        "stats": {
            "documents_uploaded": docs_count,
            "pages_scanned": current_user.pages_scanned_count
        }
    }

# --- FLUXO DE RECUPERAÇÃO DE SENHA ---

@router.post("/forgot-password")
def forgot_password(email_data: dict = Body(...), db: Session = Depends(get_db)):
    email = email_data.get("email")
    user = db.query(User).filter(User.email == email).first()
    
    if not user:
        # Retorna sucesso mesmo se não achar para evitar enumeração de usuários
        return {"message": "Se o email existir, um código foi enviado."}

    # Gera código 6 dígitos
    code = ''.join(random.choices(string.digits, k=6))
    
    # Salva no Redis (10 min de validade)
    redis_client.setex(f"reset:{email}", 600, code)
    
    # MOCK DE ENVIO (Aqui entraria o envio real de email)
    print(f"\n========================================")
    print(f"📧 EMAIL PARA: {email}")
    print(f"🔑 CÓDIGO: {code}")
    print(f"========================================\n")
    
    return {"message": "Código de verificação enviado para o email."}

@router.post("/verify-code")
def verify_code(data: dict = Body(...)):
    email = data.get("email")
    code = data.get("code")
    
    stored_code = redis_client.get(f"reset:{email}")
    
    if not stored_code or stored_code != code:
        raise HTTPException(status_code=400, detail="Código inválido ou expirado.")
    
    redis_client.delete(f"reset:{email}")
    
    # Token especial para resetar a senha
    reset_token = create_reset_token(email)
    
    return {"message": "Código verificado.", "reset_token": reset_token}

@router.post("/reset-password-confirm")
def reset_password_confirm(data: dict = Body(...), db: Session = Depends(get_db)):
    reset_token = data.get("reset_token")
    new_password = data.get("new_password")
    
    try:
        payload = jwt.decode(reset_token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
        email = payload.get("sub")
        token_type = payload.get("type")
        
        if token_type != "reset_token":
            raise HTTPException(status_code=401, detail="Token inválido.")
            
    except JWTError:
        raise HTTPException(status_code=401, detail="Token expirado.")
        
    user = db.query(User).filter(User.email == email).first()
    if not user:
        raise HTTPException(status_code=404, detail="Usuário não encontrado.")
        
    user.hashed_password = get_password_hash(new_password)
    user.must_change_password = False 
    
    db.commit()
    return {"message": "Senha redefinida com sucesso."}

# --- TROCA DE SENHA (LOGADO) ---
@router.post("/change-password")
def change_password(
    request: Request, 
    new_password: str = Body(..., embed=True),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user) 
):
    current_user.hashed_password = get_password_hash(new_password)
    current_user.must_change_password = False
    
    # Auditoria de Troca de Senha
    try:
        register_audit_log(
            db, request,
            action="UPDATE_PASSWORD",
            resource_type="USER",
            user=current_user,
            details="Senha alterada pelo usuário"
        )
    except Exception as e:
        print(f"Erro auditoria change_pass: {e}")
    
    db.commit()
    return {"message": "Senha alterada com sucesso!"}