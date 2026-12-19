"""Panel dentro de Home Assistant (ingress): cómo va el buscador y qué vio en Volaris.

Home Assistant lo enseña en su barra lateral y ya pide la sesión de la casa, así que aquí no hay
clave propia; solo se aceptan conexiones del proxy de ingress (172.30.32.2). Sirve para ver de un
vistazo las rutas, el último resultado y las capturas de diagnóstico cuando algo falla, sin tener
que entrar al contenedor.

Las rutas de los enlaces son relativas: el panel vive bajo /api/hassio_ingress/<token>/.
"""
from __future__ import annotations

import html
import logging
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

log = logging.getLogger("vuelos.panel")

PROXY_INGRESS = "172.30.32.2"
NOMBRE_DIAG = re.compile(r"^[\w.-]+\.(png|html)$")

PAGINA = """<!doctype html><html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Buscador de vuelos</title>
<style>
body{{font-family:system-ui,sans-serif;margin:0;padding:16px;background:#fafafa;color:#222;max-width:900px}}
h1{{font-size:1.3em;margin:0 0 12px}} h2{{font-size:1.05em;margin:20px 0 8px}}
.caja{{background:#fff;border:1px solid #ddd;border-radius:10px;padding:12px 14px;margin-bottom:10px}}
.ok{{color:#1b7f3b}} .mal{{color:#b3261e}} .gris{{color:#666}}
table{{border-collapse:collapse;width:100%}} td,th{{text-align:left;padding:6px 8px;border-bottom:1px solid #eee;font-size:.95em}}
button{{background:#03a9f4;color:#fff;border:0;border-radius:18px;padding:8px 16px;font-size:.95em;cursor:pointer}}
img{{max-width:100%;border:1px solid #ddd;border-radius:6px;margin-top:6px}}
</style></head><body>
<h1>Buscador de vuelos Pase Anual</h1>
<div class="caja">
<div>Sesión en Volaris: {sesion}</div>
<div class="gris">Última revisión: {ultima}</div>
{error}
<form method="post" action="ahora" style="margin-top:10px"><button>Buscar ahora</button></form>
{pedido}
</div>
<h2>Rutas vigiladas</h2>
<div class="caja">{rutas}</div>
<h2>Diagnóstico</h2>
<div class="caja">{diag}</div>
</body></html>"""


def _e(x) -> str:
    return html.escape(str(x if x is not None else "—"))


def _diagnosticos(carpeta: Path, cuantos: int = 8) -> list[Path]:
    if not carpeta.exists():
        return []
    return sorted(carpeta.glob("*.png"), reverse=True)[:cuantos]


def pagina(vigilante, carpeta_diag: Path, pedido: bool = False) -> str:
    estado = vigilante.estado
    with vigilante.cerrojo:
        sesion = {True: '<span class="ok">bien</span>', False: '<span class="mal">sin entrar</span>'}.get(
            estado.sesion_ok, '<span class="gris">aún no se ha probado</span>')
        error = f'<div class="mal">Último problema: {_e(estado.ultimo_error)}</div>' if estado.ultimo_error else ""
        if estado.busquedas:
            filas = "".join(
                f"<tr><td>#{b.id}</td><td>{_e(b.origen)} → {_e(b.destino)}</td><td>{_e(b.para)}</td>"
                f"<td>{_e(b.ultimo_resultado)}</td><td class='gris'>{_e(b.ultima_revision)}</td></tr>"
                for b in estado.busquedas)
            rutas = ("<table><tr><th></th><th>Ruta</th><th>Avisa a</th><th>Último resultado</th>"
                     f"<th>Revisada</th></tr>{filas}</table>")
        else:
            rutas = '<span class="gris">Ninguna. Escríbele «SJD GDL» por Chasqui o ponla en «vigilar».</span>'
        ultima = estado.ultima_vuelta
    capturas = _diagnosticos(carpeta_diag)
    if capturas:
        partes = []
        for i, c in enumerate(capturas):
            nombre = _e(c.name)
            enlace_html = f' · <a href="diag/{_e(c.stem)}.html">HTML</a>' if c.with_suffix(".html").exists() else ""
            img = f'<br><img src="diag/{nombre}" alt="{nombre}">' if i == 0 else ""
            partes.append(f'<div><a href="diag/{nombre}">{nombre}</a>{enlace_html}{img}</div>')
        diag = "".join(partes)
    else:
        diag = '<span class="gris">Sin capturas: no ha fallado nada.</span>'
    return PAGINA.format(
        sesion=sesion, ultima=_e(ultima), error=error, rutas=rutas, diag=diag,
        pedido='<div class="ok" style="margin-top:6px">Listo, busco en un momento.</div>' if pedido else "",
    )


def arrancar(puerto: int, vigilante, carpeta_diag: Path, solo_ingress: bool = True) -> ThreadingHTTPServer:
    class Manejador(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            log.debug(fmt, *args)

        def _permitido(self) -> bool:
            if not solo_ingress or self.client_address[0] == PROXY_INGRESS:
                return True
            self._enviar(403, "Solo desde Home Assistant.", "text/plain; charset=utf-8")
            return False

        def _enviar(self, codigo: int, cuerpo: bytes | str, tipo: str, extra: dict | None = None) -> None:
            datos = cuerpo.encode() if isinstance(cuerpo, str) else cuerpo
            self.send_response(codigo)
            self.send_header("Content-Type", tipo)
            self.send_header("Content-Length", str(len(datos)))
            self.send_header("Cache-Control", "no-store")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(datos)

        def do_GET(self):  # noqa: N802
            if not self._permitido():
                return
            ruta = self.path.split("?", 1)[0]
            if ruta in ("", "/"):
                pedido = "pedido=1" in self.path
                self._enviar(200, pagina(vigilante, carpeta_diag, pedido), "text/html; charset=utf-8")
                return
            if ruta.startswith("/diag/"):
                nombre = ruta.removeprefix("/diag/")
                archivo = carpeta_diag / nombre
                if not NOMBRE_DIAG.match(nombre) or not archivo.is_file():
                    self._enviar(404, "No existe.", "text/plain; charset=utf-8")
                    return
                if nombre.endswith(".png"):
                    self._enviar(200, archivo.read_bytes(), "image/png")
                else:
                    # El HTML guardado es de Volaris: se enseña como texto para que no corra nada
                    # dentro de Home Assistant.
                    self._enviar(200, archivo.read_bytes(), "text/plain; charset=utf-8")
                return
            self._enviar(404, "No existe.", "text/plain; charset=utf-8")

        def do_POST(self):  # noqa: N802
            if not self._permitido():
                return
            if self.path.split("?", 1)[0] == "/ahora":
                vigilante.pedir_vuelta()
                # Vuelve a la página (relativo, para que funcione bajo la ruta de ingress).
                self._enviar(303, "", "text/plain", {"Location": "./?pedido=1"})
                return
            self._enviar(404, "No existe.", "text/plain; charset=utf-8")

    servidor = ThreadingHTTPServer(("0.0.0.0", puerto), Manejador)
    threading.Thread(target=servidor.serve_forever, name="panel", daemon=True).start()
    log.info("Panel en el puerto %d", puerto)
    return servidor
