"""Configuración por variables de entorno (en Docker, el archivo .env)."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _secreto(nombre: str) -> str:
    """Lee NOMBRE o, si existe, el archivo de NOMBRE_ARCHIVO (secretos de Docker)."""
    archivo = os.environ.get(f"{nombre}_ARCHIVO")
    if archivo and Path(archivo).exists():
        return Path(archivo).read_text(encoding="utf-8").strip()
    return os.environ.get(nombre, "").strip()


def _num(nombre: str, defecto: float) -> float:
    v = os.environ.get(nombre, "").strip()
    return float(v) if v else defecto


def cargar_opciones_ha(archivo: str = "/data/options.json") -> None:
    """Dentro de Home Assistant (complemento), la configuración llega en options.json.

    Se pasa a variables de entorno para que todo lo demás funcione igual que en Docker. Además,
    con `homeassistant_api` el supervisor da un token para lanzar el evento chasqui_mandar.
    """
    if not os.environ.get("SUPERVISOR_TOKEN") or not Path(archivo).exists():
        return
    import json

    opciones = json.loads(Path(archivo).read_text(encoding="utf-8"))
    for clave, valor in opciones.items():
        if valor not in (None, ""):
            os.environ.setdefault(clave.upper(), str(valor))
    if not opciones.get("chasqui_clave"):
        # Sin la clave del servicio no hay Chasqui todavía: se avisa solo por Home Assistant.
        os.environ.pop("CHASQUI_API", None)
    os.environ.setdefault("HA_URL", "http://supervisor/core")
    os.environ.setdefault("HA_TOKEN", os.environ["SUPERVISOR_TOKEN"])


def limpiar_clave(texto: str) -> str:
    """La clave tal como se copia del panel de Chasqui puede traer de más («Clave de la API: …»,
    comillas, punto final). Se queda la palabra más larga que parezca clave."""
    import re

    piezas = re.findall(r"[A-Za-z0-9_\-]{16,}", texto)
    return max(piezas, key=len) if piezas else texto.strip()


def _sin_guiones(x: str) -> str:
    return x.replace("-", "").replace(" ", "").upper()


def leer_contactos(texto: str, avisar_a: str = "") -> dict[str, str]:
    """«César=80E4-34A9-873D, Dany» → {"César": "80E4-34A9-873D", "Dany": "Dany"}. Quien está en
    AVISAR_A siempre queda, el primero; si no está en la lista, con su propio texto como nombre."""
    contactos: dict[str, str] = {}
    for pieza in filter(None, (p.strip() for p in texto.replace(";", ",").split(","))):
        nombre, _, destino = pieza.partition("=")
        nombre, destino = nombre.strip(), (destino.strip() or nombre.strip())
        if nombre:
            contactos[nombre] = destino
    if avisar_a and not any(_sin_guiones(d) == _sin_guiones(avisar_a) or _sin_guiones(n) == _sin_guiones(avisar_a)
                            for n, d in contactos.items()):
        contactos = {avisar_a: avisar_a, **contactos}
    return contactos


@dataclass
class Config:
    volaris_url: str
    volaris_usuario: str
    volaris_contrasena: str
    intervalo_min: float
    variacion: float
    datos: Path
    zona: str
    navegador_visible: bool
    chrome_ruta: str  # opcional: usar un Chrome instalado en vez del Chromium de Playwright
    # Chasqui: la API de usuarios de servicio de Chasqui Casa (puerto 47802).
    chasqui_api: str
    chasqui_clave: str
    # Aviso provisional por Home Assistant: evento chasqui_mandar, que Chasqui Casa reparte.
    ha_url: str
    ha_token: str
    avisar_a: str
    # Quiénes pueden recibir avisos: nombre → serie o nombre en Chasqui («César=80E4-34A9-873D, Dany»).
    contactos: dict[str, str]
    # API local para pedir búsquedas sin Chasqui (curl, rest_command de Home Assistant).
    api_puerto: int
    api_clave: str
    vigilar_al_iniciar: str

    @classmethod
    def desde_entorno(cls) -> "Config":
        return cls(
            volaris_url=os.environ.get("VOLARIS_URL", "https://paseanual.volaris.com/").strip(),
            volaris_usuario=_secreto("VOLARIS_USUARIO"),
            volaris_contrasena=_secreto("VOLARIS_CONTRASENA"),
            intervalo_min=_num("INTERVALO_MIN", 30),
            variacion=_num("VARIACION", 0.15),
            datos=Path(os.environ.get("DATOS", "/data")),
            zona=os.environ.get("TZ", "America/Mazatlan"),
            navegador_visible=os.environ.get("NAVEGADOR_VISIBLE", "0") == "1",
            chrome_ruta=os.environ.get("CHROME_RUTA", "").strip(),
            chasqui_api=os.environ.get("CHASQUI_API", "").rstrip("/"),
            chasqui_clave=limpiar_clave(_secreto("CHASQUI_CLAVE")),
            ha_url=os.environ.get("HA_URL", "").rstrip("/"),
            ha_token=_secreto("HA_TOKEN"),
            avisar_a=os.environ.get("AVISAR_A", "").strip(),
            contactos=leer_contactos(os.environ.get("CONTACTOS", ""), os.environ.get("AVISAR_A", "").strip()),
            api_puerto=int(_num("API_PUERTO", 8088)),
            api_clave=_secreto("API_CLAVE"),
            vigilar_al_iniciar=os.environ.get("VIGILAR", "").strip(),
        )

    def problemas(self) -> list[str]:
        p = []
        if not self.volaris_usuario or not self.volaris_contrasena:
            p.append("Faltan VOLARIS_USUARIO y VOLARIS_CONTRASENA.")
        if not self.chasqui_api and not self.ha_url:
            p.append("No hay por dónde avisar: pon CHASQUI_API y CHASQUI_CLAVE, o HA_URL, HA_TOKEN y AVISAR_A.")
        if self.chasqui_api and not self.chasqui_clave:
            p.append("Falta CHASQUI_CLAVE (la clave del servicio que enseña el panel de Chasqui).")
        if self.ha_url and (not self.ha_token or not self.avisar_a):
            p.append("Para avisar por Home Assistant faltan HA_TOKEN y AVISAR_A.")
        if self.intervalo_min < 10:
            p.append("INTERVALO_MIN menor a 10 minutos: Volaris podría bloquear la cuenta.")
        return p
