"""Pruebas del manejo de la página contra una imitación local del Pase Anual.

La imitación copia lo visto en la página real con sesión (2026-12-17): formulario de inicio de
sesión dentro de «Busca tu vuelo aquí», selector Nacional/Internacional, autocompletar con
`li[role=option]`, carrusel de fechas con clases Caravelo y respuestas de `/json/availability/`
(200 con `flightsOutbound`, o 400 `error.availability` cuando no hay vuelos).

Necesitan un Chrome o Chromium: CHROME_RUTA, google-chrome o el de Playwright. Sin él, se saltan.
"""
import json
import os
import shutil
import threading
from datetime import date, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs

import pytest

from vuelos.config import Config
from vuelos.modelos import RutaInexistente, SesionCaida
from vuelos.volaris import Volaris, fecha_de_carrusel, leer_disponibilidad

CHROME = os.environ.get("CHROME_RUTA") or shutil.which("google-chrome") or ""
HOY = date.today()
MANANA = HOY + timedelta(days=1)
MES = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]
DIA = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]

PORTADA = """<!doctype html><html><body><main>
<button id="abre">Busca tu vuelo aquí</button>
<article id="caja" style="display:{vis}"><h2>¿Ya tienes tu Pase Anual?</h2>
<form method="post" action="/y4/subscriptions/vplus/login">
 <input type="email" name="u" placeholder="Correo electrónico">
 <input type="password" name="p" placeholder="Contraseña">
 <button type="button">ver</button>
 <button type="submit">Busca tu vuelo aquí</button>
 {error}
</form></article>
<script>document.getElementById('abre').onclick=()=>document.getElementById('caja').style.display='block'</script>
</main></body></html>"""

BUSQUEDA = """<!doctype html><html><body><main>
<form onsubmit="return false">
<label class="CvoToggleButton-label is-selected"><p>Nacional</p><input type="radio" name="t" value="DOM"></label>
<label class="CvoToggleButton-label"><p>Internacional</p><input type="radio" name="t" value="INT"></label>
<div><input name="CvoSearchLastMinute-origin" role="combobox"><ul id="l1" role="listbox"></ul></div>
<div><input name="CvoSearchLastMinute-destination" role="combobox"><ul id="l2" role="listbox"></ul></div>
<button type="submit" class="CvoSearchLastMinute-submit button">Buscar vuelos</button>
</form>
<div id="carrusel"></div><div id="res"></div>
<script>
const EST={DOM:{SJD:'Los Cabos (SJD)',GDL:'Guadalajara (GDL)',MEX:'Cd. México (AICM) (MEX)',MXL:'Mexicali (MXL)'},INT:{SJD:'Los Cabos (SJD)',LAX:'Los Ángeles (LAX)'}};
const FECHAS=__FECHAS__;
let modo='DOM';
document.querySelectorAll('label.CvoToggleButton-label').forEach(l=>l.onclick=()=>{
  document.querySelectorAll('label.CvoToggleButton-label').forEach(x=>x.classList.remove('is-selected'));
  l.classList.add('is-selected'); modo=l.querySelector('input').value;});
for (const [n,lid] of [['origin','l1'],['destination','l2']]) {
  const inp=document.querySelector(`input[name="CvoSearchLastMinute-${n}"]`); const ul=document.getElementById(lid);
  inp.oninput=()=>{ul.innerHTML=''; const q=inp.value.toUpperCase();
    for (const k in EST[modo]) if (EST[modo][k].toUpperCase().includes(q)) {
      const li=document.createElement('li'); li.setAttribute('role','option'); li.textContent=' '+EST[modo][k]+' ';
      li.onclick=()=>{inp.value=EST[modo][k]; inp.dataset.k=k; ul.innerHTML='';}; ul.appendChild(li);}};
}
async function pedir(f){
  const o=document.querySelector('input[name="CvoSearchLastMinute-origin"]').dataset.k;
  const d=document.querySelector('input[name="CvoSearchLastMinute-destination"]').dataset.k;
  const r=await fetch('/y4/subscriptions/vplus/json/availability/abc',{method:'POST',body:JSON.stringify({o,d,f})});
  document.getElementById('res').textContent = r.status==200 ? 'vuelos' : 'Lo sentimos, no se han encontrado vuelos';
}
// Como la página real del 2026-12-20: pinta los vuelos de la fecha elegida sin pedir el JSON.
function pintar(iso){
  const res=document.getElementById('res'); res.innerHTML='';
  const vs=(VUELOS_DOM[iso]||[]);
  if(!vs.length){res.textContent='Lo sentimos, no se han encontrado vuelos';return;}
  for(const v of vs){const a=document.createElement('article');a.className='CvoCollapsibleDirectFlightRow mb-5';
    a.innerHTML=`<span class="CvoCollapsibleDirectFlightRow-hour">${v[0]}</span><span class="CvoCollapsibleDirectFlightRow-hour">${v[1]}</span>`+
      `<span class="CvoCollapsibleDirectFlightRow-flightCode">${v[2]}</span><span class="CvoCollapsibleDirectFlightRow-totalPrice">655.00</span>`;
    res.appendChild(a);}
}
const VUELOS_DOM=__VUELOS_DOM__;
document.querySelector('.CvoSearchLastMinute-submit').onclick=()=>{
  const c=document.getElementById('carrusel'); c.innerHTML='';
  for (const f of FECHAS) { const div=document.createElement('div');
    div.className='CvoCarouselSlider-slide is-7 '+(f.activa?'':'CvoFlightDateSelector-disabled ')+(f.elegida?'CvoFlightDateSelector-selectedDate is-selected':'');
    div.innerHTML='<div><p>'+f.texto+'</p></div>';
    if (f.activa) div.onclick=()=>{document.querySelectorAll('.CvoFlightDateSelector-selectedDate').forEach(x=>x.classList.remove('CvoFlightDateSelector-selectedDate')); div.classList.add('CvoFlightDateSelector-selectedDate'); pedir(f.iso);};
    c.appendChild(div);}
  if (__JSON_INICIAL__) pedir(FECHAS.find(f=>f.elegida).iso);
  else if (__PINTA_SIN_JSON__) pintar(FECHAS.find(f=>f.elegida).iso);
  else document.getElementById('res').textContent='Cargando';
};
</script></main></body></html>"""


def _texto(d: date) -> str:
    return f"{DIA[d.weekday()]} <br> {MES[d.month - 1]} {d.day:02d}, {d.year}"


def _fechas() -> str:
    fs = []
    for i in range(-3, 5):
        d = HOY + timedelta(days=i)
        fs.append({"texto": _texto(d), "iso": d.isoformat(), "activa": i in (0, 1), "elegida": i == 1})
    return json.dumps(fs, ensure_ascii=False)


def _vuelo(dia: date, sale: str, llega: str, n: str, s12: str, l12: str) -> dict:
    return {"departure": s12, "arrival": l12, "departureDateIso": dia.isoformat(),
            "departureDateTimeIso": f"{dia} {sale}:00", "arrivalDateTimeIso": f"{dia} {llega}:00",
            "flightCode": n, "currency": "MXN", "totalPrice": "655.00", "stops": "Sin escalas"}


class Sitio:
    """Imitación del Pase Anual. SJD→GDL: hoy nada, mañana dos vuelos."""

    def __init__(self, json_inicial=True, pinta_sin_json=False):
        self.logins = 0
        self.consultas = []
        sitio = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _enviar(self, codigo, cuerpo, tipo="text/html; charset=utf-8", extra=None):
                b = cuerpo.encode()
                self.send_response(codigo)
                self.send_header("Content-Type", tipo)
                self.send_header("Content-Length", str(len(b)))
                for k, v in (extra or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(b)

            def _sesion(self):
                return "sesion=1" in (self.headers.get("Cookie") or "")

            def do_GET(self):  # noqa: N802
                if self.path.startswith("/y4/subscriptions/vplus/availability"):
                    if not self._sesion():
                        return self._enviar(302, "", extra={"Location": "/y4/subscriptions/vplus"})
                    return self._enviar(200, BUSQUEDA.replace("__FECHAS__", _fechas()).replace("__JSON_INICIAL__", "true" if json_inicial else "false")
                                         .replace("__PINTA_SIN_JSON__", "true" if pinta_sin_json else "false")
                                         .replace("__VUELOS_DOM__", json.dumps({MANANA.isoformat(): [["5:01 pm", "7:33 pm", "Y41147"]]})))
                self._enviar(200, PORTADA.format(vis="none", error=""))

            def do_POST(self):  # noqa: N802
                cuerpo = self.rfile.read(int(self.headers.get("Content-Length", 0))).decode()
                if self.path.endswith("/login"):
                    sitio.logins += 1
                    d = parse_qs(cuerpo)
                    if d.get("u") == ["yo@ejemplo.com"] and d.get("p") == ["secreta"]:
                        return self._enviar(302, "", extra={"Location": "/y4/subscriptions/vplus/availability", "Set-Cookie": "sesion=1; Path=/"})
                    return self._enviar(200, PORTADA.format(vis="block", error='<p role="alert">Usuario o contraseña incorrectos</p>'))
                if "/json/availability/" in self.path:
                    q = json.loads(cuerpo)
                    sitio.consultas.append((q["o"], q["d"], q["f"]))
                    if (q["o"], q["d"], q["f"]) == ("SJD", "GDL", MANANA.isoformat()):
                        vuelos = [_vuelo(MANANA, "11:15", "13:47", "Y41145", "11:15 am", "1:47 pm"),
                                  _vuelo(MANANA, "17:18", "19:50", "Y41147", "5:18 pm", "7:50 pm")]
                        return self._enviar(200, json.dumps({"flightsOutbound": vuelos, "flightsInbound": []}), "application/json")
                    return self._enviar(400, '{"code":"error.availability","message":"error.availability"}', "application/json")
                self._enviar(404, "")

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_port}/y4/subscriptions/vplus"


def _cfg(tmp_path: Path, url: str, contrasena="secreta") -> Config:
    os.environ.update({"VOLARIS_URL": url, "VOLARIS_USUARIO": "yo@ejemplo.com", "VOLARIS_CONTRASENA": contrasena,
                       "DATOS": str(tmp_path), "CHROME_RUTA": CHROME})
    return Config.desde_entorno()


# --- Lectura (sin navegador) ---------------------------------------------------------------------

def test_fecha_de_carrusel():
    assert fecha_de_carrusel("viernes \n dic 18, 2026") == "2026-12-18"
    assert fecha_de_carrusel("miércoles dic 09, 2026") == "2026-12-09"
    assert fecha_de_carrusel("lo que sea") is None


def test_leer_disponibilidad_real():
    # Respuesta copiada de la página real (2026-12-17), recortada.
    cuerpo = json.dumps({"flightsOutbound": [{"departure": "11:15 am", "arrival": "1:47 pm", "departureDateIso": "2026-12-18",
        "departureDateTimeIso": "2026-12-18 11:15:00", "arrivalDateIso": None, "arrivalDateTimeIso": "2026-12-18 13:47:00",
        "flightCode": "Y41145", "currency": "MXN", "totalPrice": "655.00"}], "flightsInbound": []})
    [v] = leer_disponibilidad(200, cuerpo, "2026-12-18")
    assert (v.fecha, v.sale, v.llega, v.numero) == ("2026-12-18", "11:15", "13:47", "Y4 1145")
    assert leer_disponibilidad(400, '{"code":"error.availability","message":"error.availability"}', "2026-12-17") == []
    with pytest.raises(RuntimeError):
        leer_disponibilidad(500, '{"code":"otra"}', "2026-12-17")


def test_horas_12h_sin_iso():
    cuerpo = json.dumps({"flightsOutbound": [{"departure": "12:05 am", "arrival": "1:47 pm", "flightCode": "Y4900"}]})
    [v] = leer_disponibilidad(200, cuerpo, "2026-12-18")
    assert (v.sale, v.llega) == ("00:05", "13:47")


# --- Con navegador -------------------------------------------------------------------------------

@pytest.fixture
def sin_pausas(monkeypatch):
    monkeypatch.setattr("vuelos.volaris.Volaris._pausa", lambda *a, **k: None)


@pytest.mark.skipif(not CHROME, reason="sin Chrome")
def test_entra_busca_y_lee(tmp_path, sin_pausas):
    sitio = Sitio()
    v = Volaris(_cfg(tmp_path, sitio.url))
    try:
        r = v.buscar("SJD", "GDL")
        assert sitio.logins == 1
        assert r[HOY.isoformat()] == []
        assert [(x.sale, x.numero) for x in r[MANANA.isoformat()]] == [("11:15", "Y4 1145"), ("17:18", "Y4 1147")]
        # Solo se consultan las fechas activas; las grises no.
        assert sorted(f for *_, f in sitio.consultas) == sorted([HOY.isoformat(), MANANA.isoformat()])

        r = v.buscar("GDL", "MEX")  # ya con sesión: no vuelve a iniciar
        assert sitio.logins == 1 and all(x == [] for x in r.values())
    finally:
        v.cerrar()


@pytest.mark.skipif(not CHROME, reason="sin Chrome")
def test_internacional_y_ruta_inexistente(tmp_path, sin_pausas):
    sitio = Sitio()
    v = Volaris(_cfg(tmp_path, sitio.url))
    try:
        r = v.buscar("SJD", "LAX")  # cambia a Internacional solo
        assert set(r) == {HOY.isoformat(), MANANA.isoformat()}
        with pytest.raises(RutaInexistente):
            v.buscar("SJD", "XXX")
    finally:
        v.cerrar()


@pytest.mark.skipif(not CHROME, reason="sin Chrome")
def test_contrasena_mala(tmp_path, sin_pausas):
    sitio = Sitio()
    v = Volaris(_cfg(tmp_path, sitio.url, contrasena="mala"))
    try:
        with pytest.raises(SesionCaida, match="incorrectos"):
            v.buscar("SJD", "GDL")
        assert list((tmp_path / "diagnostico").glob("*.png"))
    finally:
        v.cerrar()


@pytest.mark.skipif(not CHROME, reason="sin Chrome")
def test_sin_json_al_buscar(tmp_path, sin_pausas, monkeypatch):
    # Si «Buscar vuelos» no pide los vuelos de la fecha elegida, se vuelve a tocar esa fecha.
    monkeypatch.setattr("vuelos.volaris.Volaris._esperar_disponibilidad",
                        lambda self, accion, segundos=45: _espera_corta(self, accion))
    sitio = Sitio(json_inicial=False)
    v = Volaris(_cfg(tmp_path, sitio.url))
    try:
        r = v.buscar("SJD", "GDL")
        assert [x.numero for x in r[MANANA.isoformat()]] == ["Y4 1145", "Y4 1147"]
        assert r[HOY.isoformat()] == []
    finally:
        v.cerrar()


_original = Volaris._esperar_disponibilidad


def _espera_corta(self, accion):
    return _original(self, accion, segundos=3)


@pytest.mark.skipif(not CHROME, reason="sin Chrome")
def test_vuelos_pintados_sin_json(tmp_path, sin_pausas, monkeypatch):
    # La página enseña el vuelo de la fecha elegida sin pedir /json/availability/: se lee de la tarjeta.
    monkeypatch.setattr("vuelos.volaris.Volaris._esperar_disponibilidad",
                        lambda self, accion, segundos=45: _espera_corta(self, accion))
    sitio = Sitio(json_inicial=False, pinta_sin_json=True)
    v = Volaris(_cfg(tmp_path, sitio.url))
    try:
        r = v.buscar("SJD", "GDL")
        [x] = r[MANANA.isoformat()]
        assert (x.sale, x.llega, x.numero, x.detalle) == ("17:01", "19:33", "Y4 1147", "pagas $655.00 MXN")
    finally:
        v.cerrar()


def test_vuelos_de_tarjetas():
    from vuelos.volaris import vuelos_de_tarjetas
    [x] = vuelos_de_tarjetas([{"horas": ["5:01 pm", "7:33 pm"], "codigo": "Y41147", "precio": "655.00", "moneda": "MXN"}, {"horas": []}], "2026-12-20")
    assert (x.fecha, x.sale, x.llega, x.numero) == ("2026-12-20", "17:01", "19:33", "Y4 1147")
