"""El panel de Home Assistant: enseña el estado y escapa lo que viene de fuera."""
import threading
import urllib.error
import urllib.request
from datetime import datetime

from vuelos.estado import Estado
from vuelos.panel import arrancar, pagina


class _Vig:
    def __init__(self, estado):
        self.estado = estado
        self.cerrojo = threading.RLock()
        self.pedidas = 0
        self.ordenes = []

    def pedir_vuelta(self):
        self.pedidas += 1

    def atender(self, m):
        self.ordenes.append((m.de, m.texto))
        return "Listo, vigilo <SJD>."


def test_pagina_y_escapado(tmp_path):
    e = Estado(tmp_path / "estado.json")
    e.agregar("SJD", "GDL", "<script>x</script>", datetime(2026, 12, 19))
    e.ultimo_error = "SJD-GDL: <b>timeout</b>"
    e.sesion_ok = True
    html = pagina(_Vig(e), tmp_path / "diag")
    assert "SJD → GDL" in html and "bien" in html
    assert "<script>x</script>" not in html and "&lt;script&gt;" in html
    assert "<b>timeout</b>" not in html


def test_servidor(tmp_path):
    e = Estado(tmp_path / "estado.json")
    diag = tmp_path / "diag"
    diag.mkdir()
    (diag / "20261219-002815-fallo.png").write_bytes(b"\x89PNG")
    (diag / "20261219-002815-fallo.html").write_text("<script>alert(1)</script>")
    v = _Vig(e)
    srv = arrancar(0, v, diag, solo_ingress=False)
    base = f"http://127.0.0.1:{srv.server_port}/"
    try:
        cuerpo = urllib.request.urlopen(base).read().decode()
        assert "20261219-002815-fallo.png" in cuerpo
        r = urllib.request.urlopen(base + "diag/20261219-002815-fallo.png")
        assert r.headers["Content-Type"] == "image/png"
        r = urllib.request.urlopen(base + "diag/20261219-002815-fallo.html")
        assert r.headers["Content-Type"].startswith("text/plain")
        for malo in ("diag/../estado.json", "diag/estado.json", "otra"):
            try:
                urllib.request.urlopen(base + malo)
                raise AssertionError(malo)
            except urllib.error.HTTPError as err:
                assert err.code == 404
        req = urllib.request.Request(base + "ahora", data=b"", method="POST")
        urllib.request.urlopen(req)
        assert v.pedidas == 1
    finally:
        srv.shutdown()


def test_solo_ingress(tmp_path):
    srv = arrancar(0, _Vig(Estado(tmp_path / "e.json")), tmp_path, solo_ingress=True)
    try:
        urllib.request.urlopen(f"http://127.0.0.1:{srv.server_port}/")
        raise AssertionError("debía rechazar")
    except urllib.error.HTTPError as err:
        assert err.code == 403
    finally:
        srv.shutdown()


def _post(url, datos=b""):
    req = urllib.request.Request(url, data=datos, method="POST",
                                 headers={"Content-Type": "application/x-www-form-urlencoded"})
    return urllib.request.urlopen(req).read().decode()


def test_rutas_y_pausa_desde_el_panel(tmp_path):
    e = Estado(tmp_path / "estado.json")
    b, _ = e.agregar("SJD", "GDL", "80E434A9873D", datetime(2026, 12, 19))
    v = _Vig(e)
    srv = arrancar(0, v, tmp_path / "diag", solo_ingress=False, avisar_a="80E434A9873D")
    base = f"http://127.0.0.1:{srv.server_port}/"
    try:
        html = _post(base + "agregar", b"origen=gdl&destino=Los+Cabos")
        assert v.ordenes == [("80E434A9873D", "de gdl a Los Cabos")]
        assert "Listo, vigilo &lt;SJD&gt;." in html  # la respuesta se enseña una vez, escapada
        assert "Listo, vigilo" not in urllib.request.urlopen(base).read().decode()

        html = _post(base + "pausar")
        assert e.pausado and "en pausa" in html and "Reanudar búsqueda" in html
        assert Estado(tmp_path / "estado.json").pausado  # se guarda
        _post(base + "reanudar")
        assert not e.pausado and v.pedidas == 1

        _post(base + "quitar", f"id={b.id}".encode())
        assert e.busquedas == []
    finally:
        srv.shutdown()
