import os
import shutil
from pathlib import Path
from fastapi import UploadFile

MEDIA_ROOT = "/app/media"

def save_upload_file(upload_file: UploadFile, tenant_id: int, doc_id: int) -> str:
    """
    Salva o arquivo recebido na estrutura: /media/{tenant_id}/{doc_id}/original.pdf
    """
    directory = Path(MEDIA_ROOT) / str(tenant_id) / str(doc_id)
    directory.mkdir(parents=True, exist_ok=True)
    
    file_path = directory / "original.pdf"
    
    with file_path.open("wb") as buffer:
        shutil.copyfileobj(upload_file.file, buffer)
        
    return str(file_path)

def delete_document_files(tenant_id: int, doc_id: int):
    """
    Remove recursivamente a pasta do documento e todas as imagens geradas.
    """
    directory = Path(MEDIA_ROOT) / str(tenant_id) / str(doc_id)
    if directory.exists() and directory.is_dir():
        shutil.rmtree(directory)
        return True
    return False