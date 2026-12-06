FROM python:3.12-slim-bookworm
# Tesseract with English, Hindi and Marathi, for the scanned and broken PDFs
RUN apt-get update && apt-get install -y --no-install-recommends \
        tesseract-ocr tesseract-ocr-eng tesseract-ocr-hin tesseract-ocr-mar \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
# CPU-only torch first: the default wheel on x86 pulls in gigabytes of CUDA libraries.
# 2.6 or newer, or transformers refuses to load bge-m3's weights (CVE-2025-32434)
RUN pip install --no-cache-dir torch==2.6.0 --index-url https://download.pytorch.org/whl/cpu
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY tests ./tests
COPY pytest.ini .
# the embedding model is downloaded here on first start (a volume in compose)
ENV HF_HOME=/models
# transformers otherwise fetches a second copy of the weights (1.7 GB, safetensors) in a
# background thread, which kept the ingest from exiting for minutes
ENV DISABLE_SAFETENSORS_CONVERSION=true
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
