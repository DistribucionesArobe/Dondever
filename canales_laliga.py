"""Canales de LaLiga, Hypermotion y Liga F, desde la web de la propia liga.

QUÉ PROBLEMA RESUELVE
---------------------
España es el 20 % del tráfico del sitio y el 31 % del dinero: mil visitas
españolas valen 67 MXN contra las 10,61 de Venezuela (medido el 13/12/2026).
Y lo que España busca no es el Madrid ni el Barça —eso lo tienen cubierto los
medios grandes— sino lo pequeño:

    "dónde mirar ud ibiza contra atlético madrileño"   41 clics, CTR 38 %
    "dónde mirar uni girona contra gernika kesb"       16 clics, CTR 40 %
    "reus barakaldo donde ver"                         15 clics, CTR  4,9 %

Donde tenemos el canal del partido, el CTR es del 30-40 %. Donde no, cae al
5 %. El canal por partido ES el producto en ese mercado.

Para Segunda publicábamos esto, de DEFAULT_LEAGUE_CHANNELS:

    "segunda": ["DAZN España", "Orange TV"]

La fuente oficial de la jornada 18 no menciona DAZN en ninguno de los once
partidos. DAZN tuvo esos derechos en temporadas anteriores; esta no. Cada
partido de Segunda que servíamos llevaba un canal que no era.

LA FUENTE
---------
    https://www.laliga.com/laliga-easports/resultados      (la-liga)
    https://www.laliga.com/laliga-hypermotion/resultados   (segunda)
    https://www.laliga.com/futbol-femenino/resultados      (liga-f)

Con `?week=N` para una jornada concreta; sin parámetro, la jornada en curso.

NO se raspa la tabla HTML. La página es Next.js y lleva todo el dato limpio
en el <script id="__NEXT_DATA__">, en props.pageProps.matches[], donde cada
partido trae:

    date        "2026-12-12T15:15:00+00:00"   (UTC)
    home_team   {slug, name, shortname, ...}
    away_team   {slug, name, ...}
    channels    [{"id": 76, "name": "Orange Fútbol 2"}, ...]

Comprobado el 14/12/2026 en las tres competiciones. Ejemplos reales:

    cadiz-cf vs ce-sabadell      Orange Fútbol 2, LALIGA TV HYPERMOTION
    levante-ud vs d-alaves       DAZN EN ABIERTO, Movistar LALIGA
    madrid-cff vs levante-las-planas   3cat, RTVE Play, tdp, DAZN

Leer el JSON y no la tabla importa: la tabla cambia de maquetación cada
rediseño y el JSON es el que alimenta su propia web.

ROBOTS.TXT
----------
laliga.com permite leer estas rutas, pero pide `Crawl-delay: 30`. Se respeta
con un candado global: nunca hay dos peticiones a la vez y nunca van a menos
de 30 segundos una de otra. Con la caché de media hora, un día entero de
tráfico son tres peticiones, una por competición.

LA REGLA, Y NO ES NEGOCIABLE
----------------------------
Igual que en canales_lmp.py: esto SOLO sube la certeza, nunca la baja.

  - Si la liga da canales para un partido, sustituyen a los de la lista por
    defecto y el partido pasa a CONFIRMADO: es el titular de la competición
    hablando de ese encuentro concreto.
  - Si la web no responde, tarda, cambia de formato o no trae ese partido, no
    se toca nada. El partido se queda como estaba, marcado como probable.

Todas las salidas de error devuelven un diccionario vacío en vez de lanzar.
Un fallo de red no debe convertirse en una afirmación ni borrar lo que había.
"""

import asyncio
import json
import logging
import re
import time
import unicodedata

import httpx
from cachetools import TTLCache

logger = logging.getLogger("dondever.laliga")


# Las tres competiciones que publica laliga.com, con el slug que usa el sitio.
COMPETICIONES = {
    "la-liga": "laliga-easports",
    "segunda": "laliga-hypermotion",
    "liga-f": "futbol-femenino",
}

_URL = "https://www.laliga.com/{competicion}/resultados"

# Media hora. Una parrilla no cambia cada minuto y así un día con tráfico no
# se traduce en cientos de llamadas a la liga.
_cache: TTLCache = TTLCache(maxsize=8, ttl=1800)

# Si la web falla, se sirve la última respuesta buena en vez de vaciar la
# parrilla. Un corte de red no debe borrar el canal que ya sabíamos.
_ultimo_bueno: dict[str, dict] = {}

# Crawl-delay: 30 segundos entre peticiones, como pide su robots.txt. El
# candado garantiza además que no salgan dos a la vez.
_CRAWL_DELAY = 30.0
_candado = asyncio.Lock()
_ultima_peticion = 0.0

# Ligas cuya parrilla se esta pidiendo en segundo plano ahora mismo. Evita
# lanzar veinte cargas iguales si llegan veinte visitas con la cache fria.
_calentando: set = set()


# El nombre que publica la liga no siempre es el que entiende un lector, ni el
# que tenemos en CHANNEL_ALIASES. Se normaliza aquí y no en la plantilla.
_NOMBRES = {
    "LALIGA TV HYPERMOTION": "LaLiga TV Hypermotion",
    "LALIGA TV": "LaLiga TV",
    "MOVISTAR LALIGA": "Movistar LaLiga",
    "DAZN EN ABIERTO": "DAZN (en abierto)",
    "TDP": "Teledeporte",
    "3CAT": "3Cat",
    "RTVE PLAY": "RTVE Play",
    "TV CANARIA": "Televisión Canaria",
    "CRTVG": "TVG",
    "IB3": "IB3",
    "EITB": "EITB",
    "REPLAY": "LaLiga+ Replay",
}


def _bonito(nombre: str) -> str:
    """Nombre del canal tal y como lo va a leer una persona."""
    n = (nombre or "").strip()
    return _NOMBRES.get(n.upper(), n)


def _norm(s: str) -> str:
    """Minúsculas, sin acentos y sin puntuación, para comparar nombres."""
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9 ]+", " ", s.lower()).strip()


# Palabras que no distinguen a un club español de otro: casi todos los
# nombres oficiales las llevan y solo estorban al emparejar.
_RUIDO = {
    "club", "deportivo", "deportiva", "deportivos", "cf", "fc", "sad", "sd",
    "cd", "ud", "ca", "ce", "rc", "rcd", "ad", "sa", "sl",
    "real", "atletico", "athletic", "de", "del", "la", "el", "los", "las",
    "futbol", "football", "balompie", "balonpie", "sociedad", "esportiva",
    "esports", "unio", "centre", "union", "femenino", "femenina", "fem",
    "d", "r", "s", "y", "e",
}


def _tokens(nombre: str) -> set:
    """Todas las palabras con valor identificativo de un nombre de equipo."""
    return {p for p in _norm(nombre).split() if p and p not in _RUIDO}


def _nucleo(nombre: str) -> str:
    """La palabra que de verdad identifica al equipo.

    "Unión Deportiva Almería SAD"                -> "almeria"
    "Centre d' Esports Sabadell Fútbol Club SAD" -> "sabadell"
    "FC Andorra"                                 -> "andorra"

    Se usa la palabra más larga que no sea ruido, no la primera: los nombres
    oficiales españoles empiezan casi todos por Club/Real/Unión Deportiva, y
    emparejar por la primera palabra —como hace canales_lmp con los equipos
    mexicanos, que se llaman Naranjeros o Tomateros— aquí fallaría en casi
    todos.
    """
    palabras = _tokens(nombre)
    if not palabras:
        palabras = set(_norm(nombre).split())
    return max(palabras, key=len) if palabras else ""


def _casa(nuestro: str, suyo: str) -> bool:
    """¿Son el mismo equipo?

    El sitio usa nombres cortos, de ESPN ("Eldense", "FC Andorra"), y la liga
    publica los oficiales largos ("Club Deportivo Eldense SAD"). Por eso no
    sirve comparar claves iguales: lo que se mira es si la palabra que
    identifica a NUESTRO equipo aparece entre las del suyo, o al revés para
    los casos en que el corto sea el de la liga.

    Ante la duda, mejor no emparejar: un partido sin emparejar se queda como
    estaba, y eso siempre es preferible a atribuirle el canal de otro.
    """
    a, b = _tokens(nuestro), _tokens(suyo)
    if not a or not b:
        return False
    return bool(a & b)


def clave_partido(local: str, visitante: str) -> str:
    """Clave legible de un partido. Solo para depurar y para los registros."""
    return "%s|%s" % (_nucleo(local), _nucleo(visitante))


def aplica(broadcasts: list, oficiales: list, confirmado: bool,
           alias: dict) -> tuple:
    """Mezcla los canales oficiales con los que ya teníamos.

    Devuelve (broadcasts, channels_confirmed). Vive aquí, y no dentro de
    sports_api.py, para poder probarla sin levantar la aplicación entera:
    es la parte con reglas y por tanto la que puede fallar en silencio.

    Las tres reglas:

      1. Los oficiales se AÑADEN, no sustituyen a todo. Un Cádiz-Sabadell se
         ve por Orange Fútbol 2 en España y por Disney+/ESPN+ en México: las
         dos cosas son ciertas y el sitio sirve a los dos mercados.

      2. Se retiran los canales ESPAÑOLES que venían de un default de liga o
         de una estimación de derechos, porque los sustituye un dato real del
         titular. Los de otros países no se tocan.

      3. `channels_confirmed` solo pasa a True si NO queda ningún canal
         inventado. Es un único booleano para todo el partido, así que
         ponerlo a True con un default mexicano todavía dentro haría pasar
         por confirmado algo que no lo está. Ese error ya se cometió con
         LF Endesa y no se repite.
    """
    if not oficiales:
        return broadcasts, confirmado

    inventado = ("league_default", "rights_estimate")
    salida = [
        b for b in broadcasts
        if not (
            b.get("source") in inventado
            and (b.get("info") or {}).get("country") == "ES"
        )
    ]
    ya = {_norm(b.get("channel", "")) for b in salida}
    for c in oficiales:
        if _norm(c["channel"]) in ya:
            continue
        salida.append({
            "channel": c["channel"],
            "market": "ES",
            "info": alias.get(c["channel"], {}),
            "is_us_regional": False,
            "source": "liga_oficial",
        })
    if not any(b.get("source") in inventado for b in salida):
        confirmado = True
    return salida, confirmado


def busca_canales(parrilla: list, local: str, visitante: str) -> list:
    """Canales de ESTE partido dentro de la parrilla de la jornada.

    Devuelve [] si no hay una coincidencia clara. Se exige que casen los DOS
    equipos y en el mismo orden: si solo casa uno, podría ser otro partido
    del mismo equipo en otra jornada.
    """
    for p in parrilla or []:
        if _casa(local, p["local"]) and _casa(visitante, p["visitante"]):
            return p["canales"]
    return []


def _extrae_next_data(html: str) -> dict:
    """Saca el JSON de __NEXT_DATA__ del HTML.

    Devuelve {} si no está o no parsea: la página pudo cambiar, y eso no es
    motivo para romper nada.
    """
    m = re.search(
        r'<script[^>]+id="__NEXT_DATA__"[^>]*>(.*?)</script>',
        html,
        re.S,
    )
    if not m:
        return {}
    try:
        return json.loads(m.group(1))
    except Exception:
        return {}


async def _pide(url: str) -> str:
    """Una petición, respetando el Crawl-delay de 30 s de su robots.txt."""
    global _ultima_peticion
    async with _candado:
        espera = _CRAWL_DELAY - (time.monotonic() - _ultima_peticion)
        if espera > 0:
            await asyncio.sleep(espera)
        _ultima_peticion = time.monotonic()
        async with httpx.AsyncClient(
            timeout=6,
            follow_redirects=True,
            headers={"User-Agent": "DondeVer.app (+https://dondever.app)"},
        ) as cli:
            r = await cli.get(url)
            r.raise_for_status()
            return r.text


async def canales_de_liga(liga_slug: str) -> list:
    """Parrilla de la jornada en curso de `liga_slug`. NUNCA bloquea.

    Devuelve una lista de {"local", "visitante", "canales"}, donde canales es
    [{"channel": "...", "url": None}, ...]. Lista vacía si la liga no es una
    de las tres, si todavía no hay nada en caché, si la web falla, o si el
    formato cambió. Nunca lanza.

    Se devuelve lista y no diccionario a propósito: los nombres de los
    equipos no casan literalmente entre nuestra fuente y la suya, así que la
    búsqueda es por tokens (ver busca_canales) y no por clave exacta.

    POR QUÉ NO BLOQUEA, que es lo importante
    ----------------------------------------
    La primera versión pedía la página dentro de la petición del usuario. Eso
    significaba que un visitante podía esperar hasta 12 segundos por el
    tiempo de espera de laliga.com, y hasta 30 más si el candado del
    crawl-delay estaba ocupado por otra competición. Render corta mucho antes
    y devuelve 502: una fuente externa lenta se convertía en una caída del
    sitio, y además en la página más lenta, no en la menos importante.

    Ahora, si la caché está fría, se devuelve lo que haya —normalmente nada—
    y se calienta en segundo plano. El primer visitante tras un reinicio ve
    el partido sin el canal español; el siguiente ya lo ve. Es un precio
    pequeño comparado con un 502, y sobre todo: el sitio nunca depende de que
    un tercero conteste a tiempo.
    """
    competicion = COMPETICIONES.get(liga_slug)
    if not competicion:
        return []

    if liga_slug in _cache:
        return _cache[liga_slug]

    # Caché fría: se lanza la carga en segundo plano y se contesta ya.
    if liga_slug not in _calentando:
        _calentando.add(liga_slug)
        try:
            asyncio.create_task(_calienta(liga_slug, competicion))
        except RuntimeError:
            # Sin bucle de eventos (un script, una prueba): no se calienta y
            # tampoco se rompe nada.
            _calentando.discard(liga_slug)
    return _ultimo_bueno.get(liga_slug, [])


async def _calienta(liga_slug: str, competicion: str) -> None:
    """Pide la parrilla y la deja en caché. Corre fuera de la petición."""
    try:
        await _rellena(liga_slug, competicion)
    except Exception as e:
        logger.warning("canales_laliga: fallo calentando %s: %s", liga_slug, e)
    finally:
        _calentando.discard(liga_slug)


async def _rellena(liga_slug: str, competicion: str) -> list:
    """La carga de verdad. Separada para poder probarla."""
    try:
        html = await _pide(_URL.format(competicion=competicion))
    except Exception as e:
        logger.warning("laliga.com no responde para %s: %s", liga_slug, e)
        return _ultimo_bueno.get(liga_slug, [])

    datos = _extrae_next_data(html)
    partidos = (
        datos.get("props", {}).get("pageProps", {}).get("matches")
        if isinstance(datos, dict)
        else None
    )
    if not isinstance(partidos, list) or not partidos:
        # Formato cambiado o jornada vacía: se avisa una vez y se deja todo
        # como estaba. Es exactamente el caso en que NO hay que inventar.
        logger.warning(
            "laliga.com: no encuentro matches[] en %s; ¿cambió el formato?",
            liga_slug,
        )
        return _ultimo_bueno.get(liga_slug, [])

    salida: list = []
    for p in partidos:
        try:
            local = (p.get("home_team") or {}).get("name") or ""
            visita = (p.get("away_team") or {}).get("name") or ""
            canales = p.get("channels") or []
            if not (local and visita and canales):
                continue
            nombres = []
            for c in canales:
                n = _bonito((c or {}).get("name") or "")
                if n and n not in nombres:
                    nombres.append(n)
            if not nombres:
                continue
            salida.append({
                "local": local,
                "visitante": visita,
                "canales": [{"channel": n, "url": None} for n in nombres],
            })
        except Exception:
            # Un partido con el JSON raro no puede tirar los otros diez.
            continue

    if salida:
        _cache[liga_slug] = salida
        _ultimo_bueno[liga_slug] = salida
    return salida
