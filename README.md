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

## Instalar en el NAS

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
2. Copia su clave a `CHASQUI_CLAVE` y pon `CHASQUI_API=http://IP-DEL-EQUIPO-DE-HA:47802/api`. En la pestaña Red del complemento hay que darle un puerto a `47802/tcp`; no se abre en el router.
3. Reinicia el buscador. En tu teléfono: Chasqui, «Servicios de tu casa», y agrega «Vuelos Pase Anual».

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
