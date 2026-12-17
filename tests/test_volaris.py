"""Pruebas del manejo de la página contra una imitación local del Pase Anual.

La imitación copia lo visto en la página real (formulario de inicio de sesión dentro de «Busca tu
vuelo aquí»); la parte de búsqueda es una suposición hasta verla con sesión abierta.
Necesitan un Chrome o Chromium: CHROME_RUTA o el de Playwright. Sin él, se saltan.
"""
import os
import shutil
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs

import pytest

from vuelos.config import Config
from vuelos.modelos import SesionCaida
from vuelos.volaris import Volaris, leer_dia

CHROME = os.environ.get("CHROME_RUTA") or shutil.which("google-chrome") or ""

LOGIN = """<!doctype html><html><body><main>
<button id="abre">Busca tu vuelo aquí</button>
<article id="caja" style="display:none"><h2>¿Ya tienes tu Pase Anual?</h2>
<form method="post" action="/entrar">
 <label>Correo electrónico<input type="email" name="u" placeholder="Correo electrónico"></label>
 <label>Contraseña<input type="password" name="p" placeholder="Contraseña"></label>
 <button type="button">ver</button>
 <button type="submit">Busca tu vuelo aquí</button>
 {error}
</form></article>
<script>document.getElementById('abre').onclick=()=>document.getElementById('caja').style.display='block'</script>
</main></body></html>"""

BUSQUEDA = """<!doctype html><html><body><main>
<input placeholder="Origen" id="o"><input placeholder="Destino" id="d">
<ul id="lista"></ul>
<button id="b">Buscar</button>
<div id="res"></div>
<script>
const est={SJD:'Los Cabos (SJD)',GDL:'Guadalajara (GDL)',MEX:'Ciudad de México (MEX)'};
let campo=null;
for (const id of ['o','d']) document.getElementById(id).oninput=e=>{campo=e.target;
  const q=e.target.value.toUpperCase(); const ul=document.getElementById('lista'); ul.innerHTML='';
  for (const k in est) if (k.startsWith(q)) {const li=document.createElement('li'); li.setAttribute('role','option');
    li.textContent=est[k]; li.onclick=()=>{campo.value=k; ul.innerHTML='';}; ul.appendChild(li);} };
document.getElementById('b').onclick=()=>{
  const o=document.getElementById('o').value, d=document.getElementById('d').value;
  document.getElementById('res').innerHTML = (o==='SJD'&&d==='GDL')
   ? '<div>Y4 123 · 07:30 → 09:40</div><div>Y4 456 · 18:05 → 20:15</div>'
   : '<p>No hay vuelos disponibles para esta ruta.</p>'; };
</script></main></body></html>"""


class Sitio:
    def __init__(self):
        self.sesion = False
        self.intentos = 0
        sitio = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _html(self, html):
                b = html.encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

            def do_GET(self):  # noqa: N802
                self._html(BUSQUEDA if sitio.sesion else LOGIN.format(error=""))

            def do_POST(self):  # noqa: N802
                datos = parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode())
                sitio.intentos += 1
                if datos.get("u") == ["yo@ejemplo.com"] and datos.get("p") == ["secreta"]:
                    sitio.sesion = True
                    self._html(BUSQUEDA)
                else:
                    self._html(LOGIN.format(error='<p role="alert">Usuario o contraseña incorrectos</p>').replace('display:none', ''))

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_port}/"


def _cfg(tmp_path: Path, url: str, contrasena="secreta") -> Config:
    os.environ.update({"VOLARIS_URL": url, "VOLARIS_USUARIO": "yo@ejemplo.com", "VOLARIS_CONTRASENA": contrasena,
                       "DATOS": str(tmp_path), "CHROME_RUTA": CHROME})
    return Config.desde_entorno()


def test_leer_dia():
    assert leer_dia("No hay vuelos disponibles", "2026-12-18") == []
    vs = leer_dia("Y4 123 · 07:30 → 09:40\nY4 456 · 18:05 → 20:15", "2026-12-18")
    assert [(v.sale, v.llega, v.numero) for v in vs] == [("07:30", "09:40", "Y4 123"), ("18:05", "20:15", "Y4 456")]
    assert leer_dia("Algo raro que no se entiende", "2026-12-18") is None


@pytest.mark.skipif(not CHROME, reason="sin Chrome")
def test_entra_busca_y_lee(tmp_path, monkeypatch):
    monkeypatch.setattr("vuelos.volaris.Volaris._pausa", lambda *a, **k: None)
    sitio = Sitio()
    v = Volaris(_cfg(tmp_path, sitio.url))
    try:
        r = v.buscar("SJD", "GDL")
        assert sitio.intentos == 1
        assert all(len(x) == 2 for x in r.values()) and len(r) == 2
        r = v.buscar("GDL", "MEX")  # ya con sesión: no vuelve a iniciar
        assert sitio.intentos == 1 and all(x == [] for x in r.values())
    finally:
        v.cerrar()


@pytest.mark.skipif(not CHROME, reason="sin Chrome")
def test_contrasena_mala(tmp_path, monkeypatch):
    monkeypatch.setattr("vuelos.volaris.Volaris._pausa", lambda *a, **k: None)
    sitio = Sitio()
    v = Volaris(_cfg(tmp_path, sitio.url, contrasena="mala"))
    try:
        with pytest.raises(SesionCaida, match="incorrectos"):
            v.buscar("SJD", "GDL")
        assert list((tmp_path / "diagnostico").glob("*.png"))
    finally:
        v.cerrar()
