# Buscador de vuelos del Pase Anual Volaris

Vigila rutas en [paseanual.volaris.com](https://paseanual.volaris.com/) y avisa por **Chasqui** en cuanto aparece un lugar.

El Pase Anual solo deja ver los vuelos de hoy y de mañana (los internacionales, hasta 3 días antes), para el titular, en vuelo directo y de ida. Los lugares aparecen y desaparecen sin aviso. Este servicio entra con tu cuenta cada media hora, busca las rutas que le pediste y te escribe cuando sale algún horario. **Solo avisa: nunca reserva.**

## Cómo se usa

Por Chasqui, en la conversación con el servicio «Vuelos Pase Anual»:

| Escribes | Qué hace |
|---|---|
| `SJD GDL` o `de Los Cabos a Guadalajara` | Empieza a vigilar esa ruta y revisa en ese momento |
| `lista` | Las rutas que vigila para ti y el último resultado |
| `quitar 2` / `quitar todo` | Deja de vigilar |
| `ahora` | Revisa sin esperar a la siguiente vuelta |
| `estado` | Cuándo revisó por última vez y si la sesión de Volaris está bien |

Cuando aparece un vuelo llega un mensaje como este:

```
¡Hay lugar en el Pase Anual! Los Cabos (SJD) → Guadalajara (GDL)

Mañana 18/12:
• 07:30 → 09:40  vuelo Y4 123
```

Un mismo vuelo se avisa una sola vez. Si aparece otro horario en la misma ruta, se avisa solo del nuevo. La ruta se sigue vigilando hasta que la quitas. Si Volaris no deja entrar tres vueltas seguidas, también te avisa, y te vuelve a escribir cuando se arregla.

## Cómo llegan los mensajes

| Camino | Necesita | Recibe órdenes |
|---|---|---|
| **Servicio de Chasqui** (definitivo) | Chasqui Casa con API de usuarios de servicio (puerto 47802) | Sí, por el mismo chat |
| **Home Assistant** (provisional) | Chasqui Casa 0.19 o más: evento `chasqui_mandar` | No: las órdenes van por la API local |

Si los dos están configurados, primero intenta por el servicio de Chasqui y, si falla, por Home Assistant.

### API local

Mientras no haya servicio de Chasqui, se le dan órdenes por HTTP con el mismo texto del chat:

```bash
curl -H "Authorization: Bearer $API_CLAVE" -d '{"texto": "SJD GDL"}' http://NAS:8088/orden
curl -H "Authorization: Bearer $API_CLAVE" http://NAS:8088/estado
```

Desde Home Assistant, con un `rest_command`:

```yaml
rest_command:
  vuelos_orden:
    url: http://IP-DEL-NAS:8088/orden
    method: POST
    headers:
      Authorization: !secret vuelos_api_clave
    content_type: application/json
    payload: '{"texto": "{{ texto }}"}'
```

`vuelos_api_clave` en `secrets.yaml` va como `Bearer <API_CLAVE>`.

## Instalar

Hay dos maneras. La recomendada es como **complemento de Home Assistant**, junto a Chasqui Casa: le habla por la red interna de los complementos, sin abrir puertos, y el aviso provisional sale con el token del propio Home Assistant.

### Como complemento de Home Assistant (recomendado)

1. `scripts/preparar-complemento.sh` (copia el código dentro de `complemento-ha/buscador_vuelos/`).
2. Copia la carpeta `complemento-ha/buscador_vuelos` a `/addons/buscador_vuelos` en Home Assistant (con el complemento Samba o SSH).
3. Ajustes, Complementos, Tienda, menú de tres puntos, **Buscar actualizaciones**. Aparece en «Complementos locales». Instálalo (tarda unos minutos: trae Chromium).
4. En Configuración llena tu usuario y contraseña del Pase Anual y `avisar_a` (tu nombre como sale en Personas del panel de Chasqui). Deja `chasqui_clave` vacía mientras no tengas el servicio de Chasqui: se avisa por el evento `chasqui_mandar`.
5. Inicia y revisa el Registro.

### Con Docker en el NAS

1. Copia esta carpeta al NAS.
2. `cp .env.ejemplo .env` y llénalo: tu usuario y contraseña del Pase Anual, y por dónde avisar. El `.env` se queda solo en el NAS: no va al repositorio.
3. Haz una prueba sin avisar a nadie:
   ```bash
   docker compose run --rm buscador-vuelos probar SJD GDL
   ```
   Tiene que listar los vuelos de hoy y de mañana, o decir «sin vuelos». Las capturas de lo que vio el navegador quedan en `datos/diagnostico/`.
4. Arráncalo: `docker compose up -d --build`. Para ver el registro: `docker compose logs -f`.

La imagen sirve en amd64 y arm64. Chromium necesita unos 300 a 500 MB de RAM mientras busca.

### Conectarlo a Chasqui

1. En Home Assistant abre el panel de Chasqui, pestaña **Servicios**, **Nuevo servicio**, «Lo atiende un programa mío», con el nombre «Vuelos Pase Anual».
2. Copia su clave a `chasqui_clave` (complemento) o `CHASQUI_CLAVE` (Docker). Como complemento, `chasqui_api` ya apunta a `http://local-chasqui-casa:47802/api` (si Home Assistant le da otro nombre a Chasqui Casa, está en su pestaña Información). Con Docker, `CHASQUI_API=http://IP-DEL-EQUIPO-DE-HA:47802/api` y en la pestaña Red de Chasqui Casa hay que darle un puerto a `47802/tcp`. No se abre en el router.
3. Reinicia el buscador. En tu teléfono: Chasqui, «Servicios de tu casa», y agrega «Vuelos Pase Anual».

## Cómo lee la página

Visto con sesión el 17 de diciembre de 2026: tras «Buscar vuelos» sale un carrusel de fechas donde solo están activas las que se pueden reservar. Cada fecha pide sus vuelos a `/json/availability/…`, que contesta con la lista (`flightsOutbound`: hora, número de vuelo, lo que se paga) o con un error `error.availability` cuando no hay ninguno. El buscador da los mismos clics que una persona y lee esas respuestas, que no cambian con el diseño. Si la ruta es internacional cambia solo a «Internacional».

## Si Volaris cambia su página

Los selectores están en `vuelos/volaris.py` (`SELECTORES`). Para ajustarlos sin reconstruir la imagen, crea `datos/selectores.json` solo con los que cambian:

```json
{"origen": "input#origin", "buscar": "button.search"}
```

Cada vez que algo falla se guarda una captura y el HTML en `datos/diagnostico/` (se conservan las últimas 30).

## Desarrollo

```bash
pip install -r requirements.txt pytest
python -m pytest            # las pruebas del navegador usan google-chrome o CHROME_RUTA; sin él se saltan
```

| Archivo | Qué hace |
|---|---|
| `vuelos/volaris.py` | Entra al Pase Anual, busca y lee los resultados (Playwright) |
| `vuelos/vigilante.py` | Revisa las rutas, decide qué es nuevo, avisa y atiende las órdenes |
| `vuelos/comandos.py` | Entiende lo que se escribe por chat |
| `vuelos/avisos.py` | Chasqui (servicio) y Home Assistant |
| `vuelos/estado.py` | Rutas vigiladas y lo ya avisado, en `datos/estado.json` |
| `vuelos/api_local.py` | Órdenes por HTTP |
| `vuelos/aeropuertos.txt` | Los mismos aeropuertos que usa «Vuelos» de Chasqui Casa |

## Riesgos

Automatizar la página puede ir contra los términos de uso de Volaris. Para no parecer robot, revisa cada 30 minutos con variación al azar, conserva la sesión entre vueltas y escribe a ritmo de persona. Aun así, existe el riesgo de que Volaris bloquee o suspenda la cuenta.
