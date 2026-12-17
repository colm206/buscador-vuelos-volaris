# Igual que el Dockerfile de la raíz, pero dentro de la carpeta del complemento: Home Assistant
# solo ve esta carpeta al construir. `scripts/preparar-complemento.sh` copia aquí el código.
FROM mcr.microsoft.com/playwright/python:v1.66.0-noble
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY vuelos ./vuelos
ENV DATOS=/data PYTHONUNBUFFERED=1
ENTRYPOINT ["python", "-m", "vuelos"]
