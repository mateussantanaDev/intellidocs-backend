from sqlalchemy.orm import Session
from app.database import SessionLocal, engine
from app.models import Base, Tenant, User, UserRole
from passlib.context import CryptContext

# Configuração de hash para gerar a senha segura
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

def init():
    print("--- Iniciando Setup do Banco de Dados ---")
    
    # 1. Garante que as tabelas existem (Cria se não existirem)
    # Como você deu DROP, isso vai recriar tudo com a estrutura nova correta
    Base.metadata.create_all(bind=engine)
    
    db = SessionLocal()
    
    try:
        # 2. Cria a Prefeitura Demo (Tenant 1)
        tenant = db.query(Tenant).filter(Tenant.id == 1).first()
        if not tenant:
            print("Criando Prefeitura Demo...")
            tenant = Tenant(
                id=1, 
                name="Prefeitura Demo", 
                cnpj="00000000000191",
                plan_type="enterprise", # <--- Campo novo (evita erro de coluna)
                is_active=True
            )
            db.add(tenant)
            db.commit()
            print("✅ Prefeitura criada com sucesso.")
        else:
            print("ℹ️ Prefeitura Demo já existe.")

        # 3. Cria o Usuário Super Admin (User 1)
        user = db.query(User).filter(User.id == 1).first()
        
        # Gera o hash da senha padrão
        password_hash = pwd_context.hash("123456")

        if not user:
            print("Criando Usuário Super Admin...")
            user = User(
                id=1, 
                email="admin@demo.com", 
                hashed_password=password_hash, 
                full_name="Super Admin",
                role=UserRole.SUPER_ADMIN,
                tenant_id=1,
                department="Gestão",
                must_change_password=False # Admin mestre não precisa trocar senha agora
            )
            db.add(user)
            db.commit()
            print("✅ Usuário Admin criado! (admin@demo.com / 123456)")
        else:
            # Se o usuário já existe, vamos FORÇAR a atualização da senha e permissões
            # Isso garante que se o banco estava sujo, ele fica limpo agora
            print("Atualizando usuário existente para garantir acesso...")
            user.hashed_password = password_hash
            user.role = UserRole.SUPER_ADMIN
            user.must_change_password = False
            db.commit()
            print("✅ Senha e permissões resetadas para: 123456")
            
    except Exception as e:
        print(f"❌ Erro fatal ao popular banco: {e}")
        db.rollback()
    
    finally:
        db.close()
        print("--- Finalizado ---")

if __name__ == "__main__":
    init()