from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from app.config import settings

# Cria o motor de conexão
# pool_pre_ping=True ajuda a evitar quedas de conexão silenciosas
engine = create_engine(settings.DATABASE_URL, pool_pre_ping=True)

# Fábrica de sessões (cada request terá sua própria sessão)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

# Dependência para injetar o banco nas rotas (Dependency Injection)
def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()