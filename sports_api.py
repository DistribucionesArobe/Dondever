"""
Sports data fetcher — pulls schedules from ESPN's public API
and enriches with TV broadcast data from TheSportsDB Premium.
"""
from __future__ import annotations

import httpx
import asyncio
import logging
import os
import re
import unicodedata as _ud
from datetime import datetime, timezone, timedelta, date
from typing import Optional
from cachetools import TTLCache

from config import (
    ESPN_BASE, SPORTSDB_BASE, SPORTSDB_KEY,
    LEAGUES, ALL_LEAGUES, CHANNEL_ALIASES, ESPN_CHANNEL_NORMALIZE, TZ_MX, TEAM_ALIASES,
    PAYING_BOOKMAKER_KEYS,
)

logger = logging.getLogger("dondever.sports")


def _sin_acentos_api(t: str) -> str:
    """Minúsculas sin acentos, para comparar nombres de equipo.

    Los slugs y los nombres que guardamos no llevan acento ("america", "leon")
    y los de las APIs sí ("Club América"). Comparar en crudo hacía que la
    página del América no encontrara ni su propio partido.
    """
    return "".join(c for c in _ud.normalize("NFD", (t or "").lower())
                   if _ud.category(c) != "Mn")

# ── ESPN status description → Spanish translation ──
_STATUS_ES = {
    "Scheduled": "Programado",
    "In Progress": "En vivo",
    "Final": "Final",
    "Final/OT": "Final/Prórroga",
    "Final/SO": "Final/Shootout",
    "Postponed": "Pospuesto",
    "Cancelled": "Cancelado",
    "Suspended": "Suspendido",
    "Delayed": "Demorado",
    "Rain Delay": "Demora por lluvia",
    "Halftime": "Medio tiempo",
    "End of Period": "Fin del periodo",
    "Full Time": "Tiempo completo",
    "After Extra Time": "Después de prórroga",
    "After Penalties": "Después de penales",
    "Abandoned": "Abandonado",
    "1st Half": "1er Tiempo",
    "2nd Half": "2do Tiempo",
    "Pre-Game": "Por iniciar",
    "Warmup": "Calentamiento",
    "End of Regulation": "Fin del tiempo regular",
    # ESPN alterna entre "1st Half" y "First Half" según el deporte/competición
    "First Half": "1er Tiempo",
    "Second Half": "2do Tiempo",
    "End of 1st Half": "Fin del 1er tiempo",
    "End of 2nd Half": "Fin del 2do tiempo",
    "Extra Time": "Tiempo extra",
    "1st Extra Time": "1er tiempo extra",
    "2nd Extra Time": "2do tiempo extra",
    "Penalties": "Penales",
    "Shootout": "Tanda de penales",
    "1st Quarter": "1er cuarto",
    "2nd Quarter": "2do cuarto",
    "3rd Quarter": "3er cuarto",
    "4th Quarter": "4to cuarto",
    "Overtime": "Tiempo extra",
    "End of Game": "Fin del partido",
    "In Progress": "En juego",
    "Scheduled": "Programado",
}


def _translate_status(desc: str) -> str:
    """Translate ESPN status description to Spanish."""
    if desc in _STATUS_ES:
        return _STATUS_ES[desc]
    # Try case-insensitive match
    for en, es in _STATUS_ES.items():
        if en.lower() == desc.lower():
            return es
    return desc

def nfl_mx_channels(us_channels: list[str]) -> list[str]:
    """Canales de México para un juego de NFL, a partir de quién lo pasa en EE.UU.

    Derechos en México, temporada 2026 (verificado el 06/10/2026):
      · ESPN y Disney+        → 19 Sunday Night + 19 Monday Night + 6 playoffs
                                (El Financiero 08/09/2026)
      · FOX, FOX+ y FOX One   → Thursday Night, 4 dominicales, playoffs de la
                                Liga Nacional, Thanksgiving, Pro Bowl y Super
                                Bowl (Récord 14/08/2026, Infobae 12/08/2026)
      · Canal 5 y ViX         → 23 de fase regular y 12 de playoffs en abierto,
                                más 15 exclusivos de ViX y el Super Bowl
      · Netflix               → Australia, Thanksgiving, Navidad, semana 18
      · NFL Game Pass (DAZN)  → TODOS los partidos

    CORREGIDO el 06/10/2026: decía "Fox Sports MX", que es el canal lineal
    viejo de Lauman. La NFL pasó al FOX nuevo, cuya plataforma es FOX One.
    Mandar al lector a Fox Sports MX es mandarlo a un canal que no tiene el
    partido. Misma confusión que ya había costado dos veces hoy.
    """
    out: list[str] = []

    def add(*chs):
        for c in chs:
            if c not in out:
                out.append(c)

    joined = " ".join(c.lower() for c in us_channels)
    if "netflix" in joined:
        add("Netflix")
    if "prime" in joined or "amazon" in joined:           # Thursday Night Football
        add("FOX One")
    if "espn" in joined or "abc" in joined:               # Monday Night Football
        add("ESPN MX", "Disney+")
    if "nbc" in joined or "peacock" in joined:            # Sunday Night Football
        add("ESPN MX", "Disney+")
    if "cbs" in joined or "fox" in joined:                # ventanas dominicales
        add("FOX One")
    # Todos los partidos, siempre. Va al final porque es el último recurso
    # para el lector, pero es el único renglón de esta función que es un HECHO
    # y no una inferencia: ver PLATAFORMAS_TODOS_LOS_PARTIDOS.
    add("NFL Game Pass")
    return out


def _normalize_channel(raw: str) -> str:
    """Normalize ESPN's truncated channel names to canonical form."""
    raw = raw.strip()
    # Direct lookup in normalize map
    if raw in ESPN_CHANNEL_NORMALIZE:
        return ESPN_CHANNEL_NORMALIZE[raw]
    # Check if raw is a prefix of a known channel
    for truncated, canonical in ESPN_CHANNEL_NORMALIZE.items():
        if raw.lower() == truncated.lower():
            return canonical
    return raw



# ══ 16/11/2026 — EL TAMAÑO ERA DE CUANDO HABÍA 47 LIGAS ══
#
# El comentario de _tv_cache decía "~47 ligas" y ya no es verdad: hoy
# config.LEAGUES tiene 65 y ALL_LEAGUES 70. Su clave es liga+fecha y cada
# petición pide hoy y mañana, así que son 140 claves peleando por 96 huecos:
# un tercio se desaloja ANTES de caducar y se vuelve a pedir a la API en cada
# visita. Eso es lo que llenó el log de Render de "429 Too Many Requests" de
# TheSportsDB (límite: 100 peticiones por minuto COMPARTIDAS por todo el
# sitio, ver el docstring de _fetch_sportsdb_season en events_api.py), el día
# que el servicio se quedó sin memoria y se cayó cuatro veces en una mañana.
#
# REGLA PARA LA PRÓXIMA LIGA: este número va atado a len(ALL_LEAGUES) x las
# fechas que se piden. No es un número mágico. Si se queda corto otra vez, el
# síntoma es el mismo: 429 en el log y llamadas repetidas.
#
# _cache SE QUEDA EN 64 A PROPÓSITO. Lo subí a 160 y lo revertí al revisar:
# no hay NINGUNA evidencia de que esté desalojando. Los 429 del log son todos
# de TheSportsDB, no de ESPN, y guarda el scoreboard entero de un día (todos
# los partidos con competidores, emisoras y momios), que no sé cuánto pesa
# porque no puedo medirlo sin red. Agrandar a ojo una caché de tamaño
# desconocido, en un proceso que se está muriendo de memoria, es exactamente
# el error que acabo de evitar con las cachés de HTML — donde la sospecha
# también parecía razonable y al medirla resultaron ser 30 MB de 2.048.
#
# Su clave es espn:{sport}:{league}:{date} y hay rutas que piden 5 días
# pasados y varios futuros, así que 64 PUEDE quedarse corto. Pero eso se
# arregla midiendo el peso de una entrada en producción, no adivinando aquí.
#
# MEDIDO el 06/12/2026, que es lo que faltaba arriba. Render avisó por correo
# de ancho de banda excedido: 31,99 GB de los 25 GB incluidos, y a día 6 del
# mes. El desglose señala al culpable sin ambigüedad:
#
#     Service-Initiated   26,75 GB   ← nosotros llamando hacia fuera
#     HTTP Responses       5,24 GB   ← lo que bajan los visitantes
#
# El 84% del tráfico no son lectores: es este proceso pidiendo marcadores.
# Son 4,5 GB al día.
#
# Y el peso de una entrada, que era el dato que faltaba: el scoreboard de
# LaLiga de hoy pesa 54 KB de JSON (medido pidiéndolo). Con ~50 ligas, una
# pasada completa son unos 3 MB. 4,5 GB/día entre 3 MB da ~1.500 pasadas
# diarias: una cada 57 segundos, con un TTL de 300. La caché no está
# reteniendo NADA en la práctica.
#
# La causa es la que el comentario de arriba sospechaba: 64 huecos para
# espn:{sport}:{league}:{date}. Con ~50 ligas y hoy+mañana ya son 100 claves
# peleando por 64; con las rutas que piden días pasados, más. Se expulsan
# entre ellas antes de que expire el TTL, así que cada petición vuelve a
# pedirlo todo. Es el mismo fallo que _tv_cache tenía y se corrigió subiéndola
# a 224, y el mismo que _sportsdb_events_cache (20 → 320).
#
# 256 × 54 KB ≈ 14 MB, y cubre 50 ligas × 5 días con holgura. Es una fracción
# de lo que miden las cachés de HTML (30 MB) y no acerca al proceso al OOM que
# costó resolver en noviembre.
_cache = TTLCache(maxsize=256, ttl=300)
# _tv_cache SÍ se sube, y con prueba: los 429 del log son de este endpoint.
# La clave lleva fecha y cada petición pide hoy + mañana → 70 ligas x 2 = 140
# claves peleando por 96 huecos. Guarda la lista de eventos de UN día de UNA
# liga, que es pequeña. 224 deja margen para el próximo puñado de ligas.
_tv_cache = TTLCache(maxsize=224, ttl=14400)
# Enfriamiento tras un fallo (429, timeout). 2 min. Ver fetch_sportsdb_schedule.
_tv_fail_cache = TTLCache(maxsize=224, ttl=120)
# Último resultado BUENO por clave, para no devolver vacío durante un 429.
# Va acotado a propósito: un dict normal aquí crecería sin techo y acabaría
# siendo la fuga de memoria que estamos persiguiendo. 6 h cubre una jornada.
_tv_stale = TTLCache(maxsize=224, ttl=21600)
# Track when TheSportsDB is rate-limiting us to avoid flooding with 429s
_sportsdb_blocked_until = 0  # timestamp when we can retry
# Odds cache: 6h TTL — reduced from 200 to 50
# Créditos mensuales del plan de the-odds-api (cada request cuesta 1 crédito por mercado).
# Plan gratis = 500 → modo ahorro: solo h2h, caché 12 h y solo ligas prioritarias (~15 créditos/día).
ODDS_MONTHLY_CREDITS = int(os.getenv("ODDS_MONTHLY_CREDITS", "20000") or 20000)
ODDS_LOW_MODE = ODDS_MONTHLY_CREDITS <= 1000
ODDS_MARKETS = os.getenv("ODDS_MARKETS", "h2h" if ODDS_LOW_MODE else "h2h,spreads,totals")
_ODDS_TTL = 43200 if ODDS_LOW_MODE else 21600
_odds_cache = TTLCache(maxsize=50, ttl=_ODDS_TTL)
_odds_request_count = 0  # track requests this process lifetime
_odds_fail_cache = TTLCache(maxsize=50, ttl=600)
ODDS_DIAG: dict = {"key_configured": bool(os.getenv("ODDS_API_KEY", "")), "last_status": None, "remaining": None,
                   "used": None, "last_error": "", "errors": 0, "events_by_sport": {},
                   "monthly_credits": ODDS_MONTHLY_CREDITS, "low_mode": ODDS_LOW_MODE, "markets": ODDS_MARKETS}
_ODDS_MONTHLY_BUDGET = 6000  # ~6,666 effective requests with 3-market calls
# En modo ahorro solo pedimos cuotas de las ligas que generan clics de apuestas
ODDS_PRIORITY_LEAGUES = {"liga-mx", "nfl", "mlb", "nba", "champions", "premier-league", "la-liga", "libertadores", "ufc"}
_ODDS_RESERVE = 25  # créditos que dejamos sin usar para no quedar en 0 (la API regresa 401 al agotarse)

# ── Odds API (the-odds-api.com) ────────────────────────
ODDS_API_KEY = os.getenv("ODDS_API_KEY", "")
ODDS_API_BASE = "https://api.the-odds-api.com/v4/sports"

# Map our league slugs to the-odds-api sport keys
# Paid plan: all 19 leagues with 6h cache, ~7K credits/month of 20K budget.
ODDS_SPORT_MAP = {
    # Futbol
    "liga-mx": "soccer_mexico_ligamx",
    "premier-league": "soccer_epl",
    "la-liga": "soccer_spain_la_liga",
    "serie-a": "soccer_italy_serie_a",
    "bundesliga": "soccer_germany_bundesliga",
    "ligue-1": "soccer_france_ligue_one",
    "champions": "soccer_uefa_champs_league",
    "europa-league": "soccer_uefa_europa_league",
    "mls": "soccer_usa_mls",
    "liga-argentina": "soccer_argentina_primera_division",
    "liga-colombia": "soccer_colombia_primera_a",
    "libertadores": "soccer_conmebol_copa_libertadores",
    "sudamericana": "soccer_conmebol_copa_sudamericana",
    "copa-america": "soccer_conmebol_copa_america",
    # Copas domésticas
    "copa-del-rey": "soccer_spain_copa_del_rey",
    "fa-cup": "soccer_fa_cup",
    "carabao-cup": "soccer_england_efl_cup",
    "dfb-pokal": "soccer_germany_dfb_pokal",
    "coppa-italia": "soccer_italy_coppa_italia",
    "coupe-de-france": "soccer_france_coupe_de_france",
    # Copas internacionales
    "leagues-cup": "soccer_concacaf_leagues_cup",
    "club-world-cup": "soccer_fifa_club_world_cup",
    # Selecciones
    "euro": "soccer_uefa_european_championship",
    "nations-league": "soccer_uefa_nations_league",
    "gold-cup": "soccer_concacaf_gold_cup",
    # Futbol americano
    "nfl": "americanfootball_nfl",
    "college-football": "americanfootball_ncaaf",
    # Basquetbol
    "nba": "basketball_nba",
    "wnba": "basketball_wnba",
    # Beisbol
    "mlb": "baseball_mlb",
    # Hockey
    "nhl": "icehockey_nhl",
    # Combate
    "ufc": "mma_mixed_martial_arts",
}
# Priority order: fetch these first when budget is tight
ODDS_PRIORITY_LEAGUES = [
    "mlb", "nfl", "nba", "liga-mx", "premier-league",
    "champions", "la-liga", "mls", "nhl", "wnba",
]


# ── Default TV channels per league (fallback when ESPN has no broadcast info) ──
# Default TV channels per league (fallback when ESPN has no broadcast info)
# Updated Aug 2026 — sources: RÉCORD, Infobae, Mediotiempo
# ── Plataformas que llevan TODOS los partidos de una competencia en México ──
#
# Por qué esto existe aparte de DEFAULT_LEAGUE_CHANNELS:
#
# El diccionario de abajo contesta "¿en qué canal va ESTE partido?", y cuando
# no lo sabemos la respuesta es una suposición que hay que marcar como
# probable. Esta tabla contesta otra cosa: "¿hay una plataforma donde estén
# TODOS los partidos de esta competencia?".
#
# Y esa segunda afirmación, cuando es cierta, es cierta PARA CADA PARTIDO.
# "Todos los partidos de la NFL están en NFL Game Pass" no necesita dato por
# partido para ser verdad. Así que esto SÍ se puede publicar como hecho,
# mientras el canal lineal sigue diciendo "probable".
#
# De aquí salió la idea: el 06/10/2026 medimos los 43 partidos del día y
# México salió al 5%. El techo no era la fuente — era que las parrillas de TV
# solo listan televisión, y lo que falta (NHL, NBA, amistosos, UEFA) está en
# streaming, que no tiene parrilla que raspar. Para esos partidos la respuesta
# honesta y útil no es un canal mexicano: es la plataforma de la liga.
#
# REGLAS PARA AGREGAR UN RENGLÓN AQUÍ:
#   1. Tiene que ser TODOS los partidos, no "casi todos". Si quedan juegos
#      fuera, va abajo en DEFAULT_LEAGUE_CHANNELS, no aquí.
#   2. Tiene que estar disponible EN MÉXICO. Cuidado con las notas del
#      mercado hispano de Estados Unidos: Fox Deportes, UniMás y ESPN
#      Deportes son señales gringas, no mexicanas.
#   3. Fuente y fecha obligatorias. Sin eso no se pone.
#
# Lo de UEFA Nations League enseñó por qué: un default sin fuente ni fecha se
# vuelve mentira en silencio y nadie se da cuenta durante meses.
PLATAFORMAS_TODOS_LOS_PARTIDOS: dict[str, dict] = {
    "nfl": {
        "nombre": "NFL Game Pass",
        "via": "DAZN",
        "precio": "$3,600 MXN la temporada",
        "nota": "Señal estadounidense, en inglés.",
        # Tres fuentes mexicanas independientes, todas de 2026:
        #   Infobae 12/08/2026: "DAZN — Todos los juegos de temporada con
        #     suscripción a NFL Game Pass."
        #   El Financiero 08/09/2026: "tienen acceso a todos los partidos de
        #     la temporada mediante NFL Game Pass… En México se puede
        #     contratar mediante proveedores como DAZN o Prime Video."
        #   Expansión 11/09/2026: "3,600 pesos por todos los partidos de la
        #     temporada"; "Transmisión de la señal estadounidense nativa".
        "fuente": "Infobae 12/08/2026, El Financiero 08/09/2026, Expansión 11/09/2026",
        "verificado": "2026-10-06",
        "revisar": "2027-08",
    },
    "wnba": {
        "nombre": "WNBA League Pass",
        "via": "wnba.com o Prime Video México",
        "precio": "USD 39.99 al año",
        # Esta es la mejor verificada de las tres, porque sale del soporte
        # oficial de la WNBA y no de prensa:
        #   support.wnba.com (act. 12/08/2026): "In countries where WNBA
        #     League Pass is available, all games are available live, except
        #     in the US and Canada, where local and national blackouts apply."
        #   support.wnba.com (act. 17/03/2026): lista los países excluidos y
        #     México NO está en ella.
        #   support.wnba.com (act. 09/06/2026): confirma la compra vía
        #     Prime Video en México.
        # O sea: en México se ven TODOS en vivo, sin los bloqueos de EE.UU.
        "nota": "Sin bloqueos en México; los blackouts aplican solo en EE.UU. y Canadá.",
        "fuente": "support.wnba.com (blackouts 12/08/2026; disponibilidad 17/03/2026)",
        "verificado": "2026-10-06",
        "revisar": "2027-05",
    },
    # ── Investigadas y NO calificaron ──────────────────────────────────────
    #
    # MLB — MLB.TV NO entra. Sí está disponible fuera de Estados Unidos, pero
    # la propia MLB dice que no lleva todo (mlb.com/es, 10/02/2026): "ciertos
    # juegos de temporada regular y postemporada que son exclusivos de los
    # socios de medios nacionales de MLB estarán disponibles a través de las
    # plataformas de los socios y NO a través de una suscripción de MLB.TV".
    # Infobae afirma que sí lleva todos, pero contradice a la fuente oficial.
    # Entre las dos, le creo a MLB. Regla 1: si quedan juegos fuera, no entra.
    #
    # LIGA MX — no existe tal plataforma, y no por falta de búsqueda: los
    # derechos se negocian POR CLUB. Publimetro (16/07/2026): "un mismo
    # aficionado podría necesitar acceso a Canal 5, TV Azteca, TUDN, FOX, ViX,
    # FOX One, Disney+, Prime Video y Claro Sports, dependiendo del equipo al
    # que siga". En la jornada 10 los 9 partidos se repartieron entre seis
    # plataformas distintas. ViX Premium lleva solo a los clubes de
    # TelevisaUnivision. Para Liga MX la respuesta es por equipo, no por liga.
}


DEFAULT_LEAGUE_CHANNELS = {
    # ── Futbol México ──
    "liga-mx-femenil": ["TUDN", "ViX"],
    "liga-expansion": ["ESPN MX", "ViX"],
    "mls": ["Apple TV+", "ViX"],
    # ── Futbol Europa (2026-27 season) ──
    "premier-league": ["Fox Sports MX", "Max", "TNT Sports"],
    # ES 2026-27 verificado: Movistar y Orange llevan todos los partidos;
    # DAZN y Vodafone, cinco por jornada. No hay emision en abierto.
    # "DAZN Espana" fuera el 14/12/2026: no aparece en ninguno de los 10
    # partidos de la jornada en curso segun laliga.com. El canal espanol de
    # todos ellos es Movistar LALIGA; Orange y Vodafone lo redistribuyen, asi
    # que se quedan. SKY es el canal mexicano y tambien se queda, que este
    # sitio sirve a los dos mercados.
    "la-liga": ["SKY", "Movistar LaLiga", "Movistar Plus+", "Orange TV", "Vodafone TV"],
    # Segunda (04/11/2026): este diccionario es el que alimenta el bloque
    # "Canales habituales de {liga}" de /liga/, y es DISTINTO de
    # LEAGUE_CHANNELS_BY_COUNTRY, que es el de las fichas equipo×país. Al
    # añadir la Segunda sólo rellené el segundo, así que /liga/segunda salió
    # sin nombrar un solo canal. Mismas fuentes que allí.
    #
    # Movistar NO está, igual que en el otro diccionario: su página oficial
    # de la competición lleva ~957 días sin tocarse.
    #
    # Las autonómicas (Canal Sur, TV3, TVG, TV Canaria) tampoco: cada una
    # emite sólo el partido de SU club, y la frase de esta plantilla dice
    # "se transmite habitualmente por", sin sitio para matizar el alcance.
    # En las fichas de país sí están, porque allí cada canal lleva su campo
    # de alcance al lado.
    # Corregido el 14/12/2026 contra la fuente oficial. Decia
    # ["DAZN Espana", "Orange TV"]: DAZN tuvo estos derechos en temporadas
    # anteriores, esta no. En las jornadas 18 y 19 completas (22 partidos)
    # laliga.com no menciona DAZN ni una sola vez, y LALIGA TV HYPERMOTION
    # esta en los 22. Orange Futbol 2 aparece en 5, los autonomicos en 2:
    # eso es dato POR PARTIDO y lo pone canales_laliga.py, no una lista fija.
    "segunda": ["LaLiga TV Hypermotion"],
    # Primera Federación (11/11/2026). Fuente PRIMARIA para DAZN: su propia
    # sala de prensa, 3 de julio de 2026, "acuerdo con la Real Federación
    # Española de Fútbol (RFEF) para emitir la Primera Federación durante la
    # temporada 2026/27… diez partidos en directo por jornada durante la fase
    # regular, además de los playoffs de ascenso".
    #
    # Movistar Plus+ y FC Play salen de prensa (adslzone, roams), no de fuente
    # primaria, pero coinciden entre sí y no contradicen a DAZN. Van.
    #
    # Las autonómicas NO van en esta lista. Esta alimenta el bloque "Canales
    # habituales de {liga}" de /liga/, cuya frase es "se transmite
    # habitualmente por", y eso sería falso: TVG, Esport3, La 7 de Murcia,
    # Aragón TV y Betevé emiten SÓLO al equipo de su comunidad. Mismo criterio
    # que se aplicó a la Segunda el 04/11. Donde sí van, con su alcance
    # escrito al lado, es en LEAGUE_CHANNELS_BY_COUNTRY (server.py).
    #
    # LaLiga+ dejó de emitirla el 30/06/2026. Si alguien la ve en una guía
    # vieja, está caducada.
    "primera-federacion-g1": ["DAZN España", "Movistar Plus+", "FC Play"],
    "primera-federacion-g2": ["DAZN España", "Movistar Plus+", "FC Play"],
    # Liga F (13/11/2026). Aquí SÍ van las abiertas, al revés que en Primera
    # Federación, y la diferencia importa:
    #
    #   En 1ª Federación cada autonómica emite sólo a SU equipo, así que
    #   decir "se transmite habitualmente por TVG" sería falso para quince
    #   de los veinte clubes. Por eso allí quedaron fuera de esta lista.
    #
    #   En la Liga F no es así: RTVE y TV3 emiten CUATRO partidos de cada
    #   jornada, elegidos de toda la liga, no de un territorio. Cualquier
    #   equipo puede caer en abierto cualquier semana. La frase "se transmite
    #   habitualmente por" es cierta para los tres.
    #
    # DAZN va primero porque es la única que lleva los ocho.
    #
    # ══ CORREGIDO EL MISMO DÍA, Y LA CORRECCIÓN ES LA PARTE ÚTIL ══
    #
    # Primero puse aquí ["DAZN España", "RTVE", "TV3"] con el argumento de
    # que en la Liga F las abiertas eligen de toda la liga y cualquier equipo
    # puede caer en abierto. Eso es cierto COMO POSIBILIDAD y falso COMO
    # DATO DE PARTIDO, que es como se acaba publicando.
    #
    # El motivo: TheSportsDB no trae strTVStation en ninguno de los 240
    # partidos de esta liga (comprobado el 11/11). Con el campo vacío, la
    # línea `"channels": chs or list(_default_chs)` de más abajo le cuelga
    # ESTA LISTA ENTERA a CADA partido. O sea, el sitio diría que los ocho
    # partidos de la jornada están en RTVE y TV3 cuando sólo lo están cuatro.
    #
    # Y no todas las mentiras cuestan igual. Nombrar una plataforma de pago
    # que no lleva ese partido es una molestia; nombrar un canal GRATIS que
    # no lo lleva hace que alguien encienda La 1 y se pierda el partido. Esa
    # es la que no se puede permitir.
    #
    # Así que aquí queda sólo DAZN, que sí lleva los ocho y por tanto es
    # cierto partido a partido. Lo del abierto no se pierde: vive en
    # LEAGUE_CHANNELS_BY_COUNTRY (server.py), donde cada canal lleva su
    # alcance escrito al lado —"parte de los 4 partidos en abierto de cada
    # jornada"— y se lee como lo que es, una guía de la liga y no una
    # promesa sobre el partido de esta noche.
    "liga-f": ["DAZN España"],
    "serie-a": ["ESPN MX", "Disney+"],
    "bundesliga": ["Fox Sports MX"],
    "ligue-1": ["Fox Sports MX"],
    # Champions: se quitó "Fox Sports MX". En México la Champions es de TNT
    # Sports y se ve por TNT, Cinemax y HBO Max — Xataka México lo publicó como
    # "TNT Sports llega a México con la Champions League EN EXCLUSIVA por HBO
    # Max", y de10.com.mx (21/08/2025) lista la Concacaf Champions Cup entre lo
    # que Fox Sports México perdió. Dos señales en el mismo sentido.
    # Max y TNT Sports se quedan (México); M+ y Orange son de España.
    "champions": ["Max", "TNT Sports", "Liga de Campeones por M+", "Orange TV"],
    "europa-league": ["Fox Sports MX", "Max", "Liga de Campeones por M+", "Orange TV"],
    # ── Copas domésticas ──
    "copa-del-rey": ["SKY", "Movistar Plus+", "Orange TV"],
    "fa-cup": ["Fox Sports MX", "ESPN MX"],
    "carabao-cup": ["Fox Sports MX"],
    "dfb-pokal": ["Fox Sports MX"],
    "coppa-italia": ["ESPN MX", "Disney+"],
    # ══ VACIADA EL 15/11/2026, VISTO EN PRODUCCIÓN ══
    #
    # La portada mostraba 33 partidos de Coupe de France, TODOS con
    # "📺 Fox Sports MX · probable" y todos a las 07:00 AM:
    #
    #   Chatou vs Les Ulis · Massay vs Montlouis · Rochefort FC vs Juventus
    #   Papus · Veauche vs St Paul en Jarez · Violaines vs Vermelles…
    #
    # Son eliminatorias regionales de clubes amateur franceses. Ninguna
    # televisora mexicana las emite, y ESPN no devuelve emisor para ellas, así
    # que la línea `"channels": chs or list(_default_chs)` le colgaba esta
    # entrada a los 33. Es el mismo fallo que se corrigió a tiempo en la Liga F
    # (ver la nota larga de arriba), pero este ya estaba publicado.
    #
    # Buscado el 15/11/2026: NO hay fuente que confirme derechos de la Copa de
    # Francia en México para 2026-27. La única señal es una web de
    # programación que atribuye 7 emisiones históricas a TVC Deportes —no a
    # Fox— y que a 23/12/2025 no listaba ningún evento en vivo. Con eso no se
    # afirma nada: queda vacía y los partidos dicen "Por confirmar", que es la
    # verdad y es lo que ya hacemos con la NFL en México.
    #
    # Si algún día se confirma el emisor de una ronda final, va aquí CON fecha
    # y fuente, y aun así seguirá siendo falso para las rondas regionales: el
    # problema de fondo es que una copa de 33 partidos amateur no tiene un
    # canal por defecto, tenga o no derechos la final.
    "coupe-de-france": [],
    "us-open-cup": ["ESPN+", "Apple TV+"],
    "copa-argentina": ["ESPN", "TNT Sports"],
    # ── Copas internacionales ──
    "concacaf-cl": ["TUDN", "ViX", "Canal 5"],
    "copa-america": ["TUDN", "Canal 5", "ViX"],
    "world-cup": ["TUDN", "Canal 5", "Azteca 7", "ViX"],
    "club-friendly": ["TUDN", "ViX"],
    "leagues-cup": ["Apple TV+", "MLS Season Pass"],
    "club-world-cup": ["TUDN", "ViX", "Fox Sports MX"],
    # ── Selecciones ──
    "euro": ["Fox Sports MX", "Max"],
    "gold-cup": ["TUDN", "Canal 5", "ViX"],
    "wcq-conmebol": ["ESPN MX", "Disney+"],
    "wcq-concacaf": ["TUDN", "Canal 5", "ViX"],
    # UEFA Nations League: SIN default. Decía ["Fox Sports MX"] y la evidencia
    # va en contra, por tres vías independientes (06/10/2026):
    #
    #   1. La parrilla publicada de Fox Sports México de ese día no trae un
    #      solo partido de la competencia: solo Central Fox, La última
    #      palabra, +90, Le Mans y basquetbol de la Liga ACB.
    #   2. La medición de cobertura buscó los 10 partidos del día en los TRECE
    #      canales mexicanos que consultamos: 0 de 10.
    #   3. Los derechos 2026-27 para México no están confirmados públicamente,
    #      y lo que históricamente la transmitió fue Sky Sports y ViX, no Fox
    #      (Goal, Claro Sports).
    #
    # Cambiarlo a Sky o ViX sería intercambiar una suposición por otra. Mejor
    # no contestar: son 10 partidos al día afirmando un canal que la parrilla
    # contradice, y la página dice "Por confirmar", que es la verdad.
    #
    # Si algún día se confirman los derechos, aquí se pone y ya.
    # "nations-league": [...],
    "concacaf-nations": ["TUDN", "ViX"],
    # ── Futbol LATAM ──
    "liga-colombia": ["Win Sports+", "ESPN"],
    "liga-argentina": ["ESPN", "TNT Sports", "Disney+"],
    "liga-ecuador": ["GOLTV", "ESPN"],
    "liga-panama": ["TVMax", "RPC"],
    "liga-chile": ["TNT Sports", "ESPN"],
    "liga-peru": ["GOLPERU", "Liga1 Max"],
    "libertadores": ["ESPN", "Disney+", "Fox Sports MX"],
    "sudamericana": ["ESPN", "Disney+"],
    "liga-portugal": ["ESPN MX"],
    "eredivisie": ["ESPN MX"],
    # ── NFL 2026 ──
    # ACTUALIZADO el 06/10/2026. Decía ["ESPN MX", "Fox Sports MX", "TUDN",
    # "DAZN España"] y dos de esos estaban mal para México:
    #
    #   · "Fox Sports MX" → la NFL pasó al NUEVO FOX (FOX, FOX+ y FOX One).
    #     Récord 14/08/2026: "A partir de la temporada 2026, FOX transmitirá un
    #     amplio paquete de partidos de la NFL en territorio nacional… llegará
    #     a FOX y FOX+ en televisión, además del streaming mediante FOX One".
    #     Infobae 12/08/2026 detalla el paquete: Thursday Night Football, 4
    #     juegos dominicales, playoffs de la Liga Nacional, Thanksgiving,
    #     Pro Bowl y Super Bowl.
    #   · "TUDN" → el detalle del paquete de TelevisaUnivision es Canal 5 y
    #     ViX, no el canal TUDN. El Financiero 08/09/2026: "los juegos se
    #     reparten entre Canal 5, ViX, ESPN, Disney+"; el paquete son 23 de
    #     fase regular y 12 de playoffs en abierto, 15 más en ViX, y el Super
    #     Bowl. N+ 11/09/2026 documenta partidos concretos en Canal 5.
    #   · ESPN se queda: 19 Sunday Night, 19 Monday Night y 6 de playoffs
    #     (El Financiero 08/09/2026).
    #   · "ViX" va a secas, no "ViX Premium": está verificado que los juegos de
    #     la NFL van en la cuenta gratuita (la nota de N+ se titula "dónde ver
    #     NFL gratis"). Es lo contrario de Liga MX, que es ViX Premium.
    #
    # NO se pone "Netflix" aunque tiene juegos (Australia, Thanksgiving,
    # Navidad, uno de la semana 18): son fechas concretas, no un canal para
    # cualquier partido. Un default es para el partido genérico.
    #
    # Y lo más útil para el lector no está en esta lista: todos los partidos
    # están en NFL Game Pass vía DAZN. Eso vive en
    # PLATAFORMAS_TODOS_LOS_PARTIDOS, porque es un hecho y no una suposición.
    #
    # ES: DAZN en exclusiva. El acuerdo Movistar-DAZN no incluye futbol americano.
    # Revisar: al arrancar la temporada 2027.
    "nfl": ["Canal 5", "ViX", "ESPN MX", "FOX One", "DAZN España"],
    "college-football": ["ESPN MX"],
    # ── NBA 2025-26 ──
    # ES: Prime Video (Copa, Play-In, una final de conferencia y las Finales en
    # anos pares) y DAZN (el grueso de la temporada).
    "nba": ["ESPN MX", "Disney+", "Prime Video", "DAZN España"],
    # WNBA: SIN default de canal lineal. Decía ["ESPN MX", "Disney+"] y no se
    # pudo verificar ni uno. Todo lo que publica la prensa sobre WNBA en
    # español es del mercado de ESTADOS UNIDOS: el comunicado de ESPN dice
    # "ESPN Deportes will provide Spanish-language coverage", y ESPN Deportes
    # es la señal gringa, no ESPN México. No hay una sola página mexicana que
    # lo confirme.
    #
    # Y aquí no hace falta adivinar, porque la respuesta buena existe y está
    # verificada en PLATAFORMAS_TODOS_LOS_PARTIDOS: WNBA League Pass lleva
    # TODOS los partidos en vivo en México. El soporte oficial de la WNBA
    # (act. 12/08/2026): "all games are available live, except in the US and
    # Canada, where local and national blackouts apply" — y México no está en
    # la lista de países excluidos.
    #
    # O sea: cambiamos dos canales inventados por una plataforma comprobada.
    # Revisar: al arrancar la temporada 2027 (mayo).
    # "wnba": [...],
    # ── MLB 2026 ──
    # CORREGIDO el 06/10/2026. Decía ["ESPN MX", "Disney+", "Fox Sports MX",
    # "TUDN"] y dos de esos cuatro están mal:
    #
    #   · Fox Sports México PERDIÓ los derechos de MLB en agosto de 2025.
    #     (de10.com.mx, 21/08/2025: "han perdido los derechos de Liga MX,
    #     Concacaf Champions Cup, Fórmula 1, Premier League, WWE y más
    #     recientemente MLB"). Lo seguíamos publicando un año después.
    #   · TUDN no transmite juegos en vivo: el acuerdo TelevisaUnivision–MLB
    #     le da "programas de análisis, highlights y contenidos especiales"
    #     (Récord, 11/02/2026). Los juegos van por Canal 5, NU9VE y ViX.
    #
    # Lo verificado para 2026, con fuente y fecha:
    #   · ESPN y Disney+ → juegos de Liga Americana en esta postemporada.
    #     (Infobae 28/09/2026; El Informador 03/10/2026; Diario de México
    #     05/10/2026, los tres listando juego por juego)
    #   · Canal 5 y Canal 9 / NU9VE → acuerdo TelevisaUnivision 2026-2028:
    #     55 juegos de temporada regular, los partidos de FIN DE SEMANA de
    #     Divisionales y Campeonato, y la Serie Mundial completa.
    #     (Récord 11/02/2026; N+ 25/03/2026)
    #   · ViX → parte del mismo paquete de TelevisaUnivision.
    #
    # Lo que NO se pudo verificar y por eso no está aquí: quién lleva la Liga
    # Nacional en México. Varios medios dicen "Fox Sports" o "Grupo Imagen",
    # pero Fox perdió MLB en 2025 e Imagen fue sustituida por
    # TelevisaUnivision en 2026 — ambas cosas verificadas. Una de esas notas
    # además declara estar "redactada con ayuda de inteligencia artificial".
    # Mejor "Por confirmar" que repetir un canal que ya no tiene el derecho.
    #
    # Dodgers y Yankees son nuestras dos páginas de más tráfico, así que este
    # renglón es el que más importa de todo el diccionario.
    # Revisar: al arrancar la temporada 2027.
    "mlb": ["ESPN MX", "Disney+", "Canal 5", "Canal 9", "ViX"],
    # ── Béisbol México ──
    "lmp": ["TUDN", "ESPN MX", "Canal 5"],
    "lmb": ["ESPN MX", "TUDN"],
    # ── Béisbol invernal del Caribe (Oct–Ene) ──
    # LVBP: los ocho canales con derechos, en orden de utilidad para el lector
    # (primero la señal abierta, que no cuesta nada, después el cable).
    # Fuente: El Estímulo, 23/12/2025 — temporada 2025-26. SimpleTV estaba aquí
    # por error: es una operadora de cable, no un canal con derechos; quien la
    # tiene ve la LVBP por Meridiano, IVC o ByM, no "por SimpleTV".
    # Temporada 2026-27 (arranca el lunes 12 de octubre): la LVBP confirmó que
    # repiten Televén, Venevisión, Canal i, Meridiano y TVES en señal abierta;
    # 1Baseball, IVC y ByM Sport por cable; y BeisbolPlay por streaming con
    # todos los juegos, nacional E INTERNACIONAL.
    #
    # BeisbolPlay faltaba, y es el que más falta hacía: es la única forma legal
    # de ver la LVBP fuera de Venezuela. Buena parte de quien nos busca "LVBP
    # en vivo" no está en Venezuela, y a esa gente los otros ocho canales no le
    # sirven de nada. Va al final porque dentro del país la señal abierta es
    # la respuesta correcta primero.
    "lvbp": ["Meridiano TV", "Televen", "Venevisión", "TVES", "Canal i",
             "IVC", "ByM Sport", "1 Baseball", "BeisbolPlay"],
    "lidom": ["CDN Deportes", "Teleantillas", "Coral 39", "Digital 15"],
    # Liga FUTVE. Sólo IVC, que es quien la transmite y además la pone gratis
    # en su canal de YouTube — comprobado el 24/10/2026 en su feed:
    # "EN VIVO: Caracas FC vs. Deportivo Táchira | Liga FUTVE | 24/10/2026".
    #
    # NO se rellena con Meridiano/Televen/Venevisión por analogía con la LVBP.
    # Serían canales que no comprobamos para esta liga, y un canal inventado
    # es justo lo que hace que el lector deje de creerle a los que sí están
    # bien. Si aparece otro, se agrega cuando se verifique.
    "futve": ["IVC"],
    # ── Basquetbol México ──
    "lnbp": ["ESPN MX", "TUDN", "Claro Sports"],
    # ── NHL 2025-26 ──
    "nhl": ["ESPN MX", "Disney+", "SKY"],
    # ── Combate ──
    "ufc": ["Paramount+", "Fox Sports MX"],
    # ── Motorsport ──
    # ES: canal DAZN F1 (dial 69), tambien dentro de Movistar Plus+.
    "f1": ["Fox Sports MX", "Canal 5", "TUDN", "F1 TV", "DAZN F1"],
    # ACB: DAZN al completo; Teledeporte y autonomicas, un partido por jornada
    # en abierto (por eso Teledeporte entra en "Gratis hoy" solo en Espana).
    "liga-endesa": ["DAZN Baloncesto", "Teledeporte", "Movistar Plus+", "Orange TV"],
    # Liga Femenina Endesa 2026-27. SOLO Movistar Plus+, y es a propósito.
    #
    # El reparto confirmado por la FEB (feb.es, 11 y 23/09/2026) es: Movistar
    # Plus+ lleva la competición COMPLETA (~250 partidos), Teledeporte UNO por
    # jornada, Siroko TV siete por jornada, y las autonómicas los de SU equipo.
    #
    # Aquí estaban los ocho, y eso convertía un reparto de derechos en una
    # afirmación falsa sobre cada partido. Comprobado el 10/12/2026 contra la
    # previa oficial de la jornada 11, que la FEB publica con el canal partido
    # por partido: de los ocho encuentros, UNO llevaba Teledeporte, UNO EITB,
    # UNO Aragón TV, y TV3, TVG e IB3 no aparecían en ninguno. Uno iba solo
    # por Movistar+. Nosotros poníamos los ocho canales en los ocho partidos.
    #
    # Movistar Plus+ sí se puede afirmar de cualquier partido, porque tiene la
    # competición entera. El resto depende del encuentro, y esto es una lista
    # de liga: no sabe de qué encuentro se trata. Quien quiera los demás
    # tendrá que leer la previa semanal (beta.feb.es publica el canal por
    # partido en texto, con un día de antelación).
    "liga-femenina": ["Movistar Plus+"],
    # Primera FEB: RESUELTO el 22/11/2026 contra fuente primaria. El canal es
    # BalONcesto TV (baloncestotv.com, antes canalfeb.tv, que redirige allí).
    # Sus propios Términos dicen que lo presta "Sportway Iberia SL, proveedor
    # exclusivo de la Federación Española de Baloncesto", y su descripción
    # lista "Primera FEB, Segunda FEB, Tercera FEB, LF Challenge, Liga
    # Femenina 2 y Copa España, en directo y a la carta". Comprobado además
    # abriendo un partido real de Primera FEB (jornada 9, 22/11/2026).
    #
    # Va aquí UNA sola entrada y no "por confirmar": es la plataforma oficial.
    # Pero NO entra en FREE_CHANNELS —exige cuenta y hay contenido de pago—,
    # así que "Gratis hoy" sigue sin mentir.
    #
    # La Segunda FEB se queda vacía a propósito: el mismo sitio la emite, pero
    # no la tenemos como liga activa, así que no toco lo que no sirvo.
    "primera-feb": ["BalONcesto TV"],
    "segunda-feb": [],
    # ES: canal DAZN MotoGP (dial 70), estrenado en 2026. Jerez, Catalunya y
    # Valencia se ven en abierto.
    "motogp": ["DAZN MotoGP"],
}

# ── Liga MX: derechos por club (partidos como LOCAL) ────────────────────────
#
# Apertura 2026 / temporada 2026-27. Reconstruida el 06/10/2026.
#
# En Liga MX los derechos se negocian POR CLUB, así que la respuesta depende de
# quién es local. Publimetro (16/07/2026): "un mismo aficionado podría
# necesitar acceso a Canal 5, TV Azteca, TUDN, FOX, ViX, FOX One, Disney+,
# Prime Video y Claro Sports, dependiendo del equipo al que siga".
#
# DE DÓNDE SALE ESTA TABLA. Las guías de pretemporada de julio se contradecían
# entre sí en Atlante, Necaxa y Santos, así que no se usó ninguna como base.
# Se reconstruyó con listados PARTIDO POR PARTIDO de jornadas ya jugadas, que
# son evidencia de lo que de verdad pasó:
#   · Infobae 28/09/2026 — jornada 11, partido por partido
#   · Infobae 21/09/2026 — jornada 10, partido por partido
#   · El Informador 12/09/2026 — jornada 8, partido por partido
#
# QUÉ CAMBIÓ RESPECTO A LO QUE TENÍAMOS, Y ERA MUCHO:
#   · "Fox Sports MX" → "FOX One". El canal lineal viejo ya no tiene Liga MX;
#     Lauman perdió esos derechos (verificado, de10.com.mx 21/08/2025).
#   · Tigres: tenía Azteca 7 + Fox Sports MX. Es Azteca 7 + FOX / FOX One.
#   · Necaxa: tenía Fox Sports MX + Azteca 7. Es FOX One, sin TV Azteca.
#   · Juárez: tenía Azteca 7 primero. Es FOX One (TV Azteca solo a veces).
#   · Puebla: tenía Azteca 7 + Fox. Es Azteca 7 + ESPN y Disney+.
#   · Santos: tenía TUDN + ViX. Es ViX + ESPN y Disney+.
#   · Atlante: tenía Azteca 7 + Fox Sports MX. Es TV Azteca (Canal 7).
#   · MAZATLÁN YA NO EXISTE en Liga MX: el Atlante compró la franquicia y
#     volvió tras 12 años (El Informador, 16/07/2026). El 31/10/2026 se borró
#     de POPULAR_TEAMS, TEAM_ALIASES, TEAM_LEAGUE_MAP, TEAM_SHOP_MELI y
#     _TEAM_SEO_EXTRA, y se registró el Atlante en su lugar. Que nadie se lo
#     vuelva a agregar: ESPN /soccer/mex.1/teams no lo devuelve.
#
# POR QUÉ CANAL 5 NO ESTÁ EN LOS CLUBES DE TELEVISA, aunque a veces lo lleven.
#
# Canal 5 toma solo uno o dos partidos por jornada entre los siete clubes de
# TelevisaUnivision. Infobae (28/09/2026) lo dice textual: "América vs.
# Monterrey y Pumas vs. Cruz Azul serán transmitidos por TUDN, aunque todavía
# falta confirmar si también estarán disponibles en el canal 5."
#
# Si lo pusiéramos de default, CADA partido de Cruz Azul entraría a la sección
# "Gratis hoy", y la mayoría no son gratis. Esa sección vale justamente por
# acertar en lo que es gratis; llenarla de falsos positivos la vuelve inútil.
# Así que la base es TUDN + ViX, y Canal 5 aparece solo cuando la parrilla lo
# confirma para ese partido — que es exactamente para lo que activamos las
# parrillas mexicanas de GatoTV.
#
# Revisar: al arrancar el Clausura 2027. El reparto cambió entre Clausura y
# Apertura 2026 (p. ej. Necaxa pasó de TV Azteca/Claro a FOX One), así que
# cambia por torneo, no por año.
LIGA_MX_TEAM_CHANNELS = {
    # Dice "ViX Premium" y no "ViX" a propósito. Las tres fuentes de jornada
    # dicen "ViX Premium", que es el plan de pago. Y en server.py el cálculo de
    # "Gratis hoy" trata "ViX" a secas como gratis (tiene plan libre) pero
    # excluye explícitamente lo que lleva "premium". Si pusiéramos "ViX", los
    # siete clubes de Televisa entrarían a "Gratis hoy" sin ser gratis.
    #
    # Para NFL y MLB sí es "ViX" a secas, porque ahí está verificado que va en
    # la cuenta gratuita (N+ 11/09/2026, nota titulada "dónde ver NFL gratis").
    # Es la misma marca con dos planes; la diferencia importa para el lector.
    # ── TelevisaUnivision: TUDN + ViX Premium ──
    "america": ["TUDN", "ViX Premium"],
    "pumas": ["TUDN", "ViX Premium"],
    "unam": ["TUDN", "ViX Premium"],
    "monterrey": ["TUDN", "ViX Premium"],
    "rayados": ["TUDN", "ViX Premium"],
    "atlas": ["TUDN", "ViX Premium"],
    "cruz azul": ["TUDN", "ViX Premium"],
    "toluca": ["TUDN", "ViX Premium"],
    # Santos: ViX más ESPN y Disney+ (El Informador 12/09/2026:
    # "Transmisión (canales): Disney+ Premium, ViX Premium, ESPN")
    "santos laguna": ["ViX Premium", "ESPN MX", "Disney+"],
    "santos": ["ViX Premium", "ESPN MX", "Disney+"],
    # ── FOX One ──
    "leon": ["FOX One"],
    "pachuca": ["FOX One"],
    "queretaro": ["FOX One"],
    "tijuana": ["FOX One"],
    "xolos": ["FOX One"],
    "necaxa": ["FOX One"],
    "juarez": ["FOX One"],
    # ── TV Azteca abierta ──
    # Éstos sí van primero en abierta, y por eso sí deben entrar a "Gratis hoy".
    # Infobae 21/09/2026: "El Atlante vs Monterrey y el Tigres vs Puebla serán
    # transmitidos de manera gratuita por televisión abierta por el Canal 7 de
    # TV Azteca".
    "tigres uanl": ["Azteca 7", "FOX One"],
    "tigres": ["Azteca 7", "FOX One"],
    "atlante": ["Azteca 7"],
    # Puebla: abierta por Azteca 7, más ESPN y Disney+ (Infobae 28/09/2026:
    # "Puebla vs. León — Transmisión: TV Azteca, ESPN y Disney+")
    "puebla": ["Azteca 7", "ESPN MX", "Disney+"],
    # ── ESPN + Disney+ ──
    "atletico san luis": ["ESPN MX", "Disney+"],
    "san luis": ["ESPN MX", "Disney+"],
    # ── Amazon Prime Video en exclusiva ──
    # Los tres listados de partidos de Chivas como local dicen solo
    # "Prime Video". Chivas TV aparecía en una guía de julio, pero no se pudo
    # confirmar con una segunda fuente, así que no está.
    "guadalajara": ["Amazon Prime"],
    "chivas": ["Amazon Prime"],
}

# ── ESPN API ─────────────────────────────────────────────

_cache_ts: dict = {}      # cache_key → epoch del último fetch (para el TTL corto en vivo)
_LIVE_TTL = 25            # segundos entre refrescos cuando hay partidos en curso


def _has_live_event(data: dict) -> bool:
    try:
        return any((((e.get("status") or {}).get("type") or {}).get("state") == "in") for e in (data.get("events") or []))
    except Exception:
        return False


async def fetch_espn_scoreboard(
    sport: str, league: str, date_str: Optional[str] = None
) -> dict:
    """Fetch scoreboard for a sport/league from ESPN API.
    Cache 5 min, pero si la liga tiene partidos EN VIVO se refresca cada 25 s
    (marcador, down/yarda, outs… en tiempo real para /partido/, portada y push)."""
    import time as _time
    cache_key = f"espn:{sport}:{league}:{date_str}"
    if cache_key in _cache:
        cached = _cache[cache_key]
        age = _time.time() - _cache_ts.get(cache_key, 0)
        if age < _LIVE_TTL or not _has_live_event(cached):
            return cached

    url = f"{ESPN_BASE}/{sport}/{league}/scoreboard"
    params = {}
    if date_str:
        params["dates"] = date_str

    async with httpx.AsyncClient(timeout=15) as client:
        try:
            resp = await client.get(url, params=params)
            resp.raise_for_status()
            data = resp.json()
            _cache[cache_key] = data
            _cache_ts[cache_key] = _time.time()
            return data
        except httpx.HTTPError as e:
            logger.warning(f"ESPN API error for {sport}/{league}: {e}")
            return _cache.get(cache_key) or {"events": [], "leagues": []}


# ── ESPN Event Summary (lineups, H2H, standings, leaders) ──

_summary_cache = TTLCache(maxsize=10, ttl=300)  # 5 min

_SERIES_TITLE_ES = {
    "season series": "Serie de temporada",
    "regular season series": "Serie de temporada regular",
    "playoff series": "Serie de playoffs",
    "postseason series": "Serie de postemporada",
    "head to head": "Enfrentamientos directos",
    "head-to-head": "Enfrentamientos directos",
}


def _series_title_es(title: str) -> str:
    t = (title or "").strip()
    return _SERIES_TITLE_ES.get(t.lower(), t)


def _series_summary_es(summary: str) -> str:
    """ESPN: 'FIO leads series 2-1' / 'Series tied 1-1' / 'LAD wins series 3-1' → español."""
    t = (summary or "").strip()
    if not t:
        return t
    m = re.match(r"^(.+?)\s+leads?\s+(?:the\s+)?series\s+([\d-]+)$", t, re.I)
    if m:
        return f"{m.group(1)} lidera la serie {m.group(2)}"
    m = re.match(r"^(.+?)\s+(?:wins?|won)\s+(?:the\s+)?series\s+([\d-]+)$", t, re.I)
    if m:
        return f"{m.group(1)} gana la serie {m.group(2)}"
    m = re.match(r"^series\s+tied\s+([\d-]+)$", t, re.I)
    if m:
        return f"Serie empatada {m.group(1)}"
    m = re.match(r"^(.+?)\s+leads?\s+([\d-]+)$", t, re.I)
    if m:
        return f"{m.group(1)} lidera {m.group(2)}"
    return t.replace("leads series", "lidera la serie").replace("Series tied", "Serie empatada").replace("wins series", "gana la serie")


async def fetch_espn_event_summary(
    sport: str, league: str, event_id: str
) -> dict:
    """
    Fetch ESPN summary for a single event.
    Returns parsed dict with rosters, standings, seasonseries, boxscore.
    """
    cache_key = f"summary:{sport}:{league}:{event_id}"
    if cache_key in _summary_cache:
        return _summary_cache[cache_key]

    url = f"{ESPN_BASE}/{sport}/{league}/summary"
    params = {"event": event_id}

    async with httpx.AsyncClient(timeout=15) as client:
        try:
            resp = await client.get(url, params=params)
            resp.raise_for_status()
            data = resp.json()
        except httpx.HTTPError as e:
            logger.warning(f"ESPN summary error for {event_id}: {e}")
            return {}
        except Exception as e:
            logger.warning(f"ESPN summary parse error for {event_id}: {e}")
            return {}

    result = {}

    # ── Rosters / Lineups ──
    try:
        rosters_raw = data.get("rosters", [])
        parsed_rosters = []
        for team_roster in rosters_raw:
            team_info = team_roster.get("team", {})
            players = []
            for p in team_roster.get("roster", []):
                athlete = p.get("athlete", {})
                pos = p.get("position", {})
                # Parse stats array into dict
                stats = {}
                for s in p.get("stats", []):
                    if isinstance(s, dict):
                        stats[s.get("abbreviation", s.get("name", ""))] = s.get("displayValue", s.get("value", ""))
                players.append({
                    "name": athlete.get("displayName", ""),
                    "short_name": athlete.get("shortName", ""),
                    "headshot": athlete.get("headshot", {}).get("href", "") if isinstance(athlete.get("headshot"), dict) else athlete.get("headshot", ""),
                    "jersey": p.get("jersey", ""),
                    "position": pos.get("abbreviation", pos.get("name", "")),
                    "starter": p.get("starter", False),
                    "bat_order": p.get("batOrder", 0),
                    "stats": stats,
                })
            parsed_rosters.append({
                "team_id": team_info.get("id", ""),
                "team_name": team_info.get("displayName", ""),
                "team_abbr": team_info.get("abbreviation", ""),
                "team_logo": team_info.get("logo", ""),
                "players": players,
            })
        if parsed_rosters:
            result["rosters"] = parsed_rosters
    except Exception as e:
        logger.debug(f"Rosters parse error: {e}")

    # ── Season Series (H2H) ──
    try:
        series_raw = data.get("seasonseries", [])
        parsed_series = []
        for s in series_raw:
            events = []
            for ev in s.get("events", []):
                competitors = ev.get("competitors", [])
                teams = []
                for c in competitors:
                    teams.append({
                        "name": c.get("team", {}).get("displayName", c.get("team", {}).get("name", "")),
                        "abbr": c.get("team", {}).get("abbreviation", ""),
                        "score": c.get("score", ""),
                        "winner": c.get("winner", False),
                    })
                events.append({
                    "id": ev.get("id", ""),
                    "date": ev.get("date", ""),
                    "status": ev.get("statusType", {}).get("name", ev.get("status", "")),
                    "teams": teams,
                })
            parsed_series.append({
                "type": s.get("type", ""),
                "title": _series_title_es(s.get("title", "")),
                "summary": _series_summary_es(s.get("summary", "")),
                "events": events,
            })
        if parsed_series:
            result["seasonseries"] = parsed_series
    except Exception as e:
        logger.debug(f"Season series parse error: {e}")

    # ── Standings ──
    try:
        standings_raw = data.get("standings", {})
        groups = standings_raw.get("groups", [])
        parsed_standings = []
        for g in groups:
            header = g.get("header", "")
            entries = []
            for entry in g.get("standings", {}).get("entries", []):
                team = entry.get("team", {})
                stats = {}
                for st in entry.get("stats", []):
                    stats[st.get("abbreviation", st.get("name", ""))] = st.get("displayValue", st.get("value", ""))
                entries.append({
                    "team_name": team.get("displayName", team.get("name", "")),
                    "team_abbr": team.get("abbreviation", ""),
                    "team_logo": team.get("logos", [{}])[0].get("href", "") if team.get("logos") else "",
                    "wins": stats.get("W", ""),
                    "losses": stats.get("L", ""),
                    "pct": stats.get("PCT", ""),
                    "gb": stats.get("GB", ""),
                    "streak": stats.get("STRK", ""),
                })
            parsed_standings.append({
                "header": header,
                "entries": entries,
            })
        if parsed_standings:
            result["standings"] = parsed_standings
    except Exception as e:
        logger.debug(f"Standings parse error: {e}")

    # ── Boxscore Player Stats (for key players) ──
    try:
        boxscore = data.get("boxscore", {})
        players_raw = boxscore.get("players", [])
        parsed_players = []
        for team_players in players_raw:
            team_info = team_players.get("team", {})
            stat_groups = []
            for group in team_players.get("statistics", []):
                group_name = group.get("type", group.get("name", ""))
                labels = group.get("labels", [])
                athletes = []
                for ath in group.get("athletes", []):
                    athlete_info = ath.get("athlete", {})
                    stat_values = ath.get("stats", [])
                    stat_dict = {}
                    for i, label in enumerate(labels):
                        if i < len(stat_values):
                            stat_dict[label] = stat_values[i]
                    athletes.append({
                        "name": athlete_info.get("displayName", ""),
                        "short_name": athlete_info.get("shortName", ""),
                        "headshot": athlete_info.get("headshot", ""),
                        "jersey": athlete_info.get("jersey", ""),
                        "position": ath.get("position", {}).get("abbreviation", ""),
                        "starter": ath.get("starter", False),
                        "stats": stat_dict,
                    })
                stat_groups.append({
                    "type": group_name,
                    "labels": labels,
                    "athletes": athletes,
                })
            parsed_players.append({
                "team_name": team_info.get("displayName", ""),
                "team_abbr": team_info.get("abbreviation", ""),
                "stat_groups": stat_groups,
            })
        if parsed_players:
            result["boxscore_players"] = parsed_players
    except Exception as e:
        logger.debug(f"Boxscore players parse error: {e}")

    # ── Probables (starting pitchers, etc.) from header ──
    try:
        header = data.get("header", {})
        competitions = header.get("competitions", [{}])
        if competitions:
            comp = competitions[0]
            for competitor in comp.get("competitors", []):
                probables = competitor.get("probables", [])
                if probables:
                    if "probables" not in result:
                        result["probables"] = []
                    for prob in probables:
                        athlete = prob.get("athlete", {})
                        stats_list = []
                        splits = prob.get("statistics", {}).get("splits", {})
                        if splits:
                            for cat in splits.get("categories", []):
                                for st in cat.get("stats", []):
                                    stats_list.append({
                                        "name": st.get("abbreviation", st.get("name", "")),
                                        "value": st.get("displayValue", st.get("value", "")),
                                    })
                        result["probables"].append({
                            "team_id": competitor.get("id", ""),
                            "name": athlete.get("displayName", ""),
                            "short_name": athlete.get("shortName", ""),
                            "headshot": athlete.get("headshot", {}).get("href", "") if isinstance(athlete.get("headshot"), dict) else "",
                            "stats": {s["name"]: s["value"] for s in stats_list},
                        })
    except Exception as e:
        logger.debug(f"Probables parse error: {e}")

    _summary_cache[cache_key] = result
    return result


# ── TheSportsDB Premium API ─────────────────────────────

# Map ESPN league IDs to TheSportsDB league IDs
SPORTSDB_LEAGUE_MAP = {
    # LPF Panama: TheSportsDB es la unica fuente (ESPN devuelve 400 con los nueve
    # codigos que probe). Sin esta entrada los partidos salen sin canal.
    "liga-panama": "4819",
    # Liga Endesa (ACB): la liga grande de basquet en Espana.
    "liga-endesa": "4408",
    "primera-feb": "5134",
    "segunda-feb": "5509",
    "liga-femenina": "5486",
    "liga-mx": "4350",
    "mls": "4346",
    "premier-league": "4328",
    "la-liga": "4335",
    "serie-a": "4332",
    "bundesliga": "4331",
    "ligue-1": "4334",
    "champions": "4480",
    "europa-league": "4481",
    "nfl": "4391",
    "nba": "4387",
    "mlb": "4424",
    "nhl": "4380",
    # Ligas mexicanas (TheSportsDB-only, sin ESPN)
    "lmp": "5109",
    "lmb": "5064",
    "lnbp": "5119",
    # Ligas caribeñas (TheSportsDB-only)
    "lvbp": "5112",
    # Faltaba y se notó en producción: la liga estaba en LEAGUES pero no aquí,
    # así que fetch_sportsdb_next_events no encontraba su slug y dejaba los
    # próximos partidos sin canales. /liga/futve decía que IVC la transmite y
    # la ficha de equipo decía "Canales por confirmar": se contradecían.
    "futve": "4513",
}

# Relleno automático desde LEAGUES. El mapa de arriba es manual y se queda corto
# cada vez que entra una liga nueva: el 27/10/2026 le faltaba `lidom`, que sí
# tiene "sportsdb:<id>" en la configuración. Sin la entrada, sus próximos
# partidos salen sin canal. Lo escrito a mano manda —ahí hay ids elegidos a
# propósito para ligas que TAMBIÉN están en ESPN, como liga-mx o premier—; esto
# solo rellena lo que falte.
# Sólo ids NUMÉRICOS. No todo lo que lleva el prefijo es un id de la API: LIDOM
# se añadió a mano y su entrada es "sportsdb:lidom", un marcador. Copiándola tal
# cual, el relleno pedía a TheSportsDB con id=lidom y traía basura. Es lo que
# salió al verificar la primera versión de este bucle.
for _slug, _t in ALL_LEAGUES.items():
    if len(_t) >= 2 and str(_t[1]).startswith("sportsdb:"):
        _id = str(_t[1]).split(":", 1)[1]
        if _id.isdigit():
            SPORTSDB_LEAGUE_MAP.setdefault(_slug, _id)
del _slug, _t

# Leagues that use TheSportsDB as PRIMARY source (no ESPN data)
# Ligas cuya única fuente es TheSportsDB: no se les pide nada a ESPN.
#
# Se DERIVA de la configuración, no se escribe a mano. Estaba fijo como
# {"lmp","lmb","lnbp","lvbp","lidom"} y faltaban SEIS ligas que sí tienen id de
# TheSportsDB: futve, liga-endesa, liga-femenina, liga-panama, primera-feb y
# segunda-feb. A esas se les pedía el marcador del día a ESPN con un código de
# liga "sportsdb:4513", que ESPN no entiende, así que get_todays_games devolvía
# cero SIEMPRE. Consecuencias medidas el 27/10/2026, con la FUTVE jugando:
#
#   /liga/futve   "Liga FUTVE: próximos partidos"  ← teniendo partido ese día
#   portada       la FUTVE no aparecía nunca
#   reproductor   no podía encenderse: se engancha a los partidos de hoy
#
# Es la tercera vez que una liga nueva entra en unos mapas y no en otros (antes
# pasó con SPORTSDB_LEAGUE_MAP y con _PAIS_DE_LIGA). Derivándolo, añadir una
# liga a LEAGUES con "sportsdb:<id>" basta para que funcione el día de hoy.
SPORTSDB_ONLY_LEAGUES = {
    slug for slug, t in ALL_LEAGUES.items()
    if len(t) >= 2 and str(t[1]).startswith("sportsdb:")
}


async def fetch_sportsdb_schedule(
    sportsdb_league_id: str, date_str: str
) -> list[dict]:
    """
    Fetch schedule from TheSportsDB Premium API.
    Returns events with TV station info.
    date_str format: YYYY-MM-DD
    """
    cache_key = f"sportsdb:schedule:{sportsdb_league_id}:{date_str}"
    if cache_key in _tv_cache:
        return _tv_cache[cache_key]

    # ── El cortacircuitos GLOBAL, que esta función no usaba ──────────────
    #
    # ENCONTRADO AL REVISAR, Y CORRIGE MI PROPIO ARREGLO. Primero puse aquí
    # solo un enfriamiento por clave (_tv_fail_cache, abajo). Eso corta que
    # la MISMA liga y fecha se repita, pero no sirve de nada en la tormenta
    # real: durante un 429 hay 140 claves distintas (70 ligas x 2 fechas), y
    # con el enfriamiento por clave la primera pasada dispara las 140 igual.
    #
    # _sportsdb_blocked_until ya existía y ya lo usaban fetch_sportsdb_tv_by_day
    # y fetch_sportsdb_tv_for_event: ante un 429, 30 minutos sin llamar a
    # NADA de TheSportsDB. Es lo correcto porque la cuota (100 peticiones por
    # minuto) es compartida por todos los endpoints: si uno la agotó, los
    # demás también están fuera. Esta función, que es justo la que llenaba el
    # log de 429, era la única de las tres que no lo miraba.
    #
    # Los dos se quedan y hacen cosas distintas: el global para cuando la API
    # nos echa, el de clave para fallos sueltos (timeout, 5xx de un día
    # concreto) que no deben parar el sitio entero.
    import time as _time
    global _sportsdb_blocked_until
    if _time.time() < _sportsdb_blocked_until:
        return _tv_stale.get(cache_key, [])
    if cache_key in _tv_fail_cache:
        return _tv_stale.get(cache_key, [])

    url = f"{SPORTSDB_BASE}/eventsday.php"
    params = {"d": date_str, "l": sportsdb_league_id}

    async with httpx.AsyncClient(timeout=12) as client:
        try:
            resp = await client.get(url, params=params)
            if resp.status_code == 429:
                _sportsdb_blocked_until = _time.time() + 1800
                logger.warning("TheSportsDB rate limited (429) en eventsday — 30 min de pausa")
                _tv_fail_cache[cache_key] = True
                return _tv_stale.get(cache_key, [])
            resp.raise_for_status()
            data = resp.json()
            events = data.get("events") or []
            _tv_cache[cache_key] = events
            if events:
                _tv_stale[cache_key] = events
            return events
        except Exception as e:
            # EL FALLO TAMBIÉN SE RECUERDA, Y ESTO NO ES UN DETALLE.
            #
            # Aquí caen los fallos que NO son un 429 —timeout, 5xx, JSON
            # roto—, porque el 429 se atiende arriba con la pausa global.
            #
            # Antes esta rama hacía `return []` a secas, sin tocar ninguna
            # caché: el fallo no se guardaba en ningún sitio, así que la
            # siguiente visita volvía a preguntar y volvía a fallar, sin
            # enfriarse nunca. Con el límite de 100 peticiones por minuto
            # compartidas, eso no es un error puntual: es un bucle que se
            # alimenta solo.
            #
            # Dos minutos y SOLO para esta clave: un timeout de un día
            # concreto no es motivo para dejar el sitio entero media hora sin
            # pedirle nada a TheSportsDB.
            #
            # Y mientras tanto se devuelve el último resultado BUENO de ESTA
            # misma liga y fecha (la clave lleva las dos), en vez de una lista
            # vacía. No es cosmético: con la lista vacía, el
            # `chs or list(_default_chs)` de más abajo le cuelga a TODOS los
            # partidos los canales por defecto de la liga — el fallo que nos
            # obligó a vaciar la Coupe de France y a dejar la Liga F solo con
            # DAZN. Un fallo de la API no debe convertirse en una afirmación
            # falsa sobre quién transmite.
            #
            # El precio: durante esos minutos se puede mostrar un dato de
            # hasta 6 h antes (lo que dura _tv_stale). Si un partido se aplazó
            # en ese rato, seguiría listado. Se acepta a sabiendas: es menos
            # malo que inventarle el canal a toda la jornada.
            #
            # OJO, lo que esto NO hace: no reintenta. _fetch_sportsdb_season
            # en events_api.py sí reintenta tres veces con espera, y es lo
            # correcto allí porque se llama una vez cada seis horas. Aquí se
            # llama en cada visita, así que reintentar sería echar más leña al
            # fuego que estamos apagando.
            _tv_fail_cache[cache_key] = True
            logger.warning(f"TheSportsDB schedule error for league {sportsdb_league_id}: {e}")
            return _tv_stale.get(cache_key, [])


# Nuestro tipo de deporte → el nombre que usa TheSportsDB en eventstv.php
_SPORTSDB_TV_SPORT = {
    "baseball": "Baseball",
    "soccer": "Soccer",
    "football": "American Football",
    "basketball": "Basketball",
    "hockey": "Ice Hockey",
}

_tv_day_cache = TTLCache(maxsize=40, ttl=3600)


async def fetch_sportsdb_tv_by_day(sport_type: str, date_iso: str) -> dict[str, list[dict]]:
    """Transmisiones de TV de todo un día, indexadas por idEvent de TheSportsDB.

    Reemplaza a lookupeventtv.php, que devuelve 404 con nuestra clave (probado
    2026-09-16: responde una página HTML de error, no JSON). Ese endpoint muerto
    se llamaba una vez POR PARTIDO y siempre fallaba en silencio dentro del
    try/except, así que gastábamos una petición por juego para nada.

    eventstv.php sí responde y trae strChannel + strCountry, y con una sola
    llamada por deporte y día cubre todos los partidos.
    """
    sport = _SPORTSDB_TV_SPORT.get(sport_type)
    if not sport:
        return {}
    cache_key = f"sportsdb:tvday:{sport}:{date_iso}"
    if cache_key in _tv_day_cache:
        return _tv_day_cache[cache_key]

    import time as _time
    global _sportsdb_blocked_until
    if _time.time() < _sportsdb_blocked_until:
        return {}

    by_event: dict[str, list[dict]] = {}
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.get(f"{SPORTSDB_BASE}/eventstv.php",
                                    params={"d": date_iso, "s": sport})
            if resp.status_code == 429:
                _sportsdb_blocked_until = _time.time() + 1800
                logger.warning("TheSportsDB rate limited (429) — backing off 30 min")
                return {}
            resp.raise_for_status()
            for tv in (resp.json().get("tvevents") or []):
                cc = SPORTSDB_COUNTRY_CODE.get(tv.get("strCountry", ""))
                channel = tv.get("strChannel", "")
                ev_id = str(tv.get("idEvent", ""))
                if not (cc and channel and ev_id):
                    continue
                bucket = by_event.setdefault(ev_id, [])
                if not any(x["channel"] == channel and x["cc"] == cc for x in bucket):
                    bucket.append({"channel": channel, "cc": cc})
    except Exception as e:
        logger.warning(f"TheSportsDB TV-by-day error: {e}")
        return {}

    _tv_day_cache[cache_key] = by_event
    return by_event


async def fetch_sportsdb_tv_by_event(event_id: str) -> list[dict]:
    """
    Lookup TV broadcast channels for a specific event ID.
    TheSportsDB Premium endpoint.
    Includes rate-limit protection: if we get 429, back off for 30 min.

    OJO: con nuestra clave este endpoint responde 404 (probado 2026-09-16).
    Queda por si se reactiva, pero el camino vivo es fetch_sportsdb_tv_by_day().
    """
    import time as _time
    global _sportsdb_blocked_until

    # If we're rate-limited, don't even try
    if _time.time() < _sportsdb_blocked_until:
        return []

    cache_key = f"sportsdb:tv:{event_id}"
    if cache_key in _tv_cache:
        return _tv_cache[cache_key]

    url = f"{SPORTSDB_BASE}/lookupeventtv.php"
    params = {"id": event_id}

    async with httpx.AsyncClient(timeout=10) as client:
        try:
            resp = await client.get(url, params=params)
            if resp.status_code == 429:
                # Rate limited — back off for 30 minutes
                _sportsdb_blocked_until = _time.time() + 1800
                logger.warning("TheSportsDB rate limited (429) — backing off 30 min")
                return []
            resp.raise_for_status()
            data = resp.json()
            tv_list = data.get("tvevent") or []
            result = []
            for tv in tv_list:
                country = tv.get("strCountry", "")
                # Antes sólo se guardaban México, EE.UU. y Worldwide, y todo lo
                # demás se tiraba. Según Search Console, Venezuela (17%), Panamá
                # (8%) y Dominicana (4%) son casi un tercio de los clics del
                # sitio: estábamos descartando el único dato de canal REAL que
                # tenemos para ellos. Ahora se guardan todos los países que
                # servimos, con su código ISO.
                cc = SPORTSDB_COUNTRY_CODE.get(country)
                if not cc:
                    continue
                channel = tv.get("strChannel", "")
                if channel:
                    result.append({
                        "channel": channel,
                        "country": country,
                        "cc": cc,          # "MX", "VE", "PA"… o "*" para Worldwide
                        "info": CHANNEL_ALIASES.get(channel, {
                            "name": channel,
                            "country": cc if cc != "*" else "",
                            "type": "cable",
                        }),
                    })
            _tv_cache[cache_key] = result
            return result
        except Exception as e:
            logger.warning(f"TheSportsDB TV lookup error: {e}")
            return []


# TheSportsDB uses different team names than ESPN sometimes
# Map ESPN names -> additional search terms for matching
SPORTSDB_TEAM_ALIASES = {
    "guadalajara": ["chivas", "cd guadalajara"],
    "america": ["club america", "cf america"],
    "unam": ["pumas", "pumas unam"],
    "cruz azul": ["cruz azul"],
    "tigres uanl": ["tigres", "uanl tigres"],
    "monterrey": ["cf monterrey", "rayados"],
    "santos laguna": ["santos", "santos laguna"],
    "pachuca": ["cf pachuca", "tuzos"],
    "toluca": ["deportivo toluca"],
    "tijuana": ["club tijuana", "xolos"],
    "leon": ["club leon"],
    "atletico madrid": ["atletico de madrid", "atletico"],
    "atletico de madrid": ["atletico madrid", "atletico"],
}


def _team_matches(espn_name: str, db_name: str) -> bool:
    """Check if an ESPN team name matches a TheSportsDB team name."""
    espn = espn_name.lower()
    db = db_name.lower()

    # Direct contains
    if espn in db or db in espn:
        return True

    # Last word match (e.g. "Guadalajara" matches "CD Guadalajara")
    espn_last = espn.split()[-1] if espn else ""
    db_last = db.split()[-1] if db else ""
    if espn_last and len(espn_last) > 3 and (espn_last in db or db_last in espn):
        return True

    # Check aliases
    aliases = SPORTSDB_TEAM_ALIASES.get(espn, [])
    for alias in aliases:
        if alias in db or db in alias:
            return True

    return False


async def get_sportsdb_tv_for_teams(
    home_team: str, away_team: str, league_slug: str, date_str: str
) -> list[dict]:
    """
    Try to find TV info from TheSportsDB by matching teams
    from the daily schedule.
    """
    sportsdb_league = SPORTSDB_LEAGUE_MAP.get(league_slug)
    if not sportsdb_league:
        return []

    # Convert YYYYMMDD to YYYY-MM-DD
    formatted_date = f"{date_str[:4]}-{date_str[4:6]}-{date_str[6:8]}"

    events = await fetch_sportsdb_schedule(sportsdb_league, formatted_date)

    for ev in events:
        db_home = (ev.get("strHomeTeam") or "")
        db_away = (ev.get("strAwayTeam") or "")

        home_match = _team_matches(home_team, db_home)
        away_match = _team_matches(away_team, db_away)

        if home_match and away_match:
            # Found the match! Get TV info
            event_id = ev.get("idEvent", "")
            tv_station = ev.get("strTVStation", "")

            # First try the TV station field directly
            tv_channels = []
            if tv_station:
                for ch in tv_station.split(","):
                    ch = ch.strip()
                    if ch:
                        tv_channels.append({
                            "channel": ch,
                            "country": "",
                            "info": CHANNEL_ALIASES.get(ch, {"name": ch, "type": "cable"}),
                        })

            # Then try the detailed TV lookup if we have an event ID
            if event_id and not tv_channels:
                tv_channels = await fetch_sportsdb_tv_by_event(event_id)

            return tv_channels

    return []


# ── ESPN Event Parser (enriched with TheSportsDB) ────────

# ── Situación en vivo por deporte (para /partido/ y cards de portada) ──
_ORD_ES = {1: "1er", 2: "2do", 3: "3er", 4: "4to", 5: "5to", 6: "6to", 7: "7mo", 8: "8vo", 9: "9no"}
_DOWN_ES = {1: "1ª", 2: "2ª", 3: "3ª", 4: "4ª"}


def _period_label(sport_type: str, status_raw: dict, league_slug: str = "") -> str:
    """'3er cuarto', 'Alta 5ª', '2º tiempo', 'OT'…"""
    st = status_raw.get("type") or {}
    period = status_raw.get("period", 0) or 0
    detail = (st.get("shortDetail") or st.get("detail") or "")
    if st.get("state") != "in":
        return ""
    if st.get("name") == "STATUS_HALFTIME":
        return "Medio tiempo"
    if st.get("name") == "STATUS_END_PERIOD" and sport_type != "baseball":
        return f"Fin del {_ORD_ES.get(period, str(period) + '°')}"
    if sport_type == "baseball":
        d = detail.lower()
        half = "Alta" if "top" in d else ("Baja" if "bot" in d else ("Media" if "mid" in d else ("Final" if "end" in d else "")))
        return f"{half} {period}ª".strip() if period else detail
    if sport_type == "soccer":
        if period == 1:
            return "1er tiempo"
        if period == 2:
            return "2do tiempo"
        if period in (3, 4):
            return "Tiempo extra"
        if period >= 5:
            return "Penales"
        return "Descanso" if "half" in detail.lower() else detail
    if sport_type in ("football", "college-football"):
        return f"{_ORD_ES.get(period, str(period) + '°')} cuarto" if period <= 4 else "Tiempo extra"
    if sport_type == "basketball":
        if period <= 4:
            return f"{_ORD_ES.get(period, str(period) + '°')} cuarto"
        return f"OT{period - 4 if period > 5 else ''}"
    if sport_type == "hockey":
        return f"{_ORD_ES.get(period, str(period) + '°')} periodo" if period <= 3 else ("OT" if period == 4 else "Shootout")
    if sport_type == "mma":
        return f"Round {period}" if period else detail
    return detail


def build_live(comp: dict, ev: dict, sport_type: str, home: dict, away: dict,
               home_id: str = "", away_id: str = "") -> dict:
    """Extrae del scoreboard de ESPN lo que Apple Sports muestra en vivo:
    NFL: down/distancia, posesión, yarda (0-100 → gráfico de campo), zona roja, timeouts, última jugada.
    MLB: entrada, bolas-strikes-outs, corredores en base, pitcher/bateador.
    Fútbol: minuto, goles (autor + minuto), tarjetas rojas.
    NBA/NHL: reloj, última jugada. Todos: marcador por periodo (linescores).
    Devuelve {} si el partido no está en curso y no hay linescores."""
    status_raw = ev.get("status") or {}
    st = status_raw.get("type") or {}
    state = st.get("state", "pre")
    if state == "pre":
        return {}
    live: dict = {
        "state": state,
        "clock": status_raw.get("displayClock", "") or "",
        "period": status_raw.get("period", 0) or 0,
        "period_label": _period_label(sport_type, status_raw),
        "detail": st.get("shortDetail") or st.get("detail") or "",
        "linescores": {},
        "situation_text": "",
    }
    # Marcador por periodo
    for c in comp.get("competitors") or []:
        side = "home" if c.get("homeAway") == "home" else "away"
        ls = c.get("linescores") or []
        if ls:
            live["linescores"][side] = [(x.get("displayValue") if x.get("displayValue") not in (None, "") else x.get("value", "")) for x in ls]
        if c.get("timeouts") is not None:
            live[f"{side}_timeouts"] = c.get("timeouts")
    sit = comp.get("situation") or {}
    last_play = (sit.get("lastPlay") or {}).get("text", "") if isinstance(sit.get("lastPlay"), dict) else ""
    if last_play:
        live["last_play"] = last_play[:160]

    if sport_type in ("football", "college-football") and state == "in":
        poss = str(sit.get("possession") or "")
        poss_side = "home" if poss and poss == str(home_id) else ("away" if poss and poss == str(away_id) else "")
        down = sit.get("down") or 0
        dist = sit.get("distance")
        poss_text = sit.get("possessionText") or ""
        yard = sit.get("yardLine")
        # yardLine de ESPN: 0 = zona de anotación del local… lo normalizamos a 0-100 de izquierda (visitante) a derecha (local)
        # usando possessionText ("LAC 12" = 12 yardas de la zona de LAC).
        x = None
        try:
            abbr, y = poss_text.split()
            y = int(y)
            x = (100 - y) if abbr == home.get("short") else y
        except Exception:
            if isinstance(yard, (int, float)):
                x = int(yard)
        live.update({
            "possession": poss_side,
            "down": down,
            "distance": dist,
            "down_text": (f"{_DOWN_ES.get(down, str(down))} y {'meta' if dist == 0 else dist}" if down else ""),
            "yard_text": poss_text,
            "ball_x": x,
            "red_zone": bool(sit.get("isRedZone")),
            "home_timeouts": sit.get("homeTimeouts", live.get("home_timeouts")),
            "away_timeouts": sit.get("awayTimeouts", live.get("away_timeouts")),
        })
        parts = [p for p in (live["period_label"], live["clock"], live["down_text"], poss_text) if p]
        live["situation_text"] = " · ".join(parts) + (" · 🔴 zona roja" if live["red_zone"] else "")

    elif sport_type == "baseball" and state == "in":
        pitcher = ((sit.get("pitcher") or {}).get("athlete") or {})
        batter = ((sit.get("batter") or {}).get("athlete") or {})
        live.update({
            "balls": sit.get("balls", 0), "strikes": sit.get("strikes", 0), "outs": sit.get("outs", 0),
            "on_first": bool(sit.get("onFirst")), "on_second": bool(sit.get("onSecond")), "on_third": bool(sit.get("onThird")),
            "pitcher": pitcher.get("shortName") or pitcher.get("displayName", ""),
            "batter": batter.get("shortName") or batter.get("displayName", ""),
        })
        bases = [b for b, on in (("1ª", live["on_first"]), ("2ª", live["on_second"]), ("3ª", live["on_third"])) if on]
        outs = live["outs"]
        parts = [live["period_label"], f"{outs} out{'s' if outs != 1 else ''}",
                 f"{live['balls']}-{live['strikes']}"]
        if bases:
            parts.append("corredor en " + " y ".join(bases) if len(bases) == 1 else "corredores en " + " y ".join(bases))
        live["situation_text"] = " · ".join(p for p in parts if p)

    elif sport_type == "soccer":
        goals, reds = [], []
        for d in comp.get("details") or []:
            t = d.get("team") or {}
            side = "home" if str(t.get("id")) == str(home_id) else "away"
            who = ", ".join(a.get("shortName") or a.get("displayName", "") for a in d.get("athletesInvolved") or [])
            minute = (d.get("clock") or {}).get("displayValue", "")
            if d.get("scoringPlay"):
                tag = " (pen.)" if d.get("penaltyKick") else (" (a.g.)" if d.get("ownGoal") else "")
                goals.append({"side": side, "who": who, "minute": minute, "tag": tag})
            elif d.get("redCard"):
                reds.append({"side": side, "who": who, "minute": minute})
        live["goals"] = goals
        live["red_cards"] = reds
        if state == "in":
            last = goals[-1] if goals else None
            _pl = live["period_label"]
            parts = [_pl if _pl in ("Medio tiempo", "Penales", "Descanso") else (live["clock"] or _pl)]
            if _pl == "Tiempo extra" and live["clock"]:
                parts = [f"{live['clock']} (T.E.)"]
            if last:
                parts.append(f"⚽ {last['minute']} {last['who']}{last['tag']}")
            live["situation_text"] = " · ".join(p for p in parts if p)

    elif state == "in":  # basketball / hockey / otros
        parts = [live["period_label"], live["clock"]]
        live["situation_text"] = " · ".join(p for p in parts if p)

    return live


async def parse_espn_events_enriched(
    raw: dict, league_slug: str, date_str: str
) -> list[dict]:
    """Parse ESPN events and enrich with TheSportsDB TV data."""
    league_info = ALL_LEAGUES.get(league_slug, {})
    events = []

    # Parrilla oficial de LaLiga para esta competición, UNA sola vez por
    # llamada. Su robots.txt pide 30 segundos entre peticiones, así que pedir
    # una por partido estaría fuera de lugar además de ser lentísimo.
    # Lista vacía si la liga no es suya, si la web falla o si cambió de
    # formato: en los tres casos no se toca nada más abajo.
    parrilla_laliga: list = []
    try:
        from canales_laliga import COMPETICIONES as _COMP_LALIGA
        if league_slug in _COMP_LALIGA:
            from canales_laliga import canales_de_liga
            parrilla_laliga = await canales_de_liga(league_slug)
    except Exception as e:
        logger.warning("canales_laliga no disponible: %s", e)

    # Pre-fetch TheSportsDB schedule ONCE per league (cached 4h)
    sportsdb_events = []
    # Transmisiones de TV del día, una sola llamada para todos los partidos del
    # deporte (antes era una petición por partido a un endpoint que da 404).
    sportsdb_tv_day: dict[str, list[dict]] = {}
    sportsdb_league = SPORTSDB_LEAGUE_MAP.get(league_slug)
    if sportsdb_league:
        formatted_date = f"{date_str[:4]}-{date_str[4:6]}-{date_str[6:8]}"
        try:
            sportsdb_events = await fetch_sportsdb_schedule(sportsdb_league, formatted_date)
        except Exception:
            pass
        try:
            # sport_type se calcula más abajo, dentro del bucle de partidos; aquí
            # todavía no existe, así que lo derivamos de league_info igual que allá.
            _sport_for_tv = league_info[0] if isinstance(league_info, tuple) else ""
            sportsdb_tv_day = await fetch_sportsdb_tv_by_day(_sport_for_tv, formatted_date)
        except Exception:
            pass

    for ev in raw.get("events", []):
        competitions = ev.get("competitions", [{}])
        comp = competitions[0] if competitions else {}
        competitors = comp.get("competitors", [])

        home = away = None
        _sport_kind = league_info[0] if isinstance(league_info, tuple) else ""
        if _sport_kind == "mma" and competitions:
            # UFC: cada competition es una pelea; la estelar es la ÚLTIMA. Los
            # competidores son athletes (no teams) → sin esto salía "TBD vs TBD".
            main = competitions[-1]
            fighters = sorted(main.get("competitors") or [], key=lambda x: x.get("order", 0))
            side = []
            for f in fighters[:2]:
                ath = f.get("athlete") or {}
                side.append({
                    "name": ath.get("displayName") or ath.get("fullName") or "TBD",
                    "short": (ath.get("displayName") or "").split()[-1] if ath.get("displayName") else "",
                    "logo": (ath.get("headshot") or {}).get("href", ""),
                    "score": "",
                    "record": f.get("record", "") or "",
                    "winner": bool(f.get("winner")),
                })
            if len(side) == 2:
                home, away = side[0], side[1]
            comp = main  # broadcasts/venue de la estelar
            competitors = []
            _date_override = main.get("date", "")
        else:
            _date_override = ""
        for team_data in competitors:
            # Extract team record from ESPN (W-L or W-D-L)
            records = team_data.get("records", [])
            record_str = ""
            for rec in records:
                if rec.get("type") == "total" or rec.get("name") == "overall":
                    record_str = rec.get("summary", "")
                    break
            if not record_str and records:
                record_str = records[0].get("summary", "")
            team_info = {
                "name": team_data.get("team", {}).get("displayName", "TBD"),
                "short": team_data.get("team", {}).get("abbreviation", ""),
                "team_id": str(team_data.get("team", {}).get("id", "")),
                "logo": team_data.get("team", {}).get("logo", ""),
                "score": team_data.get("score", ""),
                "record": record_str,
            }
            if team_data.get("homeAway") == "home":
                home = team_info
            else:
                away = team_info

        if not home:
            home = {"name": "TBD", "short": "", "logo": "", "score": "", "record": ""}
        if not away:
            away = {"name": "TBD", "short": "", "logo": "", "score": "", "record": ""}

        # 1) Get ESPN broadcast info (normalize truncated names)
        espn_broadcasts = []
        seen_channels = set()
        # Channels that are the same service (dedup group)
        _CHANNEL_GROUPS = {
            "mls season pass": "apple tv+",
            "apple tv+ mls season pass": "apple tv+",
        }
        for geo_broadcast in comp.get("geoBroadcasts", []):
            # ESPN mete RADIO en la misma lista que la televisión.
            #
            # Verificado el 04/10/2026 contra la API: los cuatro partidos de
            # playoffs de MLB traían {"media": {"shortName": "ERADM"},
            # "type": {"id": "5", "shortName": "Radio"}}. ERADM es ESPN Radio.
            # Como nunca se miraba `type`, esa señal salía impresa como si
            # fuera un canal de TV — y "ERADM" aparecía en /equipo/dodgers,
            # la página con más tráfico del sitio (129 mil impresiones).
            #
            # Un sitio que se llama DondeVer no puede mandarte a una estación
            # de radio cuando preguntas en qué canal VER el partido.
            if (geo_broadcast.get("type", {}).get("shortName") or "").lower() == "radio":
                continue
            market = geo_broadcast.get("market", {}).get("type", "")
            media = geo_broadcast.get("media", {})
            raw_channel = media.get("shortName", "")
            if not raw_channel:
                continue
            channel = _normalize_channel(raw_channel)
            display_name = CHANNEL_ALIASES.get(channel, {}).get("name", channel)
            # Deduplicate by display name AND by group
            key = display_name.lower()
            group_key = _CHANNEL_GROUPS.get(key, key)
            if group_key in seen_channels:
                continue
            seen_channels.add(group_key)
            seen_channels.add(key)
            info = CHANNEL_ALIASES.get(channel, {})
            # Mark US regional sports networks (not in our known channels + local market)
            is_us_regional = (not info) and market in ("Home", "Away")
            espn_broadcasts.append({
                "channel": display_name,
                "market": market,
                "info": info,
                "is_us_regional": is_us_regional,
                "source": "espn",
            })

        # 2) Smart MX channel merging — per-game, not per-league
        # Priority: TheSportsDB per-game data > US→MX mapping > league defaults
        broadcasts = list(espn_broadcasts)

        # Check if ESPN already included any MX/Spanish channel
        has_mx_channel = any(
            CHANNEL_ALIASES.get(b["channel"], {}).get("country") == "MX"
            or CHANNEL_ALIASES.get(
                _normalize_channel(b["channel"]), {}
            ).get("country") == "MX"
            for b in espn_broadcasts
        )

        # Determine MX channels to add
        mx_defaults = []
        mx_confirmed_names = set()
        # ¿Los canales salen de un dato real (ESPN, TheSportsDB, la tabla curada
        # de Liga MX) o de un default de liga? Solo lo primero se puede afirmar.
        channels_confirmed = True
        # Canal por país tal como lo reporta TheSportsDB: {"MX": [...], "VE": [...]}.
        # Vacío cuando esa fuente no tiene nada para este partido.
        channels_by_country: dict[str, list[str]] = {}
        if league_slug == "liga-mx":
            # Liga MX: always add team-specific channels (ESPN rarely has MX data)
            home_lower = home["name"].lower()
            away_lower = away["name"].lower()
            team_channels = None
            for team_key, channels in LIGA_MX_TEAM_CHANNELS.items():
                if team_key in home_lower or home_lower in team_key:
                    team_channels = channels
                    break
            if not team_channels:
                for team_key, channels in LIGA_MX_TEAM_CHANNELS.items():
                    if team_key in away_lower or away_lower in team_key:
                        team_channels = channels
                        break
            mx_defaults = team_channels or ["TUDN", "ViX"]
            # Team rights describe possible home broadcasters, not the confirmed
            # outlet for this specific fixture.
            if not has_mx_channel:
                channels_confirmed = False
        elif league_slug == "nfl":
            # NFL: rights-based mapping (TNF→Fox Sports MX, MNF/SNF→ESPN MX/Disney+, todos→Game Pass)
            mx_defaults = nfl_mx_channels([b["channel"] for b in espn_broadcasts])
            # Sin datos de ESPN, nfl_mx_channels devuelve el reparto genérico de
            # derechos, no el canal de ESTE partido: es suposición.
            if not has_mx_channel:
                channels_confirmed = False
        elif not has_mx_channel:
            # Try TheSportsDB first — match this game in pre-fetched schedule
            for sdb_ev in sportsdb_events:
                db_home = (sdb_ev.get("strHomeTeam") or "")
                db_away = (sdb_ev.get("strAwayTeam") or "")
                if _team_matches(home["name"], db_home) and _team_matches(away["name"], db_away):
                    # Found! Get TV station from schedule data
                    tv_station = sdb_ev.get("strTVStation", "")
                    if tv_station:
                        for ch in tv_station.split(","):
                            ch = ch.strip()
                            if ch:
                                normalized = _normalize_channel(ch)
                                alias = CHANNEL_ALIASES.get(normalized, CHANNEL_ALIASES.get(ch))
                                final_name = alias.get("name", ch) if alias else ch
                                if final_name not in mx_defaults:
                                    mx_defaults.append(final_name)
                                mx_confirmed_names.add(final_name)
                    # Also try detailed TV lookup if schedule had no TV data
                    if not mx_defaults:
                        sdb_event_id = str(sdb_ev.get("idEvent", ""))
                        if sdb_event_id:
                            try:
                                tv_channels = sportsdb_tv_day.get(sdb_event_id, [])
                                for tv in tv_channels:
                                    ch_name = tv.get("channel", "")
                                    cc = tv.get("cc", "")
                                    if not ch_name or not cc:
                                        continue
                                    normalized = _normalize_channel(ch_name)
                                    alias = CHANNEL_ALIASES.get(normalized, CHANNEL_ALIASES.get(ch_name))
                                    final_name = alias.get("name", ch_name) if alias else ch_name
                                    # Guardamos el canal de CADA país, no sólo el
                                    # de México: Venezuela, Panamá y Dominicana
                                    # juntas son el 29% de los clics del sitio.
                                    bucket = channels_by_country.setdefault(cc, [])
                                    if final_name not in bucket:
                                        bucket.append(final_name)
                                    if cc in ("MX", "*") and final_name not in mx_defaults:
                                        mx_defaults.append(final_name)
                                    if cc in ("MX", "*"):
                                        mx_confirmed_names.add(final_name)
                            except Exception:
                                pass
                    break

            if not mx_defaults and espn_broadcasts:
                # TheSportsDB no tenía nada — traducimos el canal de EE.UU.
                # Antes había AQUÍ una segunda copia de la tabla US→MX, aparte de
                # US_TO_MX_CHANNEL. Dos copias de la misma tabla es justo el bug
                # que ya nos dio tres respuestas distintas para Juárez–Tigres:
                # se actualiza una y la otra se queda vieja. Ahora hay una sola.
                mapped = set()
                for b in espn_broadcasts:
                    mx_ch = US_TO_MX_CHANNEL.get(b["channel"])
                    if mx_ch and mx_ch not in mapped:
                        mapped.add(mx_ch)
                        mx_defaults.append(mx_ch)
                if mx_defaults and not has_mx_channel:
                    channels_confirmed = False
            elif not mx_defaults and not espn_broadcasts:
                # Nada de ESPN ni de TheSportsDB. Los defaults de liga son una
                # SUPOSICIÓN, no un dato: se marcan como no confirmados para que
                # el título, la meta description y el JSON-LD no los afirmen.
                # Por default_mx_channels y no por el diccionario directo: es
                # la puerta única donde viven las excepciones (ver su docstring).
                mx_defaults = default_mx_channels(
                    league_slug, home.get("name", ""), away.get("name", "")
                )
                channels_confirmed = False

        # Add MX channels that aren't already in ESPN data
        for ch in mx_defaults:
            info = CHANNEL_ALIASES.get(ch, {"name": ch, "type": "cable"})
            display_name = info.get("name", ch)
            key = display_name.lower()
            group_key = _CHANNEL_GROUPS.get(key, key)
            if group_key in seen_channels or key in seen_channels:
                continue
            seen_channels.add(group_key)
            seen_channels.add(key)
            broadcasts.append({
                "channel": display_name,
                "market": "National",
                "info": info,
                "source": "sportsdb_event" if display_name in mx_confirmed_names else (
                    "league_default" if not channels_confirmed else "rights_estimate"
                ),
            })

        # Orden: primero por PAÍS, después por tipo (abierta → cable → streaming).
        #
        # El país faltaba y por eso el título de /equipo/dodgers decía "por
        # MLB.TV" a lectores de México. MLB.TV no está en CHANNEL_ALIASES, así
        # que caía en el tipo "cable" por defecto y empataba con ESPN MX; como
        # los canales de ESPN se agregan ANTES que los mexicanos y el sort de
        # Python es estable, el empate lo ganaba siempre el de Estados Unidos.
        # El público de este sitio está en México: un canal mexicano va primero
        # aunque sea streaming, y uno de EE.UU. va al final aunque sea abierto.
        def _channel_sort_key(b):
            if b.get("is_us_regional"):
                return (3, 0)
            country = (b.get("info") or {}).get("country", "")
            if country == "MX":
                geo = 0
            elif not country:          # global (Netflix, Amazon…) o desconocido
                geo = 1
            else:                      # US y cualquier otro país
                geo = 2
            ch_type = (b.get("info") or {}).get("type", "cable")
            tier = {"free": 0, "cable": 1}.get(ch_type, 2)
            return (geo, tier)
        # ── Canal oficial de LaLiga: Primera, Segunda y Liga F ──
        #
        # España es el 20 % de las visitas y el 31 % del dinero del sitio, y
        # lo que busca es "dónde mirar X contra Y" de competiciones pequeñas.
        # Donde tenemos el canal del partido, el CTR es del 30-40 %; donde no,
        # cae al 5 % (Search Console, 28 días al 14/12/2026). El canal por
        # partido ES el producto en ese mercado.
        #
        # La liga publica el canal de cada encuentro. Ver canales_laliga.py.
        #
        # QUÉ SE HACE, Y POR QUÉ ASÍ:
        #
        # Las reglas de la mezcla viven en canales_laliga.aplica(), que es
        # una función pura y por tanto se puede probar sin levantar la app.
        if parrilla_laliga:
            try:
                from zoneinfo import ZoneInfo as _ZI
                from canales_laliga import busca_canales as _busca_laliga
                from canales_laliga import aplica as _aplica_laliga
                # La fecha, en hora de España: sin ella no se asigna nada.
                # Ver canales_laliga.busca_canales — la parrilla es la de la
                # jornada en curso y el sitio sirve partidos de cualquier día.
                _fecha_es = None
                _bruta = _date_override or ev.get("date", "")
                if _bruta:
                    try:
                        _t = datetime.fromisoformat(
                            _bruta.replace("Z", "+00:00")
                        )
                        if _t.tzinfo is None:
                            _t = _t.replace(tzinfo=timezone.utc)
                        _fecha_es = _t.astimezone(_ZI("Europe/Madrid")).date()
                    except Exception:
                        _fecha_es = None
                _oficiales = _busca_laliga(
                    parrilla_laliga, home["name"], away["name"],
                    fecha=_fecha_es,
                )
                broadcasts, channels_confirmed = _aplica_laliga(
                    broadcasts, _oficiales, channels_confirmed, CHANNEL_ALIASES
                )
            except Exception as e:
                # Un fallo aquí no puede tumbar la liga entera: el partido se
                # queda exactamente como estaba.
                logger.warning("canales_laliga: %s", e)

        broadcasts.sort(key=_channel_sort_key)

        # Status
        status_type = ev.get("status", {}).get("type", {})
        status_raw = ev.get("status", {})
        raw_clock = status_raw.get("displayClock", "")
        detail = status_type.get("detail", "")
        period = status_raw.get("period", 0)
        sport_type_tmp = league_info[0] if isinstance(league_info, tuple) else ""

        # Baseball: replace useless "0:00" clock with inning info
        if sport_type_tmp == "baseball" and status_type.get("state") == "in":
            detail_lower = detail.lower()
            if "top" in detail_lower:
                raw_clock = f"▲{period}"
            elif "bot" in detail_lower:
                raw_clock = f"▼{period}"
            elif "mid" in detail_lower:
                raw_clock = f"▲▼{period}"
            elif "end" in detail_lower:
                raw_clock = f"▼{period}'"
            else:
                raw_clock = f"{period}°"

        status = {
            "state": status_type.get("state", "pre"),
            "detail": detail,
            "display": _translate_status(status_type.get("description", "Scheduled")),
            "clock": raw_clock,
            "period": period,
        }

        venue_raw = comp.get("venue", {})
        venue = venue_raw.get("fullName", "")

        sport_type = league_info[0] if isinstance(league_info, tuple) else ""

        # Situación en vivo (down/yarda, bases/outs, goles, línea por periodo)
        try:
            live = build_live(comp, ev, sport_type, home, away, home.get("team_id", ""), away.get("team_id", ""))
        except Exception as _le:
            logger.debug(f"build_live failed: {_le}")
            live = {}

        # ── Post-game recap data ──────────────────
        recap = {}
        if status.get("state") == "post":
            # Headline recap (e.g. "Keaschall hits 2-run HR as Twins top Royals 5-3")
            headlines = comp.get("headlines", [])
            if headlines:
                recap["headline"] = headlines[0].get("shortLinkText", "")
                recap["description"] = headlines[0].get("description", "")
            # MVP / top performer (competition-level leader)
            comp_leaders = comp.get("leaders", [])
            if comp_leaders:
                top_cat = comp_leaders[0]
                top_leaders = top_cat.get("leaders", [])
                if top_leaders:
                    mvp_ath = top_leaders[0].get("athlete", {})
                    recap["mvp"] = {
                        "name": mvp_ath.get("displayName", ""),
                        "short": mvp_ath.get("shortName", ""),
                        "headshot": mvp_ath.get("headshot", ""),
                        "stat": top_leaders[0].get("displayValue", ""),
                        "team_id": top_leaders[0].get("team", {}).get("id", ""),
                    }
            # Winner flag
            for team_data in competitors:
                if team_data.get("winner"):
                    winner_name = team_data.get("team", {}).get("displayName", "")
                    recap["winner"] = winner_name
                    break

        # Slug de /evento/ para UFC y F1 (misma regla que events_api → sin duplicados)
        _event_slug = ""
        try:
            if sport_type == "mma":
                from events_api import slugify as _ev_slugify, mx_date as _ev_mx_date
                _event_slug = f"{_ev_slugify(ev.get('name', ''))}-{_ev_mx_date(_date_override or ev.get('date', ''))}"
            elif sport_type == "racing" and league_slug == "f1":
                from events_api import _gp_spanish as _ev_gp
                _event_slug = _ev_gp(ev.get("name", ""), int((ev.get("date") or "2026")[:4]))[1]
            elif sport_type == "racing" and league_slug in ("nascar", "indycar"):
                from events_api import _parse_race as _ev_race
                _event_slug = _ev_race(league_slug, ev)["slug"]
        except Exception:
            _event_slug = ""

        events.append({
            "id": ev.get("id", ""),
            "league_slug": league_slug,
            "league_name": league_info[2] if isinstance(league_info, tuple) else league_slug,
            "emoji": league_info[3] if isinstance(league_info, tuple) and len(league_info) > 3 else "",
            "sport": sport_type,
            "event_slug": _event_slug,
            "date": _date_override or ev.get("date", ""),
            "name": ev.get("name", f"{away['name']} vs {home['name']}"),
            "short_name": ev.get("shortName", ""),
            "home": home,
            "away": away,
            "status": status,
            "live": live,
            "broadcasts": broadcasts,
            # False = los canales salen del default de la liga, no de un dato de
            # este partido. Quien AFIRME el canal (título, meta description,
            # JSON-LD) tiene que callarse cuando esto es False.
            "channels_confirmed": channels_confirmed,
            # Plataforma con TODOS los partidos de la competencia, si existe.
            # Va en campo APARTE y no dentro de broadcasts a propósito: es una
            # afirmación de otra naturaleza. "Todos los partidos de la NFL
            # están en Game Pass" es un hecho para cada partido; "este juego va
            # por ESPN MX" es una suposición mientras la parrilla no lo
            # confirme. Mezclarlas en la misma lista perdería justo la
            # distinción que esta tabla existe para hacer.
            "plataforma_todos": PLATAFORMAS_TODOS_LOS_PARTIDOS.get(league_slug),
            "channels_by_country": channels_by_country,
            "venue": venue,
            "recap": recap,
            "link": ev.get("links", [{}])[0].get("href", "") if ev.get("links") else "",
            # Postseason metadata (ESPN: season.type 3 = playoffs; notes carry "ALDS - Game 2")
            "season_type": (ev.get("season") or {}).get("type", 0),
            "series_note": _series_summary_es(next((n.get("headline", "") for n in (comp.get("notes") or []) if n.get("headline")), "")),
        })

    return events


# ── TheSportsDB-only event parser ───────────────────────

async def parse_sportsdb_standalone_events(
    league_slug: str, date_str: str
) -> list[dict]:
    """
    Fetch and parse events from TheSportsDB for leagues without ESPN coverage.
    Produces the same output format as parse_espn_events_enriched().
    date_str format: YYYYMMDD
    """
    league_info = ALL_LEAGUES.get(league_slug, ())
    sportsdb_id = SPORTSDB_LEAGUE_MAP.get(league_slug)
    if not sportsdb_id:
        return []

    formatted_date = f"{date_str[:4]}-{date_str[4:6]}-{date_str[6:8]}"

    # La LMP publica el canal de CADA partido en su propia API. Se pide aquí,
    # una vez por día y por fecha, en vez de por partido. Si falla devuelve {}
    # y más abajo no cambia nada: el partido se queda con la lista de liga y
    # marcado como probable, que es como estaba.
    canales_oficiales: dict = {}
    if league_slug == "lmp":
        try:
            from canales_lmp import canales_del_dia, clave_partido as _clave_lmp
            canales_oficiales = await canales_del_dia(formatted_date)
        except Exception as e:
            logger.warning("canales_lmp no disponible: %s", e)

    # Liga F sale por AQUÍ y no por parse_espn_events_enriched, porque se
    # resuelve con TheSportsDB. Por eso el enganche de LaLiga está duplicado
    # en las dos funciones: no es un descuido, son dos caminos distintos.
    # La parrilla se pide una sola vez por llamada, nunca por partido.
    parrilla_laliga: list = []
    try:
        from canales_laliga import COMPETICIONES as _COMP_LALIGA
        if league_slug in _COMP_LALIGA:
            from canales_laliga import canales_de_liga
            parrilla_laliga = await canales_de_liga(league_slug)
    except Exception as e:
        logger.warning("canales_laliga no disponible: %s", e)

    # Primera FEB, Segunda FEB y Liga Femenina Endesa. Las tres salen de
    # TheSportsDB, que no trae canal, asi que hasta ahora todo lo que
    # serviamos venia de DEFAULT_LEAGUE_CHANNELS, o sea de una estimacion por
    # liga. Ver canales_feb.py: el canal por partido vive en el articulo de
    # previa semanal de la federacion.
    #
    # Aqui va UN solo enganche y no dos, al reves que con LaLiga: ninguna de
    # las tres pasa por parse_espn_events_enriched.
    parrilla_feb: list = []
    try:
        from canales_feb import COMPETICIONES as _COMP_FEB
        if league_slug in _COMP_FEB:
            from canales_feb import canales_de_liga as _liga_feb
            parrilla_feb = await _liga_feb(league_slug)
    except Exception as e:
        logger.warning("canales_feb no disponible: %s", e)

    # TheSportsDB indexes by UTC date, but we query by MX date.
    # A 9 PM MX game = 3 AM UTC next day, so we must also check the next
    # UTC day and filter by the event's local dateEvent.
    from datetime import date as _date_cls
    target = _date_cls.fromisoformat(formatted_date)
    next_day = (target + timedelta(days=1)).isoformat()

    raw_today, raw_next = await asyncio.gather(
        fetch_sportsdb_schedule(sportsdb_id, formatted_date),
        fetch_sportsdb_schedule(sportsdb_id, next_day),
    )
    # Quedarse con los eventos cuyo día EN MÉXICO sea el pedido.
    #
    # Antes se comparaba contra dateEvent directamente, con un comentario que
    # lo llamaba "local". No lo es: dateEvent viene en UTC.
    #
    # Un partido del 7 de octubre a las 19:00 en México son las 01:00 UTC del
    # día 8. TheSportsDB lo guarda como dateEvent "2026-10-08", así que al
    # pedir el día 8 entraba como partido de hoy — cuando en México se jugó
    # ayer por la tarde. Reportado el 08/10/2026: Diablos Rojos del México vs
    # Panteras de Aguascalientes (LNBP) salía EN VIVO a las 8:57 de la mañana,
    # con el partido terminado desde la noche anterior.
    #
    # strTimestamp trae la fecha y hora UTC completas; convertirlas a hora de
    # México da el día correcto. Si falta, se arma con dateEvent + strTime, y
    # como último recurso se usa dateEvent tal cual.
    def _dia_mx(ev: dict) -> str:
        ts = (ev.get("strTimestamp") or "").strip()
        if ts:
            try:
                d = datetime.fromisoformat(ts.replace("Z", "+00:00"))
                if d.tzinfo is None:
                    d = d.replace(tzinfo=timezone.utc)
                return d.astimezone(TZ_MX).date().isoformat()
            except Exception:
                pass
        fecha = (ev.get("dateEvent") or "").strip()
        hora = (ev.get("strTime") or "").strip()
        if fecha and hora:
            try:
                d = datetime.fromisoformat(f"{fecha}T{hora}").replace(tzinfo=timezone.utc)
                return d.astimezone(TZ_MX).date().isoformat()
            except Exception:
                pass
        return fecha

    seen_ids = set()
    events_raw = []
    for ev in raw_today + raw_next:
        eid = ev.get("idEvent", "")
        if eid in seen_ids:
            continue
        seen_ids.add(eid)
        dia = _dia_mx(ev)
        if dia and dia != formatted_date:
            continue
        events_raw.append(ev)

    events = []
    for ev in events_raw:
        home_name = ev.get("strHomeTeam") or "TBD"
        away_name = ev.get("strAwayTeam") or "TBD"
        home_score = ev.get("intHomeScore")
        away_score = ev.get("intAwayScore")

        home = {
            "name": home_name,
            "short": home_name[:3].upper() if home_name != "TBD" else "",
            "logo": ev.get("strHomeTeamBadge") or "",
            "score": str(home_score) if home_score is not None else "",
            "record": "",
        }
        away = {
            "name": away_name,
            "short": away_name[:3].upper() if away_name != "TBD" else "",
            "logo": ev.get("strAwayTeamBadge") or "",
            "score": str(away_score) if away_score is not None else "",
            "record": "",
        }

        # Determine game status from TheSportsDB fields
        sdb_status = (ev.get("strStatus") or "").lower()
        event_timestamp = ev.get("strTimestamp") or ""
        sport_type = league_info[0] if isinstance(league_info, tuple) else "baseball"

        # Un partido con AMBOS marcadores y un estado que no reconocemos está
        # terminado, no en curso. Antes el `else` de abajo asumía lo contrario:
        # cualquier cadena rara de TheSportsDB se volvía "En vivo".
        #
        # El criterio es deliberadamente asimétrico. Decir "Final" de un
        # partido que sigue jugándose molesta; decir "EN VIVO" de uno que
        # acabó ayer hace que el lector abra la tele y no encuentre nada, que
        # es exactamente lo que este sitio promete evitar.
        _hay_marcador = home_score is not None and away_score is not None
        _terminados = ("match finished", "ft", "aet", "finished", "final",
                       "aot", "after over time", "game finished", "ended",
                       "awarded", "match postponed", "postponed", "cancelled",
                       "canceled", "abandoned")

        if sdb_status in _terminados or (_hay_marcador and sdb_status not in ("not started", "ns", "")):
            state = "post"
            display = "Final"
            detail = "Final"
            clock = ""
        elif sdb_status in ("not started", "ns", ""):
            state = "pre"
            display = "Programado"
            # Parse time for display
            raw_time = ev.get("strTime") or ""
            if raw_time:
                try:
                    from datetime import datetime as _dt
                    utc_time = _dt.strptime(raw_time, "%H:%M:%S").replace(
                        tzinfo=timezone.utc
                    )
                    mx_time = utc_time.astimezone(TZ_MX)
                    detail = mx_time.strftime("%H:%M") + " hrs"
                except Exception:
                    detail = raw_time
            else:
                detail = "Hora por confirmar"
            clock = ""
        else:
            # In progress
            state = "in"
            display = "En vivo"
            detail = sdb_status.title()
            # Baseball inning display
            if sport_type == "baseball":
                progress = ev.get("intProgress") or ev.get("strProgress") or ""
                clock = str(progress) if progress else ""
            else:
                clock = ""

        status = {
            "state": state,
            "detail": detail,
            "display": display,
            "clock": clock,
            "period": 0,
        }

        # Build broadcasts from TheSportsDB TV station or defaults
        broadcasts = []
        seen_channels = set()
        tv_station = ev.get("strTVStation") or ""
        if tv_station:
            for ch in tv_station.split(","):
                ch = ch.strip()
                if ch:
                    normalized = _normalize_channel(ch)
                    info = CHANNEL_ALIASES.get(normalized, CHANNEL_ALIASES.get(ch, {"name": ch, "type": "cable"}))
                    display_name = info.get("name", ch)
                    key = display_name.lower()
                    if key not in seen_channels:
                        seen_channels.add(key)
                        broadcasts.append({
                            "channel": display_name,
                            "market": "National",
                            "info": info,
                            "source": "sportsdb_event",
                        })

        # ── El canal que publica la propia liga, cuando lo hay ──
        #
        # Va ANTES del default y PISA lo de TheSportsDB a propósito: entre una
        # lista por liga, un agregador de terceros y el titular de la
        # competición diciendo quién emite ESE partido, manda el último.
        #
        # Y solo puede sumar: si `canales_oficiales` viene vacío —porque la
        # API falló, tardó, o ese partido no está— esto no se ejecuta y el
        # flujo sigue igual que antes.
        if canales_oficiales:
            _k = _clave_lmp(home_name, away_name)
            _oficiales = canales_oficiales.get(_k) or []
            if _oficiales:
                broadcasts = []
                seen_channels = set()
                for _c in _oficiales:
                    _nombre = _c["name"]
                    _info = CHANNEL_ALIASES.get(
                        _normalize_channel(_nombre),
                        CHANNEL_ALIASES.get(_nombre, {"name": _nombre, "type": "cable"}),
                    )
                    _display = _info.get("name", _nombre)
                    if _display.lower() in seen_channels:
                        continue
                    seen_channels.add(_display.lower())
                    broadcasts.append({
                        "channel": _display,
                        "market": "National",
                        "info": _info,
                        # Fuente propia, distinta de sportsdb_event: así se
                        # puede medir cuántos partidos confirma la liga.
                        "source": "liga_oficial",
                        "url": _c.get("url", ""),
                    })

        # ¿Lo de arriba dio algo? Si sí, es el canal de ESTE partido según
        # TheSportsDB o la propia liga. Si no, lo que viene son los canales de
        # la liga entera, que es una suposición y hay que marcarla.
        #
        # FALTABA ESTE CAMPO, y el efecto era el peor posible: este dict no lo
        # llevaba, y todos los consumidores hacen
        # `.get("channels_confirmed", True)`, así que lo no marcado se daba por
        # CONFIRMADO. Medido el 09/12/2026 pidiendo a TheSportsDB los cinco
        # partidos de la LMP de ese día: strTVStation no venía ni como clave
        # vacía. Y la portada publicaba en los cinco "TUDN · ESPN MX · GRATIS
        # Canal 5", idénticos, SIN la marca "probable" que sí llevaban la NHL
        # y la Liga BetPlay. O sea: afirmábamos el canal, y además que era
        # gratis, sobre partidos de los que no teníamos ni un dato.
        channels_confirmed = bool(broadcasts)

        # Add league defaults if no specific TV info
        if not broadcasts:
            # Misma puerta única que el otro lector (ver default_mx_channels).
            for ch in default_mx_channels(league_slug, home_name, away_name):
                info = CHANNEL_ALIASES.get(ch, {"name": ch, "type": "cable"})
                display_name = info.get("name", ch)
                key = display_name.lower()
                if key not in seen_channels:
                    seen_channels.add(key)
                    broadcasts.append({
                        "channel": display_name,
                        "market": "National",
                        "info": info,
                        "source": "league_default",
                    })

        # ── Canal oficial de LaLiga (aquí: Liga F) ──
        #
        # Va DESPUÉS de los defaults a propósito: aplica() necesita verlos
        # para poder retirar los españoles inventados que sustituye.
        #
        # Las reglas de la mezcla viven en canales_laliga.aplica(), que es
        # una función pura y por tanto se puede probar sin levantar la app.
        # Las mismas que en el otro camino: los oficiales se añaden sin
        # pisar los canales de otros países, y channels_confirmed solo pasa
        # a True si no queda ningún canal inventado dentro.
        if parrilla_laliga:
            try:
                from zoneinfo import ZoneInfo as _ZI
                from canales_laliga import busca_canales as _busca_laliga
                from canales_laliga import aplica as _aplica_laliga
                # Misma comprobación de fecha que en el camino de ESPN.
                _fecha_laliga = None
                if event_timestamp:
                    try:
                        _t = datetime.fromisoformat(
                            event_timestamp.replace("Z", "+00:00")
                        )
                        if _t.tzinfo is None:
                            _t = _t.replace(tzinfo=timezone.utc)
                        _fecha_laliga = _t.astimezone(
                            _ZI("Europe/Madrid")).date()
                    except Exception:
                        _fecha_laliga = None
                _oficiales = _busca_laliga(
                    parrilla_laliga, home_name, away_name,
                    fecha=_fecha_laliga,
                )
                broadcasts, channels_confirmed = _aplica_laliga(
                    broadcasts, _oficiales, channels_confirmed, CHANNEL_ALIASES
                )
            except Exception as e:
                # Un fallo aquí no puede tumbar la liga entera: el partido se
                # queda exactamente como estaba.
                logger.warning("canales_laliga: %s", e)

        # ── Canal oficial de la FEB (Primera, Segunda y LF Endesa) ──
        #
        # Igual que el de LaLiga: va DESPUÉS de los defaults porque aplica()
        # necesita verlos para retirar los españoles inventados, y las reglas
        # de la mezcla viven en canales_feb.aplica(), que es pura y se prueba
        # sin levantar la app.
        #
        # Lo propio de aquí es la FECHA. La FEB escribe los nombres
        # PATROCINADOS ("Meins Avenida") y nosotros tenemos los del club
        # ("CB Avenida Women"), así que emparejar por los dos equipos falla la
        # mitad de las veces. Con la fecha se puede emparejar por un solo lado
        # sin riesgo: en una jornada cada equipo juega una vez. Se calcula en
        # hora de ESPAÑA, no de México, porque la jornada que publica la FEB
        # está en su calendario, no en el nuestro.
        if parrilla_feb:
            try:
                from zoneinfo import ZoneInfo as _ZI
                from canales_feb import busca_canales as _busca_feb
                from canales_feb import aplica as _aplica_feb
                _fecha_es = None
                _hora_es = None
                # strTimestamp falta a veces: _dia_mx, veinte líneas más
                # arriba, ya tiene una cadena de respaldos para ESTE MISMO
                # campo. Sin ella, un partido sin strTimestamp se publicaba
                # (el respaldo lo salva del filtro de día) pero sin canal
                # oficial y sin que nadie se enterase.
                _bruto = (event_timestamp or "").strip()
                if not _bruto:
                    _d = (ev.get("dateEvent") or "").strip()
                    _h = (ev.get("strTime") or "").strip()
                    if _d and _h:
                        _bruto = f"{_d}T{_h}"
                    elif _d:
                        # Sin hora no se puede afirmar la hora. La fecha sí: se
                        # ancla a mediodía UTC para que el cambio de zona no
                        # mueva el día.
                        _bruto = f"{_d}T12:00:00"
                if _bruto:
                    try:
                        _t = datetime.fromisoformat(
                            _bruto.replace("Z", "+00:00")
                        )
                        if _t.tzinfo is None:
                            _t = _t.replace(tzinfo=timezone.utc)
                        _es = _t.astimezone(_ZI("Europe/Madrid"))
                        _fecha_es = _es.date()
                        # Solo se da por buena la hora si venía de verdad.
                        if event_timestamp or (ev.get("strTime") or "").strip():
                            _hora_es = _es.strftime("%H:%M")
                    except Exception:
                        _fecha_es = None
                        _hora_es = None
                # Sin fecha no se asigna nada, y es a propósito: la parrilla
                # es la de la jornada en curso y el sitio sirve partidos de
                # cualquier día. Ver canales_feb._misma_fecha.
                _oficiales = _busca_feb(
                    parrilla_feb, home_name, away_name,
                    fecha=_fecha_es, hora=_hora_es,
                )
                broadcasts, channels_confirmed = _aplica_feb(
                    broadcasts, _oficiales, channels_confirmed, CHANNEL_ALIASES
                )
            except Exception as e:
                # Un fallo aquí no puede tumbar la liga entera: el partido se
                # queda exactamente como estaba.
                logger.warning("canales_feb: %s", e)

        # Sort: free TV first, cable, streaming last
        def _ch_sort(b):
            ct = (b.get("info") or {}).get("type", "cable")
            return 0 if ct == "free" else (1 if ct == "cable" else 2)
        broadcasts.sort(key=_ch_sort)

        # Recap for finished games
        recap = {}
        if state == "post" and home_score is not None and away_score is not None:
            h = int(home_score)
            a = int(away_score)
            if h > a:
                recap["winner"] = home_name
            elif a > h:
                recap["winner"] = away_name

        # Build ISO date from TheSportsDB fields
        date_event = ev.get("dateEvent") or formatted_date
        time_event = ev.get("strTime") or "00:00:00"
        iso_date = f"{date_event}T{time_event}+00:00"

        venue = ev.get("strVenue") or ""
        event_id = ev.get("idEvent") or ""

        events.append({
            "id": f"sdb-{event_id}",
            "league_slug": league_slug,
            "league_name": league_info[2] if isinstance(league_info, tuple) else league_slug,
            "emoji": league_info[3] if isinstance(league_info, tuple) and len(league_info) > 3 else "⚾",
            "sport": sport_type,
            "date": iso_date,
            "name": f"{away_name} vs {home_name}",
            "short_name": f"{away['short']} @ {home['short']}",
            "home": home,
            "away": away,
            "status": status,
            "broadcasts": broadcasts,
            "channels_confirmed": channels_confirmed,
            "venue": venue,
            "recap": recap,
            "link": "",
        })

    return events


# ── Main aggregator ──────────────────────────────────────

# ══════════════════════════════════════════════════════════════════════════
# LOS LUNES, LA LVBP ES GRATIS Y MUNDIAL
#
# VERIFICADO el 10/11/2026 en el canal oficial de la liga en YouTube,
# @LVBP_Oficial, que se llama literalmente "Mastercard LVBP" y se describe
# como "Canal oficial de YouTube de la Liga Venezolana de Beisbol
# Profesional". Sus cuatro transmisiones de temporada publicadas son:
#
#     Leones vs Cardenales     lun  9 nov   449 K visualizaciones
#     Cardenales vs Tigres     lun  2 nov   301 K
#     Tigres vs Leones         lun 26 oct   546 K
#     Magallanes vs Cardenales lun 19 oct   679 K
#
# Cuatro de cuatro en lunes, desde el arranque de la temporada. Partido
# completo, no resumen: entre 4 y 5 horas cada uno.
#
# POR QUÉ ESTO VALE TANTO (Search Console, 28 días). Las consultas de LVBP
# tienen un CTR del 10,6% contra el 1,9% del sitio entero, y la intención es
# abrumadoramente la misma:
#
#     lvbp en vivo                                33 clics
#     ver lvbp en vivo GRATIS                     24
#     lvbp en vivo hoy canales de transmisión     15
#     lvbp en vivo GRATIS                         15
#     donde ver la lvbp en vivo                   12
#     lvbp GRATIS                                  6
#
# Seis de las diez primeras piden "gratis", y NINGUNA menciona un país. Por
# eso esto va aquí y no en las páginas por país: el venezolano de Caracas y
# el de Miami escriben lo mismo, y hasta hoy a los dos les respondíamos con
# una suscripción de pago.
#
# DÓNDE VA Y POR QUÉ. En get_todays_games, que es el embudo único por el que
# pasan TODOS los juegos del sitio: portada, /equipo/, /partido/, /liga/,
# /resultados y "Gratis hoy". Ponerlo en cualquier otro sitio repetiría el
# error de las dos copias de la tabla US→MX, que ya costó un bug.
#
# channels_confirmed NO se toca. Ese campo dice si el canal sale de un dato
# del partido o del default de la liga; aquí se añade un emisor verificado
# sin pisar lo que ya hubiera.
_LVBP_CANAL_LUNES = "Mastercard LVBP (YouTube)"
_LVBP_URL_LUNES = "https://www.youtube.com/@LVBP_Oficial/streams"

# Caracas, que es donde se juega. No se reusa TZ_MX: un partido que empieza
# el lunes a las 7 PM en Caracas son las 5 PM en México (mismo día, bien) pero
# las 23:00 UTC (lunes) o 00:00 del martes según la hora exacta. Decidir el
# día en la zona del estadio es lo único que no se rompe en los bordes.
try:
    from zoneinfo import ZoneInfo as _ZI_VE
    TZ_VE = _ZI_VE("America/Caracas")
except Exception:                      # pragma: no cover
    TZ_VE = timezone(timedelta(hours=-4))


def _marcar_lvbp_lunes(eventos: list) -> None:
    """Añade el canal gratuito de YouTube a los juegos de LVBP en lunes.

    Modifica la lista en el sitio. Si algo falla con una fecha, ese partido se
    salta y los demás siguen: un canal de más que falta es un detalle, pero una
    excepción aquí tumbaría la portada entera.
    """
    for g in eventos:
        try:
            if not isinstance(g, dict) or g.get("league_slug") != "lvbp":
                continue
            crudo = g.get("date", "")
            if not crudo:
                continue
            dt = datetime.fromisoformat(str(crudo).replace("Z", "+00:00"))
            # El día se decide en hora de Venezuela, que es donde se juega.
            # Con la fecha UTC, un partido de lunes por la noche en Caracas
            # cae en martes y nos perderíamos justo los que importan.
            if dt.astimezone(TZ_VE).weekday() != 0:   # 0 = lunes
                continue
            emisores = g.setdefault("broadcasts", [])
            if any(_LVBP_CANAL_LUNES == (b.get("name") if isinstance(b, dict) else b)
                   for b in emisores):
                continue
            # Primero en la lista: es el único gratis y el único que sirve en
            # todo el mundo. country vacío = sin restricción geográfica, que es
            # lo que lo distingue de Meridiano o Televen.
            # "channel" Y "name": este insert es la CAUSA RAÍZ de la caída del
            # lunes 23/11/2026, en la que todas las páginas /canal/* y /canales
            # devolvieron 503 mientras el resto del sitio iba bien.
            #
            # Todo el sitio lee el emisor por "channel"; esta línea era la única
            # que creaba uno con "name" a secas. Quien lo leía con corchetes
            # —/canales y /canal/{slug}— se comía un KeyError y el manejador
            # global lo convertía en 503.
            #
            # Por qué tardó en aparecer: sólo entra los LUNES (el partido que la
            # LVBP sube completo a YouTube) y sólo con la LVBP en temporada. El
            # domingo 22 el sitio funcionó y facturó 91,47 MXN.
            #
            # Se deja "name" además de "channel" porque la comprobación de
            # duplicados de cuatro líneas más arriba busca por "name".
            emisores.insert(0, {"channel": _LVBP_CANAL_LUNES,
                                "name": _LVBP_CANAL_LUNES, "country": "",
                                "url": _LVBP_URL_LUNES})
        except Exception:
            continue


async def get_todays_games(
    date_str: Optional[str] = None,
    league_filter: Optional[str] = None,
    sport_filter: Optional[str] = None,
    persist: bool = True,
) -> list[dict]:
    """
    Fetch today's games across all configured leagues.
    ESPN for schedule + TheSportsDB Premium for TV channels.
    """
    if not date_str:
        now = datetime.now(TZ_MX)
        date_str = now.strftime("%Y%m%d")

    espn_tasks = []
    espn_slugs = []
    sportsdb_tasks = []
    sportsdb_slugs = []

    # Use ALL_LEAGUES when filtering specific league/sport, LEAGUES for homepage
    source = ALL_LEAGUES if (league_filter or sport_filter) else LEAGUES

    for slug, (sport, league, name, emoji) in source.items():
        if league_filter and slug != league_filter:
            continue
        if sport_filter and sport != sport_filter:
            continue
        if slug in ("boxeo", "motogp"):
            continue  # sin scoreboard ESPN: viven en events_api (/evento/)
        if slug in SPORTSDB_ONLY_LEAGUES:
            # TheSportsDB-only league — skip ESPN entirely
            sportsdb_tasks.append(parse_sportsdb_standalone_events(slug, date_str))
            sportsdb_slugs.append(slug)
        else:
            espn_tasks.append(fetch_espn_scoreboard(sport, league, date_str))
            espn_slugs.append(slug)

    # Fetch ESPN and TheSportsDB in parallel
    all_tasks = espn_tasks + sportsdb_tasks
    results = await asyncio.gather(*all_tasks, return_exceptions=True)

    espn_results = results[:len(espn_tasks)]
    sportsdb_results = results[len(espn_tasks):]

    all_events = []

    # Process ESPN results
    for slug, result in zip(espn_slugs, espn_results):
        if isinstance(result, Exception):
            logger.error(f"Error fetching {slug}: {result}")
            continue
        # Use enriched parser with TheSportsDB TV data
        events = await parse_espn_events_enriched(result, slug, date_str)
        all_events.extend(events)

    # Process TheSportsDB-only results (already parsed)
    for slug, result in zip(sportsdb_slugs, sportsdb_results):
        if isinstance(result, Exception):
            logger.error(f"Error fetching TheSportsDB {slug}: {result}")
            continue
        all_events.extend(result)

    _marcar_lvbp_lunes(all_events)

    all_events.sort(key=lambda e: e.get("date", ""))

    # ── Persist to DB (fire-and-forget) ──
    if persist:
        try:
            from db import persist_games
            asyncio.create_task(persist_games(all_events, date_str))
        except Exception:
            pass  # DB unavailable — degrade gracefully

    return all_events


async def search_games(query: str, date_str: Optional[str] = None,
                       solo_equipos: bool = False) -> list[dict]:
    """Busca partidos por término. Con solo_equipos=True ignora liga y evento.

    Por qué existe el parámetro. El buscador general SÍ quiere que "nfl"
    devuelva todos los partidos de la NFL, así que mira también league_name,
    league_slug y name. Pero la página de equipo usa la misma función, y ahí
    ese comportamiento es un desastre: /equipo/america busca "america" y
    "america" está dentro de "Fútbol Americano Universitario", de "Copa
    America" y de "Copa Sudamericana".

    Medido el 15/10/2026 en producción: la página del América encabezaba con
    "Dónde ver América hoy vs UAB Blazers" y listaba tres partidos de futbol
    americano universitario como "Partidos de hoy" del club. /equipo/universitario
    (Perú) tenía el mismo problema por la misma palabra.

    El equipo del partido es home/away. La liga nunca lo es.

    Los acentos se quitan de los dos lados. Los slugs no los llevan ("america",
    "leon", "queretaro") y los nombres de la API sí ("Club América"), así que
    comparar en crudo hacía que la página del América no encontrara ni siquiera
    su propio partido: solo salían los de futbol americano, que coincidían por
    el nombre de la liga.
    """
    _norm = _sin_acentos_api
    query_lower = query.lower().strip()

    # Expand aliases: "chivas" -> also search "guadalajara"
    search_terms = [query_lower]
    alias_target = TEAM_ALIASES.get(query_lower)
    if alias_target:
        search_terms.append(alias_target.lower())

    # Lo buscado y su alias DIRECTO. Se guarda aparte porque la expansión de
    # abajo mete nombres de OTROS equipos, y para decidir si hay coincidencia
    # exacta eso no vale: "deportivo" está dentro de la clave de alias
    # "deportivo tachira", así que sin esta separación el Táchira contaba
    # como coincidencia exacta de /equipo/deportivo. Comprobado.
    terminos_propios = list(search_terms)

    # Also check if query is part of a multi-word alias key
    for alias_key, alias_val in TEAM_ALIASES.items():
        if query_lower in alias_key and alias_key != query_lower:
            search_terms.append(alias_val.lower())

    all_games = await get_todays_games(date_str=date_str)

    matches = []
    for game in all_games:
        campos = [
            game["home"]["name"],
            game["away"]["name"],
            game["home"]["short"],
            game["away"]["short"],
        ]
        if not solo_equipos:
            campos += [game["league_name"], game["league_slug"], game["name"]]
        searchable = _norm(" ".join(campos))

        if any(_norm(term) in searchable for term in search_terms):
            matches.append(game)

    # ── Si hay coincidencia EXACTA de nombre, manda esa ───────────────────
    #
    # La búsqueda es por subcadena, y eso basta mientras ningún equipo se
    # llame como el principio de otro. Al añadir la Segunda española el
    # 04/11/2026 dejó de ser cierto, y lo comprobé con partidos de prueba:
    #
    #   /equipo/deportivo     -> Deportivo vs Elche
    #                            Deportivo Cali vs Millonarios        ← ajeno
    #                            Deportivo Táchira vs Caracas FC      ← ajeno
    #   /equipo/malaga        -> Málaga vs Cádiz
    #                            Baloncesto Málaga vs Real Madrid     ← ajeno
    #   /equipo/real-sociedad -> Real Sociedad vs Getafe
    #                            Real Sociedad II vs Eldense          ← filial
    #
    # Tenemos siete "Deportivo" entre FUTVE, BetPlay y LigaPro. La ficha del
    # Dépor habría listado los partidos de todos ellos.
    #
    # La regla: si algún partido tiene un equipo que se llama EXACTAMENTE
    # como lo buscado, se devuelven sólo esos. Si no lo hay —porque el
    # nombre nuestro y el de la API difieren, como "Chivas" y "Guadalajara"—
    # se cae a la subcadena de siempre y no cambia nada.
    #
    # Sólo con solo_equipos=True, que es la ruta de la ficha de equipo. El
    # buscador general sigue igual: ahí "nfl" SÍ debe traer toda la NFL.
    if solo_equipos and matches:
        exactos = [g for g in matches
                   if any(_norm(g[lado]["name"]) == _norm(t)
                          for lado in ("home", "away") for t in terminos_propios)]
        if exactos:
            return exactos

    return matches


# ── Team Stats & Standings ──────────────────────────────

# Map team slugs to ESPN sport/league for standings lookup
TEAM_LEAGUE_MAP = {
    # Liga MX
    "chivas": ("soccer", "mex.1"), "america": ("soccer", "mex.1"),
    "cruz-azul": ("soccer", "mex.1"), "pumas": ("soccer", "mex.1"),
    "tigres": ("soccer", "mex.1"), "monterrey": ("soccer", "mex.1"),
    "toluca": ("soccer", "mex.1"), "santos": ("soccer", "mex.1"),
    "leon": ("soccer", "mex.1"), "pachuca": ("soccer", "mex.1"),
    "atlas": ("soccer", "mex.1"), "necaxa": ("soccer", "mex.1"),
    "puebla": ("soccer", "mex.1"), "queretaro": ("soccer", "mex.1"),
    "atlante": ("soccer", "mex.1"), "tijuana": ("soccer", "mex.1"),
    "juarez": ("soccer", "mex.1"),
    # Premier League
    "liverpool": ("soccer", "eng.1"), "manchester-city": ("soccer", "eng.1"),
    "manchester-united": ("soccer", "eng.1"), "arsenal": ("soccer", "eng.1"),
    "chelsea": ("soccer", "eng.1"),
    # La Liga
    "real-madrid": ("soccer", "esp.1"), "barcelona": ("soccer", "esp.1"),
    # Los cinco que faltaban en Primera 2026-27 (ver config.py, 04/11/2026).
    "deportivo": ("soccer", "esp.1"), "levante": ("soccer", "esp.1"),
    "racing-santander": ("soccer", "esp.1"), "malaga": ("soccer", "esp.1"),
    "elche": ("soccer", "esp.1"),
    # LaLiga Hypermotion (Segunda). Sin esto la ficha no encuentra tabla ni
    # estadísticas: get_team_stats busca por (deporte, liga) y sin entrada
    # aquí el equipo sale sin posición ni récord, que es justo lo que la
    # página promete.
    "girona": ("soccer", "esp.2"), "las-palmas": ("soccer", "esp.2"),
    "leganes": ("soccer", "esp.2"), "mallorca": ("soccer", "esp.2"),
    "real-valladolid": ("soccer", "esp.2"), "albacete": ("soccer", "esp.2"),
    "almeria": ("soccer", "esp.2"), "burgos": ("soccer", "esp.2"),
    "sabadell": ("soccer", "esp.2"), "castellon": ("soccer", "esp.2"),
    "ceuta": ("soccer", "esp.2"), "cadiz": ("soccer", "esp.2"),
    "cordoba": ("soccer", "esp.2"), "eibar": ("soccer", "esp.2"),
    "eldense": ("soccer", "esp.2"), "fc-andorra": ("soccer", "esp.2"),
    "granada": ("soccer", "esp.2"), "celta-fortuna": ("soccer", "esp.2"),
    "real-oviedo": ("soccer", "esp.2"), "real-sociedad-ii": ("soccer", "esp.2"),
    "sporting-gijon": ("soccer", "esp.2"), "tenerife": ("soccer", "esp.2"),
    # Serie A
    "juventus": ("soccer", "ita.1"), "inter-milan": ("soccer", "ita.1"),
    # Bundesliga
    "bayern": ("soccer", "ger.1"),
    # Ligue 1
    "psg": ("soccer", "fra.1"),
    # MLS
    "lafc": ("soccer", "usa.1"), "la-galaxy": ("soccer", "usa.1"),
    "inter-miami": ("soccer", "usa.1"), "austin-fc": ("soccer", "usa.1"),
    "houston-dynamo": ("soccer", "usa.1"), "fc-dallas": ("soccer", "usa.1"),
    # Europa extra
    "atletico-madrid": ("soccer", "esp.1"), "ac-milan": ("soccer", "ita.1"),
    "napoli": ("soccer", "ita.1"), "borussia-dortmund": ("soccer", "ger.1"),
    "tottenham": ("soccer", "eng.1"), "aston-villa": ("soccer", "eng.1"),
    # NBA
    "lakers": ("basketball", "nba"), "celtics": ("basketball", "nba"),
    "warriors": ("basketball", "nba"), "bulls": ("basketball", "nba"),
    "heat": ("basketball", "nba"), "knicks": ("basketball", "nba"),
    "nuggets": ("basketball", "nba"), "bucks": ("basketball", "nba"),
    "mavericks": ("basketball", "nba"), "clippers": ("basketball", "nba"),
    "suns": ("basketball", "nba"), "spurs-nba": ("basketball", "nba"),
    "76ers": ("basketball", "nba"), "thunder": ("basketball", "nba"),
    "timberwolves": ("basketball", "nba"), "cavaliers": ("basketball", "nba"),
    # NFL (all 32 teams)
    "cowboys": ("football", "nfl"), "chiefs": ("football", "nfl"),
    "49ers": ("football", "nfl"), "eagles": ("football", "nfl"),
    "packers": ("football", "nfl"), "steelers": ("football", "nfl"),
    "raiders": ("football", "nfl"), "dolphins": ("football", "nfl"),
    "patriots": ("football", "nfl"), "texans": ("football", "nfl"),
    "ravens": ("football", "nfl"), "bears": ("football", "nfl"),
    "rams": ("football", "nfl"), "chargers": ("football", "nfl"),
    "broncos": ("football", "nfl"), "bills": ("football", "nfl"),
    "lions": ("football", "nfl"), "vikings": ("football", "nfl"),
    "bengals": ("football", "nfl"), "giants-nfl": ("football", "nfl"),
    "jets": ("football", "nfl"), "saints": ("football", "nfl"),
    "seahawks": ("football", "nfl"), "commanders": ("football", "nfl"),
    "cardinals-nfl": ("football", "nfl"), "buccaneers": ("football", "nfl"),
    "falcons": ("football", "nfl"), "panthers-nfl": ("football", "nfl"),
    "colts": ("football", "nfl"), "jaguars": ("football", "nfl"),
    "titans": ("football", "nfl"),
    # NHL
    "bruins": ("hockey", "nhl"), "golden-knights": ("hockey", "nhl"),
    "avalanche": ("hockey", "nhl"), "panthers-nhl": ("hockey", "nhl"),
    "rangers-nhl": ("hockey", "nhl"), "maple-leafs": ("hockey", "nhl"),
    "oilers": ("hockey", "nhl"), "stars": ("hockey", "nhl"),
    "blackhawks": ("hockey", "nhl"), "penguins": ("hockey", "nhl"),
    "capitals": ("hockey", "nhl"),
    # MLB
    "dodgers": ("baseball", "mlb"), "yankees": ("baseball", "mlb"),
    "red-sox": ("baseball", "mlb"), "astros": ("baseball", "mlb"),
    "mets": ("baseball", "mlb"), "padres": ("baseball", "mlb"),
    "angels": ("baseball", "mlb"), "athletics": ("baseball", "mlb"),
    "blue-jays": ("baseball", "mlb"), "braves": ("baseball", "mlb"),
    "brewers": ("baseball", "mlb"), "cardinals": ("baseball", "mlb"),
    "cubs": ("baseball", "mlb"), "diamondbacks": ("baseball", "mlb"),
    "giants": ("baseball", "mlb"), "guardians": ("baseball", "mlb"),
    "mariners": ("baseball", "mlb"), "marlins": ("baseball", "mlb"),
    "nationals": ("baseball", "mlb"), "orioles": ("baseball", "mlb"),
    "phillies": ("baseball", "mlb"), "pirates": ("baseball", "mlb"),
    "rangers": ("baseball", "mlb"), "rays": ("baseball", "mlb"),
    "reds": ("baseball", "mlb"), "rockies": ("baseball", "mlb"),
    "royals": ("baseball", "mlb"), "tigers": ("baseball", "mlb"),
    "twins": ("baseball", "mlb"), "white-sox": ("baseball", "mlb"),
    # ── Premier League (remaining) ──
    "bournemouth": ("soccer", "eng.1"), "brentford": ("soccer", "eng.1"),
    "brighton": ("soccer", "eng.1"), "crystal-palace": ("soccer", "eng.1"),
    "everton": ("soccer", "eng.1"), "fulham": ("soccer", "eng.1"),
    "ipswich": ("soccer", "eng.1"), "leicester": ("soccer", "eng.1"),
    "newcastle": ("soccer", "eng.1"), "nottingham-forest": ("soccer", "eng.1"),
    "southampton": ("soccer", "eng.1"), "west-ham": ("soccer", "eng.1"),
    "wolverhampton": ("soccer", "eng.1"),
    # ── La Liga (remaining) ──
    #
    # Girona, Las Palmas, Leganés, Mallorca y Real Valladolid ESTABAN aquí y
    # se quitaron el 04/11/2026: bajaron a Segunda y ahora viven en el bloque
    # de esp.2, 85 líneas más arriba.
    #
    # Y esto casi se nos escapa. Los había añadido arriba con esp.2 sin borrar
    # estas entradas, y en un dict literal de Python gana la ÚLTIMA clave: las
    # de aquí abajo pisaban en silencio a las nuevas y los cinco seguían
    # buscando su tabla en Primera, donde ya no están. No habría dado ningún
    # error; la ficha simplemente habría salido sin posición ni récord.
    "alaves": ("soccer", "esp.1"), "athletic-club": ("soccer", "esp.1"),
    "celta-vigo": ("soccer", "esp.1"), "espanyol": ("soccer", "esp.1"),
    "getafe": ("soccer", "esp.1"), "osasuna": ("soccer", "esp.1"),
    "rayo-vallecano": ("soccer", "esp.1"), "real-betis": ("soccer", "esp.1"),
    "real-sociedad": ("soccer", "esp.1"),
    "sevilla": ("soccer", "esp.1"), "valencia": ("soccer", "esp.1"),
    "villarreal": ("soccer", "esp.1"),
    # ── Serie A (remaining) ──
    "as-roma": ("soccer", "ita.1"), "atalanta": ("soccer", "ita.1"),
    "bologna": ("soccer", "ita.1"), "cagliari": ("soccer", "ita.1"),
    "como": ("soccer", "ita.1"), "empoli": ("soccer", "ita.1"),
    "fiorentina": ("soccer", "ita.1"), "genoa": ("soccer", "ita.1"),
    "lazio": ("soccer", "ita.1"), "lecce": ("soccer", "ita.1"),
    "monza": ("soccer", "ita.1"), "parma": ("soccer", "ita.1"),
    "torino": ("soccer", "ita.1"), "udinese": ("soccer", "ita.1"),
    "venezia": ("soccer", "ita.1"), "verona": ("soccer", "ita.1"),
    # ── Bundesliga (remaining) ──
    "augsburg": ("soccer", "ger.1"), "frankfurt": ("soccer", "ger.1"),
    "freiburg": ("soccer", "ger.1"), "heidenheim": ("soccer", "ger.1"),
    "hoffenheim": ("soccer", "ger.1"), "koln": ("soccer", "ger.1"),
    "leverkusen": ("soccer", "ger.1"), "mainz": ("soccer", "ger.1"),
    "gladbach": ("soccer", "ger.1"), "rb-leipzig": ("soccer", "ger.1"),
    "st-pauli": ("soccer", "ger.1"), "stuttgart": ("soccer", "ger.1"),
    "union-berlin": ("soccer", "ger.1"), "werder-bremen": ("soccer", "ger.1"),
    "wolfsburg": ("soccer", "ger.1"),
    # ── Ligue 1 (remaining) ──
    "angers": ("soccer", "fra.1"), "auxerre": ("soccer", "fra.1"),
    "brest": ("soccer", "fra.1"), "le-havre": ("soccer", "fra.1"),
    "lens": ("soccer", "fra.1"), "lille": ("soccer", "fra.1"),
    "lyon": ("soccer", "fra.1"), "marseille": ("soccer", "fra.1"),
    "monaco": ("soccer", "fra.1"), "montpellier": ("soccer", "fra.1"),
    "nantes": ("soccer", "fra.1"), "nice": ("soccer", "fra.1"),
    "reims": ("soccer", "fra.1"), "rennes": ("soccer", "fra.1"),
    "strasbourg": ("soccer", "fra.1"), "toulouse": ("soccer", "fra.1"),
    # ── Liga Portugal ──
    "arouca": ("soccer", "por.1"), "benfica": ("soccer", "por.1"),
    "braga": ("soccer", "por.1"), "casa-pia": ("soccer", "por.1"),
    "estoril": ("soccer", "por.1"), "estrela": ("soccer", "por.1"),
    "famalicao": ("soccer", "por.1"), "gil-vicente": ("soccer", "por.1"),
    "guimaraes": ("soccer", "por.1"), "moreirense": ("soccer", "por.1"),
    "nacional": ("soccer", "por.1"), "porto": ("soccer", "por.1"),
    "rio-ave": ("soccer", "por.1"), "santa-clara": ("soccer", "por.1"),
    "sporting-cp": ("soccer", "por.1"),
    # ── Eredivisie ──
    "ajax": ("soccer", "ned.1"), "az-alkmaar": ("soccer", "ned.1"),
    "fc-twente": ("soccer", "ned.1"), "fc-utrecht": ("soccer", "ned.1"),
    "feyenoord": ("soccer", "ned.1"), "fortuna-sittard": ("soccer", "ned.1"),
    "go-ahead-eagles": ("soccer", "ned.1"), "groningen": ("soccer", "ned.1"),
    "heerenveen": ("soccer", "ned.1"), "heracles": ("soccer", "ned.1"),
    "nac-breda": ("soccer", "ned.1"), "nec": ("soccer", "ned.1"),
    "psv": ("soccer", "ned.1"), "sparta-rotterdam": ("soccer", "ned.1"),
    # ── Liga Colombia ──
    "america-cali": ("soccer", "col.1"), "atletico-nacional": ("soccer", "col.1"),
    "bucaramanga": ("soccer", "col.1"), "deportes-tolima": ("soccer", "col.1"),
    "deportivo-cali": ("soccer", "col.1"), "deportivo-pasto": ("soccer", "col.1"),
    "deportivo-pereira": ("soccer", "col.1"), "independiente-medellin": ("soccer", "col.1"),
    "independiente-santa-fe": ("soccer", "col.1"), "junior-barranquilla": ("soccer", "col.1"),
    "millonarios": ("soccer", "col.1"), "once-caldas": ("soccer", "col.1"),
    # ── Liga Argentina ──
    "argentinos-juniors": ("soccer", "arg.1"), "banfield": ("soccer", "arg.1"),
    "belgrano": ("soccer", "arg.1"), "boca-juniors": ("soccer", "arg.1"),
    "defensa-y-justicia": ("soccer", "arg.1"), "estudiantes": ("soccer", "arg.1"),
    "gimnasia-lp": ("soccer", "arg.1"), "huracan": ("soccer", "arg.1"),
    "independiente-arg": ("soccer", "arg.1"), "lanus": ("soccer", "arg.1"),
    "newells": ("soccer", "arg.1"), "platense": ("soccer", "arg.1"),
    "racing-club": ("soccer", "arg.1"), "river-plate": ("soccer", "arg.1"),
    "rosario-central": ("soccer", "arg.1"), "san-lorenzo": ("soccer", "arg.1"),
    "talleres": ("soccer", "arg.1"), "tigre": ("soccer", "arg.1"),
    "velez-sarsfield": ("soccer", "arg.1"),
    # ── LigaPro Ecuador ──
    "aucas": ("soccer", "ecu.1"), "barcelona-sc": ("soccer", "ecu.1"),
    "delfin": ("soccer", "ecu.1"), "deportivo-cuenca": ("soccer", "ecu.1"),
    "emelec": ("soccer", "ecu.1"), "independiente-del-valle": ("soccer", "ecu.1"),
    "ldu-quito": ("soccer", "ecu.1"), "mushuc-runa": ("soccer", "ecu.1"),
    "orense": ("soccer", "ecu.1"), "tecnico-universitario": ("soccer", "ecu.1"),
    # ── Primera Chile ──
    "audax-italiano": ("soccer", "chi.1"), "cobreloa": ("soccer", "chi.1"),
    "cobresal": ("soccer", "chi.1"), "colo-colo": ("soccer", "chi.1"),
    "everton-chile": ("soccer", "chi.1"), "huachipato": ("soccer", "chi.1"),
    "ohiggins": ("soccer", "chi.1"), "palestino": ("soccer", "chi.1"),
    "universidad-catolica": ("soccer", "chi.1"), "universidad-chile": ("soccer", "chi.1"),
    # ── Liga 1 Perú ──
    "alianza-lima": ("soccer", "per.1"), "cienciano": ("soccer", "per.1"),
    "cusco-fc": ("soccer", "per.1"), "melgar": ("soccer", "per.1"),
    "sport-boys": ("soccer", "per.1"), "sport-huancayo": ("soccer", "per.1"),
    "sporting-cristal": ("soccer", "per.1"), "universitario": ("soccer", "per.1"),
    # ── Liga MX Femenil (ESPN) ──
    "america-femenil": ("soccer", "mex.w1"), "chivas-femenil": ("soccer", "mex.w1"),
    "tigres-femenil": ("soccer", "mex.w1"), "monterrey-femenil": ("soccer", "mex.w1"),
    "cruz-azul-femenil": ("soccer", "mex.w1"), "pumas-femenil": ("soccer", "mex.w1"),
    "pachuca-femenil": ("soccer", "mex.w1"), "toluca-femenil": ("soccer", "mex.w1"),
    "santos-femenil": ("soccer", "mex.w1"), "atlas-femenil": ("soccer", "mex.w1"),
    "leon-femenil": ("soccer", "mex.w1"), "tijuana-femenil": ("soccer", "mex.w1"),
    "necaxa-femenil": ("soccer", "mex.w1"), "puebla-femenil": ("soccer", "mex.w1"),
    "queretaro-femenil": ("soccer", "mex.w1"), "mazatlan-femenil": ("soccer", "mex.w1"),
    "juarez-femenil": ("soccer", "mex.w1"), "san-luis-femenil": ("soccer", "mex.w1"),
    # ── LMP (TheSportsDB) ──
    "aguilas-mexicali": ("baseball", "sportsdb:5109"),
    "algodoneros-guasave": ("baseball", "sportsdb:5109"),
    "caneros-los-mochis": ("baseball", "sportsdb:5109"),
    "charros-jalisco": ("baseball", "sportsdb:5109"),
    "mayos-navojoa": ("baseball", "sportsdb:5109"),
    "naranjeros-hermosillo": ("baseball", "sportsdb:5109"),
    "sultanes-monterrey-lmp": ("baseball", "sportsdb:5109"),
    "tomateros-culiacan": ("baseball", "sportsdb:5109"),
    "venados-mazatlan": ("baseball", "sportsdb:5109"),
    "yaquis-obregon": ("baseball", "sportsdb:5109"),
    # ── LMB (TheSportsDB) ──
    "acereros-monclova": ("baseball", "sportsdb:5064"),
    "bravos-leon": ("baseball", "sportsdb:5064"),
    "diablos-rojos": ("baseball", "sportsdb:5064"),
    "generales-durango": ("baseball", "sportsdb:5064"),
    "guerreros-oaxaca": ("baseball", "sportsdb:5064"),
    "leones-yucatan": ("baseball", "sportsdb:5064"),
    "mariachis-guadalajara": ("baseball", "sportsdb:5064"),
    "olmecas-tabasco": ("baseball", "sportsdb:5064"),
    "pericos-puebla": ("baseball", "sportsdb:5064"),
    "rieleros-aguascalientes": ("baseball", "sportsdb:5064"),
    "saraperos-saltillo": ("baseball", "sportsdb:5064"),
    "sultanes-monterrey-lmb": ("baseball", "sportsdb:5064"),
    "tecolotes-dos-laredos": ("baseball", "sportsdb:5064"),
    "tigres-quintana-roo": ("baseball", "sportsdb:5064"),
    "toros-tijuana": ("baseball", "sportsdb:5064"),
    # ── LNBP (TheSportsDB) ──
    # WNBA. Liga de ESPN, así que aquí va el slug de ESPN y no un id de
    # TheSportsDB: get_team_stats() llama a fetch_standings("basketball","wnba").
    "lynx": ("basketball", "wnba"),
    "valkyries": ("basketball", "wnba"),
    "aces": ("basketball", "wnba"),
    "dream": ("basketball", "wnba"),
    "fever": ("basketball", "wnba"),
    "mystics": ("basketball", "wnba"),
    "wings": ("basketball", "wnba"),
    "liberty": ("basketball", "wnba"),
    "portland-fire": ("basketball", "wnba"),
    "mercury": ("basketball", "wnba"),
    "sky": ("basketball", "wnba"),
    "sparks": ("basketball", "wnba"),
    "tempo": ("basketball", "wnba"),
    "connecticut-sun": ("basketball", "wnba"),
    "storm": ("basketball", "wnba"),
    # Liga Endesa (ACB). Igual que la LNBP: el id es el de la LIGA, no el del
    # equipo — compute_sportsdb_standings() recibe la liga y saca la tabla de
    # los eventos de la temporada. Sin esta entrada, get_team_stats() devuelve
    # {} y la ficha sale sin posición ni racha.
    "real-madrid-baloncesto": ("basketball", "sportsdb:4408"),
    "barcelona-basquet": ("basketball", "sportsdb:4408"),
    "baskonia": ("basketball", "sportsdb:4408"),
    "valencia-basket": ("basketball", "sportsdb:4408"),
    "baloncesto-malaga": ("basketball", "sportsdb:4408"),
    "joventut-badalona": ("basketball", "sportsdb:4408"),
    "bilbao-basket": ("basketball", "sportsdb:4408"),
    "basket-zaragoza": ("basketball", "sportsdb:4408"),
    "basquet-manresa": ("basketball", "sportsdb:4408"),
    "basquet-girona": ("basketball", "sportsdb:4408"),
    "basquet-coruna": ("basketball", "sportsdb:4408"),
    "cb-canarias": ("basketball", "sportsdb:4408"),
    "cb-breogan": ("basketball", "sportsdb:4408"),
    "cb-murcia": ("basketball", "sportsdb:4408"),
    "cb-san-pablo-burgos": ("basketball", "sportsdb:4408"),
    "obradoiro": ("basketball", "sportsdb:4408"),
    "forca-lleida": ("basketball", "sportsdb:4408"),
    "andorra-basket": ("basketball", "sportsdb:4408"),
    "astros-jalisco": ("basketball", "sportsdb:5119"),
    "abejas-leon": ("basketball", "sportsdb:5119"),
    "fuerza-regia": ("basketball", "sportsdb:5119"),
    "capitanes-cdmx": ("basketball", "sportsdb:5119"),
    "soles-mexicali": ("basketball", "sportsdb:5119"),
    "libertadores-queretaro": ("basketball", "sportsdb:5119"),
    "plateros-fresnillo": ("basketball", "sportsdb:5119"),
    "dorados-chihuahua": ("basketball", "sportsdb:5119"),
    "correcaminos-uam": ("basketball", "sportsdb:5119"),
    "lenadores-durango": ("basketball", "sportsdb:5119"),
    # Liga FUTVE (fútbol de Venezuela). Equipos sacados del calendario real de
    # TheSportsDB 4513 el 24/10/2026.
    "caracas-fc": ("soccer", "sportsdb:4513"),
    "deportivo-tachira": ("soccer", "sportsdb:4513"),
    "deportivo-la-guaira": ("soccer", "sportsdb:4513"),
    "academia-puerto-cabello": ("soccer", "sportsdb:4513"),
    "carabobo-fc": ("soccer", "sportsdb:4513"),
    "monagas-sc": ("soccer", "sportsdb:4513"),
    "zamora-fc": ("soccer", "sportsdb:4513"),
    "portuguesa-fc": ("soccer", "sportsdb:4513"),
    "metropolitanos-fc": ("soccer", "sportsdb:4513"),
    "estudiantes-merida": ("soccer", "sportsdb:4513"),
    "rayo-zuliano": ("soccer", "sportsdb:4513"),
    "ucv-fc": ("soccer", "sportsdb:4513"),
    "trujillanos-fc": ("soccer", "sportsdb:4513"),
    "anzoategui-fc": ("soccer", "sportsdb:4513"),
    # LVBP (Liga Venezolana de Béisbol Profesional)
    "navegantes-del-magallanes": ("baseball", "sportsdb:5112"),
    "leones-del-caracas": ("baseball", "sportsdb:5112"),
    "tigres-de-aragua": ("baseball", "sportsdb:5112"),
    "cardenales-de-lara": ("baseball", "sportsdb:5112"),
    "aguilas-del-zulia": ("baseball", "sportsdb:5112"),
    "tiburones-de-la-guaira": ("baseball", "sportsdb:5112"),
    "caribes-de-anzoategui": ("baseball", "sportsdb:5112"),
    "bravos-de-margarita": ("baseball", "sportsdb:5112"),
    # LIDOM (Liga Dominicana de Béisbol Invernal) — no TheSportsDB data
    "tigres-del-licey": ("baseball", "sportsdb:lidom"),
    "aguilas-cibaenas": ("baseball", "sportsdb:lidom"),
    "leones-del-escogido": ("baseball", "sportsdb:lidom"),
    "estrellas-orientales": ("baseball", "sportsdb:lidom"),
    "gigantes-del-cibao": ("baseball", "sportsdb:lidom"),
    "toros-del-este": ("baseball", "sportsdb:lidom"),
    # ── F1 (pilotos) ──
    "checo-perez": ("racing", "f1"),
    "verstappen": ("racing", "f1"),
    "hamilton": ("racing", "f1"),
    "sainz": ("racing", "f1"),
    "norris": ("racing", "f1"),
    "leclerc": ("racing", "f1"),
    "alonso": ("racing", "f1"),
    # ── UFC (peleadores) ──
    "brandon-moreno": ("mma", "ufc"),
    "alexa-grasso": ("mma", "ufc"),
    "islam-makhachev": ("mma", "ufc"),
    "alex-pereira": ("mma", "ufc"),
    "jon-jones": ("mma", "ufc"),
    "ilia-topuria": ("mma", "ufc"),
}

# ── TheSportsDB helpers for team pages ──

# MEDIDO en los logs de Render (27/11): este caché compartido tenía cupo para
# 20 claves y lo usan CUATRO familias de claves —sdb_past, sdb_next,
# sdb_standings y sdb_team— sobre 23 ligas de TheSportsDB. Solo past+next ya
# son 46 claves peleando por 20 huecos: cada visita desalojaba a la anterior y
# volvía a pedir a la API. Eso es lo que disparaba los "429 Too Many Requests"
# del log, y por eso /liga/asobal salía sin próxima jornada. 320 cubre las 4
# familias con margen; cada valor es una lista de ~15 eventos, no pesa.
_sportsdb_events_cache = TTLCache(maxsize=320, ttl=1800)  # 30 min
# Último resultado BUENO de past/next por liga. Durante un 429 devolvemos esto
# en vez de una lista vacía, que es lo que dejaba la página en blanco.
_sportsdb_events_stale = TTLCache(maxsize=320, ttl=21600)  # 6 h
_sportsdb_standings_cache = TTLCache(maxsize=10, ttl=3600)  # 1 hour
_sportsdb_team_cache = TTLCache(maxsize=60, ttl=86400)  # 24 hours

# Season format per league: "summer" = YYYY, "winter" = YYYY-YYYY+1
SPORTSDB_SEASON_FORMAT = {
    "5109": "winter",  # LMP: Oct-Jan
    "5064": "summer",  # LMB: Apr-Aug
    "5119": "winter",  # LNBP: Feb-Jun (spans year boundary in naming)
    "5112": "winter",  # LVBP: Oct-Feb
}


def _get_sportsdb_season(league_id: str) -> str:
    """Compute current season string for a TheSportsDB league."""
    now = datetime.now(TZ_MX)
    fmt = SPORTSDB_SEASON_FORMAT.get(league_id, "summer")
    if fmt == "winter":
        # Winter leagues: if month >= Oct, season is YYYY-YYYY+1; else YYYY-1-YYYY
        if now.month >= 10:
            return f"{now.year}-{now.year + 1}"
        else:
            return f"{now.year - 1}-{now.year}"
    else:
        return str(now.year)


def _resumen_es_equipo(t: dict) -> str:
    """Una frase en español con lo que TheSportsDB sí da bien.

    Sustituye al párrafo en inglés. Sólo usa datos estructurados —liga, año
    de fundación, estadio y ciudad—, así que no hay nada que traducir ni que
    pueda estar mal redactado. Si no hay suficientes datos, devuelve cadena
    vacía y la plantilla no pinta nada: mejor eso que un texto de relleno.
    """
    nombre = (t.get("strTeam") or "").strip()
    if not nombre:
        return ""
    anio = (t.get("intFormedYear") or "").strip()
    estadio = (t.get("strStadium") or "").strip()
    ciudad = (t.get("strLocation") or "").strip()

    # NO se usa strLeague: TheSportsDB lo da en inglés ("Venezuelan
    # Professional Baseball League", "Venezuela Primera Division") y meterlo
    # aquí sería repetir en pequeño el defecto que esto viene a arreglar. La
    # liga ya aparece bajo el nombre del equipo, con nuestro nombre en español.
    partes = []
    if anio and anio.isdigit() and 1800 < int(anio) <= datetime.now().year:
        partes.append(f"{nombre} fue fundado en {anio}.")
    if estadio:
        donde = f"Juega de local en {estadio}"
        if ciudad:
            donde += f", en {ciudad}"
        partes.append(donde + ".")
    return " ".join(partes)


# Palabras que no distinguen a un club de fútbol. El nombre corto de antes
# —"la última palabra"— producía esto en la tabla de la FUTVE, en producción:
#
#   Portuguesa FC  → "FC"        Zamora FC            → "FC"   (¡la misma!)
#   Universidad Central → "Central"   Academia Puerto Cabello → "Cabello"
#
# Dos equipos distintos con la misma etiqueta en una tabla de posiciones.
#
# OJO con dos cosas que ya se probaron y salieron mal:
#
# 1) "atletico" y "universidad" NO van aquí. Distinguen de verdad:
#    Atlético Madrid → "Madrid" choca con Real Madrid en la misma tabla, y
#    Universidad Central → "Central" no es como se le llama a nadie.
#    Esta función corre para CUALQUIER liga de fútbol de TheSportsDB, no
#    sólo la FUTVE, así que LaLiga y Liga MX entran por aquí.
#
# 2) Sólo se quita por los extremos. Quitando en medio, "Atlético de
#    Madrid" quedaba como "de Madrid".
_GENERICAS_CLUB = {"fc", "cf", "sc", "ac", "cd", "ud", "sd", "club",
                   "deportivo", "academia", "asociacion", "asociación"}


def _corto_futbol(nombre: str) -> str:
    """Nombre corto de un club quitando las palabras genéricas de los extremos."""
    partes = (nombre or "").split()

    def _es_generica(p: str) -> bool:
        return _sin_acentos_min(p).strip(".") in _GENERICAS_CLUB

    while partes and _es_generica(partes[0]):
        partes.pop(0)
    while partes and _es_generica(partes[-1]):
        partes.pop()
    corto = " ".join(partes).strip()
    # Si al quitar lo genérico no queda nada útil, vale más el nombre entero
    # que una etiqueta vacía o de una letra.
    return corto if len(corto) >= 3 else (nombre or "")


def _cortos_sin_choque(nombres: list[str]) -> dict[str, str]:
    """Nombres cortos de una tabla, cayendo al nombre entero si dos coinciden.

    Última red: si una liga futura vuelve a producir dos etiquetas iguales,
    la tabla muestra el nombre completo en vez de mentir sobre quién es quién.
    """
    corto = {n: _corto_futbol(n) for n in nombres}
    cuenta: dict[str, int] = {}
    for c in corto.values():
        cuenta[c.lower()] = cuenta.get(c.lower(), 0) + 1
    return {n: (c if cuenta.get(c.lower(), 0) == 1 else n) for n, c in corto.items()}


def _sin_acentos_min(s: str) -> str:
    return "".join(c for c in _ud.normalize("NFD", (s or "").lower())
                   if _ud.category(c) != "Mn")


async def compute_sportsdb_standings(league_id: str) -> list[dict]:
    # OJO: estas cuatro funciones usaban SPORTSDB_API_KEY, que NO EXISTE — la
    # constante se llama SPORTSDB_KEY. Y el f-string va ANTES del try, asi que
    # el NameError ni siquiera se atrapaba: reventaban siempre, en silencio.
    # Afectaba a TODAS las ligas de TheSportsDB (LMP, LMB, LVBP, LIDOM, LNBP):
    # sin tabla, sin resultados, sin proximos partidos y sin datos de equipo.
    # Los partidos DEL DIA si salian, porque vienen por otra funcion.
    """
    Compute W/L standings from TheSportsDB season events.
    Returns list of dicts compatible with fetch_standings() output.
    """
    # El id TIENE que ser numérico. No todo lo que lleva el prefijo
    # "sportsdb:" es un id de la API: LIDOM se añadió a mano y su entrada es
    # "sportsdb:lidom", un marcador (ver el comentario junto a
    # SPORTSDB_LEAGUE_MAP, que ya se defiende de lo mismo).
    #
    # CAÍDA EN PRODUCCIÓN, medida el 04/12/2026. Las SEIS fichas de la LIDOM
    # —Licey, Águilas, Escogido, Estrellas, Gigantes y Toros— devolvían 503
    # con {"error":"temporalmente no disponible"}, o sea el manejador global
    # convirtiendo un fallo real. Y /liga/lidom responde 200 y las enlaza a
    # las seis, así que Googlebot entraba y se comía un 5xx.
    #
    # La cadena: get_team_stats parte "sportsdb:lidom" por los dos puntos y
    # llama aquí con league_id="lidom" → eventsseason.php?id=lidom devuelve
    # 200 con "events" como CADENA en vez de lista → el bucle itera sus
    # caracteres → ev.get() sobre un str → AttributeError.
    if not str(league_id).isdigit():
        return []

    cache_key = f"sdb_standings:{league_id}"
    if cache_key in _sportsdb_standings_cache:
        return _sportsdb_standings_cache[cache_key]

    season = _get_sportsdb_season(league_id)
    url = f"https://www.thesportsdb.com/api/v1/json/{SPORTSDB_KEY}/eventsseason.php?id={league_id}&s={season}"

    async with httpx.AsyncClient(timeout=20) as client:
        try:
            resp = await client.get(url)
            resp.raise_for_status()
            data = resp.json()
        except Exception as e:
            logger.warning(f"SportsDB season events error for {league_id}/{season}: {e}")
            return []

    # ── ¿Es fútbol? ────────────────────────────────────────────────────────
    # Esta función nació cuando todas las ligas de TheSportsDB eran béisbol o
    # básquet, donde el empate casi no existe. Con la Liga FUTVE entró la
    # primera de fútbol y la tabla salió rota en producción el 24/10/2026:
    #
    #   #  EQUIPO      PJ  G   E  P  GF GC DG PTS
    #   1  Táchira     20  15     5
    #   2  Metropolit. 20  15     5
    #
    # Empates, goles, diferencia y PUNTOS vacíos, y G+P siempre igual a PJ
    # —o sea que los empates se contaban como derrotas—. En fútbol la tabla
    # ES los puntos: así no dice nada y además miente.
    _es_futbol = False
    for _slug, _t in LEAGUES.items():
        if _t[1] == f"sportsdb:{league_id}":
            _es_futbol = _t[0] == "soccer"
            break

    # Red por si la API responde 200 con "events" como cadena —un mensaje de
    # error, un aviso de cuota— en vez de lista. Un id válido hoy puede traer
    # eso mañana, y el precio de no cubrirlo es tumbar la ficha entera con un
    # 503. Es lo que pasó con la LIDOM; esto protege también a LVBP, LMP, LMB
    # y LNBP, que sí tienen id numérico.
    events = data.get("events")
    if not isinstance(events, list):
        events = []
    teams = {}  # team_name → {w, l, team_id, badge}

    for ev in events:
        if not isinstance(ev, dict):
            continue
        if ev.get("strStatus") != "FT":
            continue
        hs = ev.get("intHomeScore")
        aws = ev.get("intAwayScore")
        if hs is None or aws is None:
            continue
        try:
            hs, aws = int(hs), int(aws)
        except (ValueError, TypeError):
            continue

        home = ev.get("strHomeTeam", "")
        away = ev.get("strAwayTeam", "")

        if home not in teams:
            teams[home] = {"w": 0, "l": 0, "d": 0, "gf": 0, "ga": 0,
                           "team_id": ev.get("idHomeTeam", ""), "badge": ev.get("strHomeTeamBadge", "")}
        if away not in teams:
            teams[away] = {"w": 0, "l": 0, "d": 0, "gf": 0, "ga": 0,
                           "team_id": ev.get("idAwayTeam", ""), "badge": ev.get("strAwayTeamBadge", "")}

        teams[home]["gf"] += hs; teams[home]["ga"] += aws
        teams[away]["gf"] += aws; teams[away]["ga"] += hs

        if hs > aws:
            teams[home]["w"] += 1
            teams[away]["l"] += 1
        elif aws > hs:
            teams[away]["w"] += 1
            teams[home]["l"] += 1
        else:
            # El empate es un resultado de pleno derecho en fútbol. Antes no
            # se contaba en ningún lado y el equipo perdía esos partidos de
            # su propio total.
            teams[home]["d"] += 1
            teams[away]["d"] += 1

    # Sort by win pct descending
    entries = []
    if _es_futbol:
        # Puntos: 3 por victoria, 1 por empate. Se desempata por diferencia de
        # goles y luego por goles a favor, que es el criterio de la FUTVE y de
        # casi todas las ligas de fútbol.
        sorted_teams = sorted(
            teams.items(),
            key=lambda x: (3 * x[1]["w"] + x[1]["d"],
                           x[1]["gf"] - x[1]["ga"],
                           x[1]["gf"]),
            reverse=True)
    else:
        sorted_teams = sorted(
            teams.items(),
            key=lambda x: x[1]["w"] / max(x[1]["w"] + x[1]["l"], 1), reverse=True)

    _cortos = _cortos_sin_choque([n for n, _ in sorted_teams]) if _es_futbol else {}

    for rank, (name, stats) in enumerate(sorted_teams, 1):
        total = stats["w"] + stats["l"] + (stats["d"] if _es_futbol else 0)
        _den = stats["w"] + stats["l"]
        pct = f"{stats['w'] / _den:.3f}" if _den > 0 else ".000"
        entries.append({
            "team_id": stats["team_id"],
            "team_name": name,
            "team_short": _cortos.get(name, name) if _es_futbol else (
                name.split(" de ")[0] if " de " in name else name.split()[-1]),
            "team_logo": stats["badge"],
            "group": "",
            "rank": str(rank),
            "wins": str(stats["w"]),
            "losses": str(stats["l"]),
            "ties": str(stats["d"]) if _es_futbol else "",
            "points": str(3 * stats["w"] + stats["d"]) if _es_futbol else "",
            "games_played": str(total),
            "goals_for": str(stats["gf"]) if _es_futbol else "",
            "goals_against": str(stats["ga"]) if _es_futbol else "",
            "goal_diff": (f"+{stats['gf'] - stats['ga']}"
                          if stats["gf"] - stats["ga"] > 0
                          else str(stats["gf"] - stats["ga"])) if _es_futbol else "",
            "win_pct": pct,
            "streak": "",
            "record": (f"{stats['w']}-{stats['d']}-{stats['l']}" if _es_futbol
                       else f"{stats['w']}-{stats['l']}"),
            "all_stats": {"wins": str(stats["w"]), "losses": str(stats["l"]), "winPercent": pct},
        })

    _sportsdb_standings_cache[cache_key] = entries
    logger.info(f"Computed {len(entries)} standings for SportsDB league {league_id} ({season})")
    return entries


_logo_liga_cache: dict[str, dict] = {}


async def fetch_league_logo(sport: str, league_id: str) -> dict:
    """Escudo oficial de la liga, con variante para modo oscuro.

    Las paginas de liga eran las unicas del sitio sin ninguna imagen: solo un
    emoji y texto. Los escudos salen de las MISMAS fuentes que ya usamos para
    los equipos, no de un banco de imagenes ni de un generador:

      · ESPN  -> scoreboard, leagues[0].logos[]. Es la respuesta que YA
        pedimos para pintar los partidos del dia, asi que con la cache
        caliente no cuesta una peticion extra. Verificado el 30/10/2026 con
        esp.copa_del_rey:
            https://a.espncdn.com/i/leaguelogos/soccer/500/80.png
            https://a.espncdn.com/i/leaguelogos/soccer/500-dark/80.png
        Mismo CDN del que ya salen los escudos de equipo.

      · TheSportsDB -> lookupleague.php, campo strBadge. Verificado el
        30/10/2026 con la LVBP (id 5112).

    Devuelve {} cuando no hay escudo. La plantilla no pinta nada en ese caso:
    un hueco vacio se ve mejor que una imagen rota, y un icono generico de
    relleno no aporta nada.
    """
    clave = f"logo_liga:{sport}:{league_id}"
    if clave in _logo_liga_cache:
        return _logo_liga_cache[clave]

    salida: dict = {}
    try:
        if str(league_id).startswith("sportsdb:"):
            sdb_id = str(league_id).split(":", 1)[1]
            # lidom no tiene id numerico: es una liga nuestra, montada a mano.
            if sdb_id.isdigit():
                url = (f"https://www.thesportsdb.com/api/v1/json/"
                       f"{SPORTSDB_KEY}/lookupleague.php?id={sdb_id}")
                # 4 s y no 10. Para las ligas de ESPN el escudo sale del
                # scoreboard que ya esta en cache y no cuesta nada, pero las 11
                # ligas de TheSportsDB —LVBP, LMP, LMB, Liga Endesa, LPF
                # Panama, FUTVE, LNBP…— si hacen una peticion nueva, y va al
                # final de la ruta, en serie. Con 10 s, un dia lento de
                # TheSportsDB podria tener la pagina de la LVBP colgada diez
                # segundos por un escudo. Mejor sin escudo que sin pagina.
                # Solo pasa la primera vez: despues queda en cache.
                async with httpx.AsyncClient(timeout=4) as client:
                    resp = await client.get(url)
                    resp.raise_for_status()
                    ligas = (resp.json() or {}).get("leagues") or []
                if ligas:
                    insignia = ligas[0].get("strBadge") or ligas[0].get("strLogo") or ""
                    if insignia:
                        salida = {"claro": insignia, "oscuro": insignia}
        else:
            datos = await fetch_espn_scoreboard(sport, league_id)
            ligas = (datos or {}).get("leagues") or []
            if ligas:
                for lg in ligas[0].get("logos") or []:
                    rel = lg.get("rel") or []
                    if "dark" in rel:
                        salida.setdefault("oscuro", lg.get("href", ""))
                    elif lg.get("href"):
                        salida.setdefault("claro", lg["href"])
                # Si solo vino uno de los dos, el que haya sirve para ambos.
                if salida.get("claro") and not salida.get("oscuro"):
                    salida["oscuro"] = salida["claro"]
                if salida.get("oscuro") and not salida.get("claro"):
                    salida["claro"] = salida["oscuro"]
    except Exception as e:
        logger.warning(f"Sin escudo de liga para {sport}/{league_id}: {e}")
        salida = {}

    salida = {k: v for k, v in salida.items() if v}
    # Solo se cachea lo que SIRVE. Guardar el vacio parecia inofensivo y no lo
    # es: este cache no caduca, asi que un fallo pasajero de ESPN —un timeout,
    # un 503— dejaba a esa liga sin escudo hasta que alguien reiniciara el
    # proceso. Si no hubo escudo, el siguiente visitante lo vuelve a intentar.
    if salida:
        _logo_liga_cache[clave] = salida
    return salida


async def fetch_sportsdb_team_info(team_id: str) -> dict:
    """Fetch rich team info from TheSportsDB lookupteam endpoint."""
    cache_key = f"sdb_team:{team_id}"
    if cache_key in _sportsdb_team_cache:
        return _sportsdb_team_cache[cache_key]

    url = f"https://www.thesportsdb.com/api/v1/json/{SPORTSDB_KEY}/lookupteam.php?id={team_id}"
    async with httpx.AsyncClient(timeout=10) as client:
        try:
            resp = await client.get(url)
            resp.raise_for_status()
            data = resp.json()
        except Exception as e:
            logger.warning(f"SportsDB team lookup error for {team_id}: {e}")
            return {}

    teams = data.get("teams") or []
    if not teams:
        return {}

    t = teams[0]
    info = {
        "team_id": t.get("idTeam", ""),
        "name": t.get("strTeam", ""),
        "stadium": t.get("strStadium", ""),
        "location": t.get("strLocation", ""),
        "stadium_capacity": t.get("intStadiumCapacity", ""),
        "formed_year": t.get("intFormedYear", ""),
        # NUNCA el texto en inglés. TheSportsDB tiene strDescriptionES, pero
        # está vacío: comprobado el 24/10/2026 sobre 20 equipos nuestros —los
        # 14 de la FUTVE más Leones del Caracas, Magallanes, Tigres de Aragua,
        # Naranjeros, Charros y Fuerza Regia— y los 20 traían SOLO inglés.
        # O sea que la rama "ES or EN" caía siempre al inglés, y las fichas de
        # LVBP, LMP, LMB, LIDOM y LNBP llevan tiempo con un párrafo en inglés
        # en un sitio que es íntegramente en español. Se deja la preferencia
        # por si algún día la rellenan, pero el inglés ya no pasa.
        "description": (t.get("strDescriptionES") or "").strip(),
        # Sustituto en español hecho con los campos estructurados, que sí son
        # fiables. No es prosa traducida: es el dato que ya mostramos arriba.
        "resumen_es": _resumen_es_equipo(t),
        "badge": t.get("strBadge", ""),
        "jersey": t.get("strJersey", ""),
        "country": t.get("strCountry", ""),
        "website": t.get("strWebsite", ""),
        "facebook": t.get("strFacebook", ""),
        "twitter": t.get("strTwitter", ""),
        "instagram": t.get("strInstagram", ""),
    }
    _sportsdb_team_cache[cache_key] = info
    return info


async def fetch_sportsdb_past_events(league_id: str) -> list[dict]:
    """Fetch last 15 completed events from TheSportsDB for a league."""
    cache_key = f"sdb_past:{league_id}"
    if cache_key in _sportsdb_events_cache:
        return _sportsdb_events_cache[cache_key]

    import time as _time
    global _sportsdb_blocked_until
    if _time.time() < _sportsdb_blocked_until:
        return _sportsdb_events_stale.get(cache_key, [])

    url = f"https://www.thesportsdb.com/api/v1/json/{SPORTSDB_KEY}/eventspastleague.php?id={league_id}"
    async with httpx.AsyncClient(timeout=12) as client:
        try:
            resp = await client.get(url)
            if resp.status_code == 429:
                _sportsdb_blocked_until = _time.time() + 1800
                logger.warning("TheSportsDB rate limited (429) en eventspastleague — 30 min de pausa")
                return _sportsdb_events_stale.get(cache_key, [])
            resp.raise_for_status()
            data = resp.json()
        except Exception as e:
            logger.warning(f"SportsDB past events error for league {league_id}: {e}")
            return _sportsdb_events_stale.get(cache_key, [])

    # Misma red que en compute_sportsdb_standings: "events" puede llegar como
    # cadena (mensaje de error de la API, id no numérico como "lidom") y el
    # bucle iteraría sus caracteres hasta reventar con AttributeError.
    events = data.get("events")
    if not isinstance(events, list):
        events = []
    results = []
    for ev in events:
        if not isinstance(ev, dict):
            continue
        results.append({
            "id": ev.get("idEvent", ""),
            "home": ev.get("strHomeTeam", ""),
            "away": ev.get("strAwayTeam", ""),
            "home_score": ev.get("intHomeScore", "0"),
            "away_score": ev.get("intAwayScore", "0"),
            "home_logo": ev.get("strHomeTeamBadge", ""),
            "away_logo": ev.get("strAwayTeamBadge", ""),
            "date": ev.get("strTimestamp") or ev.get("dateEvent", ""),
        })
    _sportsdb_events_cache[cache_key] = results
    if results:
        _sportsdb_events_stale[cache_key] = results
    return results


async def fetch_sportsdb_next_events(league_id: str) -> list[dict]:
    """Fetch next 15 upcoming events from TheSportsDB for a league."""
    cache_key = f"sdb_next:{league_id}"
    if cache_key in _sportsdb_events_cache:
        return _sportsdb_events_cache[cache_key]

    import time as _time
    global _sportsdb_blocked_until
    if _time.time() < _sportsdb_blocked_until:
        return _sportsdb_events_stale.get(cache_key, [])

    url = f"https://www.thesportsdb.com/api/v1/json/{SPORTSDB_KEY}/eventsnextleague.php?id={league_id}"
    async with httpx.AsyncClient(timeout=12) as client:
        try:
            resp = await client.get(url)
            if resp.status_code == 429:
                _sportsdb_blocked_until = _time.time() + 1800
                logger.warning("TheSportsDB rate limited (429) en eventsnextleague — 30 min de pausa")
                return _sportsdb_events_stale.get(cache_key, [])
            resp.raise_for_status()
            data = resp.json()
        except Exception as e:
            logger.warning(f"SportsDB next events error for league {league_id}: {e}")
            return _sportsdb_events_stale.get(cache_key, [])

    # Default channels for this league (TheSportsDB rarely has TV data for LatAm leagues)
    _slug = next((s for s, i in SPORTSDB_LEAGUE_MAP.items() if i == str(league_id)), "")
    _default_chs = []
    for ch in DEFAULT_LEAGUE_CHANNELS.get(_slug, []):
        info = CHANNEL_ALIASES.get(ch, {})
        _default_chs.append({"name": info.get("name", ch), "country": info.get("country", "MX")})

    # Misma red que arriba: "events" puede venir como cadena.
    events = data.get("events")
    if not isinstance(events, list):
        events = []
    results = []
    for ev in events:
        if not isinstance(ev, dict):
            continue
        chs = []
        tv = (ev.get("strTVStation") or "").strip()
        if tv:
            for c in tv.split(","):
                c = c.strip()
                if c:
                    info = CHANNEL_ALIASES.get(_normalize_channel(c), CHANNEL_ALIASES.get(c, {}))
                    chs.append({"name": info.get("name", c), "country": info.get("country", "")})
        results.append({
            "id": ev.get("idEvent", ""),
            "home": ev.get("strHomeTeam", ""),
            "away": ev.get("strAwayTeam", ""),
            "home_logo": ev.get("strHomeTeamBadge", ""),
            "away_logo": ev.get("strAwayTeamBadge", ""),
            "date_utc": ev.get("strTimestamp") or ev.get("dateEvent", ""),
            "date": ev.get("strTimestamp") or ev.get("dateEvent", ""),
            "channels": chs or list(_default_chs),
            # `chs` es lo que TheSportsDB dijo de ESTE partido; _default_chs es
            # la lista de la liga entera. Lo segundo es una suposición y hay
            # que decirlo, porque quien lee no distingue entre las dos.
            #
            # FALTABA, y el efecto era el peor posible: este dict no llevaba el
            # campo, y todos los consumidores hacen
            # `.get("channels_confirmed", True)`. O sea que lo no marcado se
            # daba por CONFIRMADO. Medido el 09/12/2026 contra la API: para los
            # cinco partidos de la LMP de ese día, strTVStation no venía
            # siquiera en la respuesta, y aun así la portada publicaba "TUDN ·
            # ESPN MX · GRATIS Canal 5" en los cinco, idénticos y sin la marca
            # "probable" que sí llevaban la NHL y la Liga BetPlay. Afirmábamos
            # un canal que nadie nos había confirmado, y encima que era gratis.
            "channels_confirmed": bool(chs),
        })
    # No se cachea una lista vacía. Un `{"events": null}` momentáneo de
    # TheSportsDB se quedaba 30 minutos en caché, y durante esa media hora
    # /liga/{slug} veía cero próximos partidos: con `games`, `recent_results`
    # y `upcoming_games` vacíos, `liga_inactiva` se enciende y la página
    # declara la liga parada. El 26/10/2026 /liga/futve decía "Liga FUTVE no
    # tiene partidos programados por ahora" mientras la API tenía 20, dos de
    # ellos al día siguiente. Reintentar es baratísimo comparado con eso.
    if results:
        _sportsdb_events_cache[cache_key] = results
        _sportsdb_events_stale[cache_key] = results
    return results


# Standings cache: 1 hour TTL
_standings_cache = TTLCache(maxsize=15, ttl=3600)  # ~15 leagues


async def fetch_standings(sport: str, league: str) -> list[dict]:
    """
    Fetch standings from ESPN API.
    Returns list of team entries with position, record, stats.
    """
    cache_key = f"standings:{sport}:{league}"
    if cache_key in _standings_cache:
        return _standings_cache[cache_key]

    url = f"https://site.api.espn.com/apis/v2/sports/{sport}/{league}/standings"

    async with httpx.AsyncClient(timeout=15) as client:
        try:
            resp = await client.get(url)
            resp.raise_for_status()
            data = resp.json()
        except Exception as e:
            logger.warning(f"Standings error for {sport}/{league}: {e}")
            return []

    entries = []

    # ESPN returns standings in different structures depending on sport
    standings_data = []
    if "children" in data:
        # Soccer leagues, NFL, MLB (divisions/groups)
        for group in data["children"]:
            group_name = group.get("name", "")
            for entry in group.get("standings", {}).get("entries", []):
                entry["_group"] = group_name
                standings_data.append(entry)
    elif "standings" in data:
        standings_data = data.get("standings", {}).get("entries", [])

    for entry in standings_data:
        team = entry.get("team", {})
        raw_stats = entry.get("stats", [])

        # Convert stats list to dict for easy access
        stats = {}
        for s in raw_stats:
            name = s.get("name", "")
            val = s.get("displayValue", s.get("value", ""))
            stats[name] = val

        parsed = {
            "team_id": team.get("id", ""),
            "team_name": team.get("displayName", ""),
            "team_short": team.get("abbreviation", ""),
            "team_logo": team.get("logos", [{}])[0].get("href", "") if team.get("logos") else "",
            # Color de marca del equipo, tal como lo publica ESPN (hex sin "#").
            # Se usa para teñir la cabecera de /equipo/. Puede no venir: la
            # plantilla cae a su color neutro y no se rompe nada.
            "team_color": (team.get("color") or "").lstrip("#"),
            "team_color_alt": (team.get("alternateColor") or "").lstrip("#"),
            "group": entry.get("_group", ""),
            # Soccer stats
            "rank": stats.get("rank", ""),
            "wins": stats.get("wins", ""),
            "losses": stats.get("losses", ""),
            "ties": stats.get("ties", stats.get("draws", "")),
            "points": stats.get("points", ""),
            "games_played": stats.get("gamesPlayed", ""),
            "goals_for": stats.get("pointsFor", stats.get("goalsFor", "")),
            "goals_against": stats.get("pointsAgainst", stats.get("goalsAgainst", "")),
            "goal_diff": stats.get("pointDifferential", stats.get("goalDifference", "")),
            # US sports stats
            "win_pct": stats.get("winPercent", stats.get("winPct", "")),
            "streak": stats.get("streak", ""),
            "record": stats.get("overall", stats.get("record", "")),
            "all_stats": stats,
        }
        entries.append(parsed)

    entries = _ordenar_tabla(entries)
    _standings_cache[cache_key] = entries
    logger.info(f"Fetched {len(entries)} standings entries for {sport}/{league}")
    return entries


def _num(v, default=-1e9) -> float:
    """Texto de ESPN a número. '.578', '0.578', '+138', '93' y '' incluidos."""
    try:
        s = str(v).strip().replace("+", "")
        if not s or s == "-":
            return default
        return float(s)
    except Exception:
        return default


def _ordenar_tabla(entries: list[dict]) -> list[dict]:
    """Ordena la tabla de posiciones y numera las filas.

    Faltaba por completo: fetch_standings iba agregando en el orden en que
    ESPN los manda, que viene AGRUPADO POR DIVISIÓN. Al aplanarlo en una sola
    tabla el resultado quedaba revuelto, y las dos plantillas lo mostraban mal
    cada una a su manera:

      · league.html numeraba con `loop.index`, así que ponía 1, 2, 3… sobre una
        lista desordenada. En /liga/wnba salía el #9 con mejor récord que el #5.
      · team.html mostraba `row.rank`, y como ESPN no manda rank en MLB, pintaba
        un "·" en las 30 filas. Milwaukee, con el mejor récord del año
        (103-59), aparecía ÚLTIMO en /equipo/dodgers.

    Criterio, en este orden:
      1. Puntos (fútbol), desempatado por diferencia de goles.
      2. Porcentaje de victorias (ligas de EE.UU.).
      3. Victorias, si no hay ninguno de los dos.

    Lo que esto NO hace: separar por conferencia o división. La plantilla
    siempre pintó una sola tabla; ordenarla entera es estrictamente mejor que
    dejarla revuelta. Separar por conferencia sería otro cambio, en la
    plantilla, y con el riesgo de que las ligas de fútbol no tienen
    conferencias. Primero que esté bien ordenada.
    """
    if not entries:
        return entries

    tiene_puntos = any(_num(e.get("points")) > -1e8 for e in entries)
    tiene_pct = any(_num(e.get("win_pct")) > -1e8 for e in entries)

    if tiene_puntos:
        clave = lambda e: (-_num(e.get("points")), -_num(e.get("goal_diff")))
    elif tiene_pct:
        clave = lambda e: (-_num(e.get("win_pct")), -_num(e.get("wins")))
    else:
        clave = lambda e: (-_num(e.get("wins")), _num(e.get("losses"), 1e9))

    ordenadas = sorted(entries, key=clave)
    # Numeramos nosotros. El rank de ESPN es por división cuando existe, así
    # que en una tabla aplanada miente; y en MLB simplemente no viene.
    for i, e in enumerate(ordenadas, 1):
        e["pos"] = i
        e["rank"] = str(i)
    return ordenadas


async def get_team_stats(team_slug: str) -> dict:
    """
    Get stats for a specific team: standing position, record, form.
    Returns a dict with the team's stats or empty dict if not found.
    """
    league_info = TEAM_LEAGUE_MAP.get(team_slug)
    if not league_info:
        return {}

    sport, league = league_info
    # TheSportsDB-only leagues: compute standings from season events
    if league.startswith("sportsdb:"):
        league_id = league.split(":")[1]
        standings = await compute_sportsdb_standings(league_id)
    else:
        standings = await fetch_standings(sport, league)
    if not standings:
        return {}

    # Resolve team name from slug
    from config import TEAM_ALIASES
    # Sin quitar acentos esta búsqueda fallaba para medio Liga MX: el slug es
    # "america" y ESPN manda "América", y "america" no está dentro de
    # "américa". Comprobado el 15/10/2026 contra la tabla real: no encontraba a
    # América, León, Querétaro, Mazatlán, Juárez ni Atlético de San Luis.
    #
    # Y como get_team_stats devuelve {} cuando no encuentra, esas fichas salían
    # sin escudo, sin color, sin posición en la tabla y sin récord. La del
    # América es la página de equipo más visitada del sitio.
    team_name_search = _sin_acentos_api(
        TEAM_ALIASES.get(team_slug.replace("-", " "), team_slug.replace("-", " ")))

    # Find the team in standings
    for entry in standings:
        entry_name = _sin_acentos_api(entry["team_name"])
        entry_short = _sin_acentos_api(entry["team_short"])
        if (team_name_search in entry_name or
            entry_name in team_name_search or
            team_slug.replace("-", "") in entry_name.replace(" ", "") or
            team_name_search in entry_short):
            # Determine sport type for formatting
            entry["sport_type"] = sport
            entry["league_id"] = league
            return entry

    return {}


# 30 min: un partido termina y la racha cambia, pero no cada minuto.
_form_cache = TTLCache(maxsize=400, ttl=1800)


async def fetch_team_form(sport: str, league: str, team_id: str, n: int = 5) -> list[dict]:
    """Últimos N partidos JUGADOS de un equipo, del más reciente al más viejo.

    POR QUÉ NO SE USA LA VENTANA DE DÍAS
    ------------------------------------
    La racha se armaba recorriendo el marcador día por día con una ventana de
    10 días. En ligas de un partido por semana eso da uno o dos juegos: el
    17/09/2026 la ficha del Toluca decía "últimos 2 partidos" siendo el líder
    con 8 jugados. No mentía, pero es una muestra pobre para hablar de racha.
    Y ampliar la ventana costaba una petición HTTP POR DÍA.

    Este endpoint devuelve el calendario completo del equipo en UNA petición.
    Verificado el 17/09/2026 con Toluca (id 223): 8 partidos, todos de Liga MX,
    y el arreglo viene en orden DESCENDENTE — el primero es el más reciente.
    Ese detalle importa: leerlo al revés daba los cinco más viejos.
    """
    if not team_id or league.startswith("sportsdb:"):
        return []
    key = f"form:{sport}:{league}:{team_id}"
    if key in _form_cache:
        return _form_cache[key]

    base = f"{ESPN_BASE}/{sport}/{league}/teams/{team_id}/schedule"

    async def _traer(url: str) -> dict:
        try:
            async with httpx.AsyncClient(timeout=12) as client:
                resp = await client.get(url)
                resp.raise_for_status()
                return resp.json()
        except Exception as e:
            logger.warning(f"Team form error {sport}/{league}/{team_id}: {e}")
            return {}

    def _cosechar(data: dict, out: list[dict], vistos: set) -> None:
        for ev in (data.get("events") or []):
            if len(out) >= n:
                return
            comps = ev.get("competitions") or []
            if not comps:
                continue
            comp = comps[0]
            if not (comp.get("status", {}).get("type", {}) or {}).get("completed"):
                continue
            eid = str(ev.get("id") or "")
            if eid and eid in vistos:
                continue
            cs = comp.get("competitors") or []
            yo = next((c for c in cs if str((c.get("team") or {}).get("id")) == str(team_id)), None)
            rival = next((c for c in cs if c is not yo), None)
            if not yo or not rival:
                continue
            try:
                mia = int((yo.get("score") or {}).get("displayValue") or yo.get("score") or 0)
                suya = int((rival.get("score") or {}).get("displayValue") or rival.get("score") or 0)
            except (TypeError, ValueError):
                continue
            if eid:
                vistos.add(eid)
            out.append({
                "result": "W" if mia > suya else ("L" if mia < suya else "D"),
                "date": (ev.get("date") or "")[:10],
                "rival": (rival.get("team") or {}).get("displayName", ""),
                "home": yo.get("homeAway") == "home",
                "score": f"{mia}-{suya}",
            })

    out: list[dict] = []
    vistos: set = set()
    _cosechar(await _traer(base), out, vistos)

    # ── Rellenar con la temporada regular si la fase en curso no alcanza ──
    #
    # Este endpoint devuelve SOLO el tipo de temporada en curso, y eso rompía
    # la racha justo cuando más se mira. Visto en producción el 06/10/2026:
    #
    #   /equipo/dodgers → "Forma reciente (últimos 2): 1V 0E 1D"
    #
    # Los Dodgers llevaban 100-62 en el año, pero en octubre la fase en curso
    # es la postemporada y ahí solo habían jugado 2. La ficha decía la verdad y
    # al mismo tiempo daba una impresión falsa: dos partidos no son una racha.
    # Mismo caso en Tigres, con un solo partido.
    #
    # seasontype=2 es la temporada regular. Se pide SOLO si la primera llamada
    # no llenó los N, así que en plena temporada regular no cuesta nada: una
    # petición como antes. En playoffs cuesta una más y a cambio la racha deja
    # de ser engañosa.
    #
    # El orden se conserva: los de la fase en curso son los más recientes y
    # entran primero; la temporada regular rellena hacia atrás. El set de ids
    # evita duplicar un partido que aparezca en las dos respuestas.
    if len(out) < n:
        _cosechar(await _traer(f"{base}?seasontype=2"), out, vistos)

    _form_cache[key] = out
    return out


async def fetch_team_news(sport: str, league: str, team_name: str, limit: int = 6) -> list[dict]:
    """
    Fetch recent news articles for a team from ESPN.
    Returns list of dicts with headline, description, link, image, published.
    """
    # ESPN news endpoint — search by league
    url = f"https://site.api.espn.com/apis/site/v2/sports/{sport}/{league}/news"
    articles = []

    async with httpx.AsyncClient(timeout=10) as client:
        try:
            resp = await client.get(url, params={"limit": 30})
            resp.raise_for_status()
            data = resp.json()
        except Exception as e:
            logger.warning(f"News fetch error for {sport}/{league}: {e}")
            return []

    team_lower = team_name.lower()
    team_words = [w for w in team_lower.split() if len(w) > 3]

    for item in data.get("articles", []):
        headline = item.get("headline", "")
        description = item.get("description", "")
        text_check = (headline + " " + description).lower()

        # Check if article mentions this team
        matched = any(word in text_check for word in team_words)
        if not matched:
            # Also check categories
            for cat in item.get("categories", []):
                if cat.get("description", "").lower() in team_lower or team_lower in cat.get("description", "").lower():
                    matched = True
                    break

        if matched:
            img = ""
            for image in item.get("images", []):
                img = image.get("url", "")
                break

            articles.append({
                "headline": headline,
                "description": description[:120] + "..." if len(description) > 120 else description,
                "link": item.get("links", {}).get("web", {}).get("href", ""),
                "image": img,
                "published": item.get("published", ""),
            })
            if len(articles) >= limit:
                break

    return articles


# ── Béisbol de invierno del Caribe: API de la propia MLB ────────────────
#
# Para LMP, LVBP y LIDOM no había de dónde sacar posiciones ni líderes:
#   · ESPN tiene scoreboard de LVBP y LIDOM, pero su endpoint de líderes
#     devuelve 404 en las dos (comprobado el 08/10/2026 contra la misma ruta
#     que sí funciona para MLB), y de la LMP no tiene nada.
#   · TheSportsDB da calendario, y las posiciones hay que calcularlas a mano
#     desde los resultados. De estadística individual, nada.
#
# statsapi.mlb.com sí las cubre, con el sportId 17 "Winter Leagues". Es la
# API pública de MLB: gratuita, sin llave, y la fuente de la que beben los
# propios sitios de las ligas. Verificado con la temporada 2025-26:
#   LMP    10 equipos · 1º Nayarit 40-28  · HR: Leo Heras 14
#   LVBP    8 equipos · 1º Cardenales 30-26 · HR: Balbino Fuenmayor 17
#   LIDOM   6 equipos · 1º Águilas 32-17  · HR: Miguel Sanó 9
#
# Se usa SOLO para posiciones y líderes. El calendario y los canales siguen
# viniendo de donde ya venían: esta API no trae datos de transmisión, que es
# lo que de verdad vende el sitio.
_MLB_STATS_LEAGUES = {
    # clave: el id que ya tiene la liga en LEAGUES → id en statsapi.mlb.com
    "sportsdb:5109": 132,   # Liga Mexicana del Pacífico
    "sportsdb:5112": 135,   # LVBP (Venezuela)
    "sportsdb:lidom": 131,  # LIDOM (Dominicana)
}

_mlbstats_cache = TTLCache(maxsize=32, ttl=1800)  # 30 min: cambian por jornada


def _temporada_invierno(hoy: Optional[datetime] = None) -> int:
    """Año con el que statsapi identifica la temporada de invierno en curso.

    La temporada cruza el año: la 2026-27 empieza en octubre de 2026 y
    termina con la Serie del Caribe en febrero de 2027. statsapi la etiqueta
    con el año de INICIO — comprobado el 08/10/2026: season=2026 devuelve los
    340 partidos que arrancan el 13 de octubre, y season=2027 devuelve cero.

    De enero a junio seguimos dentro de la temporada que empezó el año
    anterior, así que se resta uno.
    """
    d = hoy or datetime.now(TZ_MX)
    return d.year - 1 if d.month <= 6 else d.year


async def fetch_mlbstats_standings(liga_id: int, season: int) -> list[dict]:
    """Posiciones de una liga de invierno, en el formato que usan las plantillas."""
    clave = f"mlbstats:standings:{liga_id}:{season}"
    if clave in _mlbstats_cache:
        return _mlbstats_cache[clave]

    url = ("https://statsapi.mlb.com/api/v1/standings"
           f"?leagueId={liga_id}&season={season}")
    filas: list[dict] = []
    async with httpx.AsyncClient(timeout=15) as client:
        try:
            r = await client.get(url)
            r.raise_for_status()
            data = r.json()
        except Exception as e:
            logger.warning("statsapi standings %s/%s falló: %s", liga_id, season, e)
            return []

    for grupo in data.get("records", []) or []:
        for t in grupo.get("teamRecords", []) or []:
            equipo = t.get("team") or {}
            ganados = t.get("wins") or 0
            perdidos = t.get("losses") or 0
            _nombre = equipo.get("name", "")
            filas.append({
                "name": _nombre,
                "team": _nombre,
                # Las plantillas leen team_name / team_short / team_logo /
                # games_played, que es la forma que devuelven el resto de los
                # proveedores de tabla. Aquí salían solo con "name", así que
                # /liga/lvbp, /liga/lidom y /liga/lmp llevaban quién sabe
                # cuánto pintando una tabla SIN NOMBRES DE EQUIPO: se veía el
                # número, los ganados y el porcentaje, y la columna Equipo en
                # blanco. Justo en las tres ligas que son nuestra ventaja,
                # porque ESPN no publica sus tablas.
                #
                # team_short va vacío a propósito: inventar abreviaturas desde
                # "Leones del Caracas" o "Águilas Cibaeñas" da resultados
                # inconsistentes, y las plantillas ya caen al nombre completo.
                "team_name": _nombre,
                "team_short": "",
                "team_logo": "",
                # El año de la tabla. get_league_standings cae a la temporada
                # ANTERIOR cuando la nueva todavía no tiene juegos, y su
                # comentario decía que la plantilla pondría el año "porque para
                # eso se devuelve season" — pero season nunca se devolvía. Hoy
                # se vio el resultado: /en/baseball/dominican-winter-league
                # mostraba la tabla con 49 y 50 juegos jugados el 14 de octubre,
                # con la temporada recién empezada. Era la final del año pasado
                # presentada como si fuera la de ahora.
                "season": int(season),
                "games_played": ganados + perdidos,
                "wins": ganados,
                "losses": perdidos,
                "win_pct": t.get("winningPercentage", ""),
                "games_back": t.get("gamesBack", "-"),
                "streak": (t.get("streak") or {}).get("streakCode", ""),
                "logo": "",
            })

    # Primero el que más ha ganado. statsapi ya suele mandarlos ordenados,
    # pero no lo promete, y una tabla desordenada se nota al instante.
    filas.sort(key=lambda f: (-(f["wins"] or 0), f["losses"] or 0))
    for i, f in enumerate(filas, 1):
        f["pos"] = i
        f["rank"] = i

    _mlbstats_cache[clave] = filas
    return filas


# Qué categorías mostrar. Cada una: clave en statsapi, grupo, etiqueta, emoji.
_CATEGORIAS_INVIERNO = [
    ("homeRuns",       "hitting",  "Jonrones",            "💣"),
    ("battingAverage", "hitting",  "Promedio de bateo",   "🏏"),
    ("runsBattedIn",   "hitting",  "Carreras impulsadas", "🏃"),
    ("earnedRunAverage", "pitching", "Efectividad",       "⚾"),
    ("strikeouts",     "pitching", "Ponches",             "🔥"),
]


# Primera temporada con calendario completo en statsapi para las ligas de
# invierno. Comprobado el 15/10/2026 pidiendo el calendario año por año:
#   LVBP  2000 → 4 partidos   2005 → 4   2008 → 264 ✓
#   LMP   2014 → 274 ✓        LIDOM 2014 → 155 ✓
# Antes de 2008 sólo hay restos sueltos, así que empezar ahí sería prometer un
# historial que no existe. Se usa 2014 porque son doce temporadas —sobra para
# que la serie signifique algo— y son doce peticiones, no dieciocho.
_H2H_INVIERNO_DESDE = 2014

# 12 h. Las temporadas cerradas no cambian nunca y la actual cambia una vez al
# día como mucho. La página además está detrás del caché de HTML.
_h2h_invierno_cache = TTLCache(maxsize=16, ttl=43200)


async def _calendario_invierno(liga_id: int, season: int) -> list[dict]:
    """Calendario terminado de una temporada de invierno. Sin filtrar."""
    url = ("https://statsapi.mlb.com/api/v1/schedule"
           f"?sportId=17&leagueId={liga_id}&season={season}&gameType=R")
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            r = await client.get(url)
            r.raise_for_status()
            data = r.json()
    except Exception as e:
        logger.warning("statsapi calendario %s/%s falló: %s", liga_id, season, e)
        return []
    juegos = []
    for dia in data.get("dates") or []:
        juegos.extend(dia.get("games") or [])
    return juegos


def _escudo_mlb(team_id) -> str:
    """Escudo de un equipo de statsapi, en PNG pequeño.

    NO se usa www.mlbstatic.com/team-logos/{id}.svg, que es el que parece el
    oficial: medido el 15/10/2026, el de Caribes de Anzoátegui pesa 1.294 KB y
    el del Zulia 990 KB. Dos escudos así en la cabecera son 2 MB de imágenes en
    una página que se ve sobre todo desde Venezuela y con datos móviles.

    midfield sirve el mismo escudo como PNG: 3 KB a 120 px.
    """
    return f"https://midfield.mlbstatic.com/v1/team/{team_id}/spots/120" if team_id else ""


async def fetch_mlbstats_h2h(liga_id: int, nombre_a: str, nombre_b: str) -> list[dict]:
    """Enfrentamientos entre dos equipos de una liga de invierno.

    POR QUÉ NO SALE DE NUESTRA BASE
    -------------------------------
    El resto de los clásicos lee `games`, que sólo tiene lo que hemos guardado
    desde que existe el sitio. Para LVBP, LIDOM y LMP eso sería casi nada justo
    en las ligas donde el clásico es lo más buscado de la temporada.

    statsapi.mlb.com publica el calendario completo con marcadores. Comprobado
    el 15/10/2026 sobre 2014-2025:
        Magallanes vs Caracas     96 partidos   49-47
        Licey vs Escogido        114 partidos   58-56
        Tomateros vs Naranjeros  109 partidos   50-59

    Devuelve filas con las mismas claves que db.get_h2h para que _resumen_h2h y
    la plantilla no tengan que saber de dónde vino el dato. Sin escudos: la
    plantilla ya cae a la inicial sobre el color del equipo.

    Del más reciente al más viejo, igual que db.get_h2h — la plantilla toma
    h2h[-1] para decir desde cuándo hay historial.

    Devuelve TODO el historial, sin recortar. El recorte es cosa de quien lo
    pinta: la serie tiene que calcularse sobre el total. Cuando esto devolvía
    sólo 40 filas, /clasico/magallanes-vs-caracas anunciaba "Caracas domina la
    serie 22-18" porque contaba los últimos 40 partidos, cuando el histórico
    completo es 49-47 para Magallanes. Decirle a media Venezuela que gana el
    rival equivocado es el peor error posible en esa página.
    """
    clave = f"h2h:inv:{liga_id}:{nombre_a}:{nombre_b}"
    if clave in _h2h_invierno_cache:
        return _h2h_invierno_cache[clave]

    a, b = _sin_acentos_api(nombre_a), _sin_acentos_api(nombre_b)
    temporadas = range(_H2H_INVIERNO_DESDE, _temporada_invierno() + 1)
    # En paralelo: son doce peticiones y en serie se notarían en una caja de 1 CPU.
    tandas = await asyncio.gather(*[_calendario_invierno(liga_id, s) for s in temporadas],
                                  return_exceptions=True)

    filas: list[dict] = []
    for tanda in tandas:
        if isinstance(tanda, Exception):
            continue
        for g in tanda:
            if (g.get("status") or {}).get("abstractGameState") != "Final":
                continue
            eq = g.get("teams") or {}
            loc, vis = eq.get("home") or {}, eq.get("away") or {}
            n_loc = ((loc.get("team") or {}).get("name") or "")
            n_vis = ((vis.get("team") or {}).get("name") or "")
            nl, nv = _sin_acentos_api(n_loc), _sin_acentos_api(n_vis)
            if not ((a in nl and b in nv) or (b in nl and a in nv)):
                continue
            if loc.get("score") is None or vis.get("score") is None:
                continue
            fecha = g.get("officialDate") or ""
            filas.append({
                "id": str(g.get("gamePk") or ""),
                "game_date": fecha.replace("-", ""),
                "date_utc": g.get("gameDate") or "",
                "league_slug": "", "league_name": "", "sport": "baseball",
                "home_name": n_loc, "away_name": n_vis,
                "home_short": (loc.get("team") or {}).get("abbreviation") or "",
                "away_short": (vis.get("team") or {}).get("abbreviation") or "",
                "home_logo": _escudo_mlb((loc.get("team") or {}).get("id")),
                "away_logo": _escudo_mlb((vis.get("team") or {}).get("id")),
                "home_score": loc.get("score"), "away_score": vis.get("score"),
                "venue": (g.get("venue") or {}).get("name") or "",
                "winner": n_loc if loc.get("score") > vis.get("score") else (
                    n_vis if vis.get("score") > loc.get("score") else ""),
            })

    filas.sort(key=lambda f: f["game_date"], reverse=True)
    _h2h_invierno_cache[clave] = filas
    return filas


async def fetch_mlbstats_leaders(liga_id: int, season: int, top_n: int = 5) -> list[dict]:
    """Líderes de bateo y pitcheo, en el formato que ya pinta league.html."""
    clave = f"mlbstats:leaders:{liga_id}:{season}:{top_n}"
    if clave in _mlbstats_cache:
        return _mlbstats_cache[clave]

    async def _una(cat: str, grupo: str, etiqueta: str, emoji: str) -> Optional[dict]:
        url = ("https://statsapi.mlb.com/api/v1/stats/leaders"
               f"?leaderCategories={cat}&statGroup={grupo}"
               f"&season={season}&leagueId={liga_id}&limit={top_n}")
        try:
            async with httpx.AsyncClient(timeout=15) as client:
                r = await client.get(url)
                r.raise_for_status()
                data = r.json()
        except Exception:
            return None
        bloques = data.get("leagueLeaders") or []
        if not bloques:
            return None
        lideres = []
        for L in (bloques[0].get("leaders") or [])[:top_n]:
            persona = L.get("person") or {}
            equipo = L.get("team") or {}
            nombre = persona.get("fullName") or ""
            if not nombre:
                continue
            lideres.append({
                "name": nombre,
                "value": str(L.get("value", "")),
                "team": equipo.get("name", ""),
                "position": "",
                "headshot": "",
                "flag": "",
            })
        if not lideres:
            return None
        return {"name": cat, "label": etiqueta, "emoji": emoji, "leaders": lideres}

    resultados = await asyncio.gather(
        *[_una(c, g, e, em) for c, g, e, em in _CATEGORIAS_INVIERNO],
        return_exceptions=True,
    )
    cats = [x for x in resultados if isinstance(x, dict)]
    _mlbstats_cache[clave] = cats
    return cats


# ── MLB fuera de temporada ──────────────────────────────────────────────────
#
# De octubre a febrero, 29 de los 30 equipos de MLB no juegan. Sus páginas
# siguen recibiendo tráfico —y mucho— pero no tienen nada que decir. Medido en
# Search Console el 17/10/2026, 90 días:
#
#   programación de tampa bay rays        31.603 impr ·  2 clics · 0 %
#   programación de san diego padres      19.987      ·  3       · 0 %
#   programación de atlanta braves        18.888      ·  1       · 0 %
#   programación de boston red sox        18.176      ·  3       · 0 %
#   programación de philadelphia phillies 16.444      ·  2       · 0 %
#
# Unas 140.000 impresiones en posición 8-10 y 17 clics. El título ya se arregló
# (ver _build_team_seo en server.py); lo que falta es que la página responda la
# pregunta en vez de decir "se reanuda en unas semanas". statsapi publica el
# calendario completo de pretemporada y el opener con meses de antelación.
#
# CUIDADO CON LA HORA. Comprobado el 24/10/2026 pidiendo el calendario de
# pretemporada 2027 de los Yankees: 30 de los 32 partidos traen
# status.startTimeTBD = true, y gameDate es un relleno (2027-02-19T08:33:00Z,
# que en México son las 2:33 de la mañana). Por eso aquí sólo se usa
# officialDate y la plantilla no muestra hora: la fecha es cierta, la hora no.
_MLB_IDS_TTL = TTLCache(maxsize=4, ttl=86400)       # 24 h — 30 equipos fijos
_mlb_offseason_cache = TTLCache(maxsize=64, ttl=43200)  # 12 h


def _temporada_mlb_siguiente(hoy: date | None = None) -> int:
    """Año de la próxima temporada de MLB.

    La temporada regular va de marzo/abril a septiembre, y los playoffs a
    octubre. A partir de octubre lo "siguiente" ya es el año que viene.
    """
    hoy = hoy or date.today()
    return hoy.year + 1 if hoy.month >= 10 else hoy.year


async def _ids_equipos_mlb(season: int) -> dict[str, int]:
    """Mapa nombre → teamId de statsapi para los 30 equipos de MLB.

    Se indexa por todas las formas en que statsapi nombra al equipo (name,
    teamName, clubName, shortName, abbreviation) para que valga tanto
    "New York Yankees" como "Yankees" o "NYY", que es lo que nos llega desde
    POPULAR_TEAMS y desde ESPN.
    """
    if season in _MLB_IDS_TTL:
        return _MLB_IDS_TTL[season]
    url = f"https://statsapi.mlb.com/api/v1/teams?sportId=1&season={season}"
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            r = await client.get(url)
            r.raise_for_status()
            data = r.json()
    except Exception as e:
        logger.warning("statsapi teams %s falló: %s", season, e)
        return {}
    mapa: dict[str, int] = {}
    for t in data.get("teams") or []:
        tid = t.get("id")
        if not tid:
            continue
        for campo in ("name", "teamName", "clubName", "shortName", "abbreviation"):
            v = (t.get(campo) or "").strip().lower()
            # Sin sobrescribir: "Athletics" es a la vez name y teamName, y
            # "Chicago" es shortName de Cubs y de White Sox. El primero gana,
            # y los nombres completos van antes en el bucle.
            if v and v not in mapa:
                mapa[v] = tid
    _MLB_IDS_TTL[season] = mapa
    return mapa


async def _calendario_mlb(team_id: int, season: int, game_type: str) -> list[dict]:
    """Partidos de un equipo de MLB en una temporada. gameType S o R."""
    url = ("https://statsapi.mlb.com/api/v1/schedule"
           f"?sportId=1&teamId={team_id}&season={season}&gameType={game_type}")
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            r = await client.get(url)
            r.raise_for_status()
            data = r.json()
    except Exception as e:
        logger.warning("statsapi calendario MLB %s/%s/%s falló: %s",
                       team_id, season, game_type, e)
        return []
    juegos: list[dict] = []
    for dia in data.get("dates") or []:
        juegos.extend(dia.get("games") or [])
    juegos.sort(key=lambda g: g.get("officialDate") or "")
    return juegos


def _fila_mlb(g: dict, team_id: int) -> dict:
    """Una fila de calendario, ya resuelta de quién es casa y quién visita."""
    eq = (g.get("teams") or {})
    casa = ((eq.get("home") or {}).get("team") or {})
    fuera = ((eq.get("away") or {}).get("team") or {})
    es_casa = casa.get("id") == team_id
    rival = fuera if es_casa else casa
    return {
        "fecha": g.get("officialDate") or "",
        "rival": rival.get("name") or "",
        "rival_id": rival.get("id"),
        "en_casa": es_casa,
        "estadio": ((g.get("venue") or {}).get("name") or ""),
        # La plantilla no muestra hora cuando esto es True (casi siempre, en
        # pretemporada). Ver el comentario de arriba.
        "hora_por_confirmar": bool((g.get("status") or {}).get("startTimeTBD")),
    }


async def fetch_mlb_offseason(team_name: str, season: int | None = None) -> dict | None:
    """Cuándo vuelve un equipo de MLB y con qué calendario.

    Devuelve None si el equipo no es de MLB o si statsapi no tiene todavía el
    calendario de esa temporada. Nunca inventa fechas: si no hay calendario,
    la página no promete nada.
    """
    nombre = (team_name or "").strip().lower()
    if not nombre:
        return None
    season = season or _temporada_mlb_siguiente()
    clave = (nombre, season)
    if clave in _mlb_offseason_cache:
        return _mlb_offseason_cache[clave]

    ids = await _ids_equipos_mlb(season)
    tid = ids.get(nombre)
    if not tid:
        # Último intento: por última palabra ("Yankees" dentro de
        # "New York Yankees"), que es como lo escribe la gente.
        for k, v in ids.items():
            if k and (nombre.endswith(" " + k) or k.endswith(" " + nombre)):
                tid = v
                break
    if not tid:
        return None

    pre, reg = await asyncio.gather(
        _calendario_mlb(tid, season, "S"),
        _calendario_mlb(tid, season, "R"),
        return_exceptions=True,
    )
    pre = pre if isinstance(pre, list) else []
    reg = reg if isinstance(reg, list) else []
    if not pre and not reg:
        return None

    filas_pre = [_fila_mlb(g, tid) for g in pre]
    filas_pre = [f for f in filas_pre if f["fecha"] and f["rival"]]
    opener = None
    for g in reg:
        f = _fila_mlb(g, tid)
        if f["fecha"] and f["rival"]:
            opener = f
            break

    out = {
        "season": season,
        "team_id": tid,
        "escudo": _escudo_mlb(tid),
        "pretemporada": filas_pre,
        "pre_desde": filas_pre[0]["fecha"] if filas_pre else "",
        "pre_hasta": filas_pre[-1]["fecha"] if filas_pre else "",
        "opener": opener,
        "n_regular": len(reg),
    }
    _mlb_offseason_cache[clave] = out
    return out


async def get_league_standings(sport: str, league: str, limit: int = 10) -> list[dict]:
    """Get top N standings for a league."""
    # Las ligas del Caribe primero: statsapi da la tabla oficial, en vez de
    # calcularla a mano desde los resultados de TheSportsDB.
    if league in _MLB_STATS_LEAGUES:
        temporada = _temporada_invierno()
        tabla = await fetch_mlbstats_standings(_MLB_STATS_LEAGUES[league], temporada)
        if not tabla and temporada > 2000:
            # Arranque de temporada: aún no hay juegos. Se muestra la tabla
            # final de la anterior antes que un hueco — con el año claro en
            # la plantilla, que para eso se devuelve `season`.
            tabla = await fetch_mlbstats_standings(
                _MLB_STATS_LEAGUES[league], temporada - 1)
        if tabla:
            return tabla[:limit]
        # Si statsapi falla, se sigue al camino de siempre.

    if league.startswith("sportsdb:"):
        league_id = league.split(":")[1]
        standings = await compute_sportsdb_standings(league_id)
        return standings[:limit]
    standings = await fetch_standings(sport, league)
    return standings[:limit]


# ── League Leaders ──────────────────────────────────────

# Categories to fetch per sport (name in ESPN API → display label in Spanish)
_LEADER_CATEGORIES = {
    "soccer": [
        ("goals", "Goles", "⚽"),
        ("assists", "Asistencias", "🅰️"),
        ("yellowCards", "Tarjetas amarillas", "🟨"),
    ],
    "football": [
        ("passingYards", "Yardas por pase", "🏈"),
        ("rushingYards", "Yardas por tierra", "🏃"),
        ("receivingYards", "Yardas recibidas", "🙌"),
    ],
    "basketball": [
        ("avgPoints", "Puntos por juego", "🏀"),
        ("avgRebounds", "Rebotes por juego", "📊"),
        ("avgAssists", "Asistencias por juego", "🅰️"),
    ],
    "baseball": [
        ("homeRuns", "Home runs", "💣"),
        ("RBIs", "Carreras impulsadas", "🔥"),
        ("ERA", "ERA", "⚾"),
    ],
    "hockey": [
        ("points", "Puntos", "🏒"),
        ("goals", "Goles", "🥅"),
        ("assists", "Asistencias", "🅰️"),
    ],
}

_leaders_cache: dict = TTLCache(maxsize=20, ttl=3600)  # 1 hour


async def fetch_league_leaders(sport: str, league: str, top_n: int = 5) -> list[dict]:
    """
    Fetch league stat leaders from ESPN.
    Returns list of category dicts: {name, label, emoji, leaders: [{name, value, flag, position, headshot}]}
    Only for ESPN leagues (not TheSportsDB).
    """
    # LMP, LVBP y LIDOM sí tienen líderes, pero no en ESPN: salen de la API
    # de MLB (ver _MLB_STATS_LEAGUES más arriba). Esta rama va antes del
    # corte por "sportsdb:" porque esas tres lo llevan en su id.
    if league in _MLB_STATS_LEAGUES:
        temporada = _temporada_invierno()
        cats = await fetch_mlbstats_leaders(_MLB_STATS_LEAGUES[league], temporada, top_n)
        if not cats:
            # Temporada recién empezada: sin turnos al bat no hay líderes.
            # Se enseñan los de la campaña anterior, que siguen siendo de
            # interés, en vez de dejar el bloque vacío.
            cats = await fetch_mlbstats_leaders(
                _MLB_STATS_LEAGUES[league], temporada - 1, top_n)
        return cats

    if league.startswith("sportsdb:"):
        return []

    # Normalize sport for ESPN API and category lookup
    # college-football uses sport="football" in ESPN URL path
    espn_sport = "football" if sport == "college-football" else sport

    cache_key = f"leaders:{sport}:{league}"
    if cache_key in _leaders_cache:
        return _leaders_cache[cache_key]

    url = f"https://site.api.espn.com/apis/site/v3/sports/{espn_sport}/{league}/leaders"

    # ── Qué temporada pedir ───────────────────────────────────────────────────
    # Sin parámetros, ESPN devuelve basura para el fútbol. Comprobado el
    # 17/09/2026 contra la jornada 8 del Apertura:
    #   Liga MX  sin params -> Paulinho 3 goles   (viejo, de otro torneo)
    #            con params -> Salomón Rondón 8   (correcto)
    #   MLS      sin params -> nada               con params -> Messi 19
    #   Premier  sin params -> nada               con params -> Haaland 4
    # Y al revés en las ligas de EE.UU.: MLB, NFL, NBA y NHL responden bien sin
    # parámetros y devuelven vacío con ellos. Por eso la regla es por deporte.
    #
    # Se prueba también el año anterior porque las temporadas europeas cruzan el
    # año: en enero, Premier 2026-27 sigue siendo season=2026 para ESPN.
    if espn_sport == "soccer":
        _y = datetime.now(timezone.utc).year
        intentos = [f"?season={_y}&seasontype=1", f"?season={_y - 1}&seasontype=1", ""]
    else:
        intentos = [""]

    raw_categories = []
    async with httpx.AsyncClient(timeout=15) as client:
        for _q in intentos:
            try:
                resp = await client.get(url + _q)
                resp.raise_for_status()
                data = resp.json()
            except Exception as e:
                logger.warning(f"Leaders error for {sport}/{league}{_q}: {e}")
                continue
            cats = data.get("leaders", {}).get("categories", [])
            # "Tiene categorías" no basta: ESPN devuelve el armazón vacío.
            if any(c.get("leaders") for c in cats):
                raw_categories = cats
                break

    if not raw_categories:
        return []

    # Map ESPN category names to our display config
    wanted = _LEADER_CATEGORIES.get(espn_sport, [])
    if not wanted:
        return []

    result = []
    for cat_name, label, emoji in wanted:
        cat = next((c for c in raw_categories if c.get("name") == cat_name), None)
        if not cat:
            continue
        leaders = []
        for entry in cat.get("leaders", [])[:top_n]:
            ath = entry.get("athlete", {})
            flag_obj = ath.get("flag", {})
            headshot_obj = ath.get("headshot", {})
            # El equipo NO cuelga del atleta, cuelga de la entrada. Por no
            # leerlo de ahi mostrabamos la NACIONALIDAD donde el lector espera
            # el club, y se lee como si Paulinho jugara en Portugal (juega en
            # Toluca) o Helinho en Brasil (Toluca tambien). El dato correcto
            # estaba en la respuesta todo este tiempo, sin usar.
            team_obj = entry.get("team", {}) or ath.get("team", {}) or {}
            leaders.append({
                "name": ath.get("displayName", ""),
                "value": entry.get("displayValue", str(entry.get("value", ""))),
                "num_value": entry.get("value", 0),
                "position": ath.get("position", {}).get("abbreviation", ""),
                "jersey": ath.get("jersey", ""),
                "team": team_obj.get("displayName") or team_obj.get("name") or "",
                "team_abbr": team_obj.get("abbreviation", ""),
                "team_logo": (team_obj.get("logos") or [{}])[0].get("href", "")
                             if team_obj.get("logos") else "",
                "flag": flag_obj.get("alt", ""),
                "flag_img": flag_obj.get("href", ""),
                "headshot": headshot_obj.get("href", ""),
            })
        if leaders:
            result.append({
                "name": cat_name,
                "label": label,
                "emoji": emoji,
                "leaders": leaders,
            })

    _leaders_cache[cache_key] = result
    logger.info(f"Fetched {len(result)} leader categories for {sport}/{league}")
    return result


async def generate_nfl_power_rankings() -> list[dict]:
    """
    Generate NFL Power Rankings based on standings data.
    Ranks all 32 teams by win percentage, point differential, and streak.
    Returns list sorted by power_rank with tier labels.
    """
    standings = await fetch_standings("football", "nfl")
    if not standings:
        return []

    # Don't generate rankings if no team has played any games (preseason)
    any_games_played = any(
        (int(t.get("wins") or 0) + int(t.get("losses") or 0)) > 0
        for t in standings
    )
    if not any_games_played:
        return []

    # Score each team: win_pct (50%) + normalized point_diff (30%) + streak bonus (20%)
    scored = []
    for team in standings:
        try:
            w = int(team.get("wins") or 0)
            l = int(team.get("losses") or 0)
            total = w + l
            win_pct = w / total if total > 0 else 0.0
        except (ValueError, ZeroDivisionError):
            win_pct = 0.0

        # Point differential
        try:
            pts_for = float(team.get("goals_for") or team.get("all_stats", {}).get("pointsFor", 0))
            pts_against = float(team.get("goals_against") or team.get("all_stats", {}).get("pointsAgainst", 0))
            pt_diff = pts_for - pts_against
        except (ValueError, TypeError):
            pt_diff = 0.0

        # Streak bonus
        streak_str = str(team.get("streak", ""))
        streak_bonus = 0.0
        if streak_str.startswith("W"):
            try:
                streak_bonus = int(streak_str[1:]) * 0.02
            except ValueError:
                streak_bonus = 0.02
        elif streak_str.startswith("L"):
            try:
                streak_bonus = -int(streak_str[1:]) * 0.02
            except ValueError:
                streak_bonus = -0.02

        # Composite score (0-100 scale)
        score = (win_pct * 50) + (min(max(pt_diff / 200, -1), 1) * 30) + (streak_bonus * 20)

        scored.append({
            **team,
            "power_score": round(score, 1),
            "pt_diff": int(pt_diff),
            "win_pct_display": f"{win_pct:.3f}",
        })

    # Sort by power_score descending
    scored.sort(key=lambda x: x["power_score"], reverse=True)

    # Assign ranks and tiers
    for i, team in enumerate(scored):
        team["power_rank"] = i + 1
        if i < 5:
            team["tier"] = "Elite"
            team["tier_color"] = "#059669"
        elif i < 12:
            team["tier"] = "Contendiente"
            team["tier_color"] = "#2563eb"
        elif i < 20:
            team["tier"] = "En la pelea"
            team["tier_color"] = "#f59e0b"
        elif i < 27:
            team["tier"] = "En desarrollo"
            team["tier_color"] = "#f97316"
        else:
            team["tier"] = "Reconstruccion"
            team["tier_color"] = "#ef4444"

        # Movement indicator (placeholder — could track week-over-week later)
        team["movement"] = "—"

    return scored


async def generate_nfl_picks(upcoming_games: list[dict], standings: list[dict]) -> list[dict]:
    """
    Generate simple picks/predictions for upcoming NFL games.
    Based on win percentage differential and home advantage.
    Returns list of game dicts with pick info.
    """
    if not upcoming_games or not standings:
        return []

    # Don't generate picks if no team has played any games (preseason)
    any_games_played = any(
        (int(t.get("wins") or 0) + int(t.get("losses") or 0)) > 0
        for t in standings
    )
    if not any_games_played:
        return []

    # Build lookup by team name
    team_stats = {}
    for t in standings:
        team_stats[t["team_name"].lower()] = t
        team_stats[t["team_short"].lower()] = t

    picks = []
    for game in upcoming_games[:10]:
        home_name = game.get("home", "").lower()
        away_name = game.get("away", "").lower()

        home_data = team_stats.get(home_name, {})
        away_data = team_stats.get(away_name, {})

        # Calculate win probabilities
        try:
            h_w = int(home_data.get("wins") or 0)
            h_l = int(home_data.get("losses") or 0)
            h_pct = h_w / (h_w + h_l) if (h_w + h_l) > 0 else 0.5
        except (ValueError, ZeroDivisionError):
            h_pct = 0.5

        try:
            a_w = int(away_data.get("wins") or 0)
            a_l = int(away_data.get("losses") or 0)
            a_pct = a_w / (a_w + a_l) if (a_w + a_l) > 0 else 0.5
        except (ValueError, ZeroDivisionError):
            a_pct = 0.5

        # Home advantage bonus (+3%)
        h_pct_adj = min(h_pct + 0.03, 1.0)

        # Determine pick
        if h_pct_adj >= a_pct:
            pick_team = game.get("home", "Local")
            confidence = min(int((h_pct_adj - a_pct) * 100 + 55), 90)
        else:
            pick_team = game.get("away", "Visitante")
            confidence = min(int((a_pct - h_pct_adj) * 100 + 55), 90)

        # Confidence label
        if confidence >= 75:
            conf_label = "Alta"
            conf_color = "#059669"
        elif confidence >= 60:
            conf_label = "Media"
            conf_color = "#f59e0b"
        else:
            conf_label = "Baja"
            conf_color = "#ef4444"

        home_record = f"{home_data.get('wins', '?')}-{home_data.get('losses', '?')}"
        away_record = f"{away_data.get('wins', '?')}-{away_data.get('losses', '?')}"

        picks.append({
            "home": game.get("home", ""),
            "away": game.get("away", ""),
            "home_logo": game.get("home_logo", ""),
            "away_logo": game.get("away_logo", ""),
            "home_record": home_record,
            "away_record": away_record,
            "date": game.get("date", ""),
            "pick_team": pick_team,
            "confidence": confidence,
            "conf_label": conf_label,
            "conf_color": conf_color,
            "reasoning": _pick_reasoning(game.get("home", ""), game.get("away", ""),
                                         h_pct, a_pct, home_data, away_data),
        })

    return picks


def _pick_reasoning(home: str, away: str, h_pct: float, a_pct: float,
                    home_data: dict, away_data: dict) -> str:
    """Generate a short reasoning sentence for a pick."""
    reasons = []
    if h_pct > a_pct + 0.1:
        reasons.append(f"{home} tiene mejor record")
    elif a_pct > h_pct + 0.1:
        reasons.append(f"{away} tiene mejor record")
    else:
        reasons.append("Records muy parejos")

    h_streak = str(home_data.get("streak", ""))
    a_streak = str(away_data.get("streak", ""))
    if h_streak.startswith("W") and len(h_streak) > 1:
        reasons.append(f"{home} en racha de {h_streak[1:]} victorias")
    if a_streak.startswith("W") and len(a_streak) > 1:
        reasons.append(f"{away} en racha de {a_streak[1:]} victorias")

    reasons.append("ventaja de local")
    return ". ".join(reasons[:2]) + "."


async def get_nfl_team_advanced_stats(team_slug: str) -> dict:
    """
    Get advanced NFL team stats from ESPN: points per game, yards,
    turnovers, etc. Returns dict with enriched stats.
    """
    league_info = TEAM_LEAGUE_MAP.get(team_slug)
    if not league_info or league_info[0] != "football":
        return {}

    standings = await fetch_standings("football", "nfl")
    if not standings:
        return {}

    # Find team
    from config import TEAM_ALIASES
    search = TEAM_ALIASES.get(team_slug.replace("-", " "), team_slug.replace("-", " ")).lower()

    for entry in standings:
        name_lower = entry["team_name"].lower()
        short_lower = entry["team_short"].lower()
        if (search in name_lower or name_lower in search or
            team_slug.replace("-", "") in name_lower.replace(" ", "") or
            search in short_lower):
            stats = entry.get("all_stats", {})
            w = int(entry.get("wins") or 0)
            l = int(entry.get("losses") or 0)
            total = w + l

            return {
                "record": f"{w}-{l}",
                "win_pct": f"{(w/total*100):.1f}%" if total else "—",
                "division": entry.get("group", ""),
                "streak": entry.get("streak", "—"),
                "pts_for": stats.get("pointsFor", "—"),
                "pts_against": stats.get("pointsAgainst", "—"),
                "pt_diff": str(int(float(stats.get("pointsFor", 0)) - float(stats.get("pointsAgainst", 0)))) if stats.get("pointsFor") else "—",
                "ppg": f"{float(stats.get('pointsFor', 0))/total:.1f}" if total and stats.get("pointsFor") else "—",
                "ppg_against": f"{float(stats.get('pointsAgainst', 0))/total:.1f}" if total and stats.get("pointsAgainst") else "—",
                "div_record": stats.get("divisionRecord", stats.get("vsDivision", "—")),
                "conf_record": stats.get("conferenceRecord", stats.get("vsConference", "—")),
                "home_record": stats.get("Home", stats.get("homeRecord", "—")),
                "away_record": stats.get("Road", stats.get("awayRecord", stats.get("roadRecord", "—"))),
                "team_logo": entry.get("team_logo", ""),
                "team_name": entry.get("team_name", ""),
            }

    return {}


# ── Recent & Upcoming Games (for enriched pages) ──────

async def get_recent_league_results(sport: str, league: str, days: int = 5, limit: int = 10) -> list[dict]:
    """
    Get completed games from the past N days for a league.
    Returns a list of simplified game dicts sorted by date desc.
    """
    # TheSportsDB-only leagues
    if league.startswith("sportsdb:"):
        league_id = league.split(":")[1]
        return (await fetch_sportsdb_past_events(league_id))[:limit]

    now = datetime.now(TZ_MX)
    results = []

    tasks = []
    for d in range(1, days + 1):
        past_date = (now - timedelta(days=d)).strftime("%Y%m%d")
        tasks.append(fetch_espn_scoreboard(sport, league, past_date))

    scoreboards = await asyncio.gather(*tasks, return_exceptions=True)

    for sb in scoreboards:
        if isinstance(sb, Exception):
            continue
        for event in sb.get("events", []):
            status = event.get("status", {}).get("type", {}).get("state", "")
            if status != "post":
                continue
            comp = event.get("competitions", [{}])[0]
            competitors = comp.get("competitors", [])
            if len(competitors) < 2:
                continue

            home_c = next((c for c in competitors if c.get("homeAway") == "home"), competitors[0])
            away_c = next((c for c in competitors if c.get("homeAway") == "away"), competitors[1])

            results.append({
                "id": event.get("id", ""),
                "home": home_c.get("team", {}).get("displayName", ""),
                "away": away_c.get("team", {}).get("displayName", ""),
                "home_score": home_c.get("score", "0"),
                "away_score": away_c.get("score", "0"),
                "home_logo": home_c.get("team", {}).get("logo", ""),
                "away_logo": away_c.get("team", {}).get("logo", ""),
                "date": event.get("date", ""),
            })

    # Sort by date descending (most recent first)
    results.sort(key=lambda x: x.get("date", ""), reverse=True)
    return results[:limit]


# Mapa US→MX compartido: antes vivía dentro de get_todays_games, así que
# get_upcoming_league_games no lo aplicaba y el mismo partido salía con canales
# distintos según la página desde la que se mirara.
# Nombres de país que usa TheSportsDB → código ISO. La lista sale del reparto
# real de tráfico en Search Console (28 días): MX 41%, VE 17%, PA 8%, US 6%,
# DO 4%, CO 4%, ES 4%, PE/EC/PR ~2% cada uno.
SPORTSDB_COUNTRY_CODE = {
    "Mexico": "MX", "México": "MX", "MX": "MX",
    "Guatemala": "GT", "GT": "GT", "El Salvador": "SV", "SV": "SV",
    "Honduras": "HN", "HN": "HN", "Nicaragua": "NI", "NI": "NI",
    "Costa Rica": "CR", "CR": "CR", "Cuba": "CU", "CU": "CU",
    "Venezuela": "VE", "VE": "VE",
    "Panama": "PA", "Panamá": "PA", "PA": "PA",
    "Dominican Republic": "DO", "República Dominicana": "DO", "DO": "DO",
    "Haiti": "HT", "Haití": "HT", "HT": "HT",
    "Colombia": "CO", "CO": "CO",
    "Peru": "PE", "Perú": "PE", "PE": "PE",
    "Ecuador": "EC", "EC": "EC",
    "Bolivia": "BO", "BO": "BO", "Brazil": "BR", "Brasil": "BR", "BR": "BR",
    "Paraguay": "PY", "PY": "PY", "Uruguay": "UY", "UY": "UY",
    "Argentina": "AR", "AR": "AR",
    "Chile": "CL", "CL": "CL",
    "Spain": "ES", "España": "ES", "ES": "ES",
    "United States": "US", "USA": "US", "US": "US",
    "Puerto Rico": "PR", "PR": "PR",
    # eventstv.php devuelve "World" (no "Worldwide", que es lo que usa el
    # endpoint viejo). Sin esta entrada se descartaban las transmisiones globales.
    "World": "*", "Worldwide": "*", "International": "*",
}

# ── Traducción de canal de EE.UU. a canal de México ─────────────────────────
#
# LA REGLA, y es una sola: aquí solo se traduce cuando la MISMA empresa o la
# MISMA marca opera en México. Nunca cuando es una apuesta sobre quién compró
# los derechos.
#
# Por qué hizo falta escribirla. Esta tabla se llenó con pares que "suenan
# equivalentes" (FOX de EE.UU. → Fox Sports MX, CBS → Fox Sports MX, NBC →
# ESPN MX) y eso no es una traducción: es adivinar un contrato. El 05 y el 06
# de octubre de 2026 esa adivinanza nos reventó dos veces en la cara, las dos
# en las páginas de más tráfico del sitio:
#
#   · "TNT" → "TNT Sports" publicaba "MX: TNT Sports" en los playoffs de MLB.
#     TNT Sports México transmite Champions League, no beisbol.
#   · "FS1" → "Fox Sports MX" publicaba "MX: Fox Sports MX" en Dodgers vs
#     Braves. Fox Sports México PERDIÓ los derechos de MLB en agosto de 2025
#     (de10.com.mx 21/08/2025), junto con Liga MX, Champions, F1 y Premier.
#     Se arregló el default de MLB y el canal volvió a salir por aquí, porque
#     esta tabla no pasa por los defaults.
#
# QUÉ SE QUEDA (misma empresa o misma marca en México):
#   ESPN, ESPN2, ESPNU, ESPNews, ABC → ESPN MX   (Disney; ESPN Internacional
#                                                 simultanea buena parte)
#   ESPN+                            → Disney+   (misma casa)
#   Univision, UniMas                → TUDN      (TelevisaUnivision)
#   Telemundo, Max, Prime Video, Netflix → su propia marca en México
#
# QUÉ SE QUITÓ, y por qué cada uno:
#   FOX, FS1, FS2   → "Fox Sports MX" es el canal lineal viejo de Lauman, que
#                     perdió casi todo. Y el FOX nuevo de México (FOX, FOX+,
#                     FOX One) tiene NFL y Liga MX, no MLB. Donde el FOX nuevo
#                     sí transmite, ya está en DEFAULT_LEAGUE_CHANNELS.
#   NBC, NBCSN      → NBC y ESPN MX son empresas distintas. Que NBC pase un
#                     juego en EE.UU. no dice nada de México.
#   CBS, CBSSN      → igual, y además apuntaban al canal que perdió todo.
#   Peacock         → Peacock es de NBCUniversal; Disney+ es de Disney.
#   TNT, TBS        → ver arriba.
#
# Quitarlas no pierde información: donde de verdad sabemos el canal mexicano,
# está en DEFAULT_LEAGUE_CHANNELS con fuente y fecha. Lo que se pierde es la
# invención, y eso era el problema.
US_TO_MX_CHANNEL = {
    "ESPN": "ESPN MX", "ESPN2": "ESPN MX", "ESPNU": "ESPN MX",
    "ESPNews": "ESPN MX", "ABC": "ESPN MX",
    "ESPN+": "Disney+",
    "Univision": "TUDN", "UniMas": "TUDN",
    "Telemundo": "Telemundo",
    "Max": "Max", "HBO Max": "Max",
    "Amazon Prime": "Amazon Prime", "Prime Video": "Amazon Prime",
    "Netflix": "Netflix",
}


def default_mx_channels(league_slug: str, home_name: str = "",
                        away_name: str = "") -> list[str]:
    """El default de liga para México, con las excepciones que lo hacen honesto.

    Hay cuatro lugares en el código que leían DEFAULT_LEAGUE_CHANNELS directo.
    Esta función es la única puerta, para que la excepción no quede en uno y
    falte en los otros tres — que es exactamente el bug de las dos copias de
    la tabla US→MX que ya nos costó una vez.

    ── Amistosos de selecciones ──
    El slug se llama "club-friendly" pero apunta a `fifa.friendly` de ESPN,
    que son amistosos de SELECCIONES, de todo el mundo. El default
    ["TUDN", "ViX"] se le aplicaba a todos, y el 05/10/2026 eso producía en
    producción:

        Mauricio vs Sri Lanka      → "MX: TUDN, ViX"
        Uganda vs Congo RD         → "MX: TUDN, ViX"
        Ruanda vs Kenia            → "MX: TUDN, ViX"
        Liechtenstein vs Gibraltar → "MX: TUDN, ViX"

    TUDN no transmite Mauricio–Sri Lanka. TUDN y ViX son TelevisaUnivision,
    que tiene los derechos de la SELECCIÓN MEXICANA: de ahí venía el default y
    ahí es donde se sostiene, no fuera.

    Un default que acierta casi nunca es peor que no decir nada. Cuando el
    lector ve una respuesta que reconoce como falsa, deja de creerle también a
    las que están bien. Fuera de los partidos de México no se contesta, y la
    página dice "Por confirmar", que es la verdad.
    """
    if league_slug == "club-friendly":
        nombres = f"{home_name or ''} {away_name or ''}".lower()
        # ESPN manda "Mexico" sin acento; el acento se contempla por si otra
        # fuente lo trae con él.
        if "mexico" not in nombres and "méxico" not in nombres:
            return []
    return list(DEFAULT_LEAGUE_CHANNELS.get(league_slug, []))


def mx_channels_for_game(league_slug: str, home_name: str, away_name: str,
                         us_channels: list[str] | None = None) -> list[str]:
    """Canales de México para un partido, con las mismas reglas en todo el sitio.

    Una sola fuente de verdad: la ficha del partido, la página de equipo, la de
    país y el calendario tienen que responder lo mismo. Antes cada una calculaba
    lo suyo (o no calculaba nada) y Juárez–Tigres salía con tres respuestas.
    """
    us_channels = us_channels or []
    out: list[str] = []

    if league_slug == "liga-mx":
        hl, al = (home_name or "").lower(), (away_name or "").lower()
        for names in (hl, al):
            for team_key, channels in LIGA_MX_TEAM_CHANNELS.items():
                if team_key in names or (names and names in team_key):
                    return list(channels)
        return ["TUDN", "ViX"]

    if league_slug == "nfl":
        return list(nfl_mx_channels(us_channels))

    # ── Amistosos de selecciones: el default solo vale si juega México ──────
    #
    # El slug se llama "club-friendly" pero apunta a `fifa.friendly` de ESPN,
    # que son amistosos de SELECCIONES, de todo el mundo. El default era
    # ["TUDN", "ViX"] para cualquiera de ellos, y el 05/10/2026 eso producía,
    # en producción:
    #
    #     Mauricio vs Sri Lanka   → "MX: TUDN, ViX"
    #     Uganda vs Congo RD      → "MX: TUDN, ViX"
    #     Ruanda vs Kenia         → "MX: TUDN, ViX"
    #     Liechtenstein vs Gibraltar → "MX: TUDN, ViX"
    #
    # TUDN no transmite Mauricio–Sri Lanka. TUDN y ViX son TelevisaUnivision,
    # que tiene los derechos de la SELECCIÓN MEXICANA; de ahí venía el default
    # y ahí es donde se sostiene.
    #
    # Un default que acierta casi nunca es peor que no decir nada: cuando el
    # lector ve una respuesta que reconoce como falsa, deja de creerle también
    # a las que están bien. Así que fuera de los partidos de México, aquí no
    # se contesta y la página dice "Por confirmar", que es la verdad.
    if league_slug == "club-friendly":
        return default_mx_channels(league_slug, home_name, away_name)

    for ch in us_channels:
        mx = US_TO_MX_CHANNEL.get(ch)
        if mx and mx not in out:
            out.append(mx)
    if not out:
        out = default_mx_channels(league_slug, home_name, away_name)
    return out


async def get_upcoming_league_games(sport: str, league: str, days: int = 5, limit: int = 10) -> list[dict]:
    """
    Get upcoming (not started) games for the next N days for a league.
    Returns simplified game dicts sorted by date asc.
    """
    # TheSportsDB-only leagues
    if league.startswith("sportsdb:"):
        league_id = league.split(":")[1]
        return (await fetch_sportsdb_next_events(league_id))[:limit]

    now = datetime.now(TZ_MX)
    upcoming = []

    # El slug interno (liga-mx, nfl…) a partir del código ESPN (mex.1, nfl…)
    league_slug_hint = next(
        (slug for slug, v in ALL_LEAGUES.items() if len(v) >= 2 and v[0] == sport and v[1] == league),
        league,
    )

    # ══ POR TANDAS, NO LAS 120 DE GOLPE. 18/11/2026 ══
    #
    # Esto era un `gather` con TODAS las fechas a la vez. Con el default de 5
    # días no se nota; el problema es quien pide muchos: /clasico/ llama con
    # days=120 para encontrar el próximo duelo entre dos rivales, que puede
    # estar a meses. Eso disparaba 120 peticiones simultáneas a ESPN y dejaba
    # las 120 respuestas JSON vivas a la vez en la lista `scoreboards`.
    #
    # Lo dijo el vigía de memoria.py en el log de Render del 18/11, justo
    # antes de un OOM, con las cachés medio vacías:
    #
    #   12:19:41   324 MB  tras /clasico/nacional-vs-medellin
    #   12:19:45   487 MB  tras /clasico/chiefs-vs-raiders
    #   12:19:47   626 MB  tras /clasico/lakers-vs-clippers
    #   12:19:51   924 MB  tras /clasico/manchester-city-vs-manchester-united
    #   12:20:13 1.425 MB  tras /liga/lmp
    #
    # De 324 MB a 1.425 MB en 32 segundos, ocho de los catorce saltos en
    # páginas de clásicos. Era Googlebot recorriendo /clasicos: 52 rivalidades
    # x 120 fechas = 6.240 peticiones, en ráfagas de 120.
    #
    # Y encima no se reaprovechaba nada: _cache tiene 64 huecos y una sola
    # liga pedía 120 fechas, así que se desalojaban entre ellas y la siguiente
    # visita repetía las 120.
    #
    # Con tandas de 10 el pico baja de 120 respuestas vivas a 10. Tarda más en
    # total, pero esta función no está en el camino crítico de la portada ni de
    # la ficha de partido: alimenta bloques secundarios. Preferimos una página
    # un poco más lenta a un proceso muerto, que es lo que teníamos.
    _TANDA = 10
    fechas = [(now + timedelta(days=d)).strftime("%Y%m%d") for d in range(1, days + 1)]
    eventos: list[dict] = []
    for i in range(0, len(fechas), _TANDA):
        lote = await asyncio.gather(
            *(fetch_espn_scoreboard(sport, league, f) for f in fechas[i:i + _TANDA]),
            return_exceptions=True,
        )
        for sb in lote:
            if isinstance(sb, Exception):
                continue
            eventos.extend(sb.get("events", []))
        # El lote se suelta aquí: solo nos quedamos con los eventos, no con el
        # scoreboard entero (que trae ligas, semanas, cabeceras y temporada).
        del lote

    for event in eventos:
        status = event.get("status", {}).get("type", {}).get("state", "")
        if status != "pre":
            continue
        comp = event.get("competitions", [{}])[0]
        competitors = comp.get("competitors", [])
        if len(competitors) < 2:
            continue

        home_c = next((c for c in competitors if c.get("homeAway") == "home"), competitors[0])
        away_c = next((c for c in competitors if c.get("homeAway") == "away"), competitors[1])

        # Extract broadcast channels with country info
        channels = []
        seen_ch = set()
        for geo in comp.get("geoBroadcasts", []):
            # Radio fuera (ver el comentario largo en el otro lector de
            # geoBroadcasts). ESPN mezcla radio y TV en la misma lista.
            if (geo.get("type", {}).get("shortName") or "").lower() == "radio":
                continue
            raw = geo.get("media", {}).get("shortName", "")
            if not raw:
                continue
            ch = _normalize_channel(raw)
            info = CHANNEL_ALIASES.get(ch, {})
            display = info.get("name", ch)
            if display.lower() not in seen_ch:
                seen_ch.add(display.lower())
                channels.append({
                    "name": display,
                    "country": info.get("country", ""),
                    # Cadena local de un mercado de EE.UU. (Atlanta News First,
                    # Victory+ ATL, NBC Sports BO…). ESPN las marca con
                    # market Home/Away y no están en CHANNEL_ALIASES. Sin este
                    # dato, la página de liga las imprimía sin etiqueta justo
                    # después de "MX:", y parecían opciones para México.
                    "is_us_regional": (not info) and geo.get("market", {}).get("type", "") in ("Home", "Away"),
                })

        # Canales de México con las MISMAS reglas que usa la ficha del partido
        _home_nm = home_c.get("team", {}).get("displayName", "")
        _away_nm = away_c.get("team", {}).get("displayName", "")
        # Mismo criterio que parse_espn_events_enriched: si ESPN no dio un
        # canal de México para ESTE partido y hay que caer al reparto de
        # derechos de la liga, el canal es probable, no confirmado. Las
        # páginas de liga y equipo lo pintaban como un hecho.
        channels_confirmed = any(c.get("country") == "MX" for c in channels)
        if not channels_confirmed:
            for mx in mx_channels_for_game(league_slug_hint, _home_nm, _away_nm,
                                           [c["name"] for c in channels]):
                info = CHANNEL_ALIASES.get(mx, {})
                display = info.get("name", mx)
                if display.lower() not in seen_ch:
                    seen_ch.add(display.lower())
                    channels.append({"name": display, "country": info.get("country", "MX"),
                                     "confirmed": False})

        upcoming.append({
            "id": event.get("id", ""),
            "home": home_c.get("team", {}).get("displayName", ""),
            "away": away_c.get("team", {}).get("displayName", ""),
            "home_logo": home_c.get("team", {}).get("logo", ""),
            "away_logo": away_c.get("team", {}).get("logo", ""),
            "date": event.get("date", ""),
            "channels": channels[:8],
            "channels_confirmed": channels_confirmed,
        })

    upcoming.sort(key=lambda x: x.get("date", ""))
    return upcoming[:limit]


# ── Odds API Functions ──────────────────────────────────

async def fetch_odds(league_slug: str, markets: str = "h2h,spreads,totals") -> list[dict]:
    """
    Fetch odds from the-odds-api.com for a given league.
    ALWAYS fetches all markets (h2h,spreads,totals) so homepage and game page
    share the same cache entry — this halves our API usage.
    Free tier: 500 requests/month — caching is critical.
    """
    global _odds_request_count

    if not ODDS_API_KEY:
        return []

    odds_sport = ODDS_SPORT_MAP.get(league_slug)
    if not odds_sport:
        return []

    # Always use the same markets so homepage and game page share one cache entry
    markets = ODDS_MARKETS
    cache_key = f"odds:{odds_sport}"
    if cache_key in _odds_cache:
        return _odds_cache[cache_key]
    if cache_key in _odds_fail_cache:
        return []
    if ODDS_LOW_MODE and league_slug not in ODDS_PRIORITY_LEAGUES:
        return []
    # Cuota restante reportada por la API (persiste entre reinicios): no bajar de la reserva
    try:
        _rem = int(ODDS_DIAG.get("remaining") or -1)
    except (TypeError, ValueError):
        _rem = -1
    if 0 <= _rem < _ODDS_RESERVE + len(markets.split(",")):
        logger.warning(f"Odds API: créditos casi agotados ({_rem}); sin pedir {odds_sport}")
        return []

    # Budget guard — stop fetching if we're burning too many requests
    if _odds_request_count >= _ODDS_MONTHLY_BUDGET:
        logger.warning(f"Odds API budget exhausted ({_odds_request_count} requests this process). Skipping.")
        return []

    url = f"{ODDS_API_BASE}/{odds_sport}/odds"
    params = {
        "apiKey": ODDS_API_KEY,
        "regions": "us",
        "markets": markets,
        "oddsFormat": "american",
        "dateFormat": "iso",
    }

    try:
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.get(url, params=params)
            _odds_request_count += 1

            # The API returns remaining quota in headers — log it
            remaining = resp.headers.get("x-requests-remaining", "?")
            used = resp.headers.get("x-requests-used", "?")
            logger.info(f"Odds API: {odds_sport} — used={used}, remaining={remaining}")
            ODDS_DIAG.update({"last_status": resp.status_code, "remaining": remaining, "used": used,
                              "last_sport": odds_sport, "last_at": datetime.now().isoformat(timespec="seconds"),
                              "requests_this_process": _odds_request_count})

            resp.raise_for_status()
            data = resp.json()
            _odds_cache[cache_key] = data
            ODDS_DIAG["last_error"] = ""
            ODDS_DIAG["events_by_sport"][odds_sport] = len(data)
            return data
    except Exception as e:
        logger.warning(f"Odds API error for {odds_sport}: {e}")
        ODDS_DIAG["last_error"] = f"{odds_sport}: {e}"[:300]
        ODDS_DIAG["errors"] = ODDS_DIAG.get("errors", 0) + 1
        # No martillar la API si falla (cuota agotada, key inválida): reintenta en 10 min
        _odds_fail_cache[cache_key] = True
        return []


def _extract_h2h_from_bookie(bookie: dict, home_name: str, away_name: str) -> dict | None:
    """Extract h2h odds from a single bookmaker."""
    markets = bookie.get("markets", [])
    h2h = next((m for m in markets if m["key"] == "h2h"), None)
    if not h2h:
        return None
    outcomes = h2h.get("outcomes", [])
    if len(outcomes) < 2:
        return None
    r = {"bookmaker": bookie.get("title", ""), "home_odds": None, "away_odds": None, "draw_odds": None,
         "home_price": 0, "away_price": 0, "draw_price": 0}
    for outcome in outcomes:
        name = outcome.get("name", "").lower()
        price = outcome.get("price", 0)
        if "draw" in name:
            r["draw_odds"] = _format_american_odds(price)
            r["draw_price"] = price
        elif any(w in name for w in home_name.split() if len(w) > 3):
            r["home_odds"] = _format_american_odds(price)
            r["home_price"] = price
        elif any(w in name for w in away_name.split() if len(w) > 3):
            r["away_odds"] = _format_american_odds(price)
            r["away_price"] = price
    # Fallback by position
    if not r["home_odds"] and len(outcomes) >= 2:
        r["home_odds"] = _format_american_odds(outcomes[0].get("price", 0))
        r["home_price"] = outcomes[0].get("price", 0)
        r["away_odds"] = _format_american_odds(outcomes[1].get("price", 0))
        r["away_price"] = outcomes[1].get("price", 0)
        if len(outcomes) >= 3:
            r["draw_odds"] = _format_american_odds(outcomes[2].get("price", 0))
            r["draw_price"] = outcomes[2].get("price", 0)
    return r


def match_odds_to_game(game: dict, odds_list: list[dict]) -> dict | None:
    """
    Match a game (from ESPN) to odds data (from the-odds-api).
    Returns dict with best odds across ALL bookmakers + list of individual bookmaker odds.
    """
    if not odds_list:
        return None

    home_name = game["home"]["name"].lower()
    away_name = game["away"]["name"].lower()

    for odds_game in odds_list:
        odds_home = odds_game.get("home_team", "").lower()
        odds_away = odds_game.get("away_team", "").lower()

        # Fuzzy match: check if any significant word matches
        home_match = (
            home_name in odds_home or odds_home in home_name or
            any(w in odds_home for w in home_name.split() if len(w) > 3)
        )
        away_match = (
            away_name in odds_away or odds_away in away_name or
            any(w in odds_away for w in away_name.split() if len(w) > 3)
        )

        if home_match and away_match:
            bookmakers = odds_game.get("bookmakers", [])
            if not bookmakers:
                return None

            # Collect odds from ALL bookmakers
            all_bookies: list[dict] = []
            best_home_price = -99999
            best_away_price = -99999
            best_draw_price = -99999
            best_home_odds = None
            best_away_odds = None
            best_draw_odds = None
            best_home_bookie = ""
            best_away_bookie = ""
            best_draw_bookie = ""

            for b in bookmakers:
                extracted = _extract_h2h_from_bookie(b, home_name, away_name)
                if not extracted or not extracted["home_odds"]:
                    continue
                all_bookies.append(extracted)
                # Track best odds (highest price = best for bettor)
                if extracted["home_price"] > best_home_price:
                    best_home_price = extracted["home_price"]
                    best_home_odds = extracted["home_odds"]
                    best_home_bookie = extracted["bookmaker"]
                if extracted["away_price"] > best_away_price:
                    best_away_price = extracted["away_price"]
                    best_away_odds = extracted["away_odds"]
                    best_away_bookie = extracted["bookmaker"]
                if extracted["draw_price"] and extracted["draw_price"] > best_draw_price:
                    best_draw_price = extracted["draw_price"]
                    best_draw_odds = extracted["draw_odds"]
                    best_draw_bookie = extracted["bookmaker"]

            if not all_bookies:
                return None

            # Filter to only paying affiliate bookmakers for display
            paying_bookies = [
                b for b in all_bookies
                if any(pk in b["bookmaker"].lower() for pk in PAYING_BOOKMAKER_KEYS)
            ]

            # Primary result: best odds across ALL bookmakers (for accuracy),
            # but only list/count paying bookmakers
            result = {
                "bookmaker": paying_bookies[0]["bookmaker"] if paying_bookies else all_bookies[0]["bookmaker"],
                "home_odds": best_home_odds,
                "away_odds": best_away_odds,
                "draw_odds": best_draw_odds,
                "best_home_bookie": best_home_bookie,
                "best_away_bookie": best_away_bookie,
                "best_draw_bookie": best_draw_bookie,
                "bookmakers": paying_bookies,
                "total_bookmakers": len(paying_bookies),
            }
            return result

    return None


def match_full_odds_to_game(game: dict, odds_list: list[dict]) -> dict | None:
    """
    Match a game to full odds data including h2h, spreads, and totals.
    Returns dict with all markets or None if no match found.
    Used for game detail pages.
    """
    if not odds_list:
        return None

    home_name = game["home"]["name"].lower()
    away_name = game["away"]["name"].lower()

    for odds_game in odds_list:
        odds_home = odds_game.get("home_team", "").lower()
        odds_away = odds_game.get("away_team", "").lower()

        home_match = (
            home_name in odds_home or odds_home in home_name or
            any(w in odds_home for w in home_name.split() if len(w) > 3)
        )
        away_match = (
            away_name in odds_away or odds_away in away_name or
            any(w in odds_away for w in away_name.split() if len(w) > 3)
        )

        if home_match and away_match:
            bookmakers = odds_game.get("bookmakers", [])
            if not bookmakers:
                return None

            # Prefer paying affiliate bookmakers; fall back to any
            paying_prefs = list(PAYING_BOOKMAKER_KEYS)
            fallback = ["draftkings", "fanduel", "betmgm", "pinnacle", "bet365"]
            bookie = None
            for pref in paying_prefs + fallback:
                bookie = next((b for b in bookmakers if pref in b["key"].lower()), None)
                if bookie:
                    break
            if not bookie:
                bookie = bookmakers[0]

            markets = bookie.get("markets", [])
            result = {
                "bookmaker": bookie.get("title", ""),
                "home_odds": None, "away_odds": None, "draw_odds": None,
                "spread_home": None, "spread_away": None,
                "spread_home_point": None, "spread_away_point": None,
                "total_over": None, "total_under": None,
                "total_point": None,
            }

            # h2h
            h2h = next((m for m in markets if m["key"] == "h2h"), None)
            if h2h:
                for outcome in h2h.get("outcomes", []):
                    name = outcome.get("name", "").lower()
                    price = outcome.get("price", 0)
                    if "draw" in name:
                        result["draw_odds"] = _format_american_odds(price)
                    elif any(w in name for w in home_name.split() if len(w) > 3):
                        result["home_odds"] = _format_american_odds(price)
                    elif any(w in name for w in away_name.split() if len(w) > 3):
                        result["away_odds"] = _format_american_odds(price)
                # Fallback by position
                if not result["home_odds"] and len(h2h.get("outcomes", [])) >= 2:
                    outcomes = h2h["outcomes"]
                    result["home_odds"] = _format_american_odds(outcomes[0].get("price", 0))
                    result["away_odds"] = _format_american_odds(outcomes[1].get("price", 0))
                    if len(outcomes) >= 3:
                        result["draw_odds"] = _format_american_odds(outcomes[2].get("price", 0))

            # spreads
            spreads = next((m for m in markets if m["key"] == "spreads"), None)
            if spreads:
                for outcome in spreads.get("outcomes", []):
                    name = outcome.get("name", "").lower()
                    price = outcome.get("price", 0)
                    point = outcome.get("point", 0)
                    if any(w in name for w in home_name.split() if len(w) > 3):
                        result["spread_home"] = _format_american_odds(price)
                        result["spread_home_point"] = f"{point:+g}" if point >= 0 else str(point)
                    elif any(w in name for w in away_name.split() if len(w) > 3):
                        result["spread_away"] = _format_american_odds(price)
                        result["spread_away_point"] = f"{point:+g}" if point >= 0 else str(point)
                # Fallback by position
                if not result["spread_home"] and len(spreads.get("outcomes", [])) >= 2:
                    outcomes = spreads["outcomes"]
                    result["spread_home"] = _format_american_odds(outcomes[0].get("price", 0))
                    result["spread_home_point"] = f"{outcomes[0].get('point', 0):+g}"
                    result["spread_away"] = _format_american_odds(outcomes[1].get("price", 0))
                    result["spread_away_point"] = f"{outcomes[1].get('point', 0):+g}"

            # totals
            totals = next((m for m in markets if m["key"] == "totals"), None)
            if totals:
                for outcome in totals.get("outcomes", []):
                    name = outcome.get("name", "").lower()
                    price = outcome.get("price", 0)
                    point = outcome.get("point", 0)
                    if "over" in name:
                        result["total_over"] = _format_american_odds(price)
                        result["total_point"] = str(point)
                    elif "under" in name:
                        result["total_under"] = _format_american_odds(price)
                        if not result["total_point"]:
                            result["total_point"] = str(point)

            return result

    return None


def _format_american_odds(price: int) -> str:
    """Format american odds with + or - prefix."""
    if price >= 0:
        return f"+{price}"
    return str(price)


# ── MercadoLibre Product Images (free public API) ──────────

_meli_cache = TTLCache(maxsize=15, ttl=14400)  # 4h, reduced from 24h/50


async def fetch_meli_product_image(query: str) -> dict | None:
    """
    Search MercadoLibre Mexico for a product and return thumbnail + link.
    Uses the free public API — no auth required.
    Returns: {"thumbnail": "https://...", "title": "...", "price": 799, "link": "https://..."}
    """
    cache_key = f"meli:{query}"
    if cache_key in _meli_cache:
        return _meli_cache[cache_key]

    url = "https://api.mercadolibre.com/sites/MLM/search"
    params = {"q": query, "limit": 1, "sort": "relevance"}

    try:
        async with httpx.AsyncClient(timeout=8) as client:
            resp = await client.get(url, params=params)
            resp.raise_for_status()
            data = resp.json()
            results = data.get("results", [])
            if not results:
                _meli_cache[cache_key] = None
                return None

            item = results[0]
            # Convert http thumbnail to https and use bigger size
            thumb = item.get("thumbnail", "")
            if thumb:
                thumb = thumb.replace("http://", "https://")
                # Use higher quality image: D_NQ_NP -> D_Q_NP, or append size
                thumb = thumb.replace("-I.jpg", "-O.jpg")  # O = larger

            result = {
                "thumbnail": thumb,
                "title": item.get("title", ""),
                "price": item.get("price", 0),
                "link": item.get("permalink", ""),
            }
            _meli_cache[cache_key] = result
            return result
    except Exception as e:
        logger.warning(f"MercadoLibre API error for '{query}': {e}")
        _meli_cache[cache_key] = None
        return None
