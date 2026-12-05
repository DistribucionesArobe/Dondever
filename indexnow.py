"""IndexNow: avisar a Bing al instante de las páginas que cambian hoy.

POR QUÉ EXISTE
──────────────
Bing Webmaster Tools lo pone como su recomendación número uno, en rojo, y
para este sitio en concreto encaja como un guante: el valor entero de
DondeVer es "qué hay HOY y en qué canal". Una página que el rastreador
visita mañana ya no sirve.

Y el problema no es teórico. Medido el 02/12/2026 en la SERP de Google, el
fragmento de /canal/ivc decía:

    "IVC en vivo hoy: qué partidos pasan. Hoy IVC no tiene partidos en
     nuestra programación."

...el mismo día que la página, pedida en ese momento, listaba 5 partidos.
El buscador enseñaba una versión vieja y le contestaba que no al que
preguntaba si había algo hoy. Ya pusimos una barrera en la caché (la fecha
de México entró en la clave el 02/12). Esto ataca la otra mitad: que el
buscador venga a mirar cuando cambia, en vez de cuando le toque.

LO QUE MIDE LA APUESTA
──────────────────────
Bing, 01/10–02/12/2026: 6,2K clics y 213,6K impresiones, con 2,91 % de CTR
contra el 1,9 % de Google. Y su público es OTRO: su consulta número uno es
"nfl hoy" con 11.200 impresiones, cinco veces la segunda, mientras que en
Google mandan las venezolanas. O sea que Bing nos trae desproporcionadamente
al perfil de EE.UU., que paga 280-300 MXN de RPM contra los 17 de Venezuela.
Es el canal mejor pagado del sitio y nadie lo había tocado nunca.

LO QUE **NO** HACE
──────────────────
No manda las 5.000 páginas del sitemap. Solo las que cambian de verdad hoy:
la portada, las fichas de los partidos de hoy, los equipos que juegan, los
canales que transmiten y las ligas con actividad. Inundar IndexNow con URLs
que no han cambiado es la forma conocida de que dejen de hacerte caso, y
además no tendría sentido: /sobre-nosotros no cambia porque sea martes.

Tampoco inventa nada ni toca el contenido. Solo avisa.
"""

from __future__ import annotations

import logging
import os

import httpx

logger = logging.getLogger("dondever.indexnow")

# Vamos al endpoint de Bing, no al genérico api.indexnow.org.
#
# MEDIDO el 05/12/2026, y por eso está escrito aquí. El primer envío real a
# api.indexnow.org devolvió 403 con las 292 URLs del día. 403 significa, según
# la documentación, "key not valid (key not found, file found but key not in
# the file)". Comprobamos lo obvio antes de tocar nada:
#
#   · el fichero https://dondever.app/<clave>.txt responde 200 con la clave
#   · host y keyLocation del payload salen bien de APP_URL
#   · robots.txt no bloquea el fichero
#
# Todo correcto. Entonces mandamos UNA url al endpoint de Bing con la MISMA
# clave: https://www.bing.com/indexnow?url=...&key=... → 200 OK. O sea que la
# clave es válida y quien la rechaza es el endpoint genérico, no Bing.
#
# No perdemos alcance: la especificación obliga a los buscadores adheridos a
# compartir entre ellos las URLs recibidas ("submitted URLs will be
# automatically shared with all other participating search engines"). Y Bing
# es justo el que nos importa: 2,91% de CTR contra el 1,9% de Google, y su
# consulta número uno es "nfl hoy", o sea público de EE.UU., que paga 304 MXN
# de RPM contra los 18 de Venezuela.
INDEXNOW_ENDPOINT = "https://www.bing.com/indexnow"

# La clave se lee del entorno. Si no está, el módulo se queda callado y no
# rompe nada: es una mejora, no una dependencia. Generarla es un hex de 32
# caracteres cualquiera; va en INDEXNOW_KEY en Render y se sirve como fichero
# en la raíz (ver la ruta /{key}.txt en server.py).
def get_key() -> str:
    return (os.getenv("INDEXNOW_KEY", "") or "").strip()


# Tope por petición. El protocolo admite 10.000, pero nosotros nunca vamos a
# acercarnos: un día cargado son ~300 URLs. El límite está para que un bug en
# la construcción de la lista no se convierta en un envío absurdo.
MAX_URLS = 1000


async def submit(urls: list[str], host: str, key: str | None = None) -> dict:
    """Envía las URLs a IndexNow. Devuelve un dict con lo que pasó.

    No lanza excepciones hacia arriba: si IndexNow falla, el sitio sigue
    funcionando exactamente igual. Un aviso que no llega es una mejora que no
    ocurre, no un error que haya que propagar a quien está mirando la página.
    """
    key = (key or get_key()).strip()
    if not key:
        return {"ok": False, "razon": "sin INDEXNOW_KEY", "enviadas": 0}

    # Deduplicar conservando el orden y quedarnos solo con las del propio host:
    # IndexNow rechaza el lote entero si una URL es de otro dominio.
    vistas: set[str] = set()
    limpias: list[str] = []
    for u in urls:
        if not isinstance(u, str) or not u.startswith(f"https://{host}"):
            continue
        if u in vistas:
            continue
        vistas.add(u)
        limpias.append(u)

    if not limpias:
        return {"ok": False, "razon": "lista vacia", "enviadas": 0}

    if len(limpias) > MAX_URLS:
        logger.warning("IndexNow: %d URLs, recortando a %d", len(limpias), MAX_URLS)
        limpias = limpias[:MAX_URLS]

    payload = {
        "host": host,
        "key": key,
        "keyLocation": f"https://{host}/{key}.txt",
        "urlList": limpias,
    }

    try:
        async with httpx.AsyncClient(timeout=20) as client:
            resp = await client.post(INDEXNOW_ENDPOINT, json=payload)
    except Exception as e:
        logger.warning("IndexNow: no se pudo enviar: %s", e)
        return {"ok": False, "razon": f"{type(e).__name__}: {e}", "enviadas": 0}

    # 200 y 202 son los dos "recibido". 400 es payload mal formado, 403 clave
    # no válida, 422 la URL no casa con el host o la clave, 429 demasiadas
    # peticiones. Se registran distinto porque significan cosas distintas y
    # confundirlas cuesta una tarde.
    ok = resp.status_code in (200, 202)
    if not ok:
        logger.warning("IndexNow: HTTP %s — %s", resp.status_code, (resp.text or "")[:200])
    else:
        logger.info("IndexNow: %d URLs enviadas (HTTP %s)", len(limpias), resp.status_code)

    return {
        "ok": ok,
        "http": resp.status_code,
        "enviadas": len(limpias) if ok else 0,
        "urls": limpias[:20],   # muestra, para poder revisar sin volcar 300 líneas
        "total": len(limpias),
    }
