"""Lo que se le puede escribir al buscador por Chasqui, en español y sin formato fijo."""
from __future__ import annotations

import re
from dataclasses import dataclass

from . import aeropuertos


@dataclass(frozen=True)
class Comando:
    tipo: str  # agregar, listar, quitar, ahora, estado, sigue, ayuda, desconocido
    origen: str | None = None
    destino: str | None = None
    numero: int | None = None  # para quitar; 0 = todas
    error: str | None = None
    quien: str | None = None  # a quién avisar de esa ruta: un nombre de contacto o «todos»


AYUDA = (
    "Busco vuelos del Pase Anual Volaris y te aviso en cuanto aparece uno. Escríbeme:\n"
    "• «SJD GDL» o «de Los Cabos a Guadalajara»: empiezo a vigilar esa ruta (hoy y mañana).\n"
    "• «SJD GDL los dos» o «SJD GDL para Dany»: además aviso a esa persona (o a todos).\n"
    "• «lista»: las rutas que estoy vigilando.\n"
    "• «quitar 2» o «quitar todo»: dejo de vigilar.\n"
    "• «ahora»: reviso en este momento sin esperar a la siguiente vuelta.\n"
    "• «estado»: cuándo revisé por última vez y si la sesión de Volaris está bien."
)

_PALABRAS_AGREGAR = r"(?:buscar|busca|busqueda|vigila|vigilar|vuelo|vuelos|ruta|nueva)"


def _limpio(texto: str) -> str:
    return aeropuertos.normalizar(texto).strip(" .!¡?¿")


def _quien(t: str, contactos) -> tuple[str, str | None]:
    """Separa «… los dos» o «… para Dany» del final de una ruta."""
    m = re.fullmatch(r"(.+?)\s+(?:para\s+|a\s+)?(?:los dos|las dos|ambos|ambas|todos)", t)
    if m:
        return m.group(1), "todos"
    for nombre in sorted(contactos, key=len, reverse=True):
        n = aeropuertos.normalizar(nombre)
        m = re.fullmatch(rf"(.+?)\s+(?:para|a)\s+{re.escape(n)}", t)
        if n and m:
            return m.group(1), nombre
    return t, None


def interpretar(texto: str, contactos=()) -> Comando:
    t = _limpio(texto)
    if not t:
        return Comando("ayuda")

    if t in {"ayuda", "?", "hola", "menu", "help", "inicio", "que haces"}:
        return Comando("ayuda")
    if t in {"lista", "listar", "mis busquedas", "busquedas", "rutas", "mis rutas", "que buscas"}:
        return Comando("listar")
    if t in {"ahora", "busca ahora", "buscar ahora", "revisa", "revisa ahora", "ya"}:
        return Comando("ahora")
    if t in {"estado", "como vas", "status"}:
        return Comando("estado")
    if t in {"sigue buscando", "sigue", "seguir", "ok", "gracias"}:
        return Comando("sigue")

    m = re.fullmatch(r"(?:quitar|quita|borrar|borra|cancelar|cancela|eliminar|elimina|parar|para|detener)\s+(.+)", t)
    if m:
        cual = m.group(1).strip()
        if cual in {"todo", "todas", "todos", "todas las rutas"}:
            return Comando("quitar", numero=0)
        n = re.fullmatch(r"#?(\d+)", cual)
        if n:
            return Comando("quitar", numero=int(n.group(1)))
        ruta = _ruta(cual)
        if ruta and not ruta.error:
            return Comando("quitar", origen=ruta.origen, destino=ruta.destino)
        return Comando("quitar", error="Dime el número de la lista («quitar 2») o «quitar todo».")

    # Lo demás se lee como una ruta, con o sin palabra delante («buscar SJD GDL»).
    t = re.sub(rf"^{_PALABRAS_AGREGAR}\s+", "", t)
    t, quien = _quien(t, contactos)
    ruta = _ruta(t)
    if ruta:
        if quien and not ruta.error:
            return Comando("agregar", origen=ruta.origen, destino=ruta.destino, quien=quien)
        return ruta
    return Comando("desconocido")


def _ruta(t: str) -> Comando | None:
    # «de X a Y», «X a Y», «X - Y», «X > Y», «X Y» (solo con dos códigos o dos nombres de una palabra).
    m = re.fullmatch(r"(?:de(?:sde)?\s+)?(.+?)\s*(?:\s+a\s+|\s+para\s+|\s*-\s*|\s*>\s*|\s*→\s*|\s+hacia\s+)\s*(.+)", t)
    if m:
        partes = (m.group(1), m.group(2))
    else:
        piezas = t.split()
        if len(piezas) != 2:
            return None
        partes = (piezas[0], piezas[1])

    origen = aeropuertos.codigo_o_texto(partes[0])
    destino = aeropuertos.codigo_o_texto(partes[1])
    if not origen or not destino:
        faltan = [p for p, c in zip(partes, (origen, destino)) if not c]
        return Comando(
            "agregar",
            error=f"No reconozco «{faltan[0]}». Usa el código del aeropuerto, por ejemplo «SJD GDL».",
        )
    if origen == destino:
        return Comando("agregar", error="El origen y el destino son el mismo.")
    return Comando("agregar", origen=origen, destino=destino)
