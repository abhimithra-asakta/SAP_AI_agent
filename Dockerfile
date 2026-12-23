FROM python:3.13-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
RUN pip install --no-cache-dir torch --index-url https://download.pytorch.org/whl/cpu
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt gunicorn uvicorn-worker
COPY gunicorn.conf.py .
COPY agent ./agent
CMD ["gunicorn", "agent.api:app", "-c", "gunicorn.conf.py"]
