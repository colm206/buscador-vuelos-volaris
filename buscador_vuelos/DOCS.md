# Buscador de vuelos Pase Anual

Vigila rutas en paseanual.volaris.com con tu cuenta y te avisa por Chasqui en cuanto aparece un lugar. Solo avisa: nunca reserva.

## Configuración

1. **Correo y contraseña del Pase Anual.** Se guardan solo aquí.
2. **A quién avisar**: la serie de tu teléfono en Chasqui (la más segura) o tu nombre como sale en Personas del panel de Chasqui.
3. **Rutas a vigilar desde el arranque** (opcional): `SJD-GDL, GDL-SJD`.
4. **Clave del servicio de Chasqui**: en el panel de Chasqui, pestaña Servicios, crea «Vuelos Pase Anual» («Lo atiende un programa mío») y copia aquí su clave. Luego, en tu teléfono, agrégalo desde «Servicios de tu casa». Sin clave, los avisos llegan como mensaje de la casa (evento `chasqui_mandar`).

Inicia el complemento y abre **Vuelos** en la barra lateral: ahí agregas o quitas rutas, pausas o reanudas la búsqueda, ves el último resultado y tienes «Buscar ahora». Las rutas de «vigilar» se agregan solo la primera vez; luego se manejan desde el panel. El Registro dice cuántos vuelos vio por fecha en cada vuelta.

## Por chat con «Vuelos Pase Anual»

| Escribes | Qué hace |
|---|---|
| `SJD GDL` o `de Los Cabos a Guadalajara` | Vigila esa ruta y revisa al momento |
| `lista` | Lo que vigila para ti |
| `quitar 2` / `quitar todo` | Deja de vigilar |
| `ahora` | Revisa ya |
| `estado` | Última revisión y estado de la sesión |

Cada aviso trae botones para dejar de vigilar esa ruta o seguir buscando.

## Si algo falla

El panel **Vuelos** enseña la captura de lo que vio el navegador la última vez que algo salió mal (también quedan en `diagnostico/` dentro de los datos del complemento). Si Volaris no deja entrar tres vueltas seguidas, te avisa.
