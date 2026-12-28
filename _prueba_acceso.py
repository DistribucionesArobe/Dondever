"""Guarda del bloque "cómo verla desde fuera". 28/12/2026.

QUÉ PROTEGE
-----------
Las tres ligas de invierno están en situaciones DISTINTAS, comprobadas una por
una el 24/12/2026 en sus webs oficiales:

    LVBP   lvbp.com enlaza a BeisbolPlay; no publica canal por juego.
    LMP    api.lmp.mx publica el canal de CADA juego (ver canales_lmp.py).
    LIDOM  lidom.com no publica NADA: ni plataforma, ni canal, ni enlace.
           Se revisó calendario, posiciones, estadísticas, rosters, draft,
           noticias y vídeos.

Lo que esta prueba defiende, por orden de importancia:

1. QUE LIDOM SIGA DICIENDO "NO LO SABEMOS". Es la pieza frágil. La tentación
   —hoy, o dentro de seis meses cuando alguien lo retome— es rellenarlo con lo
   que diga la prensa dominicana. Eso es afirmar un canal sin confirmar, que es
   la regla que no se rompe en este proyecto.

2. QUE NO SE ESCRIBA UN PRECIO EN EL CÓDIGO. BeisbolPlay cobraba 7,99 USD/mes
   y 20,99 USD/temporada el 24/12/2026. Un precio en el código envejece sin
   avisar y convierte la página en mentira el día que cambie. Se enlaza a la
   página de suscripción y ya.

3. QUE EL BLOQUE NO DEPENDA DE NADA. Al escribirlo lo metí, sin darme cuenta,
   DENTRO de {% if standings %} en la plantilla inglesa. Resultado: el bloque
   desaparecía en cuanto no había tabla de posiciones —justo al principio y al
   final de temporada, y en cualquier fallo de la API—. No daba error: se
   esfumaba en silencio. Por eso se comprueba la profundidad de bloques.
"""

import pathlib
import re

RAIZ = pathlib.Path(__file__).parent
CONFIG = (RAIZ / "config.py").read_text(encoding="utf-8")
SERVER = (RAIZ / "server.py").read_text(encoding="utf-8")
T_ES = (RAIZ / "templates" / "league.html").read_text(encoding="utf-8")
T_EN = (RAIZ / "templates" / "winter_league_en.html").read_text(encoding="utf-8")

fallos = []


def comprueba(nombre, condicion, detalle=""):
    if condicion:
        print(f"  OK    {nombre}")
    else:
        print(f"  FALLO {nombre}" + (f" — {detalle}" if detalle else ""))
        fallos.append(nombre)


def profundidad(texto, ancla):
    """Cuántos {% if %} / {% for %} quedan abiertos donde empieza `ancla`."""
    if ancla not in texto:
        return None
    previo = texto[:texto.index(ancla)]
    n = 0
    for tag in re.findall(r"\{%-?\s*(if|for|endif|endfor)\b", previo):
        n += 1 if tag in ("if", "for") else -1
    return n


# ── 1. Los datos ─────────────────────────────────────────────────────────
print("1. ACCESO_INVIERNO")

import importlib.util  # noqa: E402
_spec = importlib.util.spec_from_file_location("_cfg_acceso", RAIZ / "config.py")
_cfg = importlib.util.module_from_spec(_spec)
try:
    _spec.loader.exec_module(_cfg)
    ACC = _cfg.ACCESO_INVIERNO
except Exception as e:  # pragma: no cover
    ACC = {}
    comprueba("config.py se puede cargar", False, f"{type(e).__name__}: {e}")

comprueba("están las tres ligas de invierno",
          set(ACC) == {"lvbp", "lmp", "lidom"}, str(sorted(ACC)))

comprueba("LVBP tiene plataforma oficial y enlace",
          ACC.get("lvbp", {}).get("estado") == "plataforma_oficial"
          and ACC.get("lvbp", {}).get("plataforma") == "BeisbolPlay"
          and ACC.get("lvbp", {}).get("url", "").startswith("https://"))

comprueba("LMP se resuelve con el canal de cada partido",
          ACC.get("lmp", {}).get("estado") == "canal_por_partido",
          "la liga publica el canal por juego; mandar a una plataforma única "
          "sería peor información que la que ya hay")

# ── La que de verdad importa ──
comprueba("LIDOM sigue marcada como NO verificada",
          ACC.get("lidom", {}).get("estado") == "sin_verificar",
          "lidom.com no publica dónde ver los juegos; rellenarlo con prensa "
          "sería afirmar un canal sin confirmar")

comprueba("LIDOM no tiene plataforma ni URL",
          "plataforma" not in ACC.get("lidom", {})
          and "url" not in ACC.get("lidom", {}),
          "si aparece una, es que alguien la rellenó sin fuente oficial")

# ── 2. Ningún precio escrito en el código ────────────────────────────────
print("\n2. Sin precios congelados")

_bloque = CONFIG[CONFIG.index("ACCESO_INVIERNO = {"):] if "ACCESO_INVIERNO = {" in CONFIG else ""
# Se mira sólo el literal del diccionario, no los comentarios de arriba, que
# sí citan el precio del 24/12/2026 como dato de contexto fechado.
_dict = _bloque[:_bloque.index("\n}") + 2] if "\n}" in _bloque else _bloque
comprueba("el diccionario no lleva precios",
          not re.search(r"\d+[.,]\d{2}\s*(USD|\$|MXN)|\$\s*\d", _dict),
          "un precio en el código envejece sin avisar")

for plantilla, nombre in ((T_ES, "league.html"), (T_EN, "winter_league_en.html")):
    comprueba(f"{nombre} no escribe un precio",
              not re.search(r"\d+[.,]\d{2}\s*(USD|\$)|\$\s*\d+[.,]\d{2}", plantilla))


# ── 3. El bloque no depende de nada ──────────────────────────────────────
print("\n3. El bloque se pinta siempre que hay datos")

for plantilla, nombre, ancla in ((T_ES, "league.html", "{% if acceso %}"),
                                 (T_EN, "winter_league_en.html", "{% if acceso %}")):
    p = profundidad(plantilla, ancla)
    comprueba(f"{nombre}: el bloque está al nivel superior",
              p == 0,
              f"quedan {p} bloques abiertos; dentro de un if se esfuma en "
              f"silencio (me pasó con {{% if standings %}})")

comprueba("la ruta de liga pasa `acceso`",
          '"acceso": ACCESO_INVIERNO.get(league_slug),' in SERVER
          and SERVER.count('"acceso": ACCESO_INVIERNO.get(league_slug),') == 2,
          "hacen falta las dos: la página en español y la de /en/baseball/")


# ── 4. Render de los cuatro casos, en los dos idiomas ───────────────────
print("\n4. Render")

try:
    from jinja2 import Environment, FileSystemLoader
    env = Environment(loader=FileSystemLoader(str(RAIZ / "templates")))
    for f in set(re.findall(r'templates\.env\.filters\["([^"]+)"\]', SERVER)) | {"game_url", "dato"}:
        env.filters[f] = lambda *a, **k: ""
    for g in set(re.findall(r'templates\.env\.globals\["([^"]+)"\]', SERVER)) | {"hreflang_tags", "url_for"}:
        env.globals[g] = lambda *a, **k: ""
    env.globals["AD_SLOTS"] = {}
    env.globals["ADSENSE_PUB"] = ""
    t = env.get_template("winter_league_en.html")

    base = dict(
        cfg={"corto": "LVBP", "pais": "Venezuela", "es_url": "/liga/lvbp",
             "nombre": "LVBP", "intro": "x", "temporada": "y", "nota_datos": ""},
        # SIN standings a propósito: es el caso que rompía antes.
        standings=[], games=[], channels=[], recent_results=[], upcoming_games=[],
        others=[], fmt_et=lambda x: "", tabla_cerrada=False, temp_tabla=2026,
        temp_actual=2026, app_url="https://dondever.app", seo_title="t",
        seo_desc="d", slug="venezuelan-winter-league", league_name="LVBP")

    def texto(acceso):
        h = t.render(**base, acceso=acceso)
        i = h.find("from abroad")
        return re.sub(r"\s+", " ", re.sub("<[^>]+>", "", h[i:i + 400])) if i > 0 else ""

    r = texto(ACC.get("lvbp"))
    comprueba("EN · LVBP nombra BeisbolPlay sin tabla de posiciones",
              "BeisbolPlay" in r and "paid subscription" in r, r[:90])

    r = texto(ACC.get("lmp"))
    comprueba("EN · LMP remite al canal de cada juego",
              "each individual game" in r, r[:90])

    r = texto(ACC.get("lidom"))
    comprueba("EN · LIDOM dice que no está confirmado",
              "have not been able to confirm" in r, r[:90])
    comprueba("EN · LIDOM no nombra ninguna plataforma",
              "BeisbolPlay" not in r and "MLB.TV" not in r, r[:90])

    comprueba("EN · sin datos no se pinta nada", texto(None) == "")

except Exception as e:  # pragma: no cover
    comprueba("las plantillas renderizan", False, f"{type(e).__name__}: {e}")


print()
if fallos:
    print(f"RESULTADO: {len(fallos)} FALLO(S)")
    for f in fallos:
        print(f"  · {f}")
    raise SystemExit(1)
print("RESULTADO: todo OK")
