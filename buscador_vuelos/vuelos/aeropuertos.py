"""Aeropuertos conocidos, para entender «Los Cabos» igual que «SJD».

La lista es la misma que usa el servicio «Vuelos» de Chasqui Casa (`aeropuertos.txt`), para que
los dos entiendan los mismos nombres. Se amplía agregando líneas.
"""
from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from pathlib import Path

_ARCHIVO = Path(__file__).with_name("aeropuertos.txt")


@dataclass(frozen=True)
class Aeropuerto:
    iata: str
    ciudad: str
    nombre: str
    zona: str
    pais: str


def normalizar(texto: str) -> str:
    """Minúsculas, sin acentos y sin espacios de sobra: «Cancún » y «cancun» son lo mismo."""
    t = unicodedata.normalize("NFD", texto)
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    return " ".join(t.lower().split())


def _cargar() -> dict[str, Aeropuerto]:
    tabla: dict[str, Aeropuerto] = {}
    for linea in _ARCHIVO.read_text(encoding="utf-8").splitlines():
        if not linea.strip() or linea.startswith("#"):
            continue
        p = linea.split("|")
        if len(p) < 7:
            continue
        tabla[p[0].upper()] = Aeropuerto(p[0].upper(), p[1], p[2], p[5], p[6])
    return tabla


AEROPUERTOS = _cargar()

# Nombres que la gente usa y que no son el de la ciudad en la tabla.
_APODOS = {
    "cabos": "SJD", "san jose del cabo": "SJD", "los cabos": "SJD",
    "cdmx": "MEX", "df": "MEX", "mexico": "MEX", "ciudad de mexico": "MEX", "aicm": "MEX",
    "aifa": "NLU", "santa lucia": "NLU", "felipe angeles": "NLU",
    "gdl": "GDL", "guadalajara": "GDL", "vallarta": "PVR", "tj": "TIJ",
}


def buscar(texto: str) -> Aeropuerto | None:
    """El aeropuerto por código IATA o por nombre de ciudad; None si no se reconoce o es ambiguo."""
    t = normalizar(texto)
    if not t:
        return None
    if len(t) == 3 and t.upper() in AEROPUERTOS:
        return AEROPUERTOS[t.upper()]
    if t in _APODOS:
        return AEROPUERTOS.get(_APODOS[t])
    candidatos = [a for a in AEROPUERTOS.values() if normalizar(a.ciudad) == t or normalizar(a.nombre) == t]
    # Una ciudad con dos aeropuertos (Ciudad de México) no se adivina: se pide el código.
    if len(candidatos) == 1:
        return candidatos[0]
    return None


def codigo_o_texto(texto: str) -> str | None:
    """El IATA si se reconoce; si no, un código de 3 letras tal cual (Volaris puede tener más)."""
    a = buscar(texto)
    if a:
        return a.iata
    t = normalizar(texto)
    if len(t) == 3 and t.isalpha():
        return t.upper()
    return None


def nombre(iata: str) -> str:
    a = AEROPUERTOS.get(iata.upper())
    return f"{a.ciudad} ({a.iata})" if a else iata.upper()
