# Jaarboek in Docker, voor Render (render.yaml) of een andere host met een Postgres-database (DATABASE_URL).
# Zelfde basis als Streamlit Community Cloud en de CI: Debian 13 (trixie) + Python 3.14.
FROM python:3.14-slim-trixie

# Chromium maakt de PDF's; Liberation Sans heeft dezelfde letterbreedtes als Helvetica/Arial,
# zodat de opmaak gelijk blijft aan het origineel.
COPY packages.txt /tmp/packages.txt
RUN apt-get update \
 && xargs -a /tmp/packages.txt apt-get install -y --no-install-recommends \
 && rm -rf /var/lib/apt/lists/* /tmp/packages.txt

RUN useradd -m -u 1000 user
USER user
ENV HOME=/home/user \
    PATH=/home/user/.local/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    JAARBOEK_CONTAINER=1 \
    JAARBOEK_CHROME=/usr/bin/chromium \
    PORT=10000
WORKDIR /home/user/app

COPY --chown=user requirements.txt .
RUN pip install --no-cache-dir --user --only-binary=:all: -r requirements.txt

COPY --chown=user . .

# Render geeft de poort door in $PORT (standaard 10000).
EXPOSE 10000
CMD ["sh", "-c", "exec streamlit run app.py --server.port=${PORT} --server.address=0.0.0.0 --server.headless=true --server.maxUploadSize=50"]
