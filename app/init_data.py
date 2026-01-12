from app.database import SessionLocal
from app.models import User, Tenant, UserRole
from app.utils.security import get_password_hash
from datetime import datetime

def init_db():
    db = SessionLocal()
    print("--- INICIANDO SEED DO BANCO ---")

    # 1. Criar o Tenant Principal (Prefeitura Admin ou Sistema)
    tenant = db.query(Tenant).filter(Tenant.id == 1).first()
    if not tenant:
        print("Creating default tenant...")
        tenant = Tenant(
            name="A4 Tecnologia & Soluções LTDA",
            cnpj="00000000000000",
            plan_type="enterprise",
            is_active=True,
            payment_status="em_dia"
        )
        db.add(tenant)
        db.commit()
        db.refresh(tenant)
    else:
        print(f"Tenant {tenant.name} already exists.")

    # 2. Criar o Super Admin
    # Defina aqui o email e senha que você quer usar
    ADMIN_EMAIL = "mateushenrivieira@gmail.com"
    ADMIN_PASS = "Aguasbelas#1"  # Troque isso depois!

    user = db.query(User).filter(User.email == ADMIN_EMAIL).first()
    if not user:
        print(f"Creating Super Admin ({ADMIN_EMAIL})...")
        user = User(
            email=ADMIN_EMAIL,
            hashed_password=get_password_hash(ADMIN_PASS),
            full_name="Mateus Vieira",
            role="super_admin",  # String minúscula exata
            department="TI / Gestão",
            tenant_id=tenant.id,
            is_active=True,
            pages_scanned_count=0,
            must_change_password=False,
            account_expiration=None # Nunca expira
        )
        db.add(user)
        db.commit()
        print("✅ SUCESSO: Super Admin criado!")
    else:
        print("Admin user already exists.")

    db.close()

if __name__ == "__main__":
    init_db()