"""El corazón del servicio: revisa las rutas, decide qué es nuevo y avisa; y atiende las órdenes.

No sabe nada de navegadores ni de HTTP: recibe un buscador y un canal, así se prueba sin Volaris.
"""
from __future__ import annotations

import logging
import threading
from datetime import date, datetime, timedelta
from typing import Callable

from . import aeropuertos
from .avisos import Canal, Mensaje
from .comandos import AYUDA, interpretar
from .estado import Busqueda, Estado
from .modelos import Buscador, RutaInexistente, SesionCaida, Vuelo

log = logging.getLogger("vuelos.vigilante")

# Tras tantas vueltas seguidas sin poder entrar a Volaris se avisa una vez a quien vigila.
FALLOS_PARA_AVISAR = 3
# Revisiones seguidas sin un vuelo ya avisado para decir que ya no está disponible.
AUSENCIAS_PARA_AVISAR = 2


def _dia(fecha: str, hoy: date) -> str:
    d = date.fromisoformat(fecha)
    if d == hoy:
        return f"hoy {d:%d/%m}"
    if d == hoy + timedelta(days=1):
        return f"mañana {d:%d/%m}"
    return f"{d:%d/%m}"


class Vigilante:
    def __init__(self, estado: Estado, buscador: Buscador, canal: Canal, reloj: Callable[[], datetime]):
        self.estado = estado
        self.buscador = buscador
        self.canal = canal
        self.reloj = reloj
        self.fallos_seguidos = 0
        self.avisado_fallo = False
        self.pedir_vuelta: Callable[[], None] = lambda: None  # lo conecta el programa principal
        self.contactos: dict[str, str] = {}  # nombre → destino, de la configuración
        # Las órdenes llegan por otros hilos (Chasqui, API local) mientras el principal busca: el
        # cerrojo protege el estado, pero no se toma durante la búsqueda en el navegador.
        self.cerrojo = threading.RLock()
        # Lo que se está revisando en este momento, para que el panel lo enseñe.
        self.revisando = ""

    # --- Revisar --------------------------------------------------------------------------------

    def vuelta(self) -> None:
        """Una pasada por todas las rutas vigiladas."""
        ahora = self.reloj()
        with self.cerrojo:
            if self.estado.pausado:
                log.info("En pausa: no busco.")
                return
            self.estado.ultima_vuelta = ahora.isoformat(timespec="seconds")
            rutas = self.estado.rutas()
            if not rutas:
                log.info("Sin rutas que vigilar.")
                self.estado.guardar()
                return
        hubo_fallo = False
        for origen, destino in rutas:
            self.revisando = f"{origen} → {destino} (desde las {self.reloj():%H:%M})"
            try:
                por_fecha = self.buscador.buscar(origen, destino)
            except SesionCaida as e:
                hubo_fallo = True
                self.estado.sesion_ok = False
                self.estado.ultimo_error = str(e)
                log.warning("Sin sesión en Volaris: %s", e)
                break  # sin sesión, las demás rutas fallarían igual
            except RutaInexistente as e:
                with self.cerrojo:
                    self._ruta_inexistente(origen, destino, str(e))
                continue
            except Exception as e:  # noqa: BLE001 — una ruta con problemas no detiene a las demás
                hubo_fallo = True
                self.estado.ultimo_error = f"{origen}-{destino}: {e}"
                log.exception("Falló la búsqueda %s-%s", origen, destino)
                with self.cerrojo:
                    self._no_revisada(origen, destino, str(e), ahora)
                continue
            with self.cerrojo:
                self.estado.sesion_ok = True
                self._procesar(origen, destino, por_fecha, ahora)
        self.revisando = ""
        with self.cerrojo:
            self._seguir_fallos(hubo_fallo)
            self._olvidar_viejos(ahora.date())
            self.estado.guardar()

    def _procesar(self, origen: str, destino: str, por_fecha: dict[str, list[Vuelo]], ahora: datetime) -> None:
        resumen = ", ".join(f"{_dia(f, ahora.date())}: {len(v)}" for f, v in sorted(por_fecha.items())) or "sin datos"
        log.info("%s-%s → %s", origen, destino, resumen)
        for b in self.estado.busquedas:
            if (b.origen, b.destino) != (origen, destino):
                continue
            primera = not b.ultima_revision
            b.ultima_revision = ahora.isoformat(timespec="seconds")
            b.ultimo_resultado = resumen
            nuevos: list[Vuelo] = []
            for fecha, vuelos in por_fecha.items():
                ya = set(b.avisados.get(fecha, []))
                for v in vuelos:
                    if v.clave not in ya:
                        nuevos.append(v)
            idos = self._idos(b, por_fecha, ahora)
            if idos:
                self._avisar_idos(b, idos, ahora.date())
            if nuevos:
                self._avisar_disponibles(b, nuevos, ahora.date())
            elif primera:
                self._confirmar_inicio(b, resumen)

    def _idos(self, b: Busqueda, por_fecha: dict[str, list[Vuelo]], ahora: datetime) -> list[tuple[str, str]]:
        """(fecha, clave) de los vuelos ya avisados que dejaron de salir varias revisiones seguidas."""
        idos: list[tuple[str, str]] = []
        for fecha, vuelos in por_fecha.items():
            presentes = {v.clave for v in vuelos}
            for clave in list(b.avisados.get(fecha, [])):
                llave = f"{fecha}|{clave}"
                if clave in presentes:
                    b.faltan.pop(llave, None)
                    continue
                b.faltan[llave] = b.faltan.get(llave, 0) + 1
                if b.faltan[llave] < AUSENCIAS_PARA_AVISAR:
                    continue
                # Se olvida: si vuelve a aparecer, se avisa otra vez como nuevo.
                b.avisados[fecha].remove(clave)
                del b.faltan[llave]
                sale = clave.rsplit("@", 1)[-1]
                if fecha == ahora.date().isoformat() and sale <= f"{ahora:%H:%M}":
                    continue  # ya despegó: que no salga no es noticia
                idos.append((fecha, clave))
        return idos

    def _avisar_idos(self, b: Busqueda, idos: list[tuple[str, str]], hoy: date) -> None:
        lineas = [f"Ya no está disponible en el Pase Anual: {aeropuertos.nombre(b.origen)} → {aeropuertos.nombre(b.destino)}"]
        for fecha, clave in sorted(idos, key=lambda x: (x[0], x[1].rsplit("@", 1)[-1])):
            numero, sale = clave.rsplit("@", 1)
            vuelo = f" ({numero})" if numero != "-" else ""
            lineas.append(f"• {_dia(fecha, hoy).capitalize()}, el de las {sale}{vuelo}")
        lineas.append("Sigo vigilando y te aviso si vuelve a aparecer o sale otro.")
        for para in b.destinos():
            try:
                self.canal.enviar(para, "\n".join(lineas))
            except Exception:  # noqa: BLE001 — es informativo; no se reintenta
                log.exception("No pude avisar a %s", para)

    def _no_revisada(self, origen: str, destino: str, motivo: str, ahora: datetime) -> None:
        # Que el panel y «lista» digan que esa vuelta no se pudo, en vez de dejar el resultado viejo.
        for b in self.estado.busquedas:
            if (b.origen, b.destino) == (origen, destino):
                b.ultimo_resultado = f"no pude revisar a las {ahora:%H:%M}: {motivo}"

    def _confirmar_inicio(self, b: Busqueda, resumen: str) -> None:
        # La primera revisión de una ruta nueva se confirma aunque no haya vuelos disponibles, para saber que ya busca.
        texto = (f"Ya estoy buscando {aeropuertos.nombre(b.origen)} → {aeropuertos.nombre(b.destino)} (#{b.id}). "
                 f"Primera revisión: {resumen}. Sigo cada media hora y te escribo en cuanto aparezca un vuelo disponible.")
        for para in b.destinos():
            try:
                self.canal.enviar(para, texto)
            except Exception:  # noqa: BLE001 — es solo una confirmación
                log.exception("No pude confirmar a %s", para)

    def _avisar_disponibles(self, b: Busqueda, nuevos: list[Vuelo], hoy: date) -> None:
        lineas = [f"¡Hay vuelo disponible en el Pase Anual! {aeropuertos.nombre(b.origen)} → {aeropuertos.nombre(b.destino)}"]
        for fecha in sorted({v.fecha for v in nuevos}):
            lineas.append(f"\n{_dia(fecha, hoy).capitalize()}:")
            lineas += [f"• {v.linea()}" for v in sorted(nuevos, key=lambda x: x.sale) if v.fecha == fecha]
        lineas.append("\nReserva en paseanual.volaris.com. Sigo vigilando por si aparece otro.")
        salio = False
        for para in b.destinos():
            try:
                # Con botones: un toque para dejar de vigilar cuando ya se reservó.
                self.canal.enviar(para, "\n".join(lineas), botones=[f"Quitar {b.id}", "Sigue buscando"])
                salio = True
            except Exception:  # noqa: BLE001 — si no salió, se intenta en la siguiente vuelta
                log.exception("No pude avisar a %s", para)
        if not salio:
            return
        for v in nuevos:
            b.avisados.setdefault(v.fecha, []).append(v.clave)

    def _ruta_inexistente(self, origen: str, destino: str, motivo: str) -> None:
        # Buscar cada media hora algo que no existe no sirve: se avisa y se quita.
        for b in [b for b in self.estado.busquedas if (b.origen, b.destino) == (origen, destino)]:
            self.estado.quitar(b.para, numero=b.id)
            for para in b.destinos():
                try:
                    self.canal.enviar(para, f"Dejo de vigilar #{b.id}: {motivo}. Revisa los códigos de los aeropuertos.")
                except Exception:  # noqa: BLE001
                    log.exception("No pude avisar a %s", para)

    def _seguir_fallos(self, hubo_fallo: bool) -> None:
        if not hubo_fallo:
            if self.avisado_fallo:
                self._a_todos("Ya pude volver a entrar a Volaris. Sigo vigilando.")
            self.fallos_seguidos = 0
            self.avisado_fallo = False
            return
        self.fallos_seguidos += 1
        if self.fallos_seguidos >= FALLOS_PARA_AVISAR and not self.avisado_fallo:
            self.avisado_fallo = True
            self._a_todos(
                f"Llevo {self.fallos_seguidos} intentos sin poder revisar Volaris: {self.estado.ultimo_error}. "
                "Sigo intentando; te aviso cuando se arregle."
            )

    def _a_todos(self, texto: str) -> None:
        for para in {d for b in self.estado.busquedas for d in b.destinos()}:
            try:
                self.canal.enviar(para, texto)
            except Exception:  # noqa: BLE001
                log.exception("No pude avisar a %s", para)

    def _olvidar_viejos(self, hoy: date) -> None:
        # Lo avisado de días pasados ya no sirve; así el archivo no crece sin fin.
        for b in self.estado.busquedas:
            b.avisados = {f: c for f, c in b.avisados.items() if date.fromisoformat(f) >= hoy}
            b.faltan = {k: n for k, n in b.faltan.items() if date.fromisoformat(k.split("|", 1)[0]) >= hoy}

    # --- Órdenes ---------------------------------------------------------------------------------

    def atender(self, m: Mensaje) -> str | None:
        """La respuesta a lo que escribió la persona (None si no hay que contestar)."""
        with self.cerrojo:
            return self._atender(m)

    def _atender(self, m: Mensaje) -> str | None:
        if m.tipo == "alta":
            return "¡Hola! " + AYUDA
        if m.tipo not in ("text", "respuesta"):
            return "Por ahora solo entiendo texto. " + AYUDA.split("\n", 1)[1]
        c = interpretar(m.texto, self.contactos.keys())
        para = m.de
        if m.nombre and m.nombre != m.de:
            self.estado.adoptar(m.nombre, m.de)
        if c.error:
            return c.error
        if c.tipo == "ayuda":
            return AYUDA
        if c.tipo == "agregar":
            avisar = None
            if c.quien == "todos":
                avisar = list(dict.fromkeys(self.contactos.values())) or None
            elif c.quien:
                avisar = [self.contactos[c.quien]]
            b, nueva = self.estado.agregar(c.origen, c.destino, para, self.reloj(), avisar)
            quienes = self.nombres(b)
            ruta = f"{aeropuertos.nombre(b.origen)} → {aeropuertos.nombre(b.destino)}"
            if not nueva:
                return (f"Ya estoy vigilando {ruta} (#{b.id}); aviso a {quienes}. "
                        f"Último resultado: {b.ultimo_resultado or 'aún sin revisar'}.")
            self.pedir_vuelta()
            return (f"Listo, vigilo {ruta} (#{b.id}) y aviso a {quienes}. Reviso ahora mismo y luego cada media hora; "
                    "escribo en cuanto aparezca un vuelo disponible.")
        if c.tipo == "listar":
            return self._lista(para)
        if c.tipo == "quitar":
            quitadas = self.estado.quitar(para, c.numero, c.origen, c.destino)
            if not quitadas:
                return "No encontré esa búsqueda. " + self._lista(para)
            rutas = ", ".join(f"#{b.id} {b.origen}→{b.destino}" for b in quitadas)
            return f"Dejo de vigilar {rutas}."
        if c.tipo == "ahora":
            if not self.estado.de(para):
                return "No tienes rutas vigiladas. Escríbeme una, por ejemplo «SJD GDL»."
            self.pedir_vuelta()
            return "Reviso ahora mismo."
        if c.tipo == "estado":
            return self._estado()
        if c.tipo == "sigue":
            return "Sigo vigilando. Te escribo si aparece otro horario."
        return "No te entendí. " + AYUDA

    def nombres(self, b: Busqueda) -> str:
        """A quién avisa esa ruta, con los nombres de la configuración cuando se conocen."""
        inverso = {_llano(d): n for n, d in self.contactos.items()}
        n = [inverso.get(_llano(d), "ti" if d == b.para else d) for d in b.destinos()]
        return " y ".join(dict.fromkeys(n))

    def _lista(self, para: str) -> str:
        mias = self.estado.de(para)
        if not mias:
            return "No vigilo ninguna ruta para ti. Escríbeme una, por ejemplo «SJD GDL»."
        lineas = ["Vigilo:"]
        for b in mias:
            ultimo = f" — {b.ultimo_resultado}" if b.ultimo_resultado else " — aún sin revisar"
            lineas.append(f"#{b.id} {aeropuertos.nombre(b.origen)} → {aeropuertos.nombre(b.destino)} (aviso a {self.nombres(b)}){ultimo}")
        return "\n".join(lineas)

    def _estado(self) -> str:
        e = self.estado
        sesion = {True: "bien", False: "con problemas", None: "sin probar todavía"}[e.sesion_ok]
        t = f"Última revisión: {e.ultima_vuelta or 'ninguna'}. Sesión de Volaris: {sesion}. Rutas vigiladas: {len(e.rutas())}."
        if e.sesion_ok is False and e.ultimo_error:
            t += f"\nÚltimo error: {e.ultimo_error}"
        return t


def _llano(x: str) -> str:
    return x.replace("-", "").replace(" ", "").upper()
