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
from urllib.parse import parse_qs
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
button.gris{{background:#e0e0e0;color:#222}} button.rojo{{background:#db4437}}
form.linea{{display:inline}} .fila{{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-top:10px}}
input[type=text]{{padding:8px 10px;border:1px solid #bbb;border-radius:8px;font-size:1em;width:9em;text-transform:uppercase}}
label.casilla{{margin-right:14px;white-space:nowrap}}
.aviso{{background:#e8f5e9;border-radius:8px;padding:8px 10px;margin-bottom:10px}}
img{{max-width:100%;border:1px solid #ddd;border-radius:6px;margin-top:6px}}
</style></head><body>
<h1>Buscador de vuelos Pase Anual</h1>
{aviso}
<div class="caja">
<div>Búsqueda: {marcha}</div>
{revisando}
<div>Sesión en Volaris: {sesion}</div>
<div class="gris">Última revisión: {ultima}</div>
{error}
<div class="fila">
<form class="linea" method="post" action="ahora"><button>Buscar ahora</button></form>
<form class="linea" method="post" action="{accion_pausa}"><button class="gris">{texto_pausa}</button></form>
</div>
</div>
<h2>Rutas vigiladas</h2>
<div class="caja">{rutas}
<form method="post" action="agregar" class="fila">
<input type="text" name="origen" placeholder="Origen (SJD)" maxlength="40" required list="aeropuertos">
<span>→</span>
<input type="text" name="destino" placeholder="Destino (GDL)" maxlength="40" required list="aeropuertos">
<button>Agregar ruta</button>
<div style="width:100%">Avisar a: {casillas}</div>
</form>
<datalist id="aeropuertos">{opciones}</datalist>
<div class="gris" style="margin-top:6px">Código de aeropuerto o ciudad. Para cambiar a quién avisa una ruta que ya está, agrégala otra vez con otras casillas.</div>
</div>
<h2>Diagnóstico</h2>
<div class="caja">{diag}</div>
</body></html>"""


def _e(x) -> str:
    return html.escape(str(x if x is not None else "—"))


def _diagnosticos(carpeta: Path, cuantos: int = 8) -> list[Path]:
    if not carpeta.exists():
        return []
    return sorted(carpeta.glob("*.png"), reverse=True)[:cuantos]


def _opciones() -> str:
    try:
        from . import aeropuertos
        return "".join(f'<option value="{_e(a.iata)}">{_e(a.ciudad)}</option>' for a in sorted(aeropuertos.AEROPUERTOS.values(), key=lambda x: x.ciudad) if a.pais == "MX")
    except Exception:  # noqa: BLE001 — sin lista, se escribe a mano
        return ""


def _casillas(contactos: dict[str, str], avisar_a: str) -> str:
    # Marcada de entrada: la persona de «avisar_a».
    llano = lambda x: x.replace("-", "").replace(" ", "").upper()  # noqa: E731
    return "".join(
        f'<label class="casilla"><input type="checkbox" name="avisar" value="{_e(n)}"'
        f'{" checked" if llano(d) == llano(avisar_a) or llano(n) == llano(avisar_a) else ""}> {_e(n)}</label>'
        for n, d in contactos.items())


def pagina(vigilante, carpeta_diag: Path, aviso: str = "", avisar_a: str = "") -> str:
    estado = vigilante.estado
    with vigilante.cerrojo:
        sesion = {True: '<span class="ok">bien</span>', False: '<span class="mal">sin entrar</span>'}.get(
            estado.sesion_ok, '<span class="gris">aún no se ha probado</span>')
        error = f'<div class="mal">Último problema: {_e(estado.ultimo_error)}</div>' if estado.ultimo_error else ""
        if estado.busquedas:
            filas = "".join(
                f"<tr><td>#{b.id}</td><td>{_e(b.origen)} → {_e(b.destino)}</td><td>{_e(vigilante.nombres(b))}</td>"
                f"<td>{_e(b.ultimo_resultado)}</td><td class='gris'>{_e(b.ultima_revision)}</td>"
                f"<td><form class='linea' method='post' action='quitar'><input type='hidden' name='id' value='{b.id}'>"
                f"<button class='rojo'>Quitar</button></form></td></tr>"
                for b in estado.busquedas)
            rutas = ("<table><tr><th></th><th>Ruta</th><th>Avisa a</th><th>Último resultado</th>"
                     f"<th>Revisada</th><th></th></tr>{filas}</table>")
        else:
            rutas = '<span class="gris">Ninguna todavía. Agrega una abajo.</span>'
        ultima = estado.ultima_vuelta
        pausado = estado.pausado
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
        revisando=(f'<div class="ok">Buscando ahora: {_e(vigilante.revisando)}</div>'
                   if getattr(vigilante, "revisando", "") else ""),
        sesion=sesion, ultima=_e(ultima), error=error, rutas=rutas, diag=diag,
        aviso=f'<div class="aviso">{_e(aviso)}</div>' if aviso else "",
        marcha='<span class="mal">en pausa</span>' if pausado else '<span class="ok">en marcha</span>',
        accion_pausa="reanudar" if pausado else "pausar",
        texto_pausa="Reanudar búsqueda" if pausado else "Pausar búsqueda",
        opciones=_opciones(), casillas=_casillas(getattr(vigilante, "contactos", {}) or {avisar_a: avisar_a}, avisar_a),
    )


def arrancar(puerto: int, vigilante, carpeta_diag: Path, solo_ingress: bool = True, avisar_a: str = "panel") -> ThreadingHTTPServer:
    # Lo que contestó la última acción, para enseñarlo una vez al volver a la página.
    ultimo_aviso = {"texto": ""}

    def agregar(origen: str, destino: str, elegidos: list[str]) -> str:
        from .comandos import interpretar

        origen, destino = origen.strip(), destino.strip()
        if not origen or not destino:
            return "Escribe origen y destino."
        c = interpretar(f"de {origen} a {destino}")
        if c.error or c.tipo != "agregar":
            return c.error or "No entendí la ruta."
        contactos = getattr(vigilante, "contactos", {}) or {avisar_a: avisar_a}
        avisar = [contactos[n] for n in elegidos if n in contactos]
        if not avisar:
            return "Marca al menos a una persona para avisarle."
        with vigilante.cerrojo:
            b, nueva = vigilante.estado.agregar(c.origen, c.destino, avisar_a, vigilante.reloj(), avisar)
            quienes = vigilante.nombres(b)
        vigilante.pedir_vuelta()
        if nueva:
            return f"Listo, vigilo {c.origen} → {c.destino} y aviso a {quienes}. Reviso ahora mismo y, al terminar, te llega por Chasqui la confirmación de que ya busca."
        return f"{c.origen} → {c.destino} ya estaba; ahora aviso a {quienes}."

    def quitar(numero: int) -> str:
        with vigilante.cerrojo:
            b = next((x for x in vigilante.estado.busquedas if x.id == numero), None)
            if not b:
                return "Esa ruta ya no estaba."
            vigilante.estado.quitar(b.para, numero=numero)
            return f"Dejo de vigilar {b.origen} → {b.destino}."

    def pausa(valor: bool) -> str:
        with vigilante.cerrojo:
            vigilante.estado.pausado = valor
            vigilante.estado.guardar()
        if not valor:
            vigilante.pedir_vuelta()
        return "Búsqueda en pausa: no reviso Volaris hasta que la reanudes." if valor else "Búsqueda reanudada: reviso ahora mismo."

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
                aviso, ultimo_aviso["texto"] = ultimo_aviso["texto"], ""
                self._enviar(200, pagina(vigilante, carpeta_diag, aviso, avisar_a), "text/html; charset=utf-8")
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
            largo = min(int(self.headers.get("Content-Length") or 0), 10_000)
            campos_lista = parse_qs(self.rfile.read(largo).decode("utf-8", "replace"))
            campos = {k: v[0] for k, v in campos_lista.items()}
            accion = self.path.split("?", 1)[0]
            try:
                if accion == "/ahora":
                    vigilante.pedir_vuelta()
                    texto = "Listo, busco en un momento."
                elif accion == "/agregar":
                    texto = agregar(campos.get("origen", ""), campos.get("destino", ""), campos_lista.get("avisar", []))
                elif accion == "/quitar":
                    texto = quitar(int(campos.get("id", "0")))
                elif accion in ("/pausar", "/reanudar"):
                    texto = pausa(accion == "/pausar")
                else:
                    self._enviar(404, "No existe.", "text/plain; charset=utf-8")
                    return
            except Exception:  # noqa: BLE001
                log.exception("Falló la acción %s del panel", accion)
                texto = "No pude hacerlo; mira el Registro."
            ultimo_aviso["texto"] = texto
            # Vuelve a la página (relativo, para que funcione bajo la ruta de ingress).
            self._enviar(303, "", "text/plain", {"Location": "./"})

    servidor = ThreadingHTTPServer(("0.0.0.0", puerto), Manejador)
    threading.Thread(target=servidor.serve_forever, name="panel", daemon=True).start()
    log.info("Panel en el puerto %d", puerto)
    return servidor
