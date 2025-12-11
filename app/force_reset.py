from app.database import SessionLocal
from app.models import User
from passlib.context import CryptContext

# Configuração de criptografia
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

def force_reset():
    db = SessionLocal()
    
    # Busca o usuário admin
    user = db.query(User).filter(User.email == "admin@demo.com").first()
    
    if user:
        print(f"Usuário encontrado.")
        print(f"Hash antigo no banco (pode estar quebrado): {user.hashed_password}")
        
        # Gera um hash novo e limpo
        new_hash = pwd_context.hash("123456")
        
        # Força a atualização
        user.hashed_password = new_hash
        db.commit()
        
        print("--------------------------------------------------")
        print(f"SUCESSO! Senha redefinida forçadamente para: 123456")
        print("--------------------------------------------------")
    else:
        print("ERRO: Usuário admin@demo.com não encontrado no banco.")
    
    db.close()

if __name__ == "__main__":
    force_reset()