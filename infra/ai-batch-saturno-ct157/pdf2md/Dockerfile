FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends curl && \
    pip install --no-cache-dir fastapi uvicorn[standard] python-multipart "markitdown[pdf,docx,xlsx,pptx]" && \
    rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY app.py /app/app.py
EXPOSE 8085
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8085"]
