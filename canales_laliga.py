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
import datetime as _dt
import json
import logging
import re
import time
import unicodedata
from datetime import datetime as _datetime, timezone as _timezone
from zoneinfo import ZoneInfo as _ZoneInfo

import httpx
from cachetools import TTLCache

logger = logging.getLogger("dondever.laliga")


# Las tres competiciones que publica laliga.com, con el slug que usa el sitio.
# OJO con "liga-f": va por OTRO camino del codigo.
#
# La-liga y segunda se resuelven con ESPN, asi que las procesa
# parse_espn_events_enriched. Liga F se resuelve con TheSportsDB y la procesa
# parse_sportsdb_standalone_events. Por eso el enganche de este modulo esta
# DUPLICADO en las dos funciones de sports_api.py: no es un descuido.
#
# Estuvo fuera de esta lista entre el 15 y el 16/12/2026, cuando se descubrio
# que solo habria calentado una cache que nadie consultaba. Vuelve ahora que
# el segundo enganche existe y esta probado.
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

# asyncio solo guarda una referencia debil a las tareas: sin esto, el
# recolector puede llevarse una a medias, su `finally` no corre, y el slug se
# queda en _calentando para siempre -> esa liga no vuelve a calentarse hasta
# reiniciar el servidor.
_tareas: set = set()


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
    return " ".join(re.sub(r"[^a-z0-9 ]+", " ", s.lower()).split())


# Palabras que NO distinguen a un club de otro: formas jurídicas, "club de
# fútbol" y conectores. Solo eso.
#
# La primera versión de esta lista metía también "real", "atletico",
# "athletic", "sociedad" y "racing". Fue un error grave: dejaba
# "Atlético de Madrid" y "Real Madrid" reducidos los dos a {madrid}, y los
# dos Racing a {racing}. Con la regla de abajo eso bastaba para emparejarlos,
# y como el default español se retira, el partido quedaba CONFIRMADO con el
# canal de otro. Afirmar un canal falso es el peor fallo posible en este
# sitio, peor que no decir nada.
#
# Regla para tocar esta lista: solo entra una palabra si NINGÚN equipo se
# distingue por ella. "Real" distingue (Real Madrid / Atlético de Madrid),
# "SAD" no.
_RUIDO = {
    "club", "clube", "deportivo", "deportiva", "deportivos",
    "cf", "fc", "sad", "sd", "cd", "ud", "ca", "ce", "rc", "rcd", "ad",
    "sa", "sl", "cp", "ud",
    "de", "del", "la", "el", "los", "las",
    "futbol", "football", "balompie", "balonpie",
    "esportiva", "esports", "unio", "centre", "union",
    "d", "r", "s", "y", "e",
    # Marcas de equipo femenino: RUIDO, no marca distintiva.
    #
    # Comprobado el 16/12/2026 en laliga.com/futbol-femenino: la liga NO las
    # usa ("Athletic Club", "Futbol Club Barcelona", "Real Madrid Club de
    # Futbol") y nosotros si ("Athletic Club Women", "Barcelona Femeni").
    # Tratarlas como marca, exigiendo que coincidan, dejaba Liga F entera sin
    # emparejar.
    #
    # Y no hay riesgo de confundir el equipo femenino con el masculino: cada
    # parrilla es de UNA competicion, asi que en la de Liga F todos los
    # equipos son femeninos y la palabra no distingue a nadie.
    "femenino", "femenina", "femeni", "femenines", "fem", "femeninas",
    "women", "womens", "feminas", "femenin",
}

# Palabras que comparten demasiados clubes españoles como para identificar a
# uno por sí solas. No son ruido —"Real Madrid" no es "Atlético de Madrid"—
# pero tampoco bastan para emparejar por subconjunto.
_DEBILES = {
    "real", "racing", "madrid", "union", "sporting", "atletico", "athletic",
    "basket", "baloncesto", "futbol",
    # El Espanyol se llama oficialmente "RCD Espanyol de Barcelona": sin esto,
    # "Barcelona Femení" casaría con el Espanyol por la palabra "barcelona".
    # El Barça sigue emparejando porque sus dos conjuntos quedan IGUALES.
    "barcelona",
}

# Marcas de FILIAL. No identifican al club, pero si distinguen a dos equipos
# del mismo club que juegan en la misma competicion: "Athletic Club" no es
# "Athletic Club B". Por eso tienen que coincidir en los dos lados o en
# ninguno.
#
# "B" y "II" significan lo mismo y se tratan igual: nuestra fuente escribe
# una cosa y la liga otra para el mismo filial.
_FILIAL = {
    "b", "ii", "c", "fortuna", "promesas", "juvenil", "castilla", "atletic",
}

_FILIAL_IGUALES = {"ii": "b"}


def _marcas(tokens: set) -> set:
    """Marcas de filial de un nombre, con los sinonimos unificados."""
    return {_FILIAL_IGUALES.get(t, t) for t in tokens & _FILIAL}


def _tokens(nombre: str) -> set:
    """Todas las palabras con valor identificativo de un nombre de equipo."""
    return {p for p in _norm(nombre).split() if p and p not in _RUIDO}


def _casa(nuestro: str, suyo: str) -> bool:
    """¿Son el mismo equipo?

    El sitio usa nombres cortos, de ESPN ("Eldense", "Sporting Gijón"), y la
    liga publica los oficiales largos ("Club Deportivo Eldense", "Real
    Sporting de Gijón SAD"). No sirve comparar cadenas iguales.

    Dos condiciones, y las dos hacen falta:

      1. Las marcas de filial coinciden exactamente. "Athletic Club" no es
         "Athletic Club B", aunque compartan "athletic".

      2. Los tokens identificativos de uno están TODOS dentro de los del
         otro. Subconjunto, no intersección: "Atlético de Madrid"
         ({atletico, madrid}) y "Real Madrid" ({real, madrid}) comparten
         "madrid" pero ninguno contiene al otro, así que no casan. Con la
         regla anterior —bastaba un token común— sí casaban, y el sitio
         afirmaba el canal del otro partido.

    Ante la duda, no emparejar: el partido se queda como estaba, y eso
    siempre es preferible a atribuirle el canal de otro.
    """
    a, b = _tokens(nuestro), _tokens(suyo)
    # Nombres que son todo ruido ("Athletic Club", "Real Sociedad",
    # "Deportivo"): se cae al nombre entero en vez de quedarse sin tokens,
    # que es lo que hacía que esos equipos no emparejaran nunca.
    if not a:
        a = set(_norm(nuestro).split())
    if not b:
        b = set(_norm(suyo).split())
    if not a or not b:
        return False

    if _marcas(a) != _marcas(b):
        return False

    fuertes_a, fuertes_b = a - _FILIAL, b - _FILIAL
    if not fuertes_a or not fuertes_b:
        return False
    if not (fuertes_a <= fuertes_b or fuertes_b <= fuertes_a):
        return False

    # Un nombre que solo aporta palabras compartidas por muchos clubes no
    # puede emparejar por subconjunto. "Real Unión" se queda en {real}, que
    # es subconjunto de {real, oviedo}: sin esta regla, Real Unión casaba con
    # Real Oviedo. Si los dos conjuntos son IGUALES sí vale, porque entonces
    # no se está infiriendo nada.
    menor = fuertes_a if len(fuertes_a) <= len(fuertes_b) else fuertes_b
    if fuertes_a != fuertes_b and menor <= _DEBILES:
        return False
    return True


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
        # El alias se busca por el nombre exacto y, si falla, sin distinguir
        # mayúsculas: laliga.com escribe "tdp", "3cat" y
        # "LALIGA TV HYPERMOTION" con criterios distintos.
        #
        # Y si aun así no está, se inventa uno MÍNIMO con país ES. Sin eso el
        # canal llega con info={} y ningún consumidor lo reconoce como
        # español: se ordena como si fuera global y no sale en las vistas por
        # país. El país lo sabemos con certeza, porque la fuente es la liga
        # española hablando de su propia competición.
        info = alias.get(c["channel"])
        if info is None:
            minus = {k.lower(): v for k, v in alias.items()}
            info = minus.get(c["channel"].lower())
        if info is None:
            info = {"name": c["channel"], "country": "ES", "type": "cable"}
        salida.append({
            "channel": c["channel"],
            "market": "ES",
            "info": info,
            "url": None,
            "is_us_regional": False,
            "source": "liga_oficial",
        })
    if not any(b.get("source") in inventado for b in salida):
        confirmado = True
    return salida, confirmado


# Cuántos días alrededor de hoy puede cubrir la parrilla descargada, para las
# entradas cuyo `date` no se pudo leer.
_VENTANA_DIAS = 8


def _misma_fecha(entrada: dict, fecha, hoy) -> bool:
    """¿La entrada de la parrilla puede ser de un partido de `fecha`?"""
    # La guardia de fecha None es la misma que en canales_feb. Hoy es
    # inalcanzable porque busca_canales sale antes, pero sin ella un reordenado
    # daría TypeError, y el except de sports_api se lo tragaría entero.
    if fecha is None:
        return False
    suya = entrada.get("fecha")
    if suya is not None:
        return fecha == suya
    return abs((fecha - hoy).days) <= _VENTANA_DIAS


def busca_canales(parrilla: list, local: str, visitante: str,
                  fecha=None, hoy=None) -> list:
    """Canales de ESTE partido dentro de la parrilla de la jornada.

    Devuelve [] si no hay UNA coincidencia y solo una. Se exige:

      · que el partido sea de la MISMA FECHA que la entrada de la parrilla;
      · que casen los dos equipos, y en el mismo orden (local con local): si
        solo casa uno, podría ser otro partido del mismo equipo;
      · que no haya dos entradas candidatas. Si la parrilla ofrece dos, el
        emparejamiento es ambiguo y no se puede afirmar ninguna. Preferimos
        quedarnos sin canal a poner el del partido de al lado.

    LO DE LA FECHA ES UN ARREGLO, Y DE LOS GORDOS (16/12/2026)
    ---------------------------------------------------------
    La parrilla que se descarga es SIEMPRE la de la jornada en curso. Pero el
    sitio sirve partidos de cualquier fecha: la portada acepta ?date=YYYYMMDD,
    /canal/{slug} también, y _res_terminados pide los días anteriores para los
    resultados. Sin comparar fechas, la parrilla de esta semana se aplicaba
    igual a partidos de hace meses.

    Y en una liga de ida y vuelta eso no es un caso raro, es la norma: cada
    partido de la jornada en curso es la INVERSA exacta de uno ya jugado, y la
    regla del orden invertido de más abajo emparejaba justo ese. Cada semana se
    reescribía una docena de páginas de partidos antiguos —indexadas— con los
    canales de la jornada en curso, y marcadas como confirmadas.

    Lo encontró una revisión del módulo hermano, canales_feb.py, donde el
    mismo fallo estaba recién escrito.
    """
    hoy = hoy or _dt.date.today()
    if fecha is None:
        # Sin fecha no se puede comprobar que la parrilla hable de ESTE
        # partido y no de su vuelta.
        return []
    posibles = [p for p in (parrilla or []) if _misma_fecha(p, fecha, hoy)]

    candidatas = [
        p for p in posibles
        if _casa(local, p["local"]) and _casa(visitante, p["visitante"])
    ]

    # Si no casa en ese orden, se prueba al revés.
    #
    # Comprobado en producción el 16/12/2026: nuestra fuente decía "Granada vs
    # Castellón" y la liga "CD Castellón vs Granada CF" para el mismo partido
    # de la jornada 19. ESPN y LaLiga no siempre coinciden en quién es local,
    # y por ese desacuerdo se perdía el canal.
    #
    # Es seguro porque la parrilla es UNA jornada: un equipo juega una vez, y
    # el partido de vuelta cae meses después, en otra jornada. Así que si
    # A-B no casa pero B-A sí, es el mismo encuentro visto al revés, no otro.
    # Se sigue exigiendo que haya una sola candidata.
    if not candidatas:
        candidatas = [
            p for p in posibles
            if _casa(visitante, p["local"]) and _casa(local, p["visitante"])
        ]
        if len(candidatas) == 1:
            logger.info(
                "canales_laliga: %s vs %s casa invertido con %s vs %s",
                local, visitante,
                candidatas[0]["local"], candidatas[0]["visitante"],
            )

    if len(candidatas) != 1:
        if len(candidatas) > 1:
            logger.warning(
                "canales_laliga: %s vs %s casa con %d partidos; no se asigna",
                local, visitante, len(candidatas),
            )
        return []
    return candidatas[0]["canales"]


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
            _t = asyncio.create_task(_calienta(liga_slug, competicion))
            _tareas.add(_t)
            _t.add_done_callback(_tareas.discard)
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
        # Tambien se cachea el fallo, por el mismo motivo: si no, cada visita
        # reintenta contra una web que ya sabemos que no contesta.
        logger.warning("laliga.com no responde para %s: %s", liga_slug, e)
        respaldo = _ultimo_bueno.get(liga_slug, [])
        _cache[liga_slug] = respaldo
        return respaldo

    datos = _extrae_next_data(html)
    partidos = (
        datos.get("props", {}).get("pageProps", {}).get("matches")
        if isinstance(datos, dict)
        else None
    )
    if not isinstance(partidos, list) or not partidos:
        # Formato cambiado o jornada vacía: se avisa una vez y se deja todo
        # como estaba. Es exactamente el caso en que NO hay que inventar.
        # Se cachea también aquí. Esta rama cubre la jornada sin publicar y
        # el cambio de formato, que son situaciones que duran horas o días:
        # sin cachearlas, cada visita vuelve a pedir la página. Era el camino
        # que más tráfico generaba contra laliga.com y el que se me escapó al
        # añadir la caché negativa, porque sale antes del final de la función.
        logger.warning(
            "laliga.com: no encuentro matches[] en %s; ¿cambió el formato?",
            liga_slug,
        )
        respaldo = _ultimo_bueno.get(liga_slug, [])
        _cache[liga_slug] = respaldo
        return respaldo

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
            # La fecha, en hora de ESPAÑA. Es lo que permite comprobar que la
            # parrilla habla de este partido y no de su vuelta; ver
            # busca_canales. El JSON la da en UTC ("2026-12-12T15:15:00+00:00")
            # y un partido de las 21:00 en Madrid son las 20:00 UTC del mismo
            # día en invierno, pero en verano uno de las 00:30 cae en el día
            # anterior en UTC: hay que convertir, no cortar la cadena.
            fecha_es = None
            bruta = (p.get("date") or "").strip()
            if bruta:
                try:
                    _t = _datetime.fromisoformat(bruta.replace("Z", "+00:00"))
                    if _t.tzinfo is None:
                        _t = _t.replace(tzinfo=_timezone.utc)
                    fecha_es = _t.astimezone(_ZoneInfo("Europe/Madrid")).date()
                except Exception:
                    fecha_es = None
            if fecha_es is None:
                # Avisar. Si laliga.com renombra el campo o cambia el formato,
                # TODAS las entradas se quedan sin fecha y la parrilla entera
                # cae al modo de ventana de días, que es más flojo. Sin este
                # aviso eso pasaba en completo silencio.
                logger.warning(
                    "canales_laliga: %s sin fecha legible (date=%r); la "
                    "comprobacion de jornada se afloja para ese partido",
                    liga_slug, bruta,
                )
            salida.append({
                "local": local,
                "visitante": visita,
                "fecha": fecha_es,
                "canales": [{"channel": n, "url": None} for n in nombres],
            })
        except Exception:
            # Un partido con el JSON raro no puede tirar los otros diez.
            continue

    # Se cachea SIEMPRE, tambien el resultado vacio. La version anterior solo
    # guardaba si habia algo, asi que una jornada sin canales todavia
    # publicados —lo normal entre jornadas— dejaba la cache fria y cada
    # visita lanzaba otra peticion: unas 2.880 al dia por competicion con el
    # crawl-delay de 30 s. La forma mas rapida de que laliga.com bloquee la
    # IP de Render.
    #
    # _ultimo_bueno, en cambio, solo se pisa cuando hay datos: es el respaldo
    # para cuando la web falla, y un vacio no debe borrar lo que ya sabiamos.
    _cache[liga_slug] = salida
    if salida:
        _ultimo_bueno[liga_slug] = salida
    return salida
