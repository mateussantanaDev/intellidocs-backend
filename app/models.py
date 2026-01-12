from sqlalchemy import Boolean, Column, ForeignKey, Integer, String, DateTime, Float, Text, JSON
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from pgvector.sqlalchemy import Vector
from enum import Enum 
from .database import Base

# --- CLASSES AUXILIARES (ENUMS) ---
class DocumentStatus(str, Enum):
    PENDING = "PENDING"
    PROCESSING = "PROCESSING"
    COMPLETED = "COMPLETED"
    ERROR = "ERROR"

class UserRole(str, Enum):
    SUPER_ADMIN = "super_admin"
    ADMIN = "admin"
    GESTOR = "gestor"
    CONSULTOR = "consultor"
    ALIMENTADOR = "alimentador"  # Papel específico para quem apenas envia docs

# --- MODELOS DO BANCO ---

class Tenant(Base):
    __tablename__ = "tenants"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, index=True)
    cnpj = Column(String, unique=True, index=True)
    
    # Plano contratado (basic, pro, enterprise)
    plan_type = Column(String, default="basic")
    plan_value = Column(Float, default=0.0)
    
    # --- CONTADORES DE USO (MENSAL) ---
    usage_reports = Column(Integer, default=0) # Quantos relatórios gerou este mês
    usage_ai_chat = Column(Integer, default=0) # Quantas perguntas fez pro chat
    usage_pages = Column(Integer, default=0)   # Quantas páginas processou
    
    # Controle Financeiro e Bloqueio
    is_active = Column(Boolean, default=True)
    payment_status = Column(String, default="em_dia")
    next_billing_date = Column(DateTime, nullable=True) # Data para resetar os contadores
    
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    # Relacionamentos (Mantidos iguais)
    users = relationship("User", back_populates="tenant")
    departments = relationship("Department", back_populates="tenant")
    documents = relationship("Document", back_populates="tenant")
    api_keys = relationship("APIKey", back_populates="tenant")

class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    email = Column(String, unique=True, index=True)
    hashed_password = Column(String)
    full_name = Column(String)
    role = Column(String, default="consultor")
    
    # A secretaria do usuário (ex: "Secretaria de Saúde")
    department = Column(String, default="Geral")
    
    tenant_id = Column(Integer, ForeignKey("tenants.id"))
    
    pages_scanned_count = Column(Integer, default=0)
    is_active = Column(Boolean, default=True)
    must_change_password = Column(Boolean, default=False)
    account_expiration = Column(DateTime, nullable=True) 
    
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    tenant = relationship("Tenant", back_populates="users")
    documents = relationship("Document", back_populates="uploaded_by")
    audit_logs = relationship("AuditLog", back_populates="user")
    api_keys = relationship("APIKey", back_populates="user")

class Department(Base):
    __tablename__ = "departments"
    
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String)
    tenant_id = Column(Integer, ForeignKey("tenants.id"))
    
    tenant = relationship("Tenant", back_populates="departments")

class APIKey(Base):
    __tablename__ = "api_keys"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String)
    key = Column(String, unique=True, index=True) # Hash da chave
    
    user_id = Column(Integer, ForeignKey("users.id"))
    tenant_id = Column(Integer, ForeignKey("tenants.id"))
    
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    expires_at = Column(DateTime(timezone=True), nullable=True)

    user = relationship("User", back_populates="api_keys")
    tenant = relationship("Tenant", back_populates="api_keys")

class Document(Base):
    __tablename__ = "documents"

    id = Column(Integer, primary_key=True, index=True)
    title = Column(String)
    filename = Column(String)
    file_path = Column(String)
    file_size_bytes = Column(Integer)
    
    doc_type = Column(String, default="Geral") 
    expiration_date = Column(DateTime, nullable=True)
    alert_status = Column(String, default="pending") 
    
    # --- Identifica a secretaria de origem (Snapshot do envio) ---
    department = Column(String, nullable=True) 
    
    status = Column(String, default=DocumentStatus.PENDING) 
    
    uploaded_by_id = Column(Integer, ForeignKey("users.id"))
    tenant_id = Column(Integer, ForeignKey("tenants.id"))
    
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    total_pages = Column(Integer, default=0)

    uploaded_by = relationship("User", back_populates="documents")
    tenant = relationship("Tenant", back_populates="documents")
    pages = relationship("DocumentPage", back_populates="document", cascade="all, delete-orphan")
    links = relationship("PublicLink", back_populates="document", cascade="all, delete-orphan")

class DocumentPage(Base):
    __tablename__ = "document_pages"

    id = Column(Integer, primary_key=True, index=True)
    document_id = Column(Integer, ForeignKey("documents.id"))
    page_number = Column(Integer)
    text_content = Column(Text)
    image_path = Column(String) 
    
    embedding = Column(Vector(384)) 

    ocr_metadata = Column(JSON, nullable=True)

    document = relationship("Document", back_populates="pages")

class AuditLog(Base):
    __tablename__ = "audit_logs"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    tenant_id = Column(Integer, nullable=True) 
    
    action = Column(String) 
    resource_type = Column(String) 
    resource_id = Column(String, nullable=True)
    details = Column(String, nullable=True)
    ip_address = Column(String, nullable=True)
    
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    user = relationship("User", back_populates="audit_logs")

class Notification(Base):
    __tablename__ = "notifications"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"))
    title = Column(String)
    message = Column(String)
    type = Column(String, default="info") 
    is_read = Column(Boolean, default=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

class PublicLink(Base):
    __tablename__ = "public_links"
    
    id = Column(Integer, primary_key=True, index=True)
    document_id = Column(Integer, ForeignKey("documents.id"))
    token = Column(String, unique=True, index=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    expires_at = Column(DateTime(timezone=True))
    
    document = relationship("Document", back_populates="links")