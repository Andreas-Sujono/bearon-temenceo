FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# config.yaml is mounted and .env is passed at runtime (docker-compose.yml), so neither is in the image.
COPY *.py SYSTEM_PROMPT.md ./

ENV PYTHONUNBUFFERED=1

CMD ["python", "temenceo.py"]
