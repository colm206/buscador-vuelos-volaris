from datetime import datetime

import pytest

from vuelos.avisos import Canal, Mensaje
from vuelos.comandos import interpretar
from vuelos.estado import Estado
from vuelos.modelos import SesionCaida, Vuelo
from vuelos.vigilante import FALLOS_PARA_AVISAR, Vigilante

HOY = "2026-12-17"
MANANA = "2026-12-18"


class CanalFalso(Canal):
    def __init__(self):
        self.enviados: list[tuple[str, str]] = []

    def enviar(self, para, texto, botones=None):
        self.enviados.append((para, texto))
        self.botones = botones


class BuscadorFalso:
    def __init__(self):
        self.respuestas: dict[tuple[str, str], object] = {}
        self.llamadas: list[tuple[str, str]] = []

    def buscar(self, origen, destino):
        self.llamadas.append((origen, destino))
        r = self.respuestas.get((origen, destino), {HOY: [], MANANA: []})
        if isinstance(r, Exception):
            raise r
        return r

    def cerrar(self):
        pass


@pytest.fixture
def armado(tmp_path):
    estado = Estado(tmp_path / "estado.json")
    buscador = BuscadorFalso()
    canal = CanalFalso()
    v = Vigilante(estado, buscador, canal, reloj=lambda: datetime(2026, 12, 17, 8, 0))
    return v, estado, buscador, canal


def msg(texto, de="ABC123"):
    return Mensaje(1, de, "César", "text", texto)


@pytest.mark.parametrize(
    "texto,origen,destino",
    [
        ("SJD GDL", "SJD", "GDL"),
        ("sjd-gdl", "SJD", "GDL"),
        ("de Los Cabos a Guadalajara", "SJD", "GDL"),
        ("buscar Cancún a Monterrey", "CUN", "MTY"),
        ("Tijuana > CDMX", "TIJ", "MEX"),
    ],
)
def test_entiende_rutas(texto, origen, destino):
    c = interpretar(texto)
    assert (c.tipo, c.origen, c.destino, c.error) == ("agregar", origen, destino, None)


def test_ruta_desconocida_explica():
    c = interpretar("de Narnia a GDL")
    assert c.error and "narnia" in c.error.lower()


def test_otras_ordenes():
    assert interpretar("lista").tipo == "listar"
    assert interpretar("Quitar 3").numero == 3
    assert interpretar("quitar todo").numero == 0
    assert interpretar("ahora").tipo == "ahora"
    assert interpretar("¿estado?").tipo == "estado"
    assert interpretar("hola").tipo == "ayuda"


def test_agregar_y_avisar_una_sola_vez(armado):
    v, estado, buscador, canal = armado
    llamadas = []
    v.pedir_vuelta = lambda: llamadas.append(1)
    r = v.atender(msg("SJD GDL"))
    assert "#1" in r and llamadas == [1]

    v.vuelta()
    # Sin vuelos solo llega, una vez, la confirmación de que ya busca.
    assert len(canal.enviados) == 1 and "Ya estoy buscando" in canal.enviados[0][1]
    v.vuelta()
    assert len(canal.enviados) == 1  # en las siguientes vueltas sin vuelos no se molesta
    canal.enviados.clear()

    buscador.respuestas[("SJD", "GDL")] = {HOY: [], MANANA: [Vuelo(MANANA, "07:30", "09:40", "Y4 123")]}
    v.vuelta()
    assert len(canal.enviados) == 1
    para, texto = canal.enviados[0]
    assert para == "ABC123" and "07:30" in texto and "Mañana" in texto

    v.vuelta()  # el mismo vuelo sigue ahí: no se repite el aviso
    assert len(canal.enviados) == 1

    buscador.respuestas[("SJD", "GDL")] = {HOY: [], MANANA: [Vuelo(MANANA, "07:30", "09:40", "Y4 123"), Vuelo(MANANA, "18:00")]}
    v.vuelta()  # uno nuevo: se avisa solo de ese
    assert len(canal.enviados) == 2 and "18:00" in canal.enviados[1][1] and "07:30" not in canal.enviados[1][1]


def test_una_ruta_se_busca_una_vez_aunque_la_pidan_dos(armado):
    v, estado, buscador, canal = armado
    v.atender(msg("SJD GDL", de="A"))
    v.atender(msg("SJD GDL", de="B"))
    buscador.respuestas[("SJD", "GDL")] = {HOY: [Vuelo(HOY, "20:00")], MANANA: []}
    v.vuelta()
    assert buscador.llamadas == [("SJD", "GDL")]
    assert sorted(p for p, _ in canal.enviados) == ["A", "B"]


def test_quitar_y_lista_por_persona(armado):
    v, estado, *_ = armado
    v.atender(msg("SJD GDL", de="A"))
    v.atender(msg("GDL SJD", de="B"))
    assert "GDL" in v.atender(msg("lista", de="A")) and "#2" not in v.atender(msg("lista", de="A"))
    assert "No encontré" in v.atender(msg("quitar 2", de="A"))  # no es suya
    assert "Dejo de vigilar" in v.atender(msg("quitar 1", de="A"))
    assert [b.id for b in estado.busquedas] == [2]


def test_sobrevive_reinicio(armado, tmp_path):
    v, estado, buscador, canal = armado
    v.atender(msg("SJD GDL"))
    buscador.respuestas[("SJD", "GDL")] = {HOY: [Vuelo(HOY, "20:00")], MANANA: []}
    v.vuelta()
    otro = Vigilante(Estado(tmp_path / "estado.json"), buscador, canal, reloj=v.reloj)
    otro.vuelta()
    assert len(canal.enviados) == 1  # lo avisado se recuerda


def test_avisa_fallos_de_sesion_una_vez_y_la_recuperacion(armado):
    v, estado, buscador, canal = armado
    v.atender(msg("SJD GDL"))
    buscador.respuestas[("SJD", "GDL")] = SesionCaida("contraseña rechazada")
    for _ in range(FALLOS_PARA_AVISAR + 2):
        v.vuelta()
    assert len(canal.enviados) == 1 and "contraseña rechazada" in canal.enviados[0][1]
    buscador.respuestas[("SJD", "GDL")] = {HOY: [], MANANA: []}
    v.vuelta()
    textos = [t for _, t in canal.enviados[1:]]
    assert any("volver a entrar" in t for t in textos) and any("Ya estoy buscando" in t for t in textos)


def test_olvida_dias_pasados(armado):
    v, estado, buscador, canal = armado
    v.atender(msg("SJD GDL"))
    estado.busquedas[0].avisados = {"2026-12-10": ["x"], HOY: ["y"]}
    v.vuelta()
    assert list(estado.busquedas[0].avisados) == [HOY]


def test_ruta_inexistente_se_quita_y_avisa(armado):
    from vuelos.modelos import RutaInexistente
    v, estado, buscador, canal = armado
    v.atender(msg("SJD XXX"))
    buscador.respuestas[("SJD", "XXX")] = RutaInexistente("el Pase Anual no ofrece la ruta SJD→XXX")
    v.vuelta()
    assert estado.busquedas == [] and "Dejo de vigilar" in canal.enviados[0][1]


def test_aviso_trae_botones_y_quitar_con_un_toque(armado):
    v, estado, buscador, canal = armado
    v.atender(msg("SJD GDL"))
    buscador.respuestas[("SJD", "GDL")] = {HOY: [Vuelo(HOY, "20:00")], MANANA: []}
    v.vuelta()
    assert canal.botones == ["Quitar 1", "Sigue buscando"]
    assert "Sigo vigilando" in v.atender(Mensaje(2, "ABC123", "César", "respuesta", "Sigue buscando"))
    assert "Dejo de vigilar" in v.atender(Mensaje(3, "ABC123", "César", "respuesta", "Quitar 1"))
    assert estado.busquedas == []


def test_rutas_de_arranque_pasan_a_la_serie_de_quien_escribe(armado):
    v, estado, *_ = armado
    from datetime import datetime as dt
    estado.agregar("SJD", "GDL", "Cesar", dt(2026, 12, 17))
    r = v.atender(Mensaje(1, "ABC123", "César", "text", "lista"))
    assert "SJD" in r and estado.busquedas[0].para == "ABC123"


def test_serie_con_guiones():
    from vuelos.avisos import serie_con_guiones
    assert serie_con_guiones("80E434A9873D") == "80E4-34A9-873D"
    assert serie_con_guiones("80e4 34a9 873d") == "80E4-34A9-873D"
    assert serie_con_guiones("80E4-34A9-873D") == "80E4-34A9-873D"
    assert serie_con_guiones("Cesar") == "Cesar"


def test_ha_manda_serie_con_guiones(monkeypatch):
    from vuelos import avisos
    mandado = {}
    monkeypatch.setattr(avisos, "_http", lambda metodo, url, cab, cuerpo=None, **k: mandado.update(cuerpo))
    avisos.HomeAssistant("http://ha", "t", "80E434A9873D").enviar("", "hola", botones=["Quitar 1"])
    assert mandado == {"para": "80E4-34A9-873D", "mensaje": "hola"}


def test_migracion_olvida_avisos_a_serie_suelta(tmp_path):
    import json as _json
    from vuelos.estado import Estado
    archivo = tmp_path / "estado.json"
    archivo.write_text(_json.dumps({"busquedas": [
        {"id": 1, "origen": "SJD", "destino": "GDL", "para": "80E434A9873D", "creada": "x", "avisados": {"2026-12-20": ["a"]}},
        {"id": 2, "origen": "SJD", "destino": "GDL", "para": "Cesar", "creada": "x", "avisados": {"2026-12-20": ["a"]}},
    ]}))
    e = Estado(archivo)
    assert e.busquedas[0].avisados == {} and e.busquedas[1].avisados == {"2026-12-20": ["a"]}
    e.busquedas[0].avisados = {"2026-12-20": ["b"]}
    e.guardar()
    assert Estado(archivo).busquedas[0].avisados == {"2026-12-20": ["b"]}  # solo una vez


def test_en_pausa_no_busca(tmp_path):
    from datetime import datetime as _dt
    from vuelos.estado import Estado
    from vuelos.vigilante import Vigilante

    class B:
        llamadas = 0

        def buscar(self, o, d):
            B.llamadas += 1
            return {}

    class C:
        nombre = "x"
        recibe = False

        def enviar(self, *a, **k):
            pass

    e = Estado(tmp_path / "e.json")
    e.agregar("SJD", "GDL", "Cesar", _dt(2026, 12, 19))
    e.pausado = True
    v = Vigilante(e, B(), C(), reloj=lambda: _dt(2026, 12, 19, 8))
    v.vuelta()
    assert B.llamadas == 0
    e.pausado = False
    v.vuelta()
    assert B.llamadas == 1


def test_leer_contactos():
    from vuelos.config import leer_contactos
    assert leer_contactos("César=80E4-34A9-873D, Dany", "80E434A9873D") == {"César": "80E4-34A9-873D", "Dany": "Dany"}
    assert leer_contactos("Dany", "80E434A9873D") == {"80E434A9873D": "80E434A9873D", "Dany": "Dany"}
    assert leer_contactos("", "Cesar") == {"Cesar": "Cesar"}


def test_avisa_a_los_dos_y_por_chat(tmp_path):
    from datetime import datetime as _dt
    from vuelos.avisos import Mensaje
    from vuelos.estado import Estado
    from vuelos.modelos import Vuelo
    from vuelos.vigilante import Vigilante

    enviados = []

    class C:
        nombre = "x"
        recibe = False

        def enviar(self, para, texto, botones=None):
            enviados.append(para)

    class B:
        def buscar(self, o, d):
            return {"2026-12-20": [Vuelo("2026-12-20", "11:15", "13:47", "Y4 1145")]}

    e = Estado(tmp_path / "e.json")
    v = Vigilante(e, B(), C(), reloj=lambda: _dt(2026, 12, 19, 8))
    v.contactos = {"César": "80E4-34A9-873D", "Dany": "Dany"}
    r = v.atender(Mensaje(1, "80E434A9873D", "Cesar", "text", "SJD GDL los dos"))
    assert "César y Dany" in r
    v.vuelta()
    assert sorted(enviados) == ["80E4-34A9-873D", "Dany"]
    # Cambiar a solo Dany por chat: misma ruta, otro destinatario.
    r = v.atender(Mensaje(2, "80E434A9873D", "Cesar", "text", "SJD GDL para dany"))
    assert e.busquedas[0].avisar == ["Dany"] and "aviso a Dany" in r
    assert "(aviso a Dany)" in v.atender(Mensaje(3, "80E434A9873D", "Cesar", "text", "lista"))


def test_fallo_de_ruta_se_ve_en_el_resultado(armado):
    v, estado, buscador, canal = armado
    v.atender(msg("SJD GDL"))
    buscador.respuestas[("SJD", "GDL")] = RuntimeError("la página no dio los vuelos")
    v.vuelta()
    assert "no pude revisar" in estado.busquedas[0].ultimo_resultado
    assert v.revisando == ""


def test_avisa_cuando_un_vuelo_avisado_ya_no_esta(armado):
    v, estado, buscador, canal = armado
    v.atender(msg("SJD GDL"))
    vuelo = Vuelo(MANANA, "17:01", "19:33", "Y4 1147")
    buscador.respuestas[("SJD", "GDL")] = {HOY: [], MANANA: [vuelo]}
    v.vuelta()
    canal.enviados.clear()

    buscador.respuestas[("SJD", "GDL")] = {HOY: [], MANANA: []}
    v.vuelta()
    assert canal.enviados == []  # una sola revisión sin él puede ser una mala lectura
    v.vuelta()
    assert len(canal.enviados) == 1
    texto = canal.enviados[0][1]
    assert "Ya no está disponible" in texto and "17:01" in texto and "Y4 1147" in texto
    v.vuelta()
    assert len(canal.enviados) == 1  # no se repite

    buscador.respuestas[("SJD", "GDL")] = {HOY: [], MANANA: [vuelo]}
    v.vuelta()  # si vuelve, se avisa otra vez como disponible
    assert len(canal.enviados) == 2 and "Hay vuelo disponible" in canal.enviados[1][1]


def test_un_hueco_de_una_revision_no_avisa(armado):
    v, estado, buscador, canal = armado
    v.atender(msg("SJD GDL"))
    vuelo = Vuelo(MANANA, "17:01", "19:33", "Y4 1147")
    con, sin = {HOY: [], MANANA: [vuelo]}, {HOY: [], MANANA: []}
    for r in (con, sin, con, sin, con):
        buscador.respuestas[("SJD", "GDL")] = r
        v.vuelta()
    assert len(canal.enviados) == 1  # solo el primer aviso de disponible


def test_no_avisa_ido_si_ya_despego(armado):
    v, estado, buscador, canal = armado
    v.atender(msg("SJD GDL"))
    buscador.respuestas[("SJD", "GDL")] = {HOY: [Vuelo(HOY, "07:00", "09:00", "Y4 1")], MANANA: []}
    v.vuelta()
    buscador.respuestas[("SJD", "GDL")] = {HOY: [], MANANA: []}
    v.vuelta()
    v.vuelta()
    assert len(canal.enviados) == 1  # las 8:00 ya pasaron de las 7:00
