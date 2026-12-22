FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1
RUN apt-get update && apt-get install -y --no-install-recommends brotli && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY look.py .
RUN useradd --system --no-create-home look
USER look
CMD ["python", "look.py"]
