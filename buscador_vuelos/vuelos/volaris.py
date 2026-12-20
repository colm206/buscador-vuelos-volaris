"""Entrar al Pase Anual de Volaris y buscar una ruta, con un navegador real (Playwright).

Cómo es la página (plataforma Caravelo, vista con sesión el 2026-12-17):

- Sin sesión, `/y4/subscriptions/vplus` enseña el formulario de inicio de sesión (correo y
  contraseña, botón «Busca tu vuelo aquí») que envía a `/y4/subscriptions/vplus/login`.
- Con sesión, `/y4/subscriptions/vplus/availability` tiene un selector Nacional/Internacional,
  dos campos de autocompletar (origen y destino, opciones `li[role=option]` con «Ciudad (IATA)»)
  y «Buscar vuelos».
- Los resultados traen un carrusel de fechas: solo las que se pueden reservar están activas (hoy y
  mañana en nacionales). Cada fecha pide los vuelos a `/json/availability/<id>`: 200 con
  `flightsOutbound` si hay, o 400 `error.availability` si no hay ninguno.

Se maneja como lo haría una persona (clics en la página) y se leen esas respuestas JSON, que son
más fiables que el texto. Los selectores viven en SELECTORES y se pueden sobreescribir con
`selectores.json` en la carpeta de datos. Cuando algo falla se guardan captura y HTML en
`datos/diagnostico/`.
"""
from __future__ import annotations

import json
import logging
import random
import re
import time
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urljoin

from . import aeropuertos
from .config import Config
from .modelos import RutaInexistente, SesionCaida, Vuelo

log = logging.getLogger("vuelos.volaris")

RUTA_BUSQUEDA = "y4/subscriptions/vplus/availability"
JSON_DISPONIBILIDAD = "/json/availability/"

SELECTORES: dict[str, str] = {
    "abrir_login": "button:has-text('Busca tu vuelo aquí')",
    "correo": "input[type=email]",
    "contrasena": "input[type=password]",
    "entrar": "form:has(input[type=password]) button[type=submit]",
    "idioma_confirmar": "button:has-text('Confirmar')",
    "origen": "input[name='CvoSearchLastMinute-origin']",
    "destino": "input[name='CvoSearchLastMinute-destination']",
    "opcion": "li[role=option]",
    "nacional": "label.CvoToggleButton-label:has(input[value=DOM])",
    "internacional": "label.CvoToggleButton-label:has(input[value=INT])",
    "buscar": "button.CvoSearchLastMinute-submit",
    "fecha": ".CvoCarouselSlider-slide",
    "fecha_inactiva": "CvoFlightDateSelector-disabled",
    "fecha_elegida": "CvoFlightDateSelector-selectedDate",
    # Cada vuelo de la fecha elegida, tal como lo pinta la página (visto el 2026-12-20).
    "tarjeta": "article.CvoCollapsibleDirectFlightRow",
}

# Lee de cada tarjeta lo necesario; los nombres de clase son los de Caravelo.
_JS_TARJETAS = """els => els.map(a => {
  const t = c => [...a.querySelectorAll('.CvoCollapsibleDirectFlightRow-' + c)].map(e => e.textContent.trim());
  return {horas: t('hour'), codigo: (t('flightCode')[0] || ''), precio: (t('totalPrice')[0] || ''),
          moneda: (t('currency')[0] || 'MXN')};
})"""

MESES = {"ene": 1, "feb": 2, "mar": 3, "abr": 4, "may": 5, "jun": 6, "jul": 7, "ago": 8, "sep": 9, "set": 9, "oct": 10, "nov": 11, "dic": 12}
FECHA_CARRUSEL = re.compile(r"([a-záéíóú]{3})[a-z.]*\s+(\d{1,2}),?\s+(\d{4})", re.I)
SIN_VUELOS = re.compile(r"no se han encontrado vuelos|no hay vuelos disponibles", re.I)


def fecha_de_carrusel(texto: str) -> str | None:
    """«viernes dic 18, 2026» → «2026-12-18»."""
    for m in FECHA_CARRUSEL.finditer(texto):
        mes = m.group(1).lower()[:3]
        if mes in MESES:
            return date(int(m.group(3)), MESES[mes], int(m.group(2))).isoformat()
    return None


def _hhmm(fecha_hora: str | None, texto_12h: str | None) -> str:
    """De «2026-12-18 13:47:00» deja «13:47»; si no viene, convierte «1:47 pm»."""
    if fecha_hora:
        m = re.search(r"(\d{2}):(\d{2})", fecha_hora.split(" ", 1)[-1])
        if m:
            return f"{m.group(1)}:{m.group(2)}"
    m = re.match(r"\s*(\d{1,2}):(\d{2})\s*([ap])\.?\s*m", texto_12h or "", re.I)
    if m:
        h = int(m.group(1)) % 12 + (12 if m.group(3).lower() == "p" else 0)
        return f"{h:02d}:{m.group(2)}"
    return texto_12h or "?"


def leer_disponibilidad(estado_http: int, cuerpo: str, fecha: str) -> list[Vuelo]:
    """Los vuelos de la respuesta de `/json/availability/`. Lanza si no se entiende."""
    try:
        datos = json.loads(cuerpo)
    except ValueError as e:
        raise RuntimeError(f"respuesta de disponibilidad no es JSON ({estado_http})") from e
    if estado_http == 400 and datos.get("code") == "error.availability":
        return []  # así contesta Volaris cuando no hay ningún vuelo ese día
    if estado_http != 200 or "flightsOutbound" not in datos:
        raise RuntimeError(f"disponibilidad contestó {estado_http}: {cuerpo[:200]}")
    vuelos = []
    for f in datos["flightsOutbound"] or []:
        codigo = str(f.get("flightCode") or "")
        numero = re.sub(r"^(Y4)(\d+)$", r"\1 \2", codigo)
        precio = f.get("totalPrice")
        vuelos.append(Vuelo(
            fecha=f.get("departureDateIso") or fecha,
            sale=_hhmm(f.get("departureDateTimeIso"), f.get("departure")),
            llega=_hhmm(f.get("arrivalDateTimeIso"), f.get("arrival")),
            numero=numero,
            detalle=f"pagas ${precio} {f.get('currency', 'MXN')}" if precio else "",
        ))
    return vuelos


def vuelos_de_tarjetas(tarjetas: list[dict], fecha: str) -> list[Vuelo]:
    """Los vuelos leídos de las tarjetas de la página, cuando no llegó la respuesta JSON
    (pasó el 2026-12-20: la página enseñaba el vuelo de hoy sin pedirlo a /json/availability/)."""
    vuelos = []
    for t in tarjetas:
        horas = t.get("horas") or []
        if not horas:
            continue
        codigo = re.sub(r"\s+", "", str(t.get("codigo") or ""))
        precio = t.get("precio")
        vuelos.append(Vuelo(
            fecha=fecha,
            sale=_hhmm(None, horas[0]),
            llega=_hhmm(None, horas[1]) if len(horas) > 1 else "",
            numero=re.sub(r"^(Y4)(\d+)$", r"\1 \2", codigo),
            detalle=f"pagas ${precio} {t.get('moneda') or 'MXN'}" if precio else "",
        ))
    return vuelos


def es_nacional(origen: str, destino: str) -> bool | None:
    a, b = aeropuertos.AEROPUERTOS.get(origen), aeropuertos.AEROPUERTOS.get(destino)
    if not a or not b:
        return None
    return a.pais == "MX" and b.pais == "MX"


class Volaris:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.sel = dict(SELECTORES)
        extra = cfg.datos / "selectores.json"
        if extra.exists():
            self.sel.update(json.loads(extra.read_text(encoding="utf-8")))
            log.info("Selectores ajustados desde %s", extra)
        self.diag = cfg.datos / "diagnostico"
        base = cfg.volaris_url if cfg.volaris_url.endswith("/") else cfg.volaris_url + "/"
        self.url_busqueda = urljoin(base, "/" + RUTA_BUSQUEDA)
        self._pw = None
        self._ctx = None
        self.page = None

    # --- Navegador -------------------------------------------------------------------------------

    def _abrir(self) -> None:
        if self.page is not None and not self.page.is_closed():
            return
        from playwright.sync_api import sync_playwright

        self._pw = self._pw or sync_playwright().start()
        # Perfil persistente: las cookies sobreviven entre vueltas y reinicios, así no se inicia
        # sesión en cada búsqueda (menos ruido para Volaris).
        self._ctx = self._pw.chromium.launch_persistent_context(
            str(self.cfg.datos / "navegador"),
            headless=not self.cfg.navegador_visible,
            locale="es-MX",
            timezone_id=self.cfg.zona,
            viewport={"width": 1280, "height": 900},
            executable_path=self.cfg.chrome_ruta or None,
            # En contenedores la memoria compartida es poca (64 MB en Home Assistant) y Chromium
            # se cae sin avisar; así usa /tmp.
            args=["--disable-dev-shm-usage"],
        )
        self._ctx.set_default_timeout(30_000)
        self.page = self._ctx.pages[0] if self._ctx.pages else self._ctx.new_page()
        # Se anotan todas las respuestas de vuelos, lleguen cuando lleguen (también tras una
        # navegación completa), en vez de esperar una en concreto: la página real no siempre las
        # pide en el mismo momento.
        self._respuestas: list = []
        self.page.on("response", lambda r: self._respuestas.append(r) if JSON_DISPONIBILIDAD in r.url else None)

    def cerrar(self) -> None:
        try:
            if self._ctx:
                self._ctx.close()
        except Exception:  # noqa: BLE001
            pass
        finally:
            if self._pw:
                self._pw.stop()
            self._ctx = self._pw = self.page = None

    def _pausa(self, a: float = 0.6, b: float = 1.8) -> None:
        # Ritmo de persona: sin esto, los clics van tan rápido que la página no alcanza a reaccionar.
        time.sleep(random.uniform(a, b))

    def _quieto(self, ms: int = 30_000) -> None:
        try:
            self.page.wait_for_load_state("networkidle", timeout=ms)
        except Exception:  # noqa: BLE001 — algunas páginas nunca quedan quietas
            pass

    def guardar_diagnostico(self, motivo: str) -> Path | None:
        if self.page is None or self.page.is_closed():
            return None
        try:
            self.diag.mkdir(parents=True, exist_ok=True)
            base = self.diag / f"{datetime.now():%Y%m%d-%H%M%S}-{re.sub(r'[^a-z0-9]+', '-', motivo.lower())[:40]}"
            self.page.screenshot(path=f"{base}.png", full_page=True)
            Path(f"{base}.html").write_text(self.page.content(), encoding="utf-8")
            # Solo se guardan los últimos 30 (captura y HTML), para no llenar el NAS.
            for viejo in sorted(self.diag.glob("*"))[:-60]:
                viejo.unlink(missing_ok=True)
            log.info("Diagnóstico guardado en %s.png", base)
            return Path(f"{base}.png")
        except Exception:  # noqa: BLE001
            log.exception("No pude guardar el diagnóstico")
            return None

    # --- Sesión ----------------------------------------------------------------------------------

    def _visible(self, clave: str) -> bool:
        try:
            return self.page.locator(self.sel[clave]).first.is_visible()
        except Exception:  # noqa: BLE001
            return False

    def entrar(self) -> None:
        """Deja la página de búsqueda abierta con sesión; SesionCaida si Volaris no deja entrar."""
        self._abrir()
        p = self.page
        p.goto(self.url_busqueda, wait_until="domcontentloaded")
        self._quieto()
        if self._visible("origen"):
            return

        # Sin sesión. El formulario está en la portada, dentro de «Busca tu vuelo aquí».
        if not self._visible("contrasena"):
            p.goto(self.cfg.volaris_url, wait_until="domcontentloaded")
            self._quieto()
        if self._visible("idioma_confirmar") and not self._visible("contrasena"):
            p.locator(self.sel["idioma_confirmar"]).first.click()
            self._pausa(0.3, 0.8)
        if not self._visible("contrasena") and self._visible("abrir_login"):
            p.locator(self.sel["abrir_login"]).first.click()
            self._pausa()
        if not self._visible("contrasena"):
            self.guardar_diagnostico("sin formulario de login")
            raise SesionCaida("no encontré el formulario de inicio de sesión")

        log.info("Iniciando sesión en Volaris")
        p.locator(self.sel["correo"]).first.fill(self.cfg.volaris_usuario)
        self._pausa(0.3, 0.8)
        p.locator(self.sel["contrasena"]).first.fill(self.cfg.volaris_contrasena)
        self._pausa(0.3, 0.8)
        p.locator(self.sel["entrar"]).first.click()
        self._quieto(45_000)
        self._pausa(1, 2)
        if not self._visible("origen"):
            if self._visible("contrasena"):
                self._rechazado()
            p.goto(self.url_busqueda, wait_until="domcontentloaded")
            self._quieto()
        if not self._visible("origen"):
            self._rechazado()

    def _rechazado(self) -> None:
        self.guardar_diagnostico("login rechazado")
        aviso = self.page.locator("[role=alert], .error, [class*='error' i]")
        detalle = "revisa usuario y contraseña"
        for i in range(min(aviso.count(), 5)):
            t = aviso.nth(i).inner_text().strip() if aviso.nth(i).is_visible() else ""
            if t:
                detalle = t
                break
        raise SesionCaida(f"Volaris no aceptó el inicio de sesión ({detalle[:120]})")

    # --- Búsqueda --------------------------------------------------------------------------------

    def _modo(self, nacional: bool) -> None:
        etiqueta = self.page.locator(self.sel["nacional" if nacional else "internacional"]).first
        if etiqueta.count() and "is-selected" not in (etiqueta.get_attribute("class") or ""):
            etiqueta.click()
            self._pausa(0.5, 1.2)

    def _elegir(self, campo: str, iata: str) -> bool:
        """Escribe el código y toca la opción «(IATA)». False si la página no la ofrece."""
        p = self.page
        caja = p.locator(self.sel[campo]).first
        caja.click()
        caja.fill("")
        caja.press_sequentially(iata, delay=random.randint(80, 160))
        self._pausa()
        opcion = p.locator(self.sel["opcion"]).filter(has_text=re.compile(rf"\({iata}\)", re.I))
        try:
            opcion.first.wait_for(state="visible", timeout=8_000)
        except Exception:  # noqa: BLE001
            caja.press("Escape")
            return False
        opcion.first.click()
        self._pausa()
        return True

    def _llenar(self, origen: str, destino: str) -> None:
        # Nacional o internacional según los aeropuertos; si no se sabe, se prueban los dos.
        nac = es_nacional(origen, destino)
        modos = [True, False] if nac is not False else [False, True]
        for nacional in modos:
            self._modo(nacional)
            if self._elegir("origen", origen) and self._elegir("destino", destino):
                return
        self.guardar_diagnostico(f"sin ruta {origen}-{destino}")
        raise RutaInexistente(f"el Pase Anual no ofrece la ruta {origen}→{destino}")

    def _esperar_disponibilidad(self, accion, segundos: float = 45) -> tuple[int, str] | None:
        """Hace la acción y devuelve la respuesta de vuelos que provoca, o None si no llegó ninguna."""
        antes = len(self._respuestas)
        accion()
        fin = time.monotonic() + segundos
        while time.monotonic() < fin:
            if len(self._respuestas) > antes:
                r = self._respuestas[-1]
                try:
                    return r.status, r.text()
                except Exception:  # noqa: BLE001 — la página navegó y el cuerpo ya no existe
                    return r.status, ""
            self.page.wait_for_timeout(500)
        return None

    def _sin_vuelos_visible(self) -> bool:
        try:
            return bool(SIN_VUELOS.search(self.page.locator("body").inner_text(timeout=2_000)))
        except Exception:  # noqa: BLE001
            return False

    def _leer_fecha(self, fecha: str, respuesta: tuple[int, str] | None, tile=None) -> list[Vuelo]:
        """Los vuelos de una fecha: de la respuesta JSON si llegó; si no, de lo que pinta la
        página para esa fecha; y si tampoco, se vuelve a tocar la fecha una vez."""
        if respuesta is not None and respuesta[1]:
            return leer_disponibilidad(respuesta[0], respuesta[1], fecha)
        if respuesta is not None and respuesta[0] == 400:
            return []
        vistos = self._vuelos_en_pagina(fecha)
        if vistos is None and tile is not None:
            respuesta = self._esperar_disponibilidad(tile.click, segundos=30)
            if respuesta is not None and respuesta[1]:
                return leer_disponibilidad(respuesta[0], respuesta[1], fecha)
            vistos = self._vuelos_en_pagina(fecha)
        if vistos is not None:
            return vistos
        self.guardar_diagnostico(f"sin respuesta {fecha}")
        raise RuntimeError(f"la página no dio los vuelos del {fecha}")

    def _vuelos_en_pagina(self, fecha: str, segundos: float = 8) -> list[Vuelo] | None:
        """Lo que la página enseña para la fecha elegida; None si la elegida es otra o aún no
        se ve ni vuelo ni «no se han encontrado vuelos»."""
        fin = time.monotonic() + segundos
        while True:
            elegida = next((f for f, _, es in self._fechas() if es), None)
            if elegida == fecha:
                try:
                    tarjetas = self.page.eval_on_selector_all(self.sel["tarjeta"], _JS_TARJETAS)
                except Exception:  # noqa: BLE001
                    tarjetas = []
                if tarjetas:
                    return vuelos_de_tarjetas(tarjetas, fecha)
                if self._sin_vuelos_visible():
                    return []
            if time.monotonic() >= fin:
                return None
            self.page.wait_for_timeout(500)

    def _fechas(self) -> list[tuple[str, object, bool]]:
        """Las fechas activas del carrusel: (aaaa-mm-dd, elemento, ¿es la elegida?)."""
        salida = []
        tiles = self.page.locator(self.sel["fecha"])
        for i in range(tiles.count()):
            t = tiles.nth(i)
            clases = t.get_attribute("class") or ""
            if self.sel["fecha_inactiva"] in clases:
                continue
            f = fecha_de_carrusel(t.inner_text())
            if f:
                salida.append((f, t, self.sel["fecha_elegida"] in clases))
        return salida

    def buscar(self, origen: str, destino: str) -> dict[str, list[Vuelo]]:
        for intento in (1, 2):
            try:
                self.entrar()
                return self._buscar(origen, destino)
            except (SesionCaida, RutaInexistente):
                raise
            except Exception as e:  # noqa: BLE001
                # Lo más común es que la sesión caducó a media búsqueda: se reintenta una vez
                # desde cero con el navegador nuevo.
                self.guardar_diagnostico(f"fallo {origen}-{destino}")
                log.warning("Intento %d de %s-%s falló: %s", intento, origen, destino, e)
                self.cerrar()
                if intento == 2:
                    raise
        raise AssertionError("no se llega")

    def _buscar(self, origen: str, destino: str) -> dict[str, list[Vuelo]]:
        p = self.page
        self._llenar(origen, destino)
        primera = self._esperar_disponibilidad(lambda: p.locator(self.sel["buscar"]).first.click())
        self._quieto()
        self._pausa(1, 2)

        fechas = self._fechas()
        if not fechas:
            # Sin carrusel: puede ser «no se han encontrado vuelos» para todo el rango.
            if self._sin_vuelos_visible():
                return {}
            self.guardar_diagnostico(f"sin fechas {origen}-{destino}")
            raise RuntimeError("no encontré el carrusel de fechas en los resultados")

        resultado: dict[str, list[Vuelo]] = {}
        for fecha, tile, es_elegida in fechas:
            if es_elegida:
                resultado[fecha] = self._leer_fecha(fecha, primera, tile)
        for fecha, tile, es_elegida in fechas:
            if es_elegida:
                continue
            resultado[fecha] = self._leer_fecha(fecha, self._esperar_disponibilidad(tile.click, segundos=30), tile)
            self._pausa(0.8, 1.6)
        return resultado
