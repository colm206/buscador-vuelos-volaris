#!/bin/sh
# Copia el código a la carpeta del complemento de Home Assistant, lista para llevarla a /addons.
set -e
cd "$(dirname "$0")/.."
destino=complemento-ha/buscador_vuelos
rm -rf "$destino/vuelos"
cp -r vuelos requirements.txt "$destino/"
find "$destino/vuelos" -name __pycache__ -prune -exec rm -rf {} +
echo "Listo: copia la carpeta $destino a /addons/buscador_vuelos en Home Assistant."
