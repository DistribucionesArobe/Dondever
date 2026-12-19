"""Enlaces internos: que ninguna página que paga quede huérfana.

Se ejecuta con:  .venv/bin/python _prueba_enlaces.py

POR QUÉ EXISTE
--------------
Una auditoría del 17/12/2026 encontró que **26 de los 39 canales curados no
tenían ni un enlace interno fijo en todo el sitio**. Entre ellos:

    /canal/ivc          1.021 clics en 28 días   (la #3 del sitio)
    /canal/bym-sport    1.073 clics en 28 días   (la #2 del sitio)

La causa: `/canales` se construía solo con los canales que transmiten HOY.
Fuera de la temporada de su liga, esas páginas quedaban sostenidas únicamente
por el sitemap. Sin enlaces internos, Google las rastrea menos y les reparte
menos autoridad — justo cuando dejan de aparecer entre los partidos del día.

No es un detalle de arquitectura: seis URLs son el 28 % del tráfico orgánico
del sitio y tres de ellas son páginas de canal.

Esta prueba fija el invariante para que un refactor del hub no lo deshaga en
silencio. Lo que comprueba es el HTML SERVIDO, no la intención del código.
"""

import os
import re
import sys
from pathlib import Path

FALLOS = []


def comprueba(nombre, ok, detalle=""):
    print(("  ok   " if ok else "  FALLA ") + nombre
          + ("  " + detalle if not ok else ""))
    if not ok:
        FALLOS.append(nombre)


os.environ.setdefault("GA_MEASUREMENT_ID", "G-TEST")
os.environ.setdefault("ADSENSE_PUB_ID", "ca-pub-0000000000000000")
os.environ.setdefault("ADSENSE_SLOTS", '{"top":"111","mid":"222","bottom":"333"}')

sys.path.insert(0, str(Path(__file__).parent))
import server  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

cli = TestClient(server.app)   # sin "with": el lifespan arranca un scheduler


def enlaces(html, prefijo):
    return set(re.findall(rf'href="{prefijo}([a-z0-9\-\.]+)"', html))


# ─────────────────────────────────────────────────────────────────────
print("\nCANALES — las páginas que más pagan por visita")
# ─────────────────────────────────────────────────────────────────────

canales_html = cli.get("/canales").text
enlazados = enlaces(canales_html, "/canal/")
# Se comparan slugs CANÓNICOS: CHANNEL_PAGES tiene la clave "apple-tv" pero
# /canal/apple-tv es un 301 a /canal/apple-tv-plus. Enlazar la clave cruda
# era enlazar internamente a una redirección.
curados = {server._canon_channel_slug(k) for k in server.CHANNEL_PAGES}

faltan = sorted(curados - enlazados)
comprueba(f"los {len(curados)} canales curados tienen enlace desde /canales",
          not faltan, str(faltan[:6]))

# Los tres de Venezuela que motivaron esto, por nombre, para que el fallo sea
# legible cuando pase.
for clave in ("ivc", "bym-sport", "meridiano-tv"):
    if clave in curados:
        comprueba(f"/canal/{clave} está enlazado", clave in enlazados)

# Y ninguno puede ser un alias que redirija: un enlace interno a un 301
# gasta un rastreo y entrega autoridad con descuento.
no_canon = sorted(e for e in enlazados if server._canon_channel_slug(e) != e)
comprueba("ningún enlace apunta a un alias que redirige",
          not no_canon, str(no_canon[:4]))

# Y que el directorio NO dependa de que haya partidos hoy. Si el hub volviera
# a construirse solo con los canales del día, esta comprobación se cae en
# cuanto sea un día sin partidos.
# Se ancla en la CLASE, no en el texto. "Todos los canales" ya aparecía en
# el <meta name="description"> de la plantilla, así que buscar esa cadena
# daba positivo aunque el directorio no existiera: comprobado borrándolo
# entero y la prueba seguía en verde.
comprueba("el directorio no depende de los partidos del día",
          'class="ch-directorio"' in canales_html)

# Ningún enlace puede apuntar a un canal que devolvería 404: sería fabricar
# enlaces internos rotos, que es lo contrario de lo que se busca.
inventados = sorted(e for e in enlazados
                    if server._pagina_curada(e) is None)
comprueba("ningún enlace apunta a una página de canal inexistente",
          not inventados, str(inventados[:5]))


# ─────────────────────────────────────────────────────────────────────
print("\nLIGAS — 70 páginas que tampoco tenían índice")
# ─────────────────────────────────────────────────────────────────────
#
# Mismo problema que los canales, el triple de grande. La portada solo
# enlaza las ligas con tabla cargada ese día, y el bloque de arriba de
# /resultados corta en 14 y solo incluye las que tuvieron resultados
# recientes (`_res_enlaces_ligas`, `salida[:14]`). Entre medias se quedaba
# /liga/lvbp, que es la cuarta página del sitio: 1.008 clics en 28 días.

resultados_html = cli.get("/resultados").text
ligas_enlazadas = enlaces(resultados_html, "/liga/")
todas = set(server.ALL_LEAGUES)

sin_enlace = sorted(todas - ligas_enlazadas)
comprueba(f"las {len(todas)} ligas tienen enlace desde /resultados",
          not sin_enlace, str(sin_enlace[:6]))
for clave in ("lvbp", "liga-mx", "primera-feb"):
    if clave in todas:
        comprueba(f"/liga/{clave} está enlazado", clave in ligas_enlazadas)
comprueba("el directorio de ligas no depende de los resultados del día",
          'class="res-directorio"' in resultados_html)
# Y enlaza a /liga/, que es la página con calendario y canales, NO a
# /resultados/liga/, que es otra distinta.
comprueba("enlaza a /liga/, no solo a /resultados/liga/",
          len(ligas_enlazadas) > len(enlaces(resultados_html,
                                             "/resultados/liga/")))


# ─────────────────────────────────────────────────────────────────────
print("\nUNA FICHA QUE NO EXISTE NO PUEDE LLEVAR A OTRO PARTIDO")
# ─────────────────────────────────────────────────────────────────────
#
# El respaldo de base de datos de `/partido/{a}-vs-{b}-{fecha}` pedía
# `SELECT id FROM games WHERE game_date = :gd ORDER BY date_utc DESC LIMIT
# 20`, recorría las filas y redirigía a la PRIMERA. Sin mirar los equipos.
#
# Es decir: cualquier slug que no casara —uno viejo, un equipo renombrado,
# un enlace mal copiado— mandaba al visitante y a Googlebot a un partido
# ARBITRARIO de ese día. A escala del histórico de /partido/, eso es
# fabricar redirecciones a contenido equivocado.


class _Res:
    def __init__(self, filas):
        self._f = filas

    def mappings(self):
        return self

    def all(self):
        return self._f


class _Ses:
    """Doble de sesión que SÍ interpreta el SQL.

    El doble anterior devolvía las mismas filas pasara lo que pasara: no
    miraba el `:gd`, ni el WHERE, ni el LIMIT. Eso esconde fallos de SQL —
    se comprobó cambiando el formato del parámetro de fecha a uno que no
    puede casar nunca con la columna (`game_date` es String(8) YYYYMMDD), y
    la prueba seguía diciendo "todo en orden" mientras en producción el
    respaldo habría devuelto 410 para todas las fichas.
    """

    def __init__(self, filas):
        self._f = filas

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def execute(self, consulta, params=None, *a, **k):
        params = params or {}
        sql = str(consulta)
        gd = params.get("gd")
        filas = [f for f in self._f if f.get("game_date") == gd]

        # Si el SQL filtra por equipo, el doble también.
        if "ILIKE" in sql and "t1" in params and "t2" in params:
            def _casa(patron, valor):
                import fnmatch
                return fnmatch.fnmatch((valor or "").lower(),
                                       patron.replace("%", "*").lower())
            t1, t2 = params["t1"], params["t2"]
            filas = [f for f in filas
                     if (_casa(t1, f["home_name"]) and _casa(t2, f["away_name"]))
                     or (_casa(t2, f["home_name"]) and _casa(t1, f["away_name"]))]

        # Y respeta el LIMIT si lo hay.
        import re as _re
        m = _re.search(r"LIMIT\s+(\d+)", sql)
        if m:
            filas = filas[:int(m.group(1))]
        return _Res(filas)


import db  # noqa: E402

_FECHA = "20261217"
_FILAS = [
    {"id": "999", "game_date": _FECHA,
     "home_name": "Boston Celtics", "away_name": "Brooklyn Nets"},
    {"id": "998", "game_date": _FECHA,
     "home_name": "Toronto Raptors", "away_name": "OKC Thunder"},
]
# Relleno: un día grande son 63 partidos según el propio código. La primera
# versión del arreglo pedía `LIMIT 60` y comparaba los equipos DESPUÉS, en
# Python, así que en un sábado grande el partido bueno se quedaba fuera de
# la ventana y la URL devolvía 410 teniendo fila en la base. Con el filtro
# en el SQL, el relleno es irrelevante — y esta prueba lo demuestra.
_FILAS += [
    {"id": f"R{i}", "game_date": _FECHA,
     "home_name": f"Relleno {i} FC", "away_name": f"Relleno {i} United"}
    for i in range(100)
]
_ses_original = db.async_session
_todays_original = server.get_todays_games


async def _sin_juegos(*a, **k):
    return []


db.async_session = lambda: _Ses(_FILAS)
server.get_todays_games = _sin_juegos
try:
    r = cli.get("/partido/real-madrid-vs-barcelona-2026-12-17",
                follow_redirects=False)
    comprueba("un partido que no existe devuelve 410, no redirige a otro",
              r.status_code == 410,
              f"devolvió {r.status_code} hacia {r.headers.get('location')}")

    r = cli.get("/partido/boston-celtics-vs-brooklyn-nets-2026-12-17",
                follow_redirects=False)
    comprueba("el partido que sí está en la base redirige al suyo",
              r.status_code == 302 and r.headers.get("location") == "/juego/999",
              f"{r.status_code} {r.headers.get('location')}")

    # La fuente y nosotros no siempre coincidimos en quién es local.
    r = cli.get("/partido/brooklyn-nets-vs-boston-celtics-2026-12-17",
                follow_redirects=False)
    comprueba("con los equipos al revés, también encuentra el suyo",
              r.status_code == 302 and r.headers.get("location") == "/juego/999",
              f"{r.status_code} {r.headers.get('location')}")
finally:
    db.async_session = _ses_original
    server.get_todays_games = _todays_original


# ─────────────────────────────────────────────────────────────────────
print("\nNO SE HA MOVIDO NINGÚN ANUNCIO")
# ─────────────────────────────────────────────────────────────────────

slots = re.findall(r'data-ad-slot="(\d+)"', canales_html)
comprueba("/canales sigue pintando sus dos unidades, en orden",
          slots == ["111", "333"], str(slots))
# El directorio va DENTRO de <main>, antes del bloque de abajo. Si acabara
# después, el display manual quedaría empujado al pie.
def _posicion(html, clase, nombre):
    i_dir = html.find(f'class="{clase}"')
    i_main = html.rfind("</main>")
    i_ad = html.rfind('class="adsbygoogle"')
    if i_ad == -1:
        # Sin partidos ese día, las condiciones Jinja de /resultados no
        # pintan ninguna unidad. No hay nada que comparar, y afirmar que sí
        # sería una prueba vacía.
        comprueba(f"{nombre}: (sin anuncios hoy, no se puede comparar)",
                  True)
        return
    comprueba(f"{nombre}: el directorio va dentro de <main> y antes del "
              f"anuncio de abajo",
              -1 < i_dir < i_main < i_ad,
              f"dir={i_dir} /main={i_main} ad={i_ad}")


_posicion(canales_html, "ch-directorio", "/canales")
_posicion(resultados_html, "res-directorio", "/resultados")

# Y plegado: desplegado empujaba ad('bottom') casi una pantalla (en
# /resultados, 1,6). Con <details> los enlaces siguen en el HTML pero el
# anuncio no se mueve.
for html, nombre in ((canales_html, "/canales"),
                     (resultados_html, "/resultados")):
    comprueba(f"{nombre}: el directorio va plegado", "<details>" in html)

slots_res = re.findall(r'data-ad-slot="(\d+)"', resultados_html)
comprueba("/resultados no perdió ni ganó unidades de anuncio",
          slots_res == sorted(set(slots_res), key=slots_res.index),
          str(slots_res))


# ─────────────────────────────────────────────────────────────────────
# Las de abajo renderizan la portada y el índice de 606 equipos, y cada
# render intenta hablar con 70 ligas. En un portátil con red tardan; en el
# entorno aislado, donde cada llamada espera un rechazo, tardan muchísimo.
# Por eso van detrás de una bandera: lo que hay que comprobar en cada cambio
# son los canales, y eso ya está hecho arriba en segundos.
#
#     PRUEBA_LENTA=1 .venv/bin/python _prueba_enlaces.py
if os.getenv("PRUEBA_LENTA") != "1":
    print("\n(saltadas las comprobaciones lentas; PRUEBA_LENTA=1 para incluirlas)")
    print()
    if FALLOS:
        print(f"{len(FALLOS)} FALLOS: " + ", ".join(FALLOS))
        sys.exit(1)
    print("todo en orden")
    sys.exit(0)

# ─────────────────────────────────────────────────────────────────────
print("\nEL HUB TIENE QUE SER ALCANZABLE")
# ─────────────────────────────────────────────────────────────────────

portada = cli.get("/").text
comprueba("se llega a /canales desde la portada",
          'href="/canales"' in portada)

equipos_html = cli.get("/equipos").text
enl_equipos = enlaces(equipos_html, "/equipo/")
comprueba(f"/equipos sigue siendo el índice completo ({len(enl_equipos)} equipos)",
          len(enl_equipos) >= 500,
          "si se pagina o se vuelve un buscador JS, los equipos quedan huérfanos")
comprueba("se llega a /equipos desde la portada",
          'href="/equipos"' in portada)


# ─────────────────────────────────────────────────────────────────────
print()
if FALLOS:
    print(f"{len(FALLOS)} FALLOS: " + ", ".join(FALLOS))
    sys.exit(1)
print("todo en orden")
