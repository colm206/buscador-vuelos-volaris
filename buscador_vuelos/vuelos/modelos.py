"""Lo que devuelve una búsqueda en el Pase Anual."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class Vuelo:
    fecha: str  # aaaa-mm-dd
    sale: str  # HH:MM, hora local del aeropuerto de salida
    llega: str = ""
    numero: str = ""
    detalle: str = ""

    @property
    def clave(self) -> str:
        """Lo que identifica al vuelo para no avisar dos veces del mismo."""
        return f"{self.numero or '-'}@{self.sale}"

    def linea(self) -> str:
        t = f"{self.sale}"
        if self.llega:
            t += f" → {self.llega}"
        if self.numero:
            t += f"  vuelo {self.numero}"
        if self.detalle:
            t += f"  ({self.detalle})"
        return t


class SesionCaida(Exception):
    """Volaris no dejó entrar (contraseña, página cambiada o caída). Se reintenta en la siguiente vuelta."""


class RutaInexistente(Exception):
    """La página no ofrece ese origen o destino: no sirve reintentar."""


class Buscador(Protocol):
    def buscar(self, origen: str, destino: str) -> dict[str, list[Vuelo]]:
        """Los vuelos disponibles por fecha (hoy y mañana). Una fecha sin vuelos va con lista vacía."""
        ...

    def cerrar(self) -> None: ...
