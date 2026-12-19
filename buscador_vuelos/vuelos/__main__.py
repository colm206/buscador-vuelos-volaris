"""Arranque: `python -m vuelos` (servicio) o `python -m vuelos probar SJD GDL` (una búsqueda y salir)."""
from __future__ import annotations

import logging
import os
import random
import signal
import sys
import threading
from datetime import datetime
from zoneinfo import ZoneInfo

from . import api_local, panel
from .avisos import Canal, ChasquiServicio, HomeAssistant, Varios
from .comandos import interpretar
from .config import Config, cargar_opciones_ha
from .estado import Estado
from .vigilante import Vigilante
from .volaris import Volaris

log = logging.getLogger("vuelos")


def _canal(cfg: Config) -> Canal:
    canales: list[Canal] = []
    if cfg.chasqui_api:
        canales.append(ChasquiServicio(cfg.chasqui_api, cfg.chasqui_clave))
    if cfg.ha_url:
        canales.append(HomeAssistant(cfg.ha_url, cfg.ha_token, cfg.avisar_a))
    return Varios(canales)


def _escuchar_chasqui(canal: Canal, vigilante: Vigilante, parar: threading.Event) -> None:
    """Recibe lo que la gente le escribe al servicio y contesta. Espera larga: sin preguntar a cada rato."""
    estado = vigilante.estado
    espera_error = 5
    while not parar.is_set():
        try:
            mensajes, ultimo = canal.recibir(estado.chasqui_desde, espera=25)
            espera_error = 5
        except Exception as e:  # noqa: BLE001 — la casa puede estar reiniciando
            log.warning("No pude leer de Chasqui: %s (reintento en %d s)", e, espera_error)
            parar.wait(espera_error)
            espera_error = min(espera_error * 2, 300)
            continue
        for m in mensajes:
            log.info("Chasqui de %s: %s", m.nombre or m.de, m.texto[:80])
            respuesta = vigilante.atender(m)
            if respuesta:
                try:
                    canal.enviar(m.de, respuesta)
                except Exception:  # noqa: BLE001
                    log.exception("No pude contestar a %s", m.de)
        if ultimo != estado.chasqui_desde:
            with vigilante.cerrojo:
                estado.chasqui_desde = ultimo
                estado.guardar()


def servicio(cfg: Config) -> int:
    problemas = cfg.problemas()
    for p in problemas:
        log.error(p)
    if any(not p.startswith("INTERVALO") for p in problemas):
        return 2

    zona = ZoneInfo(cfg.zona)
    estado = Estado(cfg.datos / "estado.json")
    canal = _canal(cfg)
    volaris = Volaris(cfg)
    vigilante = Vigilante(estado, volaris, canal, reloj=lambda: datetime.now(zona))
    vigilante.contactos = cfg.contactos

    despertar = threading.Event()
    parar = threading.Event()
    vigilante.pedir_vuelta = despertar.set

    def _salir(*_):
        log.info("Deteniendo…")
        parar.set()
        despertar.set()

    signal.signal(signal.SIGTERM, _salir)
    signal.signal(signal.SIGINT, _salir)

    # Rutas fijas desde la configuración (VIGILAR=SJD-GDL,GDL-SJD), a nombre de AVISAR_A.
    for ruta in filter(None, (r.strip() for r in cfg.vigilar_al_iniciar.split(","))):
        c = interpretar(ruta)
        if c.tipo == "agregar" and not c.error:
            clave = f"{c.origen}-{c.destino}"
            if clave not in estado.sembradas:
                estado.agregar(c.origen, c.destino, cfg.avisar_a or "api", datetime.now(zona))
                estado.sembradas.append(clave)
                estado.guardar()
        else:
            log.error("No entiendo la ruta %r de VIGILAR", ruta)

    if canal.recibe:
        threading.Thread(target=_escuchar_chasqui, args=(canal, vigilante, parar), name="chasqui", daemon=True).start()
    if cfg.api_clave:
        api_local.arrancar(cfg.api_puerto, cfg.api_clave, vigilante, cfg.avisar_a)
    # Panel: en Home Assistant va por ingress (8099); en Docker, solo si se pide con PANEL_PUERTO.
    en_ha = bool(os.environ.get("SUPERVISOR_TOKEN"))
    puerto_panel = int(os.environ.get("PANEL_PUERTO") or (8099 if en_ha else 0))
    if puerto_panel:
        panel.arrancar(puerto_panel, vigilante, cfg.datos / "diagnostico", solo_ingress=en_ha,
                       avisar_a=cfg.avisar_a or "panel")

    log.info("Buscador listo: cada %.0f min, avisos por %s, %d rutas.", cfg.intervalo_min, canal.nombre, len(estado.rutas()))
    try:
        while not parar.is_set():
            despertar.clear()
            try:
                vigilante.vuelta()
            except Exception:  # noqa: BLE001 — nunca se cae el servicio por una vuelta
                log.exception("Falló la vuelta")
            # Con variación al azar: búsquedas a la misma hora exacta parecen de robot.
            espera = cfg.intervalo_min * 60 * random.uniform(1 - cfg.variacion, 1 + cfg.variacion)
            log.info("Siguiente revisión en %.0f min.", espera / 60)
            despertar.wait(espera)
    finally:
        volaris.cerrar()
    return 0


def probar(cfg: Config, origen: str, destino: str) -> int:
    """Entra, busca una vez y enseña lo que vio. Sirve para ajustar la página sin avisar a nadie."""
    v = Volaris(cfg)
    try:
        r = v.buscar(origen.upper(), destino.upper())
        for fecha, vuelos in sorted(r.items()):
            print(fecha, "→", ", ".join(x.linea() for x in vuelos) or "sin vuelos")
        return 0
    except Exception as e:  # noqa: BLE001
        print("Falló:", e)
        print("Mira las capturas en", cfg.datos / "diagnostico")
        return 1
    finally:
        v.guardar_diagnostico("prueba")
        v.cerrar()


def main(argv: list[str]) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    cargar_opciones_ha()
    cfg = Config.desde_entorno()
    if len(argv) == 3 and argv[0] == "probar":
        return probar(cfg, argv[1], argv[2])
    if argv:
        print("Uso: python -m vuelos            (servicio)\n     python -m vuelos probar SJD GDL")
        return 2
    return servicio(cfg)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
