FROM python:3.10-slim

# 1. Instala dependências do sistema e TESSERACT OCR (Essencial para leitura de imagens)
RUN apt-get update && apt-get install -y \
    build-essential \
    libpq-dev \
    tesseract-ocr \
    tesseract-ocr-por \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# 2. CORREÇÃO CRÍTICA: Instala ferramentas de build PRIMEIRO (do repositório padrão PyPI)
# O erro anterior ocorreu porque o repositório da PyTorch não contém 'flit_core' nem 'wheel'
RUN pip install --no-cache-dir --upgrade pip setuptools wheel "flit_core<4"

# 3. AGORA instala o PyTorch versão CPU (Leve)
# Como o flit_core já está instalado, o pip não tentará buscá-lo no lugar errado
RUN pip install --no-cache-dir torch torchvision --index-url https://download.pytorch.org/whl/cpu

# 4. Copia e instala o resto das dependências
# O pip vai perceber que o torch já está instalado e pular, economizando tempo e espaço
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# 5. Copia o código fonte da aplicação
COPY . .

# 6. Cria a pasta de mídia para garantir permissões
RUN mkdir -p /app/media