FROM python:3.12-slim
WORKDIR /eval
RUN pip install --no-cache-dir httpx==0.28.1 mutagen==1.47.0 pytest==8.3.4
ENTRYPOINT ["python", "run_eval.py"]
