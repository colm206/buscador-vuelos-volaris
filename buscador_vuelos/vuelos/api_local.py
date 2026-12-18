"""API local para pedir búsquedas sin Chasqui (curl, `rest_command` de Home Assistant).

Mientras la casa no tenga la API de usuarios de servicio, esta es la puerta de entrada. Habla el
mismo idioma que el chat: se le manda el texto tal cual («SJD GDL», «lista», «quitar 1») y
contesta lo mismo que contestaría por Chasqui.

    POST /orden   {"texto": "SJD GDL", "para": "César"}   → {"respuesta": "..."}
    GET  /estado                                          → busquedas y estado de la sesión

Cada petición lleva `Authorization: Bearer <API_CLAVE>`. No se abre en el router.
"""
from __future__ import annotations

import hmac
import json
import logging
import threading
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .avisos import Mensaje

log = logging.getLogger("vuelos.api")


def arrancar(puerto: int, clave: str, vigilante, avisar_a: str) -> ThreadingHTTPServer:
    estado = vigilante.estado

    class Manejador(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):  # al registro propio, no a stderr
            log.debug(fmt, *args)

        def _contestar(self, codigo: int, cuerpo: dict) -> None:
            datos = json.dumps(cuerpo, ensure_ascii=False).encode()
            self.send_response(codigo)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(datos)))
            self.end_headers()
            self.wfile.write(datos)

        def _autorizado(self) -> bool:
            dada = self.headers.get("Authorization", "").removeprefix("Bearer ").strip()
            if clave and hmac.compare_digest(dada, clave):
                return True
            self._contestar(401, {"error": "Falta la clave (Authorization: Bearer …)."})
            return False

        def do_GET(self):  # noqa: N802
            if not self._autorizado():
                return
            if self.path.rstrip("/") == "/estado":
                self._contestar(200, {
                    "ultima_vuelta": estado.ultima_vuelta,
                    "sesion_ok": estado.sesion_ok,
                    "ultimo_error": estado.ultimo_error,
                    "busquedas": [asdict(b) for b in estado.busquedas],
                })
            else:
                self._contestar(404, {"error": "No existe. Usa POST /orden o GET /estado."})

        def do_POST(self):  # noqa: N802
            if not self._autorizado():
                return
            if self.path.rstrip("/") != "/orden":
                self._contestar(404, {"error": "No existe. Usa POST /orden o GET /estado."})
                return
            try:
                largo = int(self.headers.get("Content-Length", "0"))
                cuerpo = json.loads(self.rfile.read(min(largo, 10_000)) or b"{}")
                texto = str(cuerpo["texto"])
            except Exception:  # noqa: BLE001
                self._contestar(400, {"error": 'Manda {"texto": "SJD GDL"}.'})
                return
            para = str(cuerpo.get("para") or avisar_a or "api")
            respuesta = vigilante.atender(Mensaje(0, para, para, "text", texto))
            self._contestar(200, {"respuesta": respuesta})

    servidor = ThreadingHTTPServer(("0.0.0.0", puerto), Manejador)
    threading.Thread(target=servidor.serve_forever, name="api", daemon=True).start()
    log.info("API local en el puerto %d", puerto)
    return servidor
