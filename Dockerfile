FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd --create-home --uid 10001 nexus
COPY nexus ./nexus
USER 10001
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "nexus.app:app", "--host", "0.0.0.0", "--port", "8000"]
