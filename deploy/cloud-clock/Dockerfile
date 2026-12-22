FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt --no-cache-dir
COPY clock.py .
RUN useradd --system --no-create-home clock
USER clock
CMD ["python", "clock.py"]
