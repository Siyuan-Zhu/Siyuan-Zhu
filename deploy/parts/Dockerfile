# The machine of the night's music, director, page and link: what GitHub's machine brings for these jobs, and the packages of both lists. The code itself is
# fetched when a job starts. A test compares this file with the jobs in site_publish.yml.
FROM node:22-bookworm-slim AS node

FROM python:3.11-slim-bookworm

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl gnupg \
 && curl -fsSL https://dl.google.com/linux/linux_signing_key.pub | gpg --dearmor -o /usr/share/keyrings/chrome.gpg \
 && curl -fsSL https://packages.cloud.google.com/apt/doc/apt-key.gpg | gpg --dearmor -o /usr/share/keyrings/cloud.gpg \
 && echo "deb [arch=amd64 signed-by=/usr/share/keyrings/chrome.gpg] https://dl.google.com/linux/chrome/deb/ stable main" > /etc/apt/sources.list.d/chrome.list \
 && echo "deb [signed-by=/usr/share/keyrings/cloud.gpg] https://packages.cloud.google.com/apt cloud-sdk main" > /etc/apt/sources.list.d/cloud.list \
 && apt-get update && apt-get install -y --no-install-recommends git apache2 brotli libraqm0 libfribidi0 libharfbuzz0b google-chrome-stable google-cloud-cli \
 && rm -rf /var/lib/apt/lists/*

# A container can have little shared memory, which Chrome needs for large pictures. With this word it uses files. The link goes first, or the line below
# would be written into Chrome's own starter.
RUN rm -f /usr/bin/google-chrome \
 && printf '#!/bin/sh\nexec /usr/bin/google-chrome-stable --disable-dev-shm-usage "$@"\n' > /usr/bin/google-chrome \
 && chmod 0755 /usr/bin/google-chrome
COPY --from=node /usr/local/bin/node /usr/local/bin/node

# The host's tool, in the version and with the checksum of site_publish.yml.
RUN cd /tmp \
 && curl -fsSLO https://github.com/hostinger/api-cli/releases/download/v10.0.0/hostinger-10.0.0-linux-amd64.tar.gz \
 && echo "c6579b51cffc63f7b80e7b49390e912f518416f72e20cb1fd44ae76ebacd7abc  hostinger-10.0.0-linux-amd64.tar.gz" | sha256sum -c - \
 && mkdir host && tar -xzf hostinger-10.0.0-linux-amd64.tar.gz -C host \
 && find host -type f -name hostinger -exec install -m 0755 {} /usr/local/bin/hostinger ';' \
 && rm -rf host hostinger-10.0.0-linux-amd64.tar.gz && hostinger version

RUN useradd --create-home parts && mkdir /work && chown parts /work
WORKDIR /app
COPY requirements.txt requirements-ci.lock requirements-music.txt ./
RUN pip install --no-cache-dir -r requirements.txt && pip install --no-cache-dir --require-hashes --only-binary=:all: --no-deps -r requirements-music.txt
COPY start.py .
USER parts
# -I: the program that starts here reads none of Python's own settings, which the part before could have set.
ENTRYPOINT ["/usr/local/bin/python", "-I", "/app/start.py"]
