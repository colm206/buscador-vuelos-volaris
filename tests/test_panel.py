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

    contactos = {"César": "80E4-34A9-873D", "Dany <3": "Dany"}

    def reloj(self):
        return datetime(2026, 12, 19, 8)

    def nombres(self, b):
        inv = {d: n for n, d in self.contactos.items()}
        return " y ".join(inv.get(d, d) for d in b.destinos())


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
        html = urllib.request.urlopen(base).read().decode()
        assert 'value="César" checked' in html and "Dany &lt;3" in html  # casillas, escapadas

        html = _post(base + "agregar", "origen=gdl&destino=Los+Cabos&avisar=César&avisar=Dany+<3".encode())
        nueva = e.busquedas[-1]
        assert (nueva.origen, nueva.destino, nueva.avisar) == ("GDL", "SJD", ["80E4-34A9-873D", "Dany"])
        assert "aviso a César y Dany &lt;3" in html  # la respuesta se enseña una vez, escapada
        assert "Listo, vigilo" not in urllib.request.urlopen(base).read().decode()

        # Otra vez la misma ruta con otras casillas: cambia a quién avisa, no se duplica.
        _post(base + "agregar", "origen=GDL&destino=SJD&avisar=Dany+<3".encode())
        assert len(e.busquedas) == 2 and e.busquedas[-1].avisar == ["Dany"]
        assert "Marca al menos" in _post(base + "agregar", b"origen=GDL&destino=SJD")

        pedidas = v.pedidas
        html = _post(base + "pausar")
        assert e.pausado and "en pausa" in html and "Reanudar búsqueda" in html
        assert Estado(tmp_path / "estado.json").pausado  # se guarda
        _post(base + "reanudar")
        assert not e.pausado and v.pedidas == pedidas + 1

        _post(base + "quitar", f"id={b.id}".encode())
        assert [x.id for x in e.busquedas] == [nueva.id]
    finally:
        srv.shutdown()
