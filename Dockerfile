# Imagen oficial de Playwright: trae Chromium y sus bibliotecas, igual en amd64 y arm64.
# La versión tiene que coincidir con la de requirements.txt.
FROM mcr.microsoft.com/playwright/python:v1.66.0-noble

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY vuelos ./vuelos

# /data guarda las rutas vigiladas, el perfil del navegador (cookies) y las capturas de diagnóstico.
ENV DATOS=/data \
    PYTHONUNBUFFERED=1 \
    TZ=America/Mazatlan
VOLUME /data

# Sin root: el navegador no necesita privilegios.
RUN useradd -m -u 1001 vuelos && mkdir -p /data && chown vuelos /data
USER vuelos

ENTRYPOINT ["python", "-m", "vuelos"]
