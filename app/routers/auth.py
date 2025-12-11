from fastapi import APIRouter, Depends, HTTPException, status, Body, Request
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy.orm import Session
from app.database import get_db
from app.models import User, Document
from app.utils.security import verify_password, create_access_token, get_password_hash, create_reset_token, get_current_user
from app.utils.audit import register_audit_log # <--- Importante para auditoria
from app.config import settings
import redis
import random
import string
from jose import jwt, JWTError

router = APIRouter(prefix="/auth", tags=["Auth"])

# Conexão com Redis
redis_client = redis.Redis(host='redis', port=6379, db=0, decode_responses=True)

# --- ROTA DE LOGIN ---
@router.post("/login")
def login(
    request: Request, # <--- Adicionado para pegar IP na auditoria
    form_data: OAuth2PasswordRequestForm = Depends(), 
    db: Session = Depends(get_db)
):
    # 1. Limpa o input (remove espaços, pontos, traços do CNPJ)
    raw_username = form_data.username.strip()
    clean_username = raw_username.replace(".", "").replace("-", "").replace("/", "")
    
    password = form_data.password.strip()
    
    print(f"--- Tentativa de Login: {raw_username} ---")

    # 2. Busca Inteligente: Tenta pelo email exato OU pelo padrão de CNPJ
    user = db.query(User).filter(
        (User.email == raw_username) | 
        (User.email == f"{clean_username}@intellidocs.admin")
    ).first()
    
    if not user:
        raise HTTPException(status_code=401, detail="Credenciais inválidas.")
    
    # 3. Validação de Senha (Tenta a normal e a limpa para CNPJ)
    clean_password = password.replace(".", "").replace("-", "").replace("/", "")
    
    password_valid = verify_password(password, user.hashed_password)
    if not password_valid:
        password_valid = verify_password(clean_password, user.hashed_password)
    
    if not password_valid:
        # Loga falha de tentativa (opcional, mas bom pra segurança)
        print(f"Falha de senha para {user.email}")
        raise HTTPException(status_code=401, detail="Credenciais inválidas.")
    
    # 4. Validação de Status (SaaS)
    if user.tenant and not user.tenant.is_active:
        raise HTTPException(status_code=403, detail="Acesso da prefeitura bloqueado.")

    # 5. Gera Token com Email Real do Banco
    access_token = create_access_token(data={
        "sub": user.email,
        "role": user.role.value
    })
    
    # --- REGISTRO DE AUDITORIA (NOVO) ---
    register_audit_log(
        db, request,
        action="LOGIN",
        resource_type="AUTH",
        user=user,
        details="Login realizado com sucesso via Web"
    )
    # ------------------------------------
    
    return {
        "access_token": access_token, 
        "token_type": "bearer",
        "role": user.role,
        "user_name": user.full_name,
        "must_change_password": user.must_change_password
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
        return {"message": "Se o email existir, um código foi enviado."}

    # Gera código 6 dígitos
    code = ''.join(random.choices(string.digits, k=6))
    
    # Salva no Redis (10 min)
    redis_client.setex(f"reset:{email}", 600, code)
    
    # MOCK DE ENVIO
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
    request: Request, # Adicionado request para log
    new_password: str = Body(..., embed=True),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user) 
):
    current_user.hashed_password = get_password_hash(new_password)
    current_user.must_change_password = False
    
    # Auditoria de Troca de Senha
    register_audit_log(
        db, request,
        action="UPDATE_PASSWORD",
        resource_type="USER",
        user=current_user,
        details="Senha alterada pelo usuário"
    )
    
    db.commit()
    return {"message": "Senha alterada com sucesso!"}