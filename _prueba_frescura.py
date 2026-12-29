"""Guarda de la fecha de actualización y del resumen de arriba. 29/12/2026.

POR QUÉ EXISTE
--------------
El 29/12/2026 abrí por primera vez el informe de IA generativa de Search
Console. Resultado de tres meses:

    7,67 mil clics · 202 mil impresiones · CTR 3,8 %

Son el 15 % de todos los clics de Google del sitio, y con MÁS DEL DOBLE de
CTR que los resultados normales (1,8 %). Y van a las páginas que publican lo
que ESPN no publica:

    /equipo/navegantes-del-magallanes   1.577 clics · 34.001 impr · 4,6 %
    /equipo/leones-del-caracas            637 ·  16.849 · 3,8 %
    /canal/bym-sport                      551 ·   6.498 · 8,5 %
    /liga/lvbp                            243 ·   4.833 · 5,0 %

De la guía oficial de Google para funciones de IA generativa salen las dos
cosas que esto implementa, y sólo esas dos. Lo demás que se vende para "salir
en la IA" está desaconsejado POR ESCRITO por Google y no se hizo:

    · llms.txt           "la Búsqueda de Google no los usa". Además, Ahrefs
                         midió que el 97 % no recibe ni una petición.
    · schema especial    "no se necesita ningún marcado de schema.org".
    · menciones          "buscar menciones inauténticas no ayuda".

LO QUE SÍ PIDE GOOGLE, Y ESTO CUMPLE
------------------------------------
1. "Actualiza las páginas cuando la información cambie". El sitio cambia
   horarios y canales a diario y NO LO DECÍA EN NINGUNA PARTE: `dateModified`
   aparecía cero veces en las 50 plantillas, y lo único con fecha era el
   "© 2026" del pie.
2. Contenido con la respuesta concreta arriba. Un re-análisis de 18.151
   páginas citadas por asistentes encontró que las influyentes llevan la
   respuesta arriba y con datos.

LA LÍNEA QUE NO SE CRUZA
------------------------
El resumen de arriba es ahora la frase más visible de la página. Por eso sólo
nombra el canal si `channels_confirmed` es True. Cuando es False el canal sale
del default de la liga —una suposición— y ponerlo ahí convertiría la suposición
en la afirmación principal del sitio. Esa es la prueba que más importa de este
archivo.
"""

import pathlib
import re

RAIZ = pathlib.Path(__file__).parent
SERVER = (RAIZ / "server.py").read_text(encoding="utf-8")
LIGA = (RAIZ / "templates" / "league.html").read_text(encoding="utf-8")

fallos = []


def comprueba(nombre, condicion, detalle=""):
    if condicion:
        print(f"  OK    {nombre}")
    else:
        print(f"  FALLO {nombre}" + (f" — {detalle}" if detalle else ""))
        fallos.append(nombre)


def profundidad(texto, ancla):
    if ancla not in texto:
        return None
    previo = texto[:texto.index(ancla)]
    n = 0
    for tag in re.findall(r"\{%-?\s*(if|for|endif|endfor)\b", previo):
        n += 1 if tag in ("if", "for") else -1
    return n


# ── 1. El ayudante del servidor ──────────────────────────────────────────
print("1. _actualizado()")

comprueba("existe y está registrado como global de Jinja",
          "def _actualizado()" in SERVER
          and 'templates.env.globals["actualizado"] = _actualizado' in SERVER,
          "va de global y no por el contexto de cada ruta: son más de cuarenta "
          "y meterlo una por una es garantía de olvidarse en la quinta")

import importlib.util  # noqa: E402
import datetime as _dt  # noqa: E402

# Se reimplementa aquí el formato para no importar server.py (que tarda
# minutos en arrancar). Lo que se comprueba del server es el contrato: que la
# función exista, que devuelva iso/humano/en y que use la hora de México.
comprueba("usa la hora de México, no UTC",
          "datetime.now(TZ_MX)" in SERVER[SERVER.index("def _actualizado()"):
                                          SERVER.index("def _actualizado()") + 700],
          "una hora en UTC diría 'actualizado a las 22:00' a alguien que son "
          "las 16:00")

for clave in ("iso", "humano", "en"):
    comprueba(f"devuelve '{clave}'",
              f'"{clave}":' in SERVER[SERVER.index("def _actualizado()"):
                                      SERVER.index("def _actualizado()") + 900])


# ── 2. En la plantilla de liga ───────────────────────────────────────────
print("\n2. league.html")

comprueba("declara dateModified en JSON-LD",
          '"dateModified": "{{ _act.iso }}"' in LIGA,
          "es lo que Google pide por escrito para funciones de IA generativa")

comprueba("enseña la fecha al visitante, no sólo a la máquina",
          'Actualizado: <time datetime="{{ _act.iso }}">{{ _act.humano }}</time>' in LIGA)

for ancla, etq in (('"dateModified"', "dateModified"),
                   ("Actualizado: <time", "fecha visible"),
                   ("{% if games and total_games %}", "resumen de arriba")):
    p = profundidad(LIGA, ancla)
    comprueba(f"{etq}: al nivel superior, no dentro de un if",
              p == 0,
              f"quedan {p} bloques abiertos; dentro de un if desaparece en silencio")

comprueba("el resumen va ANTES del primer anuncio",
          LIGA.index("{% if games and total_games %}") < LIGA.index("ad('mid'"),
          "si va después, deja de ser lo primero que se lee. En esta plantilla "
          "el primer anuncio es el de 'mid': no hay ad('top')")


# ── 3. La regla que no se cruza: canal sólo si está confirmado ──────────
print("\n3. El resumen no afirma canales sin confirmar")

comprueba("el canal del resumen depende de channels_confirmed",
          "_g.get('channels_confirmed', False)" in LIGA,
          "sin esta puerta, el default de la liga —una suposición— se "
          "convierte en la frase más visible de la página")

comprueba("el default de channels_confirmed es False, no True",
          "'channels_confirmed', False" in LIGA,
          "con True por defecto, un partido sin la marca se daría por "
          "confirmado: es el mismo error que costó cinco páginas en diciembre")


# ── 4. Render con datos controlados ─────────────────────────────────────
print("\n4. Render")

try:
    from jinja2 import Environment, FileSystemLoader
    env = Environment(loader=FileSystemLoader(str(RAIZ / "templates")))
    for f in set(re.findall(r'templates\.env\.filters\["([^"]+)"\]', SERVER)) | {"game_url", "dato"}:
        env.filters[f] = lambda *a, **k: ""
    # Los globales de server.py son de dos clases: funciones (format_mx_time)
    # y diccionarios de datos (PLATAFORMAS_TODOS, streaming_aff, team_shop...).
    # Sustituirlos todos por una lambda rompe la plantilla en el primer
    # `.get()`, y sustituirlos todos por {} rompe en la primera llamada. Este
    # objeto vale para las dos cosas y evita tener que mantener una lista.
    class _Doble(dict):
        def __call__(self, *a, **k):
            return ""

    for g in set(re.findall(r'templates\.env\.globals\["([^"]+)"\]', SERVER)):
        env.globals[g] = _Doble()
    env.globals["hreflang_tags"] = lambda *a, **k: ""
    env.globals["url_for"] = lambda *a, **k: ""
    env.globals["AD_SLOTS"] = {}
    env.globals["ADSENSE_PUB"] = ""
    env.globals["format_mx_time"] = lambda d: "7:00 PM"
    env.globals["actualizado"] = lambda: {
        "iso": "2026-12-29T16:06:33-06:00",
        "humano": "29 dic 2026, 16:06 h CDMX",
        "en": "Dec 29, 2026 at 16:06 Mexico City time"}
    t = env.get_template("league.html")

    def juego(confirmado):
        return {"home": {"name": "Tiburones de La Guaira"},
                "away": {"name": "Navegantes del Magallanes"},
                "date": "2026-12-29T23:00:00Z",
                "channels_confirmed": confirmado,
                "broadcasts": [{"channel": "Meridiano TV"}],
                "status": {"state": "pre"}}

    def render(games, total):
        h = t.render(
            league_slug="lvbp", league_name="LVBP", emoji="⚾", sport="baseball",
            mercados="Venezuela", clasicos_liga=[], games=games, total_games=total,
            standings=[], league_stats=None, league_teams=[], recent_results=[],
            upcoming_games=[], liga_inactiva=False, sin_partidos_hoy=not games,
            pais_liga={"name": "Venezuela", "flag": "🇻🇪"}, league_channels_today=[],
            default_channels=[], league_leaders=[], league_seo_extra=None,
            liga_logo="", video_oficial=None, power_rankings=None, nfl_picks=None,
            upcoming_events=[], recent_events=[], event_faq=None, event_kind=None,
            is_race=False, motor_links=[], event_seo=None, pagina_en=None,
            acceso=None, app_url="https://dondever.app", request=None,
            seo_title="LVBP hoy")
        m = re.search(r'<p class="resumen-hoy"[^>]*>([\s\S]*?)</p>', h)
        return re.sub(r"\s+", " ", re.sub("<[^>]+>", "", m.group(1))).strip() if m else ""

    r = render([juego(True)], 1)
    comprueba("con canal CONFIRMADO lo nombra",
              "Meridiano TV" in r and "1 juego" in r, r[:140])

    r = render([juego(False)], 1)
    comprueba("con canal SIN confirmar NO lo nombra",
              "Meridiano TV" not in r and "1 juego" in r, r[:140])
    comprueba("y aun así da equipos y hora",
              "Tiburones" in r and "7:00 PM" in r, r[:140])

    r = render([juego(True), juego(True)], 4)
    comprueba("el plural concuerda", "4 juegos" in r, r[:90])

    comprueba("sin partidos no se pinta resumen", render([], 0) == "")

except Exception as e:  # pragma: no cover
    comprueba("league.html renderiza", False, f"{type(e).__name__}: {e}")


print()
if fallos:
    print(f"RESULTADO: {len(fallos)} FALLO(S)")
    for f in fallos:
        print(f"  · {f}")
    raise SystemExit(1)
print("RESULTADO: todo OK")
