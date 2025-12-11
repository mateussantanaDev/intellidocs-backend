import enum
from datetime import datetime
from sqlalchemy import Column, Integer, String, Boolean, ForeignKey, DateTime, Text, Enum, Float, JSON
from sqlalchemy.orm import relationship, mapped_column
from sqlalchemy.ext.declarative import declarative_base
from pgvector.sqlalchemy import Vector

Base = declarative_base()

# --- Enums ---
class UserRole(str, enum.Enum):
    SUPER_ADMIN = "super_admin"
    ADMIN = "admin"
    GESTOR = "gestor"
    CONSULTOR = "consultor"
    ALIMENTADOR = "alimentador"

class DocumentStatus(str, enum.Enum):
    PROCESSING = "processing"
    COMPLETED = "completed"
    ERROR = "error"

# --- Tabelas ---

class Tenant(Base):
    __tablename__ = "tenants"
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, nullable=False)
    cnpj = Column(String, unique=True, index=True)
    
    # Financeiro
    plan_type = Column(String, default="basic")
    plan_value = Column(Float, default=0.0)
    next_billing_date = Column(DateTime, nullable=True)
    payment_status = Column(String, default="em_dia")
    
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    
    # Relacionamentos
    users = relationship("User", back_populates="tenant", cascade="all, delete-orphan")
    documents = relationship("Document", back_populates="tenant", cascade="all, delete-orphan")
    departments = relationship("Department", back_populates="tenant", cascade="all, delete-orphan")

class Department(Base):
    __tablename__ = "departments"
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, nullable=False)
    tenant_id = Column(Integer, ForeignKey("tenants.id"))
    created_at = Column(DateTime, default=datetime.utcnow)
    tenant = relationship("Tenant", back_populates="departments")

class Notification(Base):
    __tablename__ = "notifications"
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"))
    title = Column(String, nullable=False)
    message = Column(String, nullable=False)
    type = Column(String, default="info")
    is_read = Column(Boolean, default=False)
    created_at = Column(DateTime, default=datetime.utcnow)
    user = relationship("User", back_populates="notifications")

class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True, index=True)
    email = Column(String, unique=True, index=True, nullable=False)
    hashed_password = Column(String, nullable=False)
    full_name = Column(String)
    must_change_password = Column(Boolean, default=False)
    role = Column(Enum(UserRole), default=UserRole.CONSULTOR)
    
    tenant_id = Column(Integer, ForeignKey("tenants.id"))
    department = Column(String, nullable=True)
    
    pages_scanned_count = Column(Integer, default=0)
    created_at = Column(DateTime, default=datetime.utcnow)

    tenant = relationship("Tenant", back_populates="users")
    documents_uploaded = relationship("Document", back_populates="uploader")
    notifications = relationship("Notification", back_populates="user", cascade="all, delete-orphan")

class Document(Base):
    __tablename__ = "documents"
    id = Column(Integer, primary_key=True, index=True)
    title = Column(String, index=True)
    doc_type = Column(String, index=True, nullable=True) 
    file_path = Column(String, nullable=False)
    status = Column(Enum(DocumentStatus), default=DocumentStatus.PROCESSING)
    total_pages = Column(Integer, default=0)
    
    # Gestão de Prazos e Validade
    expiration_date = Column(DateTime, nullable=True)
    alert_status = Column(String, default="pending")

    tenant_id = Column(Integer, ForeignKey("tenants.id"))
    department = Column(String, index=True)
    uploaded_by_id = Column(Integer, ForeignKey("users.id"))
    created_at = Column(DateTime, default=datetime.utcnow)

    tenant = relationship("Tenant", back_populates="documents")
    uploader = relationship("User", back_populates="documents_uploaded")
    pages = relationship("DocumentPage", back_populates="document", cascade="all, delete-orphan")

class DocumentPage(Base):
    __tablename__ = "document_pages"
    id = Column(Integer, primary_key=True, index=True)
    document_id = Column(Integer, ForeignKey("documents.id"))
    page_number = Column(Integer, nullable=False)
    
    text_content = Column(Text)
    image_path = Column(String, nullable=False)
    
    # Coordenadas das palavras para Highlight (JSON) 
    # Ex: [{"t": "CPF", "b": [10, 20, 50, 30]}, ...]
    ocr_metadata = Column(JSON, nullable=True) 
    
    embedding = mapped_column(Vector(384))
    document = relationship("Document", back_populates="pages")

# --- AUDITORIA ---
class AuditLog(Base):
    __tablename__ = "audit_logs"
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    user_email = Column(String)
    tenant_id = Column(Integer, ForeignKey("tenants.id"), nullable=True)
    action = Column(String, nullable=False) # LOGIN, DELETE, DOWNLOAD
    resource_type = Column(String) # DOCUMENT, USER
    resource_id = Column(String, nullable=True)
    details = Column(String, nullable=True)
    ip_address = Column(String)
    user_agent = Column(String)
    created_at = Column(DateTime, default=datetime.utcnow)
    user = relationship("User")

# --- API SYNC / WEBHOOKS ---
class APIKey(Base):
    __tablename__ = "api_keys"
    id = Column(Integer, primary_key=True, index=True)
    key = Column(String, unique=True, index=True, nullable=False)
    label = Column(String)
    user_id = Column(Integer, ForeignKey("users.id"))
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    user = relationship("User")