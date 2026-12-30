FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Secrets are not in the image: they come from environment variables at runtime.
COPY *.py config.yaml SYSTEM_PROMPT.md ./

ENV PYTHONUNBUFFERED=1

CMD ["python", "temenceo.py"]
