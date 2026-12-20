import json

from vuelos.config import Config, cargar_opciones_ha


def test_opciones_de_home_assistant(tmp_path, monkeypatch):
    for k in ["VOLARIS_USUARIO", "CHASQUI_API", "CHASQUI_CLAVE", "HA_URL", "HA_TOKEN", "AVISAR_A", "INTERVALO_MIN"]:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("SUPERVISOR_TOKEN", "tok")
    f = tmp_path / "options.json"
    f.write_text(json.dumps({"volaris_usuario": "yo@x.com", "volaris_contrasena": "s", "intervalo_min": 45,
                             "avisar_a": "César", "chasqui_api": "http://local-chasqui-casa:47802/api", "chasqui_clave": ""}))
    cargar_opciones_ha(str(f))
    c = Config.desde_entorno()
    assert (c.volaris_usuario, c.intervalo_min, c.avisar_a) == ("yo@x.com", 45, "César")
    assert c.chasqui_api == "" and c.ha_url == "http://supervisor/core" and c.ha_token == "tok"
    assert c.problemas() == []


def test_limpiar_clave():
    from vuelos.config import limpiar_clave
    k = "AbCdEf0123456789ghIjKlMnOpQrStUv"
    for pegada in (k, f" {k} ", f"Clave de la API: {k}", f"«{k}».", f"'{k}'\n"):
        assert limpiar_clave(pegada) == k
    assert limpiar_clave("") == ""
