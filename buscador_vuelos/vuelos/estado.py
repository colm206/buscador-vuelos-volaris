"""Las rutas que se vigilan y lo que ya se avisó, guardado en disco para sobrevivir a reinicios."""
from __future__ import annotations

import json
import os
import re
import threading
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path


@dataclass
class Busqueda:
    id: int
    origen: str
    destino: str
    para: str  # a quién se avisa: serie de Chasqui o nombre
    creada: str
    # Por fecha (aaaa-mm-dd), las claves de los vuelos ya avisados, para no repetir el aviso.
    avisados: dict[str, list[str]] = field(default_factory=dict)
    ultima_revision: str | None = None
    ultimo_resultado: str | None = None
    # A quién llegan los avisos de esta ruta (series o nombres de Chasqui). Vacío: solo a `para`.
    avisar: list[str] = field(default_factory=list)
    # «fecha|clave» de vuelos avisados que no salieron en las últimas revisiones, y cuántas
    # seguidas: uno se da por ido tras varias, para no avisar por una lectura que falló.
    faltan: dict[str, int] = field(default_factory=dict)

    def destinos(self) -> list[str]:
        return list(self.avisar) or [self.para]


class Estado:
    def __init__(self, archivo: Path):
        self.archivo = archivo
        self._cerrojo = threading.Lock()
        self.busquedas: list[Busqueda] = []
        self.siguiente_id = 1
        self.chasqui_desde = 0  # último mensaje leído de la API de servicios
        self.ultima_vuelta: str | None = None
        self.sesion_ok: bool | None = None
        self.ultimo_error: str | None = None
        self.pausado = False  # desde el panel: no se busca hasta reanudar
        # Rutas de «vigilar» ya agregadas una vez: si alguien las quita, un reinicio no las revive.
        self.sembradas: list[str] = []
        self._leer()

    def _leer(self) -> None:
        if not self.archivo.exists():
            return
        datos = json.loads(self.archivo.read_text(encoding="utf-8"))
        self.busquedas = [Busqueda(**b) for b in datos.get("busquedas", [])]
        self.siguiente_id = datos.get("siguiente_id", 1)
        self.chasqui_desde = datos.get("chasqui_desde", 0)
        self.ultima_vuelta = datos.get("ultima_vuelta")
        self.pausado = bool(datos.get("pausado", False))
        self.sembradas = list(datos.get("sembradas", []))
        if datos.get("version", 1) < 2:
            # Hasta la 0.3.0 los avisos a una serie escrita de corrido no salían por Home
            # Assistant (la casa no la reconocía), pero se daban por avisados. Se olvidan, para
            # que lleguen ahora.
            for b in self.busquedas:
                if re.fullmatch(r"[0-9A-Fa-f]{12}", b.para.strip()):
                    b.avisados = {}

    def guardar(self) -> None:
        with self._cerrojo:
            datos = {
                "version": 2,
                "busquedas": [asdict(b) for b in self.busquedas],
                "siguiente_id": self.siguiente_id,
                "chasqui_desde": self.chasqui_desde,
                "ultima_vuelta": self.ultima_vuelta,
                "pausado": self.pausado,
                "sembradas": self.sembradas,
            }
            self.archivo.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.archivo.with_suffix(".tmp")
            tmp.write_text(json.dumps(datos, ensure_ascii=False, indent=2), encoding="utf-8")
            # Reemplazo atómico: un corte de luz no deja el archivo a medias.
            os.replace(tmp, self.archivo)

    # --- Operaciones -------------------------------------------------------------------------

    def agregar(self, origen: str, destino: str, para: str, ahora: datetime, avisar: list[str] | None = None) -> tuple[Busqueda, bool]:
        """La búsqueda nueva, o la que ya existía para esa persona y ruta (segundo valor False).
        Con `avisar`, cambia también a quién llegan los avisos de esa ruta."""
        for b in self.busquedas:
            if b.origen == origen and b.destino == destino and b.para == para:
                if avisar is not None and avisar != b.avisar:
                    b.avisar = list(avisar)
                    self.guardar()
                return b, False
        b = Busqueda(self.siguiente_id, origen, destino, para, ahora.isoformat(timespec="seconds"), avisar=list(avisar or []))
        self.siguiente_id += 1
        self.busquedas.append(b)
        self.guardar()
        return b, True

    def de(self, para: str) -> list[Busqueda]:
        return [b for b in self.busquedas if b.para == para]

    def quitar(self, para: str, numero: int | None = None, origen: str | None = None, destino: str | None = None) -> list[Busqueda]:
        """Quita y devuelve las búsquedas de esa persona: por número, por ruta o todas (numero=0)."""
        def coincide(b: Busqueda) -> bool:
            if b.para != para:
                return False
            if numero == 0:
                return True
            if numero is not None:
                return b.id == numero
            return b.origen == origen and b.destino == destino

        quitadas = [b for b in self.busquedas if coincide(b)]
        if quitadas:
            self.busquedas = [b for b in self.busquedas if b not in quitadas]
            self.guardar()
        return quitadas

    def adoptar(self, nombre: str, serie: str) -> int:
        """Pasa a la serie de Chasqui las búsquedas que se crearon con el nombre de la persona
        (las de VIGILAR o de la API local), para que las vea y las quite desde su chat."""
        from .aeropuertos import normalizar

        n = 0
        for b in self.busquedas:
            if b.para != serie and nombre and normalizar(b.para) == normalizar(nombre):
                if any(o.para == serie and (o.origen, o.destino) == (b.origen, b.destino) for o in self.busquedas):
                    continue
                b.para = serie
                n += 1
        if n:
            self.guardar()
        return n

    def rutas(self) -> list[tuple[str, str]]:
        """Cada ruta una sola vez, aunque la vigilen varias personas: se busca una vez por vuelta."""
        vistas: list[tuple[str, str]] = []
        for b in self.busquedas:
            if (b.origen, b.destino) not in vistas:
                vistas.append((b.origen, b.destino))
        return vistas
