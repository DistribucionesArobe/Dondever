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
curados = set(server.CHANNEL_PAGES)

faltan = sorted(curados - enlazados)
comprueba(f"los {len(curados)} canales curados tienen enlace desde /canales",
          not faltan, str(faltan[:6]))

# Los tres de Venezuela que motivaron esto, por nombre, para que el fallo sea
# legible cuando pase.
for clave in ("ivc", "bym-sport", "meridiano-tv"):
    if clave in curados:
        comprueba(f"/canal/{clave} está enlazado", clave in enlazados)

# Y que el directorio NO dependa de que haya partidos hoy. Si el hub volviera
# a construirse solo con los canales del día, esta comprobación se cae en
# cuanto sea un día sin partidos.
comprueba("el directorio no depende de los partidos del día",
          "Todos los canales" in canales_html)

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
          "Todas las ligas" in resultados_html)
# Y enlaza a /liga/, que es la página con calendario y canales, NO a
# /resultados/liga/, que es otra distinta.
comprueba("enlaza a /liga/, no solo a /resultados/liga/",
          len(ligas_enlazadas) > len(enlaces(resultados_html,
                                             "/resultados/liga/")))


# ─────────────────────────────────────────────────────────────────────
print("\nNO SE HA MOVIDO NINGÚN ANUNCIO")
# ─────────────────────────────────────────────────────────────────────

slots = re.findall(r'data-ad-slot="(\d+)"', canales_html)
comprueba("/canales sigue pintando sus dos unidades, en orden",
          slots == ["111", "333"], str(slots))
# El directorio va DENTRO de <main>, antes del bloque de abajo. Si acabara
# después, el display manual quedaría empujado al pie.
i_dir = canales_html.find("Todos los canales")
i_main = canales_html.rfind("</main>")
i_ad = canales_html.rfind('class="adsbygoogle"')
comprueba("el directorio va dentro de <main> y antes del anuncio de abajo",
          -1 < i_dir < i_main < i_ad,
          f"dir={i_dir} /main={i_main} ad={i_ad}")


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
