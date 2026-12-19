"""Por dónde se habla con la persona: Chasqui (servicio) o, de forma provisional, Home Assistant."""
from __future__ import annotations

import json
import logging
import re
import urllib.error
import urllib.request
from dataclasses import dataclass

log = logging.getLogger("vuelos.avisos")


@dataclass
class Mensaje:
    n: int
    de: str  # serie de Chasqui sin guiones, o el nombre si vino por otra vía
    nombre: str
    tipo: str  # text, respuesta, alta, ...
    texto: str


def _http(metodo: str, url: str, cabeceras: dict[str, str], cuerpo: dict | None = None, espera: float = 20) -> dict:
    datos = json.dumps(cuerpo).encode() if cuerpo is not None else None
    req = urllib.request.Request(url, data=datos, method=metodo)
    for k, v in cabeceras.items():
        req.add_header(k, v)
    if datos is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=espera) as r:
            texto = r.read().decode("utf-8") or "{}"
            return json.loads(texto) if texto.strip().startswith(("{", "[")) else {}
    except urllib.error.HTTPError as e:
        detalle = e.read().decode("utf-8", "replace")[:300]
        raise RuntimeError(f"{metodo} {url.split('?')[0]} contestó {e.code}: {detalle}") from e


class Canal:
    nombre = "canal"
    recibe = False

    def enviar(self, para: str, texto: str, botones: list[str] | None = None) -> None:
        raise NotImplementedError

    def recibir(self, desde: int, espera: int = 25) -> tuple[list[Mensaje], int]:
        return [], desde


class ChasquiServicio(Canal):
    """Usuario de servicio de Chasqui Casa: la persona lo agrega desde «Servicios de tu casa».

    API documentada en docs/NODO-CASA.md de Chasqui («Usuarios de servicio → La API»).
    """

    nombre = "Chasqui"
    recibe = True

    def __init__(self, api: str, clave: str):
        self.api = api.rstrip("/")
        self.cab = {"Authorization": f"Bearer {clave}"}

    def yo(self) -> dict:
        return _http("GET", f"{self.api}/yo", self.cab)

    def enviar(self, para: str, texto: str, botones: list[str] | None = None) -> None:
        cuerpo: dict = {"para": para, "texto": texto[:4000]}
        if botones:
            cuerpo["botones"] = [b[:40] for b in botones[:6]]
        _http("POST", f"{self.api}/enviar", self.cab, cuerpo)

    def recibir(self, desde: int, espera: int = 25) -> tuple[list[Mensaje], int]:
        r = _http("GET", f"{self.api}/recibir?desde={desde}&espera={espera}", self.cab, espera=espera + 10)
        mensajes = [
            Mensaje(int(m.get("n", 0)), str(m.get("de", "")), str(m.get("nombre", "")), str(m.get("tipo", "")), str(m.get("texto", "")))
            for m in r.get("mensajes", [])
        ]
        return mensajes, int(r.get("ultimo", desde))


SERIE_SUELTA = re.compile(r"^[0-9A-Fa-f]{12}$")


def serie_con_guiones(para: str) -> str:
    """chasqui_mandar reconoce la serie solo como la enseña Chasqui («80E4-34A9-873D»); si se
    escribió de corrido («80E434A9873D») la casa la busca como nombre y no encuentra a nadie
    (pasó el 2026-12-19: el primer aviso no salió). Se le ponen los guiones."""
    limpio = para.strip().replace(" ", "")
    if SERIE_SUELTA.match(limpio):
        return "-".join(limpio[i:i + 4] for i in range(0, 12, 4)).upper()
    return para


class HomeAssistant(Canal):
    """Aviso provisional: lanza el evento `chasqui_mandar`, que Chasqui Casa (0.19+) manda como
    mensaje de la casa a esa persona. Solo envía; las órdenes llegan por la API local."""

    nombre = "Home Assistant"

    def __init__(self, url: str, token: str, avisar_a: str):
        self.url = url.rstrip("/")
        self.cab = {"Authorization": f"Bearer {token}"}
        self.avisar_a = avisar_a

    def enviar(self, para: str, texto: str, botones: list[str] | None = None) -> None:
        # Por esta vía no hay quien lea la respuesta a un botón (las órdenes llegan por el
        # servicio de Chasqui o la API local), así que el aviso va sin botones.
        # `para` puede ser la serie o el nombre: chasqui_mandar acepta los dos.
        destino = serie_con_guiones(para or self.avisar_a)
        _http("POST", f"{self.url}/api/events/chasqui_mandar", self.cab, {"para": destino, "mensaje": texto})


class Varios(Canal):
    """Manda por el primero que funcione; recibe por el que sepa recibir."""

    def __init__(self, canales: list[Canal]):
        self.canales = canales
        self.recibe = any(c.recibe for c in canales)
        self.nombre = " + ".join(c.nombre for c in canales)

    def enviar(self, para: str, texto: str, botones: list[str] | None = None) -> None:
        ultimo: Exception | None = None
        for c in self.canales:
            try:
                c.enviar(para, texto, botones)
                return
            except Exception as e:  # noqa: BLE001 — se prueba el siguiente camino
                log.warning("No salió por %s: %s", c.nombre, e)
                ultimo = e
        raise RuntimeError(f"El aviso no salió por ningún camino: {ultimo}")

    def recibir(self, desde: int, espera: int = 25) -> tuple[list[Mensaje], int]:
        for c in self.canales:
            if c.recibe:
                return c.recibir(desde, espera)
        return [], desde
