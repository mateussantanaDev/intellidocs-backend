import fitz  # PyMuPDF
import os
import io
import requests
import pytesseract
import json
from datetime import datetime
from PIL import Image
from pytesseract import Output
from app.celery_app import celery
from app.database import SessionLocal
from app.models import Document, DocumentPage, DocumentStatus, User
from sqlalchemy.orm import Session
from sentence_transformers import SentenceTransformer

# --- SETUP ---
print("--- [Worker] Inicializando modelo de Vetores... ---")
try:
    embedding_model = SentenceTransformer('all-MiniLM-L6-v2')
    print("--- [Worker] Modelo carregado com sucesso! ---")
except Exception as e:
    print(f"--- [Worker] ALERTA: Falha ao carregar modelo de vetores: {e} ---")
    embedding_model = None

def get_db_session():
    return SessionLocal()

def extract_metadata_with_groq(text_snippet):
    """ Extrai Tipo e Data de Vencimento usando IA """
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
            "model": "llama-3.1-8b-instant", "messages": [{"role": "user", "content": prompt}],
            "temperature": 0.1, "response_format": {"type": "json_object"}
        }, timeout=20)
        if response.status_code == 200:
            return json.loads(response.json()['choices'][0]['message']['content'])
    except Exception as e: print(f"Erro IA: {e}")
    return default_response

@celery.task(name="process_document_task")
def process_document_task(doc_id: int, file_path_on_disk: str, tenant_id: int):
    db: Session = get_db_session()
    doc_entry = db.query(Document).filter(Document.id == doc_id).first()
    if not doc_entry: db.close(); return

    try:
        # Aumentamos a escala para 2.0x para melhor qualidade de leitura
        ZOOM_SCALE = 2.0 
        
        pdf_document = fitz.open(file_path_on_disk)
        doc_entry.total_pages = len(pdf_document)
        full_text_first_page = "" 
        output_dir = os.path.dirname(file_path_on_disk)

        for page_num in range(len(pdf_document)):
            page = pdf_document.load_page(page_num)
            
            # --- 1. GERAÇÃO DA IMAGEM ---
            matrix = fitz.Matrix(ZOOM_SCALE, ZOOM_SCALE)
            pix = page.get_pixmap(matrix=matrix)
            img_data = pix.tobytes("png")
            
            # Salva WebP Otimizado
            image_filename = f"page_{page_num + 1}.webp"
            image_full_path = os.path.join(output_dir, image_filename)
            with Image.open(io.BytesIO(img_data)) as im:
                im.save(image_full_path, format="WEBP", quality=80, optimize=True)

            # --- 2. EXTRAÇÃO DE TEXTO E COORDENADAS (HIGHLIGHT) ---
            text_content = ""
            words_metadata = [] # Lista de {t: "abc", b: [x0, y0, x1, y1]}

            # Tenta extrair nativo do PDF (Muito mais rápido e preciso)
            raw_words = page.get_text("words") # Retorna (x0, y0, x1, y1, "word", ...)
            
            if raw_words:
                # Processa texto nativo
                text_content = page.get_text()
                for w in raw_words:
                    # Multiplicamos pelo ZOOM_SCALE para alinhar com a imagem gerada
                    words_metadata.append({
                        "t": w[4], # Texto
                        # Coordenadas ajustadas para a escala da imagem (2x)
                        "b": [int(w[0]*ZOOM_SCALE), int(w[1]*ZOOM_SCALE), int(w[2]*ZOOM_SCALE), int(w[3]*ZOOM_SCALE)]
                    })
            else:
                # Fallback para OCR (Tesseract) se for imagem escaneada
                try:
                    pil_image = Image.open(io.BytesIO(img_data))
                    # image_to_data retorna coordenadas das palavras
                    ocr_data = pytesseract.image_to_data(pil_image, lang='por', output_type=Output.DICT)
                    
                    text_parts = []
                    n_boxes = len(ocr_data['text'])
                    for i in range(n_boxes):
                        word_text = ocr_data['text'][i].strip()
                        if int(ocr_data['conf'][i]) > 30 and word_text: # Filtra ruído
                            (x, y, w, h) = (ocr_data['left'][i], ocr_data['top'][i], ocr_data['width'][i], ocr_data['height'][i])
                            text_parts.append(word_text)
                            words_metadata.append({
                                "t": word_text,
                                "b": [x, y, x + w, y + h] # x0, y0, x1, y1
                            })
                    text_content = " ".join(text_parts)
                except Exception as e:
                    print(f"Erro OCR Pag {page_num}: {e}")

            if page_num == 0: full_text_first_page = text_content

            # --- 3. VETORIZAÇÃO ---
            vector = None
            if embedding_model and text_content.strip():
                try: vector = embedding_model.encode(text_content).tolist()
                except: pass
            
            # --- 4. SALVA NO BANCO ---
            db_page = DocumentPage(
                document_id=doc_id,
                page_number=page_num + 1,
                text_content=text_content,
                image_path=f"{tenant_id}/{doc_id}/{image_filename}",
                embedding=vector,
                ocr_metadata=words_metadata # <--- SALVA AS COORDENADAS AQUI
            )
            db.add(db_page)

        # --- 5. CLASSIFICAÇÃO IA E FINALIZAÇÃO ---
        if full_text_first_page.strip():
            metadata = extract_metadata_with_groq(full_text_first_page)
            doc_entry.doc_type = metadata.get("type", "Geral")
            if metadata.get("date"):
                try: doc_entry.expiration_date = datetime.strptime(metadata.get("date"), "%Y-%m-%d")
                except: pass
        else:
            doc_entry.doc_type = "Imagem sem Texto"
        
        doc_entry.status = DocumentStatus.COMPLETED
        
        # Atualiza contagem do usuário
        if doc_entry.uploaded_by_id:
            u = db.query(User).filter(User.id == doc_entry.uploaded_by_id).first()
            if u: 
                u.pages_scanned_count += len(pdf_document)
                db.add(u)
        
        db.commit()

        # Compressão
        optimized_path = f"{file_path_on_disk}.opt.pdf"
        pdf_document.save(optimized_path, garbage=4, deflate=True, clean=True)
        pdf_document.close()
        os.replace(optimized_path, file_path_on_disk)

        return f"Sucesso! Páginas: {doc_entry.total_pages}"

    except Exception as e:
        db.rollback()
        print(f"ERRO WORKER: {e}")
        doc_entry.status = DocumentStatus.ERROR
        db.commit()
    finally:
        db.close()