import fitz  # PyMuPDF
import os
import io
import requests
import pytesseract
import json
from datetime import datetime
from PIL import Image
from pytesseract import Output
from sqlalchemy.orm import Session
from sentence_transformers import SentenceTransformer

# Imports do Projeto
from app.celery_app import celery
from app.database import SessionLocal
from app.models import Document, DocumentPage, DocumentStatus, User, Tenant, Notification
from app.utils.notifications import create_notification

# --- SETUP ---
print("--- [Worker] Inicializando modelo de Vetores... ---")
try:
    # Carrega o modelo na memória global do Worker
    embedding_model = SentenceTransformer('all-MiniLM-L6-v2')
    print("--- [Worker] Modelo carregado com sucesso! ---")
except Exception as e:
    print(f"--- [Worker] ALERTA: Falha ao carregar modelo de vetores: {e} ---")
    embedding_model = None

def get_db_session():
    return SessionLocal()

def extract_metadata_with_groq(text_snippet):
    """ Extrai Tipo e Data de Vencimento usando IA (Groq) """
    api_key = os.getenv("GROQ_API_KEY")
    default_response = {"type": "Geral", "date": None}
    
    if not api_key: return default_response

    url = "https://api.groq.com/openai/v1/chat/completions"
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    
    prompt = f"""
    Você é um extrator de dados. Analise o texto e extraia JSON:
    1. "type": Classificação (Nota Fiscal, Boleto, Decreto, Memorando, Ofício, Portaria, Holerite, Extrato, Contrato, Certidão, Alvará).
    2. "date": DATA DE VENCIMENTO ou VALIDADE (YYYY-MM-DD). Se não houver, null.
    Texto: "{text_snippet[:3000]}"
    Responda APENAS JSON.
    """
    
    try:
        response = requests.post(url, headers=headers, json={
            "model": "llama-3.1-8b-instant", 
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0.1, 
            "response_format": {"type": "json_object"}
        }, timeout=20)
        
        if response.status_code == 200:
            return json.loads(response.json()['choices'][0]['message']['content'])
    except Exception as e: 
        print(f"Erro IA Metadata: {e}")
        
    return default_response

# --- TAREFA 1: PROCESSAMENTO DE DOCUMENTOS ---
# CORREÇÃO: Recebe apenas doc_id e busca o resto no banco para evitar desincronia
@celery.task(name="process_document_task")
def process_document_task(doc_id: int):
    db: Session = get_db_session()
    
    # 1. Busca o Documento no Banco
    doc_entry = db.query(Document).filter(Document.id == doc_id).first()
    if not doc_entry: 
        print(f"Erro: Documento {doc_id} não encontrado no banco.")
        db.close()
        return

    print(f"--- Iniciando processamento do Doc ID: {doc_id} ---")
    
    try:
        # Atualiza status para Processando
        doc_entry.status = DocumentStatus.PROCESSING
        db.commit()

        # Verifica arquivo físico
        file_path_on_disk = doc_entry.file_path
        if not file_path_on_disk or not os.path.exists(file_path_on_disk):
            print(f"Erro: Arquivo não encontrado em {file_path_on_disk}")
            doc_entry.status = DocumentStatus.ERROR
            db.commit()
            return

        # Configurações de saída
        output_dir = os.path.dirname(file_path_on_disk) # Mesma pasta do PDF
        ZOOM_SCALE = 2.0 # Melhora qualidade para OCR
        
        # Abre PDF
        pdf_document = fitz.open(file_path_on_disk)
        doc_entry.total_pages = len(pdf_document)
        full_text_first_page = "" 

        # Loop pelas páginas
        for page_num in range(len(pdf_document)):
            page = pdf_document.load_page(page_num)
            
            # --- A. GERAÇÃO DA IMAGEM (WEBP) ---
            matrix = fitz.Matrix(ZOOM_SCALE, ZOOM_SCALE)
            pix = page.get_pixmap(matrix=matrix)
            img_data = pix.tobytes("png")
            
            # Salva WebP
            image_filename = f"page_{page_num + 1}.webp"
            image_full_path = os.path.join(output_dir, image_filename)
            
            with Image.open(io.BytesIO(img_data)) as im:
                im.save(image_full_path, format="WEBP", quality=80, optimize=True)

            # --- B. OCR & EXTRAÇÃO DE DADOS ---
            text_content = ""
            words_metadata = [] 

            # Tenta extrair texto nativo do PDF (Rápido) 
            raw_words = page.get_text("words") 
            
            if raw_words:
                text_content = page.get_text()
                for w in raw_words:
                    # Ajusta coordenadas para a escala da imagem (2x)
                    words_metadata.append({
                        "t": w[4], 
                        "b": [int(w[0]*ZOOM_SCALE), int(w[1]*ZOOM_SCALE), int(w[2]*ZOOM_SCALE), int(w[3]*ZOOM_SCALE)]
                    })
            else:
                # Fallback: Tesseract OCR (Lento, para escaneados)
                try:
                    pil_image = Image.open(io.BytesIO(img_data))
                    ocr_data = pytesseract.image_to_data(pil_image, lang='por', output_type=Output.DICT)
                    
                    text_parts = []
                    n_boxes = len(ocr_data['text'])
                    for i in range(n_boxes):
                        word_text = ocr_data['text'][i].strip()
                        if int(ocr_data['conf'][i]) > 30 and word_text:
                            (x, y, w, h) = (ocr_data['left'][i], ocr_data['top'][i], ocr_data['width'][i], ocr_data['height'][i])
                            text_parts.append(word_text)
                            words_metadata.append({
                                "t": word_text,
                                "b": [x, y, x + w, y + h]
                            })
                    text_content = " ".join(text_parts)
                except Exception as e:
                    print(f"Erro OCR Pag {page_num}: {e}")

            if page_num == 0: full_text_first_page = text_content

            # --- C. VETORIZAÇÃO (EMBEDDING) ---
            vector = None
            if embedding_model and text_content.strip():
                try: vector = embedding_model.encode(text_content).tolist()
                except: pass
            
            # --- D. SALVA PÁGINA NO BANCO ---
            db_page = DocumentPage(
                document_id=doc_id,
                page_number=page_num + 1,
                text_content=text_content,
                image_path=image_filename, # Salva só o nome, pois a pasta é deduzida
                embedding=vector,
                ocr_metadata=words_metadata
            )
            db.add(db_page)

        # --- FINALIZAÇÃO ---
        # Tenta classificar automaticamente com a IA
        if full_text_first_page.strip():
            metadata = extract_metadata_with_groq(full_text_first_page)
            # Só atualiza se for "Geral" (padrão) ou "Aguardando Classificacao"
            if doc_entry.doc_type in ["Geral", "Aguardando Classificacao"]:
                doc_entry.doc_type = metadata.get("type", "Geral")
            
            if metadata.get("date"):
                try: doc_entry.expiration_date = datetime.strptime(metadata.get("date"), "%Y-%m-%d")
                except: pass
        
        doc_entry.status = DocumentStatus.COMPLETED
        
        # Atualiza estatísticas do usuário
        if doc_entry.uploaded_by_id:
            u = db.query(User).filter(User.id == doc_entry.uploaded_by_id).first()
            if u: 
                u.pages_scanned_count += len(pdf_document)
                db.add(u)
        
        db.commit()

        # Otimiza o PDF Original (Compressão)
        try:
            optimized_path = f"{file_path_on_disk}.opt.pdf"
            pdf_document.save(optimized_path, garbage=4, deflate=True, clean=True)
            pdf_document.close()
            os.replace(optimized_path, file_path_on_disk)
        except:
            pdf_document.close()

        print(f"Sucesso! Doc {doc_id} processado.")

    except Exception as e:
        db.rollback()
        print(f"ERRO FATAL WORKER DOC {doc_id}: {e}")
        doc_entry.status = DocumentStatus.ERROR
        db.commit()
    finally:
        db.close()

# --- TAREFA 2: VERIFICAÇÃO DE PRAZOS (Cron) ---
@celery.task(name="app.tasks.check_deadlines_task")
def check_deadlines_task():
    db = get_db_session()
    print("⏰ [Cron] Verificando prazos...")
    try:
        today = datetime.utcnow()
        docs = db.query(Document).filter(
            Document.expiration_date.isnot(None),
            Document.expiration_date > today,
            Document.alert_status == "pending"
        ).all()
        
        count = 0
        for doc in docs:
            days_left = (doc.expiration_date - today).days
            if days_left <= 15:
                if doc.uploaded_by_id:
                    create_notification(
                        db, doc.uploaded_by_id, "Aviso de Vencimento", 
                        f"O documento '{doc.title}' vence em {days_left} dias.", "warning"
                    )
                doc.alert_status = "warning_sent"
                count += 1
        
        db.commit()
        print(f"✅ [Cron] {count} alertas gerados.")
    except Exception as e:
        print(f"❌ [Cron] Erro: {e}")
    finally:
        db.close()

# --- TAREFA 3: COBRANÇA AUTOMÁTICA (Cron) ---
@celery.task(name="app.tasks.run_billing_task")
def run_billing_task():
    db = get_db_session()
    print("💰 [Cron] Iniciando ciclo de cobrança...")
    try:
        today = datetime.utcnow()
        tenants = db.query(Tenant).filter(Tenant.is_active == True).all()
        
        for t in tenants:
            if not t.next_billing_date: continue
            days_overdue = (today - t.next_billing_date).days

            if days_overdue > 5:
                t.is_active = False
                t.payment_status = "bloqueado_inadimplencia"
                print(f"🚫 Bloqueando {t.name}")
            elif days_overdue > 0:
                t.payment_status = "atrasado"
            else:
                t.payment_status = "em_dia"

        db.commit()
    except Exception as e:
        print(f"❌ [Cron] Erro na cobrança: {e}")
    finally:
        db.close()