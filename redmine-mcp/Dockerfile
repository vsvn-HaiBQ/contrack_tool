FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY service ./service
USER 65534:65534
CMD ["uvicorn", "service.server:app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
