"""Entrar al Pase Anual de Volaris y buscar una ruta, con un navegador real (Playwright).

La página (plataforma Caravelo) no tiene API pública, así que se maneja como lo haría una persona:
abrir, iniciar sesión, elegir origen y destino, buscar y leer lo que sale para hoy y para mañana.

Los selectores viven en SELECTORES y se pueden sobreescribir con `selectores.json` en la carpeta de
datos, para ajustar un cambio de la página sin reconstruir la imagen. Cuando algo falla se guardan
captura y HTML en `datos/diagnostico/` para ver qué vio el navegador.
"""
from __future__ import annotations

import json
import logging
import random
import re
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from .config import Config
from .modelos import SesionCaida, Vuelo

log = logging.getLogger("vuelos.volaris")

SELECTORES: dict[str, str] = {
    # Inicio de sesión (visto en la página el 2026-12-17).
    "abrir_login": "button:has-text('Busca tu vuelo aquí')",
    "correo": "input[type=email]",
    "contrasena": "input[type=password]",
    "entrar": "form:has(input[type=password]) button[type=submit]",
    # Búsqueda: por confirmar con la página real ya con sesión.
    "origen": "input[placeholder*='Origen' i], input[aria-label*='Origen' i], [data-testid*='origin' i] input",
    "destino": "input[placeholder*='Destino' i], input[aria-label*='Destino' i], [data-testid*='destination' i] input",
    "opcion": "[role=option], li[class*='option' i], li[class*='station' i]",
    "buscar": "button:has-text('Buscar'), button[type=submit]:has-text('Busca')",
    "dia_hoy": "text=/\\bhoy\\b/i",
    "dia_manana": "text=/ma[nñ]ana/i",
}

# Frases con las que la página dice que no hay lugares.
SIN_VUELOS = re.compile(r"no hay (vuelos|disponib|asientos|lugares)|sin disponibilidad|no (se encontraron|encontramos) vuelos", re.I)
HORA = re.compile(r"\b([01]?\d|2[0-3]):([0-5]\d)\s*(?:hrs?|h)?\b", re.I)
NUMERO_VUELO = re.compile(r"\b(Y4|V\s?\d)\s?-?\s?(\d{2,4})\b")


def leer_dia(texto: str, fecha: str) -> list[Vuelo] | None:
    """Los vuelos de un día a partir del texto visible de resultados.

    Devuelve [] si la página dice que no hay, la lista si encuentra horarios, y None si no se
    puede saber (la página cambió): en ese caso no se avisa nada y queda el diagnóstico.
    """
    if SIN_VUELOS.search(texto):
        return []
    horas = [f"{int(h):02d}:{m}" for h, m in HORA.findall(texto)]
    if not horas:
        return None
    numeros = [f"{a.replace(' ', '')} {b}" for a, b in NUMERO_VUELO.findall(texto)]
    vuelos: list[Vuelo] = []
    # Cada vuelo trae salida y llegada: se toman de dos en dos.
    for i in range(0, len(horas) - 1, 2):
        n = numeros[i // 2] if i // 2 < len(numeros) else ""
        vuelos.append(Vuelo(fecha, horas[i], horas[i + 1], n))
    if len(horas) % 2:
        vuelos.append(Vuelo(fecha, horas[-1]))
    # La misma tarjeta puede salir dos veces (vista móvil y de escritorio).
    return list(dict.fromkeys(vuelos))


class Volaris:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.sel = dict(SELECTORES)
        extra = cfg.datos / "selectores.json"
        if extra.exists():
            self.sel.update(json.loads(extra.read_text(encoding="utf-8")))
            log.info("Selectores ajustados desde %s", extra)
        self.diag = cfg.datos / "diagnostico"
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
        )
        self._ctx.set_default_timeout(30_000)
        self.page = self._ctx.pages[0] if self._ctx.pages else self._ctx.new_page()

    def cerrar(self) -> None:
        try:
            if self._ctx:
                self._ctx.close()
        finally:
            if self._pw:
                self._pw.stop()
            self._ctx = self._pw = self.page = None

    def _pausa(self, a: float = 0.6, b: float = 1.8) -> None:
        # Ritmo de persona: sin esto, los clics van tan rápido que la página no alcanza a reaccionar.
        time.sleep(random.uniform(a, b))

    def guardar_diagnostico(self, motivo: str) -> Path | None:
        if self.page is None:
            return None
        try:
            self.diag.mkdir(parents=True, exist_ok=True)
            base = self.diag / f"{datetime.now():%Y%m%d-%H%M%S}-{re.sub(r'[^a-z0-9]+', '-', motivo.lower())[:40]}"
            self.page.screenshot(path=f"{base}.png", full_page=True)
            Path(f"{base}.html").write_text(self.page.content(), encoding="utf-8")
            # Solo se guardan los últimos 30, para no llenar el NAS.
            for viejo in sorted(self.diag.glob("*"))[:-60]:
                viejo.unlink(missing_ok=True)
            log.info("Diagnóstico guardado en %s.png", base)
            return Path(f"{base}.png")
        except Exception:  # noqa: BLE001
            log.exception("No pude guardar el diagnóstico")
            return None

    # --- Sesión ----------------------------------------------------------------------------------

    def _login_visible(self) -> bool:
        return self.page.locator(self.sel["contrasena"]).first.is_visible()

    def entrar(self) -> None:
        """Deja la página con sesión abierta; SesionCaida si Volaris no deja entrar."""
        self._abrir()
        p = self.page
        p.goto(self.cfg.volaris_url, wait_until="domcontentloaded")
        p.wait_for_load_state("networkidle")
        if not self._login_visible():
            if self._con_sesion():
                return
            boton = p.locator(self.sel["abrir_login"]).first
            if boton.is_visible():
                boton.click()
                self._pausa()
        if not self._login_visible():
            if self._con_sesion():
                return
            self.guardar_diagnostico("sin formulario de login")
            raise SesionCaida("no encontré el formulario de inicio de sesión")

        log.info("Iniciando sesión en Volaris")
        p.locator(self.sel["correo"]).first.fill(self.cfg.volaris_usuario)
        self._pausa(0.3, 0.8)
        p.locator(self.sel["contrasena"]).first.fill(self.cfg.volaris_contrasena)
        self._pausa(0.3, 0.8)
        p.locator(self.sel["entrar"]).first.click()
        try:
            p.wait_for_load_state("networkidle", timeout=45_000)
        except Exception:  # noqa: BLE001 — algunas páginas nunca quedan quietas
            pass
        self._pausa(1.5, 3)
        if self._login_visible():
            self.guardar_diagnostico("login rechazado")
            aviso = p.locator("[role=alert], .error, [class*='error' i]").first
            detalle = aviso.inner_text().strip() if aviso.count() and aviso.is_visible() else "revisa usuario y contraseña"
            raise SesionCaida(f"Volaris no aceptó el inicio de sesión ({detalle[:120]})")

    def _con_sesion(self) -> bool:
        return self.page.locator(self.sel["origen"]).first.is_visible()

    # --- Búsqueda --------------------------------------------------------------------------------

    def _elegir(self, campo: str, iata: str) -> None:
        p = self.page
        caja = p.locator(self.sel[campo]).first
        caja.click()
        caja.fill("")
        caja.type(iata, delay=random.randint(80, 160))
        self._pausa()
        opciones = p.locator(self.sel["opcion"])
        opcion = opciones.filter(has_text=re.compile(rf"\b{iata}\b", re.I)).first
        if not opcion.count():
            self.guardar_diagnostico(f"sin opcion {iata}")
            raise RuntimeError(f"Volaris no ofrece {iata} como {campo} en el Pase Anual")
        opcion.click()
        self._pausa()

    def buscar(self, origen: str, destino: str) -> dict[str, list[Vuelo]]:
        for intento in (1, 2):
            try:
                self.entrar()
                return self._buscar(origen, destino)
            except SesionCaida:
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
        self._elegir("origen", origen)
        self._elegir("destino", destino)
        p.locator(self.sel["buscar"]).first.click()
        try:
            p.wait_for_load_state("networkidle", timeout=45_000)
        except Exception:  # noqa: BLE001
            pass
        self._pausa(1.5, 3)

        hoy = datetime.now(ZoneInfo(self.cfg.zona)).date()
        resultado: dict[str, list[Vuelo]] = {}
        for clave_dia, fecha in (("dia_hoy", hoy), ("dia_manana", hoy + timedelta(days=1))):
            pestana = p.locator(self.sel[clave_dia]).first
            if pestana.count() and pestana.is_visible():
                pestana.click()
                self._pausa(1, 2)
            vuelos = leer_dia(p.locator("main").first.inner_text() if p.locator("main").count() else p.inner_text("body"), fecha.isoformat())
            if vuelos is None:
                self.guardar_diagnostico(f"no entiendo {origen}-{destino}-{clave_dia}")
                raise RuntimeError("no entendí la página de resultados (¿cambió?)")
            resultado[fecha.isoformat()] = vuelos
        return resultado


def _hoy(zona: str) -> date:
    return datetime.now(ZoneInfo(zona)).date()
