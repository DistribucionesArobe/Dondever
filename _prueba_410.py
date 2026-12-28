"""Guarda de la página de "esto ya no existe" (410). 22/12/2026.

POR QUÉ EXISTE
--------------
Medido en GA4 del 19 al 22/12/2026, con el sitio ya caído: esta plantilla era
la 5.ª y la 7.ª página más vistas de todo el sitio.

    "Este juego ya no existe. Ve los juegos de hoy en la home."   69 usuarios · 95,8 % rebote
    "Este partido ya terminó. Ve los juegos de hoy en la home."   59 usuarios · 93,2 % rebote

128 personas de ~1.400 —un 9 % del tráfico— y 19 de cada 20 se iban sin tocar
nada. La página era una pantalla negra con un titular, una línea y UN botón a
la portada: quien llegaba buscando "Cádiz vs Sporting Gijón" no veía ni Cádiz,
ni Sporting, ni La Liga, ni los partidos de hoy.

LO QUE ESTE ARREGLO NO HACE, Y HAY QUE MANTENER ASÍ
---------------------------------------------------
1. No cambia ningún código de estado. 410 sigue siendo 410. Google desindexa
   más rápido con 410 que con 404 y eso nos interesa.
2. No redirige. La primera idea fue 301 a la ficha de equipo —que es lo que ya
   hace /juego/ cuando el partido sí está en la base—, y se descartó: con el
   sitio recién caído seis posiciones por el core update de diciembre y 5.987
   páginas ya en el cubo "Página con redirección" de Search Console, meter dos
   mil redirecciones nuevas es un riesgo que no hace falta correr para resolver
   un problema que es de la persona, no de Google.
3. No enlaza a ciegas. Sólo se pinta un enlace si el equipo existe de verdad
   (_equipo_publicable). Enlazar a un 404 es peor que no enlazar.

COMPROBADO EN VIVO EL 22/12/2026 (TestClient contra el servidor real)
---------------------------------------------------------------------
    410  /partido/cadiz-vs-sporting-gijon-2026-11-01
         title  : Cádiz vs Sporting Gijón: este partido ya terminó. | DondeVer.app
         salidas: /equipo/cadiz, /equipo/sporting-gijon, /liga/segunda
    410  /partido/equipoinventadoxyz-vs-otroinventadoxyz-2026-11-01   sin salidas
    410  /juego/abcdefg              (id no numérico)                 sin salidas
    410  /juego/99999999999          (id numérico inexistente)        sin salidas
    404  /partido/basura             (slug no parseable)              sin salidas

    Y los tres destinos que sí se pintan devuelven 200:
    /equipo/cadiz · /equipo/sporting-gijon · /liga/segunda

Las pruebas de abajo son estáticas y de plantilla, no HTTP: levantar el
TestClient aquí tarda minutos porque cada ruta llama a las APIs de verdad.
"""

import re
import pathlib

RAIZ = pathlib.Path(__file__).parent
SERVER = (RAIZ / "server.py").read_text(encoding="utf-8")
P404 = (RAIZ / "templates" / "404.html").read_text(encoding="utf-8")

fallos = []


def comprueba(nombre, condicion, detalle=""):
    if condicion:
        print(f"  OK    {nombre}")
    else:
        print(f"  FALLO {nombre}" + (f" — {detalle}" if detalle else ""))
        fallos.append(nombre)


# ── 1. Los códigos de estado NO se tocan ─────────────────────────────────
print("1. Códigos de estado (lo que Google lee)")

_410 = len(re.findall(r'"404\.html",\s*status_code=410', SERVER))
comprueba("siguen existiendo las salidas 410", _410 >= 4, f"encontradas {_410}")

comprueba(
    "la rama de /partido/ sin partido sigue devolviendo 410, no 301",
    'request, "404.html", status_code=410,\n            # La URL lleva escritos los dos equipos' in SERVER,
    "si alguien la convierte en RedirectResponse, se añaden ~2.000 "
    "redirecciones al cubo que ya tiene 5.987")

comprueba(
    "/juego/ conserva su 301 a la ficha de equipo cuando el partido SÍ está en la base",
    'return RedirectResponse(url=f"/equipo/{tslug}", status_code=301)' in SERVER,
    "ese redirect es anterior y correcto: ahí sí sabemos de qué partido se trata")


# ── 2. El contexto llega a la plantilla ──────────────────────────────────
print("\n2. La URL sabe de qué equipos hablaba, y se usa")

comprueba("existe _salida_410", "def _salida_410(" in SERVER)
comprueba("existe _equipo_publicable", "def _equipo_publicable(" in SERVER)

comprueba(
    "/partido/ pasa los dos equipos de la URL",
    "**_salida_410(slug_part_1, slug_part_2)" in SERVER)

comprueba(
    "/juego/ pasa los equipos cuando la fila estaba en la base",
    "**_salida_410(_s1, _s2)" in SERVER)

comprueba(
    "row se inicializa fuera del try",
    re.search(r"row = None\s*\n\s*try:", SERVER) is not None,
    "si no, la rama del except da NameError al construir la salida")

comprueba(
    "_equipo_publicable sólo acepta catálogos, no 'tiene datos hoy'",
    "team_slug in POPULAR_TEAMS" in SERVER
    and "team_slug in _TLM" in SERVER
    and "team_slug in EN_TEAMS" in SERVER)


# ── 3. La plantilla ──────────────────────────────────────────────────────
print("\n3. La página deja de ser un callejón")

comprueba(
    "sigue siendo noindex",
    '<meta name="robots" content="noindex, follow">' in P404,
    "es una página de error; indexarla sería peor que el problema original")

comprueba(
    "conserva el botón a los partidos de hoy",
    'href="/" class="btn"' in P404)

comprueba(
    "pinta enlaces de salida a equipos",
    'href="/equipo/{{ e.slug }}"' in P404)

comprueba(
    "pinta enlace de salida a la liga",
    'href="/liga/{{ liga.slug }}"' in P404)

comprueba(
    "el enlace al equipo está condicionado a que exista",
    re.search(r"\{%\s*if e\.enlazable\s*%\}.{0,120}href=\"/equipo/\{\{ e\.slug \}\}\"",
              P404, re.S) is not None,
    "sin el if, se enlaza a páginas que devuelven 404")

comprueba(
    "no se toca el bloque de AdSense de la página",
    "pagead2.googlesyndication.com" in P404)


# ── 4. Render real de la plantilla, las tres formas ──────────────────────
print("\n4. Render de la plantilla")

try:
    from jinja2 import Environment, FileSystemLoader
    env = Environment(loader=FileSystemLoader(str(RAIZ / "templates")))
    for f in set(re.findall(r'templates\.env\.filters\["([^"]+)"\]', SERVER)) | {"game_url", "dato"}:
        env.filters[f] = lambda *a, **k: ""
    for g in set(re.findall(r'templates\.env\.globals\["([^"]+)"\]', SERVER)) | {"hreflang_tags", "url_for"}:
        env.globals[g] = lambda *a, **k: ""
    t = env.get_template("404.html")

    def render(**ctx):
        h = t.render(**ctx)
        return {
            "title": re.search(r"<title>(.*?)</title>", h, re.S).group(1).strip(),
            "h1": re.search(r"<h1>(.*?)</h1>", h, re.S).group(1).strip(),
            "enlaces": re.findall(r'class="salida" href="([^"]+)"', h),
        }

    def E(s, n, ok):
        return {"slug": s, "nombre": n, "enlazable": ok}

    # a) Los dos equipos existen → se nombran y se enlazan los dos.
    r = render(message="Este partido ya terminó.",
               equipos=[E("cadiz", "Cádiz", True), E("sporting-gijon", "Sporting Gijón", True)],
               liga={"slug": "segunda", "nombre": "Segunda"})
    comprueba("dos equipos reales → se nombran en el h1",
              r["h1"] == "Cádiz vs Sporting Gijón", r["h1"])
    comprueba("dos equipos reales → tres salidas",
              r["enlaces"] == ["/equipo/cadiz", "/equipo/sporting-gijon", "/liga/segunda"],
              str(r["enlaces"]))

    # b) Uno existe y el otro no → se nombran los dos, se enlaza sólo el bueno.
    r = render(message="Este partido ya terminó.",
               equipos=[E("cadiz", "Cádiz", True), E("rival-raro", "Rival Raro", False)],
               liga={"slug": "segunda", "nombre": "Segunda"})
    comprueba("uno de dos → sólo se enlaza el que existe",
              r["enlaces"] == ["/equipo/cadiz", "/liga/segunda"], str(r["enlaces"]))

    # c) Ninguno existe → la URL es basura: titular genérico, sin enlaces.
    #    Si no, el h1 sale "Equipoinventadoxyz vs Otroinventadoxyz".
    r = render(message="Este partido ya terminó.",
               equipos=[E("equipoinventadoxyz", "Equipoinventadoxyz", False),
                        E("otroinventadoxyz", "Otroinventadoxyz", False)],
               liga=None)
    comprueba("ningún equipo real → titular genérico",
              r["h1"] == "Juego no disponible", r["h1"])
    comprueba("ningún equipo real → sin enlaces", r["enlaces"] == [], str(r["enlaces"]))

    # d) Sin contexto: la plantilla la usan también /equipo/, /canal/ y /liga/.
    r = render(message="Equipo no encontrado")
    comprueba("sin contexto no revienta", r["h1"] == "Juego no disponible", r["h1"])
    comprueba("sin contexto, el title sigue siendo el mensaje",
              r["title"].startswith("Equipo no encontrado"), r["title"])

except Exception as e:  # pragma: no cover
    comprueba("la plantilla renderiza", False, f"{type(e).__name__}: {e}")


print()
if fallos:
    print(f"RESULTADO: {len(fallos)} FALLO(S)")
    for f in fallos:
        print(f"  · {f}")
    raise SystemExit(1)
print("RESULTADO: todo OK")
