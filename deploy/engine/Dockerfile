# The engine's machine: Python as in GitHub's run, git, the library that Pillow needs to shape letters, and the packages of requirements.txt. The engine itself is fetched when the job starts.
FROM python:3.11-slim-bookworm

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
RUN apt-get update && apt-get install -y --no-install-recommends git libfribidi0 && rm -rf /var/lib/apt/lists/*
RUN useradd --create-home engine && mkdir /work && chown engine /work
WORKDIR /app
COPY requirements.txt requirements-ci.lock ./
RUN pip install -r requirements.txt --no-cache-dir
COPY start.py .
USER engine
ENV HOME=/home/engine PATH=/home/engine/.local/bin:/usr/local/bin:/usr/bin:/bin
ENTRYPOINT ["python", "/app/start.py"]
CMD ["check"]
