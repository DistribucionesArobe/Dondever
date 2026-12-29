"""
DondeVer.app — Main FastAPI server
Where to watch sports in Mexico & USA
"""

import asyncio
import json
import logging
import os
import re
import unicodedata
from datetime import datetime, timezone, timedelta
from typing import Optional

from fastapi import FastAPI, Request, Form, Query, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from twilio.twiml.messaging_response import MessagingResponse

from config import AFFILIATES, STREAMING_AFFILIATES, LEAGUES, ALL_LEAGUES, APP_URL, TZ_MX, TZ_ET, TEAM_ALIASES, TEAM_SHOP, MELI_AFF_PARAM, TEAM_SHOP_MELI, POPULAR_TEAMS, ACCESO_INVIERNO
from video_embeds import video_de_partido, video_de_liga, liga_con_transmision
from db import init_db, persist_games, get_team_history, get_team_upcoming, get_team_channels
import sports_api as _sports_api_mod
from sports_api import (
    get_todays_games as _get_todays_games_crudo,
    search_games, get_team_stats, get_league_standings,
    fetch_odds, match_odds_to_game, match_full_odds_to_game,
    get_recent_league_results, get_upcoming_league_games, fetch_team_news,
    fetch_meli_product_image, fetch_espn_event_summary,
    generate_nfl_power_rankings, generate_nfl_picks, get_nfl_team_advanced_stats,
    fetch_sportsdb_team_info, compute_sportsdb_standings,
    fetch_league_leaders, fetch_team_form, fetch_league_logo,
    DEFAULT_LEAGUE_CHANNELS,
)
from whatsapp_bot import handle_whatsapp_message
import meta_whatsapp
import email_subscribers
import user_favs
from tiktok_auth import (
    get_tiktok_auth_url, exchange_code_for_token, get_user_info,
    upload_video_to_tiktok, check_publish_status, is_authenticated,
    get_token_info,
)

# ── Logging ──────────────────────────────────────────────
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("dondever")

# ── App ──────────────────────────────────────────────────
app = FastAPI(
    title="DondeVer.app",
    description="Donde ver juegos deportivos en Mexico y USA",
    version="1.0.0",
)

from reel_storage import router as reel_router
app.include_router(reel_router)

app.mount("/static", StaticFiles(directory="static"), name="static")
templates = Jinja2Templates(directory="templates")


# ── Red de seguridad: ninguna excepción suelta debe ser un 500 ──────────────
#
# Search Console reporta 49 páginas con error de servidor, subiendo desde
# principios de agosto. Los ejemplos están repartidos por TODOS los tipos de
# ruta (/canal/, /equipo/, /juego/, /partido/, /resultado/, /evento/), y al
# recargarlas a mano funcionan. O sea: son intermitentes, no un bug de una
# ruta concreta — algo de arriba (un timeout, un campo que un día no viene)
# revienta y como no había manejador global, salía un 500 pelado.
#
# Un 500 repetido hace que Google termine sacando la página del índice. Un 503
# con Retry-After le dice "esto es temporal, vuelve" y conserva el puesto.
# Además el 503 es la verdad: la página existe, hoy no se pudo armar.
#
# OJO: esto trata el síntoma. La causa hay que buscarla en los logs de Render,
# y por eso el handler registra ruta y tipo de excepción con traza completa —
# la idea es poder arreglar el origen, no taparlo.
def _evento_page_error(ruta: str, codigo: int) -> str:
    """El evento `page_error` para GA4. Una sola definición, dos usuarios.

    PRIMERO gtag, y sólo si no aparece se recurre a dataLayer. Hacer las dos
    cosas a la vez —que es como lo escribí primero— arriesga contar el evento
    DOS VECES cuando GTM también está configurado para mandar a GA4, y un
    contador inflado es peor que no tenerlo: la próxima vez que miremos
    cuántas pantallas de error hubo, el número mentiría.

    El reintento existe porque el script de GA4 es `async`: puede no estar
    listo cuando esto se ejecuta. Cuatro segundos de margen (10 × 400 ms) y
    si para entonces no hay gtag, es que la medición va por GTM.
    """
    _r = json.dumps(ruta)
    return (f'<script>(function(){{var d={{error_path:{_r},error_status:{codigo}}};'
            f'(function t(n){{if(typeof window.gtag==="function")'
            f'{{window.gtag("event","page_error",d);return;}}'
            f'if(n>0){{setTimeout(function(){{t(n-1);}},400);return;}}'
            f'window.dataLayer=window.dataLayer||[];'
            f'window.dataLayer.push({{event:"page_error",error_path:{_r},'
            f'error_status:{codigo}}});}})(10);}})();</script>\n')


def _script_error_ga(ruta: str, codigo: int) -> bytes:
    """GTM + GA4 + el evento page_error, para las páginas que NO pasan por el
    middleware de inyección.

    POR QUÉ EXISTE, medido el 24/11/2026: las respuestas de ESTE manejador
    —todos los 503— salían SIN NINGUNA etiqueta de analítica. Y no es un
    descuido de la plantilla: `@app.exception_handler(Exception)` lo atiende
    Starlette en ServerErrorMiddleware, que envuelve por FUERA a todos los
    middlewares de la aplicación. O sea que GAInjectMiddleware nunca ve esa
    respuesta y no le inyecta nada.

    Consecuencia real: el lunes 23/11 las páginas /canal/* devolvieron 503
    durante horas y en GA4 no apareció ni una sola de esas visitas. El día
    marcó 432 vistas, todas de páginas que SÍ funcionaron; la gente que se
    topó con el error fue invisible. Por eso el tráfico parecía caer un 24 %
    mientras los ingresos caían un 49 %: la diferencia estaba sin medir.

    Las páginas de 404 y 410 sí llevan etiqueta, porque esas las devuelve la
    ruta con TemplateResponse y sí atraviesan el middleware. Era justo la
    diferencia que me hizo concluir dos veces cosas distintas.
    """
    gtm_id = os.getenv("GTM_CONTAINER_ID", "").strip()
    ga_id = os.getenv("GA_MEASUREMENT_ID", "").strip()
    if not gtm_id and not ga_id:
        return b""
    s = ""
    if gtm_id:
        s += (f'<script>(function(w,d,s,l,i){{w[l]=w[l]||[];w[l].push({{"gtm.start":'
              f'new Date().getTime(),event:"gtm.js"}});var f=d.getElementsByTagName(s)[0],'
              f'j=d.createElement(s),dl=l!="dataLayer"?"&l="+l:"";j.async=true;j.src='
              f'"https://www.googletagmanager.com/gtm.js?id="+i+dl;f.parentNode.insertBefore(j,f);'
              f'}})(window,document,"script","dataLayer","{gtm_id}");</script>\n')
    if ga_id:
        s += (f'<script async src="https://www.googletagmanager.com/gtag/js?id={ga_id}"></script>\n'
              f'<script>window.dataLayer=window.dataLayer||[];'
              f'function gtag(){{dataLayer.push(arguments);}}gtag("js",new Date());'
              f'gtag("config","{ga_id}");</script>\n')
    return (s + _evento_page_error(ruta, codigo)).encode("utf-8")


@app.exception_handler(Exception)
async def _error_no_previsto(request: Request, exc: Exception):
    logger.exception(
        "500 no previsto en %s %s — %s: %s",
        request.method, request.url.path, type(exc).__name__, exc,
    )
    acepta_html = "text/html" in (request.headers.get("accept") or "")
    if not acepta_html:
        return JSONResponse({"error": "temporalmente no disponible"}, status_code=503,
                            headers={"Retry-After": "120"})
    try:
        r = templates.TemplateResponse(
            request, "404.html", status_code=503,
            context={"message": "Estamos teniendo un problema para armar esta página. "
                                "Vuelve a intentar en un momento."},
        )
    except Exception:  # si hasta la plantilla de error falla, algo muy raro pasa
        r = HTMLResponse("<h1>Vuelve en un momento</h1>", status_code=503)
    # La etiqueta de analítica, a mano, porque aquí no llega el middleware.
    # Ver _script_error_ga para el porqué y lo que costó no tenerla.
    try:
        _s = _script_error_ga(request.url.path, 503)
        if _s and b"</head>" in r.body:
            r.body = r.body.replace(b"</head>", _s + b"</head>", 1)
            r.headers["content-length"] = str(len(r.body))
    except Exception as _e:
        logger.warning("no se pudo marcar el error en GA4: %s", _e)
    r.headers["Retry-After"] = "120"
    return r


# ── Semantic game slugs ─────────────────────────────────
def _slugify(text: str) -> str:
    """Unicode-safe slugify: 'Club América' → 'club-america'."""
    text = unicodedata.normalize("NFKD", text)
    text = text.encode("ascii", "ignore").decode("ascii").lower()
    text = re.sub(r"[^a-z0-9]+", "-", text).strip("-")
    return re.sub(r"-{2,}", "-", text)


def _make_game_slug(game: dict) -> str:
    """Build a semantic slug matching title order.
    Soccer/boxing/MMA: home-vs-away.  Other sports: away-vs-home."""
    home = _slugify(game.get("home", {}).get("name", "home"))
    away = _slugify(game.get("away", {}).get("name", "away"))
    sport = game.get("sport", "")
    home_first = sport in ("soccer", "boxing", "mma")
    first = home if home_first else away
    second = away if home_first else home
    # Parse date from ISO string (e.g. '2026-08-11T22:00Z')
    raw_date = game.get("date", "")
    try:
        dt = datetime.fromisoformat(raw_date.replace("Z", "+00:00"))
        date_str = dt.astimezone(TZ_MX).strftime("%Y-%m-%d")
    except Exception:
        date_str = datetime.now(TZ_MX).strftime("%Y-%m-%d")
    return f"{first}-vs-{second}-{date_str}"


def _url_partido_proximo(u: dict, sport: str = "") -> str:
    """URL de la ficha de un partido que AÚN NO SE JUEGA.

    Por qué existe. Hasta el 07/11/2026 las fichas de /partido/ eran páginas
    huérfanas hasta la mañana del partido: no las enlazaba nadie y no estaban
    en ningún sitemap. Medido en Search Console, cohorte del domingo 1 nov
    (~50 fichas, 28 días de ventana):

        31 oct (víspera)      4 impresiones
        1 nov  (el partido)   1.123
        2 nov                 369
        3 nov                 209
        4 nov                 174

    La demanda de "dónde ver X vs Y" está la víspera y la mañana del partido,
    y la víspera Google no tenía la página. La cohorte del lunes 2 nov, que
    era NBA y ligas menores, hizo 38 impresiones y CERO clics en toda su vida.

    `upcoming_games` trae el rival en plano (`home` y `away` son cadenas, no
    diccionarios con `name`), así que hay que adaptarlo antes de pasarlo por
    _make_game_slug. La fecha viene en `date` por la vía de ESPN y en
    `date_utc` por la vía de la base; se aceptan las dos.

    El deporte NO es decorativo: _make_game_slug ordena home-vs-away en
    fútbol, boxeo y MMA, y away-vs-home en el resto. Si se pierde, la mitad
    de los enlaces apuntarían al orden contrario y comerían un 301 cada uno.
    """
    home = (u.get("home") or "").strip()
    away = (u.get("away") or "").strip()
    fecha = u.get("date") or u.get("date_utc") or ""
    if not home or not away or not fecha:
        return ""
    if "TBD" in (home, away):
        return ""
    return "/partido/" + _make_game_slug({
        "home": {"name": home},
        "away": {"name": away},
        "date": str(fecha),
        "sport": sport or u.get("sport", ""),
    })


def _game_url(game: dict) -> str:
    """Full path for a game: /partido/america-vs-cruz-azul-2026-08-11.
    UFC y F1 tienen página de evento propia (cartelera/sesiones): /evento/{slug}."""
    if game.get("event_slug") and game.get("sport") in ("mma", "racing"):
        return f"/evento/{game['event_slug']}"
    return f"/partido/{_make_game_slug(game)}"


# Register Jinja2 filters
templates.env.filters["game_url"] = _game_url
templates.env.globals["game_url"] = _game_url


def _dato(valor):
    """El valor, o '—' cuando de verdad no hay dato.

    Las tablas de posiciones usaban `{{ row.losses or '-' }}`, y en Jinja —como
    en Python— el 0 es falso. O sea que un equipo invicto aparecía con un guión
    en la columna de derrotas, que se lee como "no sabemos", cuando el dato es
    justamente que no ha perdido ninguno. Lo vimos hoy en la tabla de la LVBP:
    Tiburones 2-0 se pintaba "2 derrotas: —".

    Hay tres formas distintas de "no hay dato" y las tres tienen que acabar en
    guión: la clave ausente (Undefined de Jinja), None, y la cadena vacía que
    manda statsapi en varios campos. El cero no es ninguna de las tres.
    """
    from jinja2 import Undefined
    if isinstance(valor, Undefined) or valor is None:
        return "—"
    if isinstance(valor, str) and not valor.strip():
        return "—"
    return valor


templates.env.filters["dato"] = _dato


_MESES_CORTO = ("ene", "feb", "mar", "abr", "may", "jun",
                "jul", "ago", "sep", "oct", "nov", "dic")


def _fecha_corta(ymd):
    """'20251221' → '21 dic 2025'.

    La columna game_date se guarda como YYYYMMDD y el historial del clásico la
    imprimía tal cual: se leía "20251221" en pantalla y "desde el 20250412" en
    la nota de procedencia.
    """
    s = str(ymd or "").strip()
    if len(s) != 8 or not s.isdigit():
        return s
    try:
        return f"{int(s[6:8])} {_MESES_CORTO[int(s[4:6]) - 1]} {s[0:4]}"
    except (IndexError, ValueError):
        return s


templates.env.filters["fecha_corta"] = _fecha_corta

# ── hreflang tags for LATAM + Spain geo-targeting ──────────────
HREFLANG_LOCALES = ["es-MX", "es-US", "es-AR", "es-CO", "es-CL", "es-PE", "es-EC", "es-VE", "es-PA", "es-DO", "es-ES"]


def _hreflang_tags(request_url: str) -> str:
    """Generate hreflang link tags for all target countries.

    All tags point to the same URL because DondeVer is a single-language
    site that covers channels for MX, USA, LATAM and Spain.  This tells
    Google the page is relevant in every listed market.
    """
    from markupsafe import Markup
    # Build canonical URL (strip query params, force https)
    from urllib.parse import urlparse
    parsed = urlparse(str(request_url))
    canonical = f"{APP_URL}{parsed.path}"
    if canonical.endswith("/") and canonical != f"{APP_URL}/":
        canonical = canonical.rstrip("/")

    tags = []
    for locale in HREFLANG_LOCALES:
        tags.append(f'<link rel="alternate" hreflang="{locale}" href="{canonical}">')
    tags.append(f'<link rel="alternate" hreflang="es" href="{canonical}">')
    tags.append(f'<link rel="alternate" hreflang="x-default" href="{canonical}">')
    return Markup("\n    ".join(tags))


templates.env.globals["hreflang_tags"] = _hreflang_tags


# ── Cuándo se actualizó esta página ───────────────────────────────────────
#
# POR QUÉ. La guía oficial de Google para funciones de IA generativa pide, con
# estas palabras, "actualiza las páginas cuando la información cambie". Este
# sitio cambia los horarios y los canales cada día y no lo decía en ninguna
# parte: medido el 29/12/2026, `dateModified` aparecía CERO veces en las 50
# plantillas. Lo único con fecha era el "© 2026" del pie.
#
# Y la IA ya nos lee: el informe de IA generativa de Search Console da 7,67 mil
# clics y 202 mil impresiones en tres meses, el 15 % de todos los clics de
# Google, con un CTR del 3,8 % frente al 1,8 % de los resultados normales.
#
# SOBRE LA CACHÉ, QUE AQUÍ IMPORTA. HTMLCacheMiddleware guarda el HTML por
# `fecha_mx|ruta|query` durante 300 s —o _TTL_LARGO en las ligas sin partidos—,
# así que la hora que se imprime es la del render, no la de la petición. Eso es
# correcto y es justo lo que queremos: la hora dice cuándo se generó ESTE
# contenido. Nunca va hacia delante; como mucho se queda corta, y cuando se
# queda corta es porque la página de verdad no ha cambiado.
#
# Se registra como global de Jinja en vez de pasarlo por el contexto de cada
# ruta: son más de cuarenta rutas y meterlo una por una es la forma segura de
# que a la quinta se olvide.
_MESES_CORTOS = ("ene", "feb", "mar", "abr", "may", "jun",
                 "jul", "ago", "sep", "oct", "nov", "dic")


def _actualizado() -> dict:
    """{'iso': ..., 'humano': ...} con la hora de México, para dateModified."""
    ahora = datetime.now(TZ_MX)
    return {
        "iso": ahora.isoformat(timespec="seconds"),
        "humano": (f"{ahora.day} {_MESES_CORTOS[ahora.month - 1]} {ahora.year}, "
                   f"{ahora.strftime('%H:%M')} h CDMX"),
        "en": (f"{_MESES_CORTOS[ahora.month - 1].capitalize()} {ahora.day}, "
               f"{ahora.year} at {ahora.strftime('%H:%M')} Mexico City time"),
    }


templates.env.globals["actualizado"] = _actualizado


# ── Free channels & Interest scoring ─────────────────────
# ── Free channels by country ──────────────────────────────────────────
# MX: TV abierta en México (Canal 5, Azteca 7, etc.)
# US: broadcast networks + Spanish-language OTA in the US
FREE_CHANNELS_MX = {
    "canal 5", "azteca 7", "las estrellas", "azteca uno", "azteca deportes",
    "tv azteca", "nu9ve", "canal 5 nu9ve", "canal once", "canal 22",
    "pluto tv",
    # "canal 9" faltaba. Estaba "nu9ve", que es el nombre comercial nuevo, pero
    # el canal se sigue llamando Canal 9 en todas las parrillas (GatoTV lo
    # titula "Canal 9 de México (XEQ-TDT)", de Televisa) y así lo nombran las
    # notas de MLB. Es TV abierta y lleva juegos de MLB del acuerdo
    # TelevisaUnivision 2026-2028, así que debe contar para "Gratis hoy".
    "canal 9",
}
# Prefixes for MX — match "ViX (free)" or "YouTube (official)" etc.
FREE_PREFIXES_MX = {"vix"}

FREE_CHANNELS_US = {
    "nbc", "cbs", "abc", "fox", "the cw",
    "univision", "unimás", "telemundo",
    "pluto tv",
}
FREE_PREFIXES_US = {"vix"}

FREE_CHANNELS_VE = {
    "televen", "rctv", "pluto tv",
    # Señal abierta en Venezuela, y las cuatro transmiten LVBP. Sin esto, el
    # filtro "Gratis hoy" no encontraba un solo juego de béisbol venezolano.
    "venevisión", "venevision", "tves", "canal i", "meridiano tv", "meridiano",
}
FREE_PREFIXES_VE = set()

FREE_CHANNELS_DO = {
    "teleantillas", "coral 39", "digital 15", "vtv canal 32",
    "teleuniverso", "telenord", "cdn deportes",
}
FREE_PREFIXES_DO = set()

FREE_CHANNELS_PA = {
    "tvn panamá", "tvn", "tvmax", "rpc", "pluto tv",
}
FREE_PREFIXES_PA = set()

# España. Lo verificado el 22/09/2026: la ACB emite UN partido por jornada en
# abierto por Teledeporte, y las autonomicas (TV3, TVG, Aragon TV, EITB) pasan
# otro los domingos por la manana, con acuerdo hasta 2027-28. El futbol de
# LaLiga NO se emite en abierto, asi que Movistar, Orange, DAZN y Vodafone se
# quedan fuera de esta lista a proposito.
FREE_CHANNELS_ES = {
    "teledeporte", "tdp", "rtve", "la 1", "tve", "tve 1",
    "tv3", "tvg", "aragón tv", "aragon tv", "eitb", "etb", "etb 1", "etb 2",
}
FREE_PREFIXES_ES = set()

_LEAGUE_TIER = {
    "liga-mx": 30, "nfl": 30, "champions": 30, "copa-del-mundo": 30,
    "premier-league": 25, "la-liga": 25, "nba": 25, "serie-a": 25,
    "bundesliga": 20, "ligue-1": 20, "mlb": 20, "mls": 20,
    "liga-argentina": 20, "copa-libertadores": 20,
    "copa-mx": 15, "liga-expansion": 15, "eredivisie": 15,
    "liga-portuguesa": 15, "fa-cup": 15, "copa-del-rey": 15,
    "leagues-cup": 15, "euro": 30, "concacaf-champions": 15,
}

DERBIES = [
    ({"america", "chivas"}, 25),
    ({"america", "cruz azul"}, 25),
    ({"pumas", "america"}, 20),
    ({"monterrey", "tigres"}, 25),
    ({"real madrid", "barcelona"}, 25),
    ({"real madrid", "atletico"}, 20),
    ({"liverpool", "manchester"}, 20),
    ({"arsenal", "tottenham"}, 20),
    ({"boca", "river"}, 25),
    ({"yankees", "red sox"}, 20),
    ({"dodgers", "giants"}, 15),
    ({"cowboys", "eagles"}, 20),
    ({"packers", "bears"}, 15),
    ({"lakers", "celtics"}, 20),
    ({"inter miami", "la galaxy"}, 15),
    ({"santos", "leon"}, 15),
    ({"atlas", "chivas"}, 20),
    ({"milan", "inter"}, 20),
    ({"man city", "manchester united"}, 20),
]


def _is_free_broadcast(channel_name: str, country: str = "MX") -> bool:
    """Check if a channel is free OTA in the given country."""
    c = channel_name.lower().strip()
    if not c:
        return False
    # El canal oficial de la LVBP en YouTube es el ÚNICO emisor del sitio que
    # es gratis en todos los países a la vez, así que va antes del mapa por
    # país y no dentro de él. Verificado el 10/11/2026: los lunes publica el
    # partido completo, en abierto y sin bloqueo geográfico.
    #
    # Esto es justo lo que busca el tráfico de LVBP: seis de sus diez
    # consultas principales llevan la palabra "gratis" y ninguna menciona un
    # país. Ver _marcar_lvbp_lunes en sports_api.
    if "mastercard lvbp" in c:
        return True
    _FREE_MAP = {
        "US": (FREE_CHANNELS_US, FREE_PREFIXES_US),
        "VE": (FREE_CHANNELS_VE, FREE_PREFIXES_VE),
        "DO": (FREE_CHANNELS_DO, FREE_PREFIXES_DO),
        "PA": (FREE_CHANNELS_PA, FREE_PREFIXES_PA),
        "ES": (FREE_CHANNELS_ES, FREE_PREFIXES_ES),
    }
    channels, prefixes = _FREE_MAP.get(country, (FREE_CHANNELS_MX, FREE_PREFIXES_MX))
    # Exact match
    if c in channels:
        return True
    # Prefix match (e.g. "vix" matches "vix free", "vix premium" should NOT)
    for pfx in prefixes:
        if c.startswith(pfx) and ("premium" not in c and "plus" not in c and "+" not in c):
            return True
    return False


def score_game_interest(game: dict) -> int:
    """Score a game 0-100 for the 'must watch' section."""
    score = 0
    league_slug = game.get("league_slug", "")
    home_name = game.get("home", {}).get("name", "").lower()
    away_name = game.get("away", {}).get("name", "").lower()

    # 1. League tier (0-30)
    score += _LEAGUE_TIER.get(league_slug, 10)

    # 2. Rivalry detection (0-25)
    for teams, bonus in DERBIES:
        team_list = list(teams)
        if ((team_list[0] in home_name or team_list[0] in away_name) and
                (team_list[1] in home_name or team_list[1] in away_name)):
            score += bonus
            break

    # 3. Free TV bonus (0-15)
    broadcasts = game.get("broadcasts", [])
    if any(_is_free_broadcast(_nombre_canal(b)) for b in broadcasts):
        score += 15

    # 4. Has odds (0-5)
    if game.get("odds"):
        score += 5

    # 5. Prime time MX (0-10)
    raw_date = game.get("date", "")
    try:
        dt = datetime.fromisoformat(raw_date.replace("Z", "+00:00")).astimezone(TZ_MX)
        hour = dt.hour
        if 18 <= hour <= 22:
            score += 10
        elif 12 <= hour < 18:
            score += 5
    except Exception:
        pass

    # 6. Close game bonus (0-10)
    odds = game.get("odds")
    if odds:
        try:
            home_ml = float(odds.get("home", 0))
            away_ml = float(odds.get("away", 0))
            if home_ml and away_ml:
                # Convert American odds to implied probability
                def _implied(ml):
                    ml = float(ml)
                    if ml > 0:
                        return 100 / (ml + 100)
                    else:
                        return abs(ml) / (abs(ml) + 100)
                p_home = _implied(home_ml)
                p_away = _implied(away_ml)
                fav_prob = max(p_home, p_away)
                if fav_prob < 0.60:
                    score += 10
                elif fav_prob < 0.65:
                    score += 5
        except (ValueError, TypeError):
            pass

    # 7. Live game bonus (0-5)
    if game.get("status", {}).get("state") == "in":
        score += 5

    return min(score, 100)


# ── Google Analytics middleware ──────────────────────────
from starlette.middleware.base import BaseHTTPMiddleware


class GAInjectMiddleware(BaseHTTPMiddleware):
    """Inject Google Analytics 4 and Microsoft Clarity snippets into every HTML response.
    Activated per-tool when env vars are set:
      - GA_MEASUREMENT_ID (format: G-XXXXXXXXXX) for GA4
      - CLARITY_PROJECT_ID (format: lowercase alphanumeric) for Microsoft Clarity
    """

    async def dispatch(self, request, call_next):
        response = await call_next(request)
        ga_id = os.getenv("GA_MEASUREMENT_ID", "").strip()
        gads_id = os.getenv("GOOGLE_ADS_ID", "").strip()  # format: AW-XXXXXXXXXXX
        clarity_id = os.getenv("CLARITY_PROJECT_ID", "").strip()
        gtm_id = os.getenv("GTM_CONTAINER_ID", "").strip()
        adsense_id = os.getenv("ADSENSE_PUB_ID", "").strip()  # format: ca-pub-XXXXXXXXXXXXXXXX
        onesignal_id = os.getenv("ONESIGNAL_APP_ID", "").strip()
        monetag_zone = os.getenv("MONETAG_ZONE_ID", "").strip()
        if not ga_id and not clarity_id and not gtm_id and not gads_id and not adsense_id and not onesignal_id and not monetag_zone:
            return response

        ctype = response.headers.get("content-type", "")
        if "text/html" not in ctype:
            return response

        try:
            body = b""
            async for chunk in response.body_iterator:
                body += chunk

            snippet = ""
            # ── Reparto A/B, lo PRIMERO de todo ──
            #
            # Va antes que GTM, GA4, Clarity y AdSense porque tiene que pintar
            # el atributo en <html> antes del primer renderizado: si llegara
            # después, la rama B vería un destello de la rama A.
            #
            # Con AB_ACTIVO=0 y AB_PORCENTAJE=0 (los valores por defecto) esto
            # devuelve cadena vacía y no añade ni un byte. Ver ab.py.
            try:
                import ab as _ab
                snippet += _ab.fragmento()
                snippet += _ab.hoja_de_estilos()
            except Exception as e:  # el experimento jamás puede tumbar el sitio
                logger.warning("ab: no disponible: %s", e)
            if gtm_id:
                snippet += (
                    f'<!-- Google Tag Manager -->\n'
                    f'<script>(function(w,d,s,l,i){{w[l]=w[l]||[];w[l].push({{"gtm.start":\n'
                    f'new Date().getTime(),event:"gtm.js"}});var f=d.getElementsByTagName(s)[0],\n'
                    f'j=d.createElement(s),dl=l!="dataLayer"?"&l="+l:"";j.async=true;j.src=\n'
                    f'"https://www.googletagmanager.com/gtm.js?id="+i+dl;f.parentNode.insertBefore(j,f);\n'
                    f'}})(window,document,"script","dataLayer","{gtm_id}");</script>\n'
                    f'<!-- End Google Tag Manager -->\n'
                )
            if ga_id:
                snippet += (
                    f'<script async src="https://www.googletagmanager.com/gtag/js?id={ga_id}"></script>\n'
                    f'<script>\n'
                    f'  window.dataLayer = window.dataLayer || [];\n'
                    f'  function gtag(){{dataLayer.push(arguments);}}\n'
                    f'  gtag("js", new Date());\n'
                    # La variante va ANTES del config, y es crítico: es
                    # `gtag("config", ...)` quien dispara el page_view
                    # automático de GA4. Puesta después, el page_view inicial
                    # —que es LA unidad de medida del experimento, porque el
                    # criterio es RPM de página— salía sin rama asignada, y un
                    # visitante que rebotara sin generar un segundo evento se
                    # quedaba sin asignar del todo.
                    #
                    # Va como propiedad de USUARIO: GA4 no admite dimensiones
                    # de ámbito de sesión, y un visitante tiene que contar
                    # siempre en la misma rama. Vacío cuando el experimento
                    # está apagado. Ver ab.py.
                    + _variante_ga()
                    + f'  gtag("config", "{ga_id}", {{ anonymize_ip: true }});\n'
                    + (f'  gtag("config", "{gads_id}");\n' if gads_id else '')
                    + f'</script>\n'
                )
            if clarity_id:
                snippet += (
                    f'<script>\n'
                    f'  (function(c,l,a,r,i,t,y){{\n'
                    f'    c[a]=c[a]||function(){{(c[a].q=c[a].q||[]).push(arguments)}};\n'
                    f'    t=l.createElement(r);t.async=1;t.src="https://www.clarity.ms/tag/"+i;\n'
                    f'    y=l.getElementsByTagName(r)[0];y.parentNode.insertBefore(t,y);\n'
                    f'  }})(window, document, "clarity", "script", "{clarity_id}");\n'
                    f'</script>\n'
                )
            if adsense_id:
                snippet += (
                    f'<script async src="https://pagead2.googlesyndication.com/pagead/js/adsbygoogle.js?client={adsense_id}"\n'
                    f'     crossorigin="anonymous"></script>\n'
                    # ── Colapsar los bloques que AdSense no llena ──
                    #
                    # Medido en la portada el 07/10/2026, con los bloques ya
                    # sirviendo con data-ad-slot:
                    #
                    #   3 unidades, las tres data-ad-status="unfilled"
                    #   467 px de alto cada una (484 con su contenedor)
                    #   = 1,452 px en blanco de una página de 6,148 px
                    #
                    # AdSense marca el bloque como "unfilled" pero NO lo
                    # colapsa: el <ins> conserva el alto que reservó. El primer
                    # partido quedaba a 980 px del inicio, o sea una pantalla
                    # entera de nada en móvil antes de ver contenido.
                    #
                    # Va aquí y no en templates/_ad.html porque el macro se
                    # pinta hasta 3 veces por página: repetir el <style> sería
                    # repetir el CSS. El middleware lo inyecta una sola vez.
                    #
                    # ── Por qué ya NO hay JavaScript aquí ──
                    #
                    # Había un temporizador que a los 4 y 12 segundos recorría
                    # los bloques y ocultaba el que no tuviera data-ad-status ni
                    # iframe dentro. La idea era tapar los huecos de los que no
                    # se llenan. El efecto real era el contrario, y tardé tres
                    # intentos en verlo:
                    #
                    #   "sin data-ad-status" no significa "vacío", significa
                    #   "todavía trabajando".
                    #
                    # A los 4 segundos el bloque que aún no había respondido se
                    # quedaba en display:none. Y un <ins> dentro de un padre
                    # oculto mide 0 px de ancho, así que AdSense ya no puede
                    # llenarlo nunca: necesita un ancho para elegir formato. El
                    # script no tapaba huecos, los creaba. Medido el 16/10/2026
                    # en la portada en vivo: los tres bloques con status null,
                    # cero iframes, display:none, ancho 0.
                    #
                    # Queda sólo el CSS, que reacciona a lo que dice Google y no
                    # a un reloj: si AdSense responde "unfilled", el bloque se
                    # colapsa; si no ha respondido, se le deja en paz. Es además
                    # lo que recomienda Google para colapsar unidades vacías.
                    '<style>\n'
                    '  ins.adsbygoogle[data-ad-status="unfilled"] { display: none !important; }\n'
                    '  .dv-ad:has(ins.adsbygoogle[data-ad-status="unfilled"]) { display: none !important; }\n'
                    '</style>\n'
                )
            if onesignal_id:
                # ── Push: SIN popup automático, desde el 16/12/2026 ──
                #
                # `OneSignal.init({appId})` a secas deja activo el aviso
                # automático que trae OneSignal de fábrica. Visto en
                # producción ese día, en la portada: un recuadro
                # "Subscribe to our notifications for the latest news and
                # updates", EN INGLÉS, en un sitio en español, saltando solo
                # al cargar y tapando el logo. Y encima de la barra de
                # instalación y del botón "Instalar" de la cabecera: tres
                # peticiones nuestras antes de que el lector vea un partido.
                #
                # `autoPrompt: false` lo apaga. NO rompe nada: los botones
                # del sitio ("Avisarme de este partido", "Seguir") no usan
                # ese aviso, llaman a OS.Notifications.requestPermission()
                # directamente desde dvPush.enable() (static/dark-mode.js).
                # O sea, el permiso se pide cuando la persona lo pide, que
                # además es cuando lo concede.
                #
                # Los textos van en español por si algún día se vuelve a
                # mostrar desde el panel de OneSignal.
                snippet += (
                    f'<script src="https://cdn.onesignal.com/sdks/web/v16/OneSignalSDK.page.js" defer></script>\n'
                    f'<script>\n'
                    f'  window.OneSignalDeferred = window.OneSignalDeferred || [];\n'
                    f'  OneSignalDeferred.push(async function(OneSignal) {{\n'
                    f'    await OneSignal.init({{\n'
                    f'      appId: "{onesignal_id}",\n'
                    f'      promptOptions: {{\n'
                    f'        slidedown: {{\n'
                    f'          prompts: [{{\n'
                    f'            type: "push",\n'
                    f'            autoPrompt: false,\n'
                    f'            text: {{\n'
                    f'              actionMessage: "\\u00bfTe avisamos cuando empiece el partido?",\n'
                    f'              acceptButton: "S\\u00ed, av\\u00edsame",\n'
                    f'              cancelButton: "Ahora no"\n'
                    f'            }}\n'
                    f'          }}]\n'
                    f'        }}\n'
                    f'      }}\n'
                    f'    }});\n'
                    f'  }});\n'
                    f'</script>\n'
                )
            # Monetag SUSPENDED — degradaba UX y afectaba visitas
            # if monetag_zone:
            #     snippet += (
            #         f'<meta name="monetag" content="ce90bfedb944d0ac4754ee93708ed15d">\n'
            #         f'<script src="https://5gvci.com/act/files/tag.min.js?z=11479109" data-cfasync="false" async></script>\n'
            #         f'<script>(function(s){{s.dataset.zone="11481358",s.src="https://nap5k.com/tag.min.js"}})([document.documentElement, document.body].filter(Boolean).pop().appendChild(document.createElement("script")))</script>\n'
            #     )
            # ── Avisar a GA4 cuando la página servida es un error ──────────
            #
            # POR QUÉ, y es una lección del lunes 23/11/2026. Ese día todas las
            # páginas /canal/* devolvieron 503 durante horas y en Analytics no
            # se notó: la etiqueta de GA4 la inyecta este mismo middleware en
            # CUALQUIER respuesta HTML, también en las de error, así que esas
            # visitas se contaron como visitas normales. Resultado: el tráfico
            # parecía bajar un 24 % mientras los ingresos bajaban un 49 %, y
            # hubo que deducir la diferencia en vez de verla.
            #
            # Con esto, cada página de error manda su propio evento con la ruta
            # y el código. Así se pregunta directamente: "¿cuánta gente vio una
            # pantalla de error ayer, y en qué rutas?".
            #
            # Va en el middleware y no en 404.html a propósito: hay VEINTIÚN
            # sitios en este fichero que renderizan esa plantilla, con códigos
            # 404, 410 y 503. Aquí se cubren los veintiuno y los que vengan.
            #
            # dataLayer.push() funciona aunque GTM aún no haya cargado —la cola
            # se procesa después—, y el gtag va con reintentos porque el script
            # de GA4 es async y puede no estar listo cuando esto se ejecuta.
            if response.status_code >= 400:
                snippet += _evento_page_error(request.url.path, response.status_code)

            snippet = snippet.encode("utf-8")

            if b"</head>" in body:
                body = body.replace(b"</head>", snippet + b"</head>", 1)

            # Logo fijo arriba al hacer scroll en TODAS las páginas interiores (la portada ya lo tiene)
            _p = request.url.path
            _is_en = _p.startswith("/en/")
            if _p != "/" and not _p.startswith("/widget") and b"</body>" in body and b'id="sticky-brand"' not in body:
                sticky_css = (
                    '<style>.dv-sticky{position:fixed;top:0;left:0;right:0;z-index:150;background:linear-gradient(135deg,#0f172a 0%,#1e293b 100%);'
                    'border-bottom:1px solid rgba(255,255,255,.08);padding:.4rem 1rem;display:flex;align-items:center;justify-content:space-between;'
                    'transform:translateY(-100%);transition:transform .3s ease;box-shadow:0 2px 12px rgba(0,0,0,.3)}'
                    '.dv-sticky.visible{transform:translateY(0)}.dv-sticky img{height:30px;width:auto;display:block}'
                    '.dv-sticky a.h{color:#10b981;font-weight:800;font-size:.8rem;text-decoration:none}</style>'
                ).encode("utf-8")
                if b"</head>" in body:
                    body = body.replace(b"</head>", sticky_css + b"</head>", 1)
                sticky_html = (
                    '<div class="dv-sticky" id="dv-sticky"><a href="/" aria-label="DondeVer inicio"><img src="/static/logo-dondever-sm.png" alt="DondeVer.app"></a>'
                    '<span style="display:flex;align-items:center;gap:0.7rem;"><a class="h dv-sticky-app" href="/app" style="display:none;">&#128241; App</a>'
                    f'<a class="h" href="/">{"Home" if _is_en else "Inicio"} &rarr;</a></span></div>'
                    '<script>(function(){try{var m=/Mobi|Android|iPhone|iPad/i.test(navigator.userAgent);var st=window.matchMedia("(display-mode: standalone)").matches||navigator.standalone===true;'
                    'if(m&&!st){var a=document.querySelector(".dv-sticky-app");if(a)a.style.display="inline";}}catch(e){}})();</script>'
                    '<script>(function(){var b=document.getElementById("dv-sticky");if(!b)return;var h=document.querySelector(".header")||document.querySelector("header");'
                    'var t=h?(h.offsetTop+h.offsetHeight):80;var on=false;function f(){var y=window.scrollY||window.pageYOffset;'
                    'if(y>t&&!on){b.classList.add("visible");on=true}else if(y<=t&&on){b.classList.remove("visible");on=false}}'
                    'window.addEventListener("scroll",f,{passive:true});f();})();</script>'
                ).encode("utf-8")
                body = body.replace(b"</body>", sticky_html + b"</body>", 1)

            # Botón de contacto en el pie de TODAS las páginas (publicidad, ideas, opiniones).
            # En las páginas en inglés (/en/) va en inglés: si el usuario de EE.UU. ve texto en
            # español se va, que es justo el problema que estas páginas vienen a resolver.
            if b"</footer>" in body and not request.url.path.startswith(("/widget", "/contacto", "/publicidad")):
                _label = ('&#128172; Contact us &middot; advertising, ideas and feedback' if _is_en
                          else '&#128172; Cont&aacute;ctanos &middot; publicidad, ideas y opiniones')
                # Debajo del botón, un enlace de texto al media kit. Va aparte y
                # en pequeño a propósito: quien busca anunciarse quiere ver
                # cifras antes de escribir, pero al lector normal no le estorba
                # ni le quita espacio a los anuncios que ya están en la página.
                _kit = ('Media kit &middot; audience and figures' if _is_en
                        else 'Anúnciate aquí &middot; audiencia y cifras')
                contact_btn = (
                    '<p style="margin:0.6rem 0 0.2rem;"><a href="/contacto" style="display:inline-block;padding:0.45rem 0.95rem;'
                    'background:#10b981;color:#fff;border-radius:999px;font-weight:800;font-size:0.78rem;text-decoration:none;">'
                    f'{_label}</a></p>'
                    '<p style="margin:0.35rem 0 0.2rem;"><a href="/publicidad" rel="nofollow" '
                    'style="color:#94a3b8;font-size:0.72rem;text-decoration:none;">'
                    f'{_kit}</a></p>'
                ).encode("utf-8")
                body = body.replace(b"</footer>", contact_btn + b"</footer>", 1)

            # GTM also needs a <noscript> iframe right after <body>
            if gtm_id:
                gtm_noscript = (
                    f'\n<!-- Google Tag Manager (noscript) -->\n'
                    f'<noscript><iframe src="https://www.googletagmanager.com/ns.html?id={gtm_id}"\n'
                    f'height="0" width="0" style="display:none;visibility:hidden"></iframe></noscript>\n'
                    f'<!-- End Google Tag Manager (noscript) -->\n'
                ).encode("utf-8")
                # Match both <body> and <body ...> variants
                import re as _re
                body = _re.sub(
                    rb"(<body\b[^>]*>)",
                    lambda m: m.group(1) + gtm_noscript,
                    body, count=1, flags=_re.IGNORECASE,
                )

            from starlette.responses import Response
            # Strip content-length so Starlette recalculates
            headers = dict(response.headers)
            headers.pop("content-length", None)
            return Response(
                content=body,
                status_code=response.status_code,
                headers=headers,
                media_type=ctype,
            )
        except Exception as e:
            # ── Dos arreglos, y el primero evitaba servir el sitio EN BLANCO ──
            #
            # 1. Aquí había `logger = logging.getLogger("dondever")`. Era una
            #    asignación LOCAL, así que sombreaba el logger global en TODO
            #    el método, incluidas las líneas de más arriba. Mientras nadie
            #    leyera `logger` antes de este punto no pasaba nada; en cuanto
            #    se añadió un `logger.warning` arriba (el del módulo ab),
            #    cualquier fallo allí lanzaba UnboundLocalError, escapaba de su
            #    propio except y caía aquí.
            #
            # 2. Y aquí se devolvía `response` tal cual. Pero para llegar a
            #    este punto ya se ha consumido `response.body_iterator`, así
            #    que lo que se devolvía era un cuerpo VACÍO con un
            #    Content-Length de miles de bytes. Medido: 200 OK, 0 bytes, sin
            #    GA4, sin AdSense y sin un solo <ins>. Y HTMLCacheMiddleware,
            #    que va por fuera, lo cachea 300 s: arreglar el fallo de origen
            #    no arreglaba el sitio.
            #
            # Ahora se devuelve el cuerpo que SÍ se leyó. Si ni siquiera se
            # llegó a leer, se deja pasar la respuesta original, que en ese
            # caso todavía está intacta.
            logger.warning("GA inject failed: %s", e)
            try:
                if body:
                    from starlette.responses import Response as _Resp
                    _h = dict(response.headers)
                    _h.pop("content-length", None)
                    return _Resp(content=body, status_code=response.status_code,
                                 headers=_h, media_type=ctype)
            except Exception:
                pass
            return response


app.add_middleware(GAInjectMiddleware)


# ── Server-side HTML cache ────────────────────────────────
# GSC crawl stats: 4,020 ms avg response to Googlebot. Team/league/game pages
# do 8-12 upstream calls each. Cache the final rendered HTML (post-GA-inject)
# for a few minutes. Stored zlib-compressed (~15 KB/page → ~12 MB for 800 pages).
import zlib as _zlib
from cachetools import TTLCache as _TTLCache

from time import monotonic as _mono

_HTML_CACHE = _TTLCache(maxsize=800, ttl=300)

# Caché largo para páginas sin nada que pase hoy.
#
# Medido en el panel de Render el 09/10/2026: el servicio tiene UN solo núcleo
# y la CPU pega en 100% cada pocos minutos durante todo el día. La memoria ni
# se acerca al límite (65% de 2 GB). Con un núcleo saturado, cinco peticiones
# simultáneas se encolan, pasan el tiempo de espera del proxy y Render contesta
# 520 — comprobado: 5 páginas en paralelo, 1 dio 520; 6 sin caché, 3 dieron 520.
# Esos son los 45 "Error de servidor (5xx)" que reporta Search Console, y los
# ve Googlebot, que rastrea en paralelo.
#
# El 90% del catálogo (423 equipos, 122 canales, 57 ligas) no tiene nada que
# mostrar la mayoría de los días: ni partido hoy, ni marcador que cambie. Esas
# páginas se re-renderizaban cada 5 minutos para producir HTML idéntico. Con 30
# minutos se hacen seis veces menos renders sin arriesgar un dato viejo, porque
# solo entran aquí las que la ruta declara "hoy no pasa nada" (cabecera
# x-dv-ttl mayor a 300). Las fichas con partido en vivo siguen con su TTL corto.
_HTML_CACHE_LARGO = _TTLCache(maxsize=1500, ttl=1800)
_TTL_LARGO = 1800

# La portada es la página más pesada (arma todas las ligas del día + momios) y
# era la única que no pasaba por el caché: /equipo/, /liga/, /partido/ y los hubs
# sí, pero "/" no estaba en ninguna de las dos listas, así que se renderizaba de
# cero en cada visita. Va en su propio caché porque necesita un TTL mucho más
# corto que los 300 s del resto: muestra marcadores y "hoy", y a los 5 minutos
# ya mentiría. Con 60 s el HTML puede quedar un minuto viejo, pero los
# marcadores en vivo se refrescan aparte desde /api/live-scores.
_HOME_CACHE = _TTLCache(maxsize=64, ttl=60)

# /sitemap-partidos.xml, 6 horas. No es un lujo: desde el 07/11/2026 ese
# sitemap recorre 8 fechas (hoy + 7 días) y cada fecha son ~150 peticiones
# salientes entre ESPN y TheSportsDB. Sin caché, cada visita de Googlebot
# dispararía ~1.200. Y esa ruta NO pasa por el caché de HTML de abajo, que
# solo mira _HTML_CACHE_PREFIXES, _HTML_CACHE_HUBS y la portada.
# Ver el docstring de sitemap_partidos para el detalle.
_SITEMAP_PARTIDOS_CACHE = _TTLCache(maxsize=2, ttl=21600)

# La portada de OTRO día vive aparte, y mucho más tiempo.
#
# Medido en producción el 26/09/2026: la portada de hoy responde en 135-250 ms,
# pero picarle a otro día tarda 3,700-4,000 ms. La segunda vez que se pide ese
# mismo día baja a 163 ms. O sea: el caché funciona, pero con 60 s de vida y
# casi nadie pidiendo el mismo día dos veces en ese minuto, prácticamente todos
# los clics caen en reconstruir la página entera.
#
# Y 60 s ahí no protege de nada: la parrilla del sábado que viene no cambia
# cada minuto. Los 60 s existen porque la portada de HOY muestra marcadores en
# vivo. Otro día no tiene marcadores que envejezcan.
#
# Media hora es conservador a propósito: deja margen para que un canal se
# confirme o un horario se mueva, y aun así convierte los 3.7 s en 163 ms para
# todos menos el primero. Ocupa poco: unos 35 KB comprimidos por día, 48 días
# como mucho — menos de 2 MB, que en un contenedor de 512 MB no es nada.
_HOME_OTRO_DIA_CACHE = _TTLCache(maxsize=48, ttl=1800)


def _es_portada_de_otro_dia(request) -> bool:
    """¿Es la portada pidiendo un día que no es hoy en México?

    Se compara contra hoy en hora de México porque es la zona en que el sitio
    decide qué es "hoy". Si el parámetro viene raro, se contesta que no: ante
    la duda, el caché corto, que es el que nunca miente.
    """
    dia = request.query_params.get("date")
    if not dia:
        return False
    # Tiene que ser una fecha de verdad. Si viene basura, la ruta acaba
    # mostrando HOY, y guardar eso media hora congelaría los marcadores en
    # vivo. Ante la duda, caché corto: el que nunca miente.
    try:
        datetime.strptime(dia, "%Y-%m-%d")
    except ValueError:
        return False
    return dia != datetime.now(TZ_MX).strftime("%Y-%m-%d")


# "/clasico/" se añadió el 20/11/2026, y faltaba desde que existen esas páginas:
# se crearon después de esta lista y nadie volvió aquí. No estaban excluidas a
# propósito; simplemente no se actualizó el prefijo.
#
# El precio, medido contra producción con fetch cronometrado:
#
#   /clasico/real-madrid-vs-barcelona   5.685 ms
#   /clasico/boca-vs-river              6.512 ms
#   /clasico/cowboys-vs-eagles          6.034 ms
#   /clasico/america-vs-chivas          3.995 ms y 4.969 ms la SEGUNDA vez
#
# frente a 120-260 ms de todo lo demás en su segunda petición. Y Googlebot
# reporta 4,37 s de media para el sitio entero con el aviso "el host tuvo
# problemas", que es lo que le hace bajar el ritmo de rastreo.
#
# Por qué la segunda no era más rápida, que era lo raro: clasico_page pedía
# get_upcoming_league_games(days=120) —el único sitio del código que pasaba de
# 14 días— y eso son 120 fechas contra ESPN, mientras que el _cache de
# scoreboards es un TTLCache(maxsize=64). Una sola visita desbordaba esa caché
# mientras se ejecutaba y se expulsaba a sí misma. Subir los 64 está descartado
# a propósito por memoria (ver el comentario en sports_api.py).
#
# Esa ventana se recortó a 30 días el mismo día (ver clasico_page), así que
# ahora hay dos arreglos y cada uno cubre lo que el otro no: la ventana corta
# abarata la PRIMERA visita —que es la que ve Googlebot, porque rastrea cada
# clásico muy de tarde en tarde y con 300 s de TTL siempre lo encuentra frío—
# y esta caché quita todas las demás, que son las de las personas.
_HTML_CACHE_PREFIXES = ("/equipo/", "/liga/", "/partido/", "/evento/", "/canal/", "/donde-ver/",
                        "/guia/", "/resultado/", "/resultados/", "/donde-ver-en-", "/equipos",
                        "/widget/", "/clasico/")
_HTML_CACHE_HUBS = {"/resultados", "/playoffs-mlb", "/gratis-hoy", "/pronosticos-hoy", "/futbol-hoy",
                    "/futbol-americano-hoy", "/basquetbol-hoy", "/beisbol-hoy", "/hockey-hoy",
                    "/streaming", "/casinos", "/clasicos"}


try:
    import memoria as _memoria
except Exception:  # pragma: no cover - el vigía nunca debe tumbar el sitio
    _memoria = None


class _ParridaInnecesaria(Exception):
    """Salir del bloque de parrillas de TV sin pedir nada.

    Es una señal, no un error: el partido ya terminó y buscar en qué canal lo
    dieron no le sirve a nadie. Existe como excepción y no como un `if` porque
    el bloque que envuelve son 120 líneas y meterlas todas un nivel adentro
    sería un diff enorme para una condición de una línea. Ver el comentario
    largo en la ruta de /partido/ para el porqué (fechas de 2025 en el log).
    """


def _variante_ga() -> str:
    """Línea de GA4 con la variante del A/B. Vacía si no hay experimento.

    Envuelto aquí y no en línea porque va dentro de una f-string larga y un
    try/except no cabe ahí. Un fallo del módulo no puede dejar al sitio sin
    analítica.
    """
    try:
        import ab as _ab
        return _ab.propiedad_ga()
    except ImportError:
        # El único caso esperado: el módulo no está. Silencio.
        return ""
    except Exception as e:
        # Cualquier otra cosa es un error de programación. Si se traga en
        # silencio, GA4 se queda sin `variante` durante todo el experimento y
        # la única señal son informes vacíos, semanas después y con el tráfico
        # ya quemado.
        logger.warning("ab: no se pudo adjuntar la variante a GA4: %s", e)
        return ""


class HTMLCacheMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        path = request.url.path
        # El vigía de memoria va aquí, en el middleware que ya pasa por TODAS
        # las peticiones, para no añadir otra capa. Ver memoria.py: en el caso
        # normal es leer /proc/self/status y comparar un número; solo escribe
        # cuando la memoria marca un máximo nuevo de 50 MB en 50 MB.
        if _memoria is not None:
            try:
                _memoria.revisar(path)
            except Exception:
                pass
        is_home = path == "/"
        cacheable = (
            request.method == "GET"
            and (is_home or path.startswith(_HTML_CACHE_PREFIXES) or path in _HTML_CACHE_HUBS
                 or path.startswith("/sitemap"))
            and "nocache" not in request.query_params
            and "token" not in request.query_params
            # ?dv= es la herramienta para revisar a mano la rama del
            # experimento. El HTML que devuelve es idéntico al de la URL sin
            # parámetro, pero la clave de caché incluye el query, así que
            # ?dv=a, ?dv=b y ?dv=b&x=1 creaban entradas duplicadas de la MISMA
            # página. _HTML_CACHE es de 800 para un catálogo de 606 equipos,
            # 39 canales y 70 ligas: ya va justo, y duplicar expulsa páginas
            # reales.
            and "dv" not in request.query_params
        )
        if not cacheable:
            return await call_next(request)

        if is_home:
            store = (_HOME_OTRO_DIA_CACHE if _es_portada_de_otro_dia(request)
                     else _HOME_CACHE)
        else:
            store = _HTML_CACHE
        # La FECHA de México entra en la clave. Sin ella, un render de un día
        # puede servirse al día siguiente, y lo medimos dos veces el 02/12/2026:
        #
        #  1. /equipo/navegantes-del-magallanes devolvía el render de "martes 1
        #     de diciembre" a las 09:33 hora de México del día 2. Más de nueve
        #     horas de desfase con un TTL de 30 minutos. La misma URL con ?z=
        #     devolvía la de hoy.
        #  2. El fragmento de /canal/ivc en Google decía "Hoy IVC no tiene
        #     partidos en nuestra programación" el mismo día que la página,
        #     pedida en ese momento, listaba 2 partidos.
        #
        # El segundo es el que cuesta dinero: en "ivc en vivo" —1.040
        # impresiones y posición 9,1— la intención es "¿hay algo hoy?", y el
        # resultado contesta que no justo cuando sí. Nadie pulsa eso.
        #
        # No sé la causa raíz y esto no la busca: es una barrera. Con la fecha
        # en la clave, un render de otro día natural no se puede servir, venga
        # el fallo de donde venga. No crece la memoria: el maxsize no cambia y
        # las entradas del día anterior caducan solas por TTL.
        _dia_mx = datetime.now(TZ_MX).strftime("%Y%m%d")
        key = (_dia_mx + "|" + path
               + ("?" + str(request.query_params) if request.query_params else ""))
        hit = store.get(key)
        # Si no está en el caché normal, puede estar en el largo (páginas sin
        # nada hoy). Se mira después para que una entrada fresca del normal
        # siempre gane.
        if hit is None and not is_home:
            hit = _HTML_CACHE_LARGO.get(key)
            if hit is not None:
                store = _HTML_CACHE_LARGO
        if hit is not None and len(hit) == 3 and hit[2] is not None and _mono() > hit[2]:
            # Venció antes que su TTL normal: es una ficha de un partido en vivo.
            # Se reporto que la portada iba en la alta de la 9a y la ficha en la
            # baja de la 8a. La portada se cachea 60 s y la ficha 300 s, asi que
            # la ficha podia ir cuatro minutos atras. En deportes eso destruye la
            # confianza en todo el sitio, no solo en esa pagina.
            hit = None
        if hit is not None:
            body, ctype = hit[0], hit[1]
            # La portada conserva su propio Cache-Control (90 s) para no
            # contradecir lo que ya manda la ruta.
            _cc = ("public, max-age=90, s-maxage=90" if is_home
                   else "public, max-age=120, s-maxage=300")
            if len(hit) == 3 and hit[2] is not None:
                _cc = "public, max-age=15, s-maxage=15"
            _h = {"X-Cache": "HIT", "Cache-Control": _cc, "Vary": "Accept-Encoding"}
            if path.startswith("/widget/"):
                _h["Content-Security-Policy"] = "frame-ancestors *"  # embebible en otros sitios
            return Response(content=_zlib.decompress(body), status_code=200, media_type=ctype, headers=_h)

        response = await call_next(request)
        ctype = response.headers.get("content-type", "")
        if response.status_code != 200 or not ("text/html" in ctype or "xml" in ctype):
            return response
        try:
            body = b""
            async for chunk in response.body_iterator:
                body += chunk
            # La ruta puede pedir un vencimiento más corto que el TTL del caché
            # (cabecera x-dv-ttl). Lo usan las fichas de partidos en vivo o a
            # punto de empezar: ahí 300 s de HTML viejo es una mentira.
            _ttl_corto = None
            _destino = store
            _no_guardar = False
            try:
                _v = int(response.headers.get("x-dv-ttl") or 0)
                # NEGATIVO = no guardar. La ruta ha visto que le falta un dato
                # y prefiere que el siguiente visitante vuelva a pedirlo antes
                # que heredar el hueco durante cinco minutos.
                #
                # Visto en producción el 27/11/2026 en /liga/asobal: el primer
                # render tras el despliegue pilló a TheSportsDB devolviendo
                # vacío en eventsnextleague, y la página se quedó sin "Próxima
                # jornada". Pidiéndola sin caché salían las 12 filas.
                #
                # fetch_sportsdb_next_events ya se protege de cachear listas
                # vacías —se arregló en su día para /liga/futve— pero este
                # caché guarda el HTML ya montado y no mira de qué está hecho.
                # Era el mismo fallo un piso más arriba.
                if _v < 0:
                    _no_guardar = True
                elif 0 < _v <= 300:
                    _ttl_corto = _mono() + _v
                elif _v > 300 and not is_home:
                    # La ruta declara que hoy no pasa nada en esta página.
                    # Se guarda en el caché largo y SIN vencimiento propio: el
                    # TTL del store manda. Un hit[2] con valor haría que la
                    # comprobación de arriba la tirara antes de tiempo.
                    _destino = _HTML_CACHE_LARGO
            except (TypeError, ValueError):
                pass
            if not _no_guardar:
                _destino[key] = (_zlib.compress(body, 6), ctype, _ttl_corto)
            headers = dict(response.headers)
            headers.pop("content-length", None)
            headers.pop("x-dv-ttl", None)
            headers["X-Cache"] = "SKIP" if _no_guardar else "MISS"
            if _no_guardar:
                # Y que tampoco lo guarde Cloudflare ni el navegador: si la
                # respuesta está incompleta, cachearla fuera es el mismo
                # problema en otra capa.
                headers["cache-control"] = "no-store"
            if _ttl_corto is not None:
                headers["cache-control"] = "public, max-age=15, s-maxage=15"
            # dict(response.headers) trae las claves en minúscula, así que un
            # setdefault("Cache-Control", …) no encontraba el valor que ya había
            # puesto la ruta y añadía un SEGUNDO Cache-Control. La portada salía
            # con "max-age=90, s-maxage=90, public, max-age=120, s-maxage=300".
            headers.setdefault("cache-control", "public, max-age=120, s-maxage=300")
            return Response(content=body, status_code=200, headers=headers, media_type=ctype)
        except Exception as e:
            logging.getLogger("dondever").warning(f"HTML cache failed: {e}")
            return response


app.add_middleware(HTMLCacheMiddleware)  # outermost: caches the final (GA-injected) HTML


# ── Template helpers ─────────────────────────────────────
def _hora_segun_zona(dt) -> str:
    """La hora escrita como se escribe en el sitio al que pertenece la zona.

    UNA SOLA FUENTE PARA ESTO, Y HAY MOTIVO. El 15/11/2026 se arregló que los
    títulos de las ligas españolas salieran en hora peninsular, y se cambió el
    formato a 24 h en format_mx_day_time. El 18/11 apareció en producción esto,
    en tres de las siete páginas más vistas del día:

        "Dónde ver Reus Fc Reddis vs Barakaldo hoy: 8:30 PM ES"
        "Dónde ver Portugalete vs Real Unión Irun hoy: 7:00 PM ES"

    El huso estaba bien —la sigla ES lo prueba— y la hora escrita como no la
    escribe nadie en España. ¿Por qué? Porque la regla se había puesto en UNA
    función y había TRES que formatean hora: format_mx_day_time (el próximo
    partido), format_mx_time (el partido de HOY) y _fmt_local (los horarios por
    país). Se arregló la primera, y el test comprobaba justamente esa rama.

    Con el helper, añadir un país con reloj de 24 h es tocar este diccionario y
    nada más. Si mañana entra Portugal o Italia, no hay tres sitios que
    recordar.
    """
    _zona = str(getattr(dt.tzinfo, "key", "") or "")
    if _zona in _ZONAS_24H:
        # Sin recortar el cero: en 24 h "09:30" se escribe así, y sobre todo
        # un .lstrip("0") aplicado fuera convertiría "00:30" en ":30". Varios
        # sitios que llaman a format_mx_time hacen ese lstrip, así que el cero
        # de la medianoche se protege aquí y no en cada uno.
        return dt.strftime("%H:%M")
    # El de 12 h sí: "01:30 PM" se lee "1:30 PM". Se recorta aquí para que los
    # que llaman no tengan que acordarse.
    return dt.strftime("%I:%M %p").lstrip("0")


# Zonas donde la hora se escribe en 24 h. España por ahora; México, EE.UU. y
# toda Latinoamérica usan el reloj de 12 h, así que el default sirve.
_ZONAS_24H = {"Europe/Madrid"}


def format_mx_time(iso_date: str, tz=None) -> str:
    """Hora local; México por defecto. Ver format_mx_day_time para el porqué de `tz`."""
    try:
        dt = datetime.fromisoformat(iso_date.replace("Z", "+00:00"))
        mx = dt.astimezone(tz or TZ_MX)
        return _hora_segun_zona(mx)
    except Exception:
        return ""


_DAYS_ES_FMT = ["Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo"]
_MONTHS_ES = ["", "Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio",
              "Julio", "Agosto", "Septiembre", "Octubre", "Noviembre", "Diciembre"]


_DAYS_ES_SHORT = ["lun", "mar", "mié", "jue", "vie", "sáb", "dom"]
_MONTHS_ES_SHORT = ["ene", "feb", "mar", "abr", "may", "jun",
                    "jul", "ago", "sep", "oct", "nov", "dic"]


def format_date_es(dt) -> str:
    """'Lunes 10 de Agosto, 2026' — fully Spanish date display."""
    return f"{_DAYS_ES_FMT[dt.weekday()]} {dt.day} de {_MONTHS_ES[dt.month]}, {dt.year}"


def format_mx_day_time(iso_date: str, tz=None) -> str:
    """'Domingo 26 · 7:20 PM', y con el MES cuando la fecha no es de esta semana.

    `tz` por defecto es México, que es el mercado principal. Se pasa otra zona
    en las ligas cuyo público no está en México: en la LVBP y la FUTVE el que
    busca está en Venezuela (3.500 usuarios/30d, +300 %), y un partido a las
    7:00 PM de Caracas se anunciaba como "5:00 PM" porque el título siempre
    hablaba hora de México.

    Por qué lleva el mes condicional. Esta función imprimía solo el día del mes
    en todas las tablas del sitio, y eso hizo INVISIBLE durante semanas el bug
    de los partidos zombi: /equipo/tigres servía partidos del 26 de agosto en
    "próximos partidos" y en pantalla decía "Miércoles 26", indistinguible de
    un 26 de este mes. Nadie podía notarlo, ni él ni yo. Lo encontramos por
    otra vía.

    La regla: si la fecha cae dentro de [ayer, +6 días], va sin mes —"Miércoles
    7" se lee mejor y no hay ambigüedad posible. Fuera de esa ventana lleva el
    mes, y eso incluye TODO el pasado. Así, si una fecha vieja vuelve a colarse
    donde no debe, se ve de inmediato: "Miércoles 26 ago · 7:20 PM" en una
    lista de próximos partidos grita que algo está mal.

    O sea que esto no es cosmético: es el detector del próximo bug de este
    tipo. Una fecha que miente debe verse mintiendo.
    """
    try:
        _tz = tz or TZ_MX
        dt = datetime.fromisoformat(iso_date.replace("Z", "+00:00"))
        mx = dt.astimezone(_tz)
        # España escribe la hora en 24 h. Con la zona corregida pero el formato
        # americano, el título de un partido de Primera Federación decía
        # "sábado 14 6:45 PM" para un partido de las 18:45: la hora ya era la
        # buena, pero escrita como no la escribe nadie en Valencia ni en
        # Zaragoza. La convención es de la ZONA, no de quien llama, así que se
        # decide aquí y no puede divergir entre el título y la plantilla.
        hora = _hora_segun_zona(mx)
        hoy = datetime.now(_tz).date()
        dias = (mx.date() - hoy).days
        mes = "" if -1 <= dias <= 6 else f" {_MONTHS_ES_SHORT[mx.month - 1]}"
        return f"{_DAYS_ES_FMT[mx.weekday()]} {mx.day}{mes} · {hora}"
    except Exception:
        return ""


def format_mx_date_short(iso_date: str) -> str:
    """'vie 18 sep' en hora de México.

    Las plantillas imprimían `date[:10]` sobre el ISO en UTC, así que un partido
    del 18 a las 20:00 (México) salía como '2026-09-19'. Todo lo que muestre una
    fecha al usuario tiene que pasar por aquí, igual en todas las ligas.
    """
    try:
        dt = datetime.fromisoformat(str(iso_date).replace("Z", "+00:00")).astimezone(TZ_MX)
        return f"{_DAYS_ES_SHORT[dt.weekday()]} {dt.day} {_MONTHS_ES_SHORT[dt.month - 1]}"
    except Exception:
        return str(iso_date)[:10] if iso_date else ""


def format_mx_date_range(ini: str, fin: str = "") -> str:
    """'21 – 24 oct' para un torneo, 'dom 4 oct' si es de un solo día.

    Un torneo de tenis o de golf dura días, y la lista de /liga/atp y /liga/pga
    sólo enseñaba la fecha de inicio con una hora: "Domingo 4 oct · 10:00 PM".
    Eso contesta mal la pregunta que trae el lector ("¿cuándo es?") y, cuando
    el torneo está en curso, deja sin explicar por qué aparece como EN VIVO una
    fecha que ya pasó. Con el rango completo la página se explica sola.
    """
    try:
        a = datetime.fromisoformat(str(ini).replace("Z", "+00:00")).astimezone(TZ_MX)
    except Exception:
        return str(ini)[:10] if ini else ""
    try:
        b = datetime.fromisoformat(str(fin).replace("Z", "+00:00")).astimezone(TZ_MX)
    except Exception:
        b = a
    if a.date() == b.date():
        return f"{_DAYS_ES_SHORT[a.weekday()]} {a.day} {_MONTHS_ES_SHORT[a.month - 1]}"
    # Mismo mes: "21 – 24 oct". Distinto mes: "28 oct – 2 nov".
    if a.month == b.month and a.year == b.year:
        return f"{a.day} – {b.day} {_MONTHS_ES_SHORT[b.month - 1]}"
    return (f"{a.day} {_MONTHS_ES_SHORT[a.month - 1]} – "
            f"{b.day} {_MONTHS_ES_SHORT[b.month - 1]}")


def mx_when_label(iso_date: str) -> str:
    """'hoy', 'mañana', 'ayer' o 'el vie 18 sep' — según la fecha en México.

    Evita el título 'Dónde ver hoy' en partidos que no son hoy.
    """
    try:
        dt = datetime.fromisoformat(str(iso_date).replace("Z", "+00:00")).astimezone(TZ_MX)
        delta = (dt.date() - datetime.now(TZ_MX).date()).days
        if delta == 0:
            return "hoy"
        if delta == 1:
            return "mañana"
        if delta == -1:
            return "ayer"
        return f"el {format_mx_date_short(iso_date)}"
    except Exception:
        return ""


def format_us_time(iso_date: str) -> str:
    """Convert ISO date to US Eastern time (DST-aware)."""
    try:
        dt = datetime.fromisoformat(iso_date.replace("Z", "+00:00"))
        et = dt.astimezone(TZ_ET)
        return et.strftime("%I:%M %p ET")
    except Exception:
        return ""


# Plataformas que llevan TODOS los partidos de una competencia (ver el
# comentario largo en sports_api.PLATAFORMAS_TODOS_LOS_PARTIDOS).
#
# Va como global de Jinja y no en el contexto de cada ruta a propósito: así lo
# ven la ficha, la liga, el equipo y la portada sin que haya que acordarse de
# pasarlo en cada una. El error que esto evita ya lo cometí: puse el bloque
# solo en game.html, quité los canales sin confirmar de WNBA, y /liga/wnba
# quedó diciendo "MX: por confirmar" sin ofrecer la alternativa que sí existe.
# Dejé la página peor de como estaba.
from sports_api import PLATAFORMAS_TODOS_LOS_PARTIDOS as _PLAT_TODOS
templates.env.globals["PLATAFORMAS_TODOS"] = _PLAT_TODOS

templates.env.globals["format_mx_time"] = format_mx_time
templates.env.globals["format_mx_day_time"] = format_mx_day_time
templates.env.globals["format_mx_date_short"] = format_mx_date_short
templates.env.globals["format_mx_date_range"] = format_mx_date_range
templates.env.globals["mx_when_label"] = mx_when_label
templates.env.globals["format_us_time"] = format_us_time
# Hora en cualquier zona, para renderizar el bloque "Horario por país" en el
# servidor. Antes México y EE.UU. salían del servidor pero Argentina y Colombia
# eran un "—" que sólo rellenaba el JavaScript: Googlebot y cualquiera con el
# JS lento veían un guion donde debía ir la hora.
templates.env.globals["format_tz_time"] = lambda iso, tz: _fmt_local(iso, tz)


_NOMBRE_SLUG_CACHE: dict = {}


def _nombre_a_slug_equipo() -> dict:
    """Nombre de equipo tal como lo manda la API → slug nuestro de POPULAR_TEAMS.

    POR QUÉ HACE FALTA
    ------------------
    Las tarjetas de la portada llevaban los equipos sólo por NOMBRE
    (data-teams), y "Mis equipos" se guarda por SLUG. Para la mayoría da
    igual porque coinciden, pero no para los que tienen nombre popular
    distinto del que manda ESPN. Caso real reportado el 17/10/2026: con
    Chivas seguido y Chivas jugando contra Tigres, la portada decía
    "ninguno de tus favoritos juega hoy".

        slug seguido:        "chivas"
        nombre en la tarjeta: "Guadalajara"

    Nunca se iban a cruzar. El mismo agujero afecta a cualquier equipo con
    alias: Pumas/UNAM, Águilas/América, San Luis/Atlético San Luis.

    Se construye desde la config que ya existe, no a mano:
      1. El nombre de cada equipo de POPULAR_TEAMS, en slug.
      2. Los alias de búsqueda (TEAM_SEARCH_ALIASES), que ya mapean
         "chivas" → "guadalajara"; aquí se usan al revés.
    """
    if _NOMBRE_SLUG_CACHE:
        return _NOMBRE_SLUG_CACHE
    import unicodedata as _ud

    def _slug(s: str) -> str:
        s = _ud.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
        return re.sub(r"[^a-z0-9]+", "-", s).strip("-")

    mapa: dict = {}
    for clave, info in POPULAR_TEAMS.items():
        nombre = (info.get("name") or "").lower().strip()
        if nombre:
            mapa.setdefault(nombre, clave)
        mapa.setdefault(clave.replace("-", " "), clave)

    # TEAM_ALIASES dice "chivas" -> "guadalajara": cuando alguien escribe
    # chivas se refiere al equipo que la API llama Guadalajara. Al revés es
    # justo lo que falta aquí — que el nombre "guadalajara" lleve al slug
    # "chivas", que es como lo guarda "Mis equipos".
    #
    # setdefault y no asignación directa: si un nombre ya salió de
    # POPULAR_TEAMS, ese gana. Los alias son el respaldo, no la verdad.
    for alias, nombre_api in (TEAM_ALIASES or {}).items():
        slug_alias = _slug(alias)
        if slug_alias in POPULAR_TEAMS and isinstance(nombre_api, str):
            mapa.setdefault(nombre_api.lower().strip(), slug_alias)

    _NOMBRE_SLUG_CACHE.update(mapa)
    return _NOMBRE_SLUG_CACHE


def slug_equipo(nombre: str) -> str:
    """Slug del equipo a partir del nombre que manda la API. '' si no se sabe."""
    import unicodedata as _ud
    n = (nombre or "").lower().strip()
    if not n:
        return ""
    directo = _nombre_a_slug_equipo().get(n)
    if directo:
        return directo
    s = _ud.normalize("NFKD", n).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")


templates.env.globals["slug_equipo"] = slug_equipo

# Etiquetas y orden de los países para el bloque "Dónde verlo en tu país".
# El orden es el del tráfico real (Search Console, 28 días), no alfabético:
# México, Venezuela y Panamá son los tres primeros por volumen de clics.
COUNTRY_LABELS = {
    "MX": ("México", "🇲🇽"), "VE": ("Venezuela", "🇻🇪"), "PA": ("Panamá", "🇵🇦"),
    "US": ("Estados Unidos", "🇺🇸"), "DO": ("Dominicana", "🇩🇴"),
    "CO": ("Colombia", "🇨🇴"), "ES": ("España", "🇪🇸"), "PE": ("Perú", "🇵🇪"),
    "EC": ("Ecuador", "🇪🇨"), "PR": ("Puerto Rico", "🇵🇷"),
    "AR": ("Argentina", "🇦🇷"), "CL": ("Chile", "🇨🇱"),
    "*": ("Internacional", "🌎"),
}
COUNTRY_ORDER = ["MX", "VE", "PA", "US", "DO", "CO", "ES", "PE", "EC", "PR", "AR", "CL", "*"]
templates.env.globals["country_labels"] = COUNTRY_LABELS
templates.env.globals["country_order"] = COUNTRY_ORDER
templates.env.globals["affiliates"] = AFFILIATES
templates.env.globals["streaming_aff"] = STREAMING_AFFILIATES
templates.env.globals["app_url"] = APP_URL
templates.env.globals["now"] = lambda: datetime.now(TZ_MX)
templates.env.globals["team_shop"] = TEAM_SHOP
templates.env.globals["meli_aff"] = MELI_AFF_PARAM
templates.env.globals["team_shop_meli"] = TEAM_SHOP_MELI
templates.env.globals["popular_teams"] = POPULAR_TEAMS


# ── Cruce entre el nombre de liga de un equipo y el slug de la liga ──────
#
# POPULAR_TEAMS guarda la liga con su nombre para mostrar ("LMP", "MLB",
# "Liga MX", "Liga BetPlay"), mientras que las rutas usan el slug ("lmp",
# "mlb", "liga-mx", "liga-colombia"). Comparar los dos a secas nunca acierta,
# y por eso /liga/* no enlazaba a un solo equipo (ver la nota en la ruta).
#
# Se normaliza quitando acentos, espacios y signos, y se acepta tanto el slug
# como el nombre oficial de la liga. Así quedan cubiertos 29 de los 30 valores
# que hay hoy en POPULAR_TEAMS; el restante va como alias explícito.
def _norm_liga(s: str) -> str:
    s = unicodedata.normalize("NFD", s or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]", "", s)


_ALIAS_LIGA_EQUIPOS = {
    # "Liga 1 Perú" no coincide ni con el slug (liga-peru) ni con el nombre
    # que tiene la liga en LEAGUES.
    "liga1peru": "liga-peru",
}

_LIGA_DE_EQUIPO: dict[str, str] = {}
for _slug, _meta in ALL_LEAGUES.items():
    _LIGA_DE_EQUIPO.setdefault(_norm_liga(_slug), _slug)
    if isinstance(_meta, tuple) and len(_meta) > 2:
        _LIGA_DE_EQUIPO.setdefault(_norm_liga(_meta[2]), _slug)
_LIGA_DE_EQUIPO.update(_ALIAS_LIGA_EQUIPOS)

# Aviso en el arranque si algún equipo quedó sin liga reconocible: así un
# nombre nuevo mal escrito se nota en los logs y no en silencio.
_sin_liga = sorted({
    i.get("league", "") for i in POPULAR_TEAMS.values()
    if i.get("league") and _norm_liga(i["league"]) not in _LIGA_DE_EQUIPO
})
if _sin_liga:
    logger.warning("Equipos con liga sin cruce, no se enlazarán: %s", _sin_liga)

# ── AdSense: publisher + slots ──────────────────────────────
# El publisher ya lo inyecta GAInjectMiddleware en todas las páginas; aquí se
# expone a las plantillas para que templates/_ad.html pueda pintar las unidades.
#
# ADSENSE_SLOTS es un JSON con los IDs de unidad de anuncio:
#   {"top":"1234567890","mid":"2345678901","bottom":"3456789012","lista":"4567890123"}
#
# Si viene vacío o mal formado, AD_SLOTS queda {} y el macro no pinta nada. Eso
# es deliberado: hasta el 07/10/2026 las unidades no tenían data-ad-slot, no se
# llenaban nunca, y dejaban huecos de 467 px de alto en /equipo/*. Un hueco vacío
# empuja el contenido y no paga; mejor no pintarlo y dejar que los auto ads
# trabajen hasta que existan los slots.
ADSENSE_PUB = os.getenv("ADSENSE_PUB_ID", "").strip()
try:
    AD_SLOTS = json.loads(os.getenv("ADSENSE_SLOTS", "").strip() or "{}")
    if not isinstance(AD_SLOTS, dict):
        AD_SLOTS = {}
except (ValueError, TypeError):
    logger.warning("ADSENSE_SLOTS no es JSON válido; no se pintarán unidades manuales")
    AD_SLOTS = {}
templates.env.globals["ADSENSE_PUB"] = ADSENSE_PUB
templates.env.globals["AD_SLOTS"] = AD_SLOTS

# JSON list for onboarding JS: [{slug, name, league}, ...]
templates.env.globals["popular_teams_json"] = json.dumps(
    [{"slug": s, "name": i["name"], "league": i["league"]} for s, i in POPULAR_TEAMS.items()],
    ensure_ascii=False
)


# ── Free / OTA channels ────────────────────────────────
# FREE_CHANNELS and _is_free_broadcast defined above (near line 116)


def _team_name_to_slug(team_name: str) -> str | None:
    """Reverse lookup: ESPN team display name → DondeVer slug."""
    if not team_name:
        return None
    name_lower = team_name.lower()
    # Exact match first
    for slug, info in POPULAR_TEAMS.items():
        if info["name"].lower() == name_lower:
            return slug
    # Slug appears in team name (e.g. "yankees" in "new york yankees")
    for slug, info in POPULAR_TEAMS.items():
        slug_clean = slug.replace("-", " ")
        if slug_clean in name_lower:
            return slug
    return None


def _equipo_publicable(team_slug: str) -> bool:
    """¿/equipo/{slug} va a devolver una ficha, o un 404?

    Es la mitad conservadora de la prueba que usa la propia ruta /equipo/:
    allí un equipo vale si está en los catálogos O si tiene datos del día.
    Aquí sólo se acepta la primera mitad, porque esto decide si PINTAMOS UN
    ENLACE: enlazar a un 404 es peor que no enlazar.
    """
    if not team_slug:
        return False
    from sports_api import TEAM_LEAGUE_MAP as _TLM
    return (team_slug in POPULAR_TEAMS
            or team_slug in _TLM
            or team_slug in EN_TEAMS)


def _salida_410(*team_slugs) -> dict:
    """Contexto para que la página de "esto ya no existe" no sea un callejón.

    POR QUÉ EXISTE
    --------------
    Medido en GA4 del 19 al 22/12/2026: entre las SIETE páginas más vistas del
    sitio estaban estas dos, que son la misma plantilla 404.html:

        "Este juego ya no existe. Ve los juegos de hoy en la home."   69 usuarios, 95,8 % de rebote
        "Este partido ya terminó. Ve los juegos de hoy en la home."   59 usuarios, 93,2 % de rebote

    128 personas de ~1.400, un 9 % de todo lo que entraba, y 19 de cada 20 se
    iban sin tocar nada. Normal: la página era una pantalla negra con un
    titular, una línea y UN botón a la portada. Ni el equipo que buscaban, ni
    su liga, ni los partidos de hoy.

    La URL sí sabe de qué equipos hablaba —/partido/{a}-vs-{b}-{fecha}—, así
    que se aprovecha.

    LO QUE ESTO NO HACE
    -------------------
    No toca el código de estado. El 410 se queda: le dice a Google que la URL
    existió y ya no existe, y desindexa más rápido que un 404. Tampoco redirige
    a la ficha de equipo, que fue la primera idea: con el sitio recién caído
    seis posiciones y 5.987 páginas ya en el cubo "Página con redirección" de
    Search Console, meter dos mil redirecciones nuevas es un riesgo que no hace
    falta correr. Un 410 con enlaces resuelve lo mismo para la persona y no le
    dice nada nuevo a Google.
    """
    equipos = []
    for s in team_slugs:
        if not s:
            continue
        info = POPULAR_TEAMS.get(s) or {}
        equipos.append({
            "slug": s,
            "nombre": info.get("name") or s.replace("-", " ").title(),
            "enlazable": _equipo_publicable(s),
        })
    # La liga sale del primer equipo que la tenga; las dos suelen ser la misma.
    liga = None
    for e in equipos:
        _nombre_liga = (POPULAR_TEAMS.get(e["slug"]) or {}).get("league", "")
        _slug_liga = _SLUG_DE_LIGA.get(str(_nombre_liga)) if _nombre_liga else None
        if _slug_liga:
            liga = {"slug": _slug_liga, "nombre": _nombre_liga}
            break
    return {"equipos": equipos, "liga": liga}


# ── Service Workers (must be at root scope) ──────────────
from pathlib import Path as _Path

@app.get("/OneSignalSDKWorker.js")
async def onesignal_service_worker():
    sw_path = _Path(__file__).parent / "OneSignalSDKWorker.js"
    return Response(
        content=sw_path.read_text(),
        media_type="application/javascript",
        headers={"Service-Worker-Allowed": "/"},
    )

# Monetag service worker SUSPENDED
# @app.get("/sw.js")
# async def monetag_service_worker():
#     sw_path = _Path(__file__).parent / "sw.js"
#     return Response(
#         content=sw_path.read_text(),
#         media_type="application/javascript",
#         headers={"Service-Worker-Allowed": "/"},
#     )

# ── PWA ──────────────────────────────────────────────────────
@app.get("/manifest.json")
async def pwa_manifest():
    manifest_path = _Path(__file__).parent / "static" / "manifest.json"
    return Response(
        content=manifest_path.read_text(),
        media_type="application/manifest+json",
    )

@app.get("/pwa-sw.js")
async def pwa_service_worker():
    sw_path = _Path(__file__).parent / "pwa-sw.js"
    return Response(
        content=sw_path.read_text(),
        media_type="application/javascript",
        headers={"Service-Worker-Allowed": "/"},
    )


def _peso_liga(item):
    """Orden de las ligas en la portada. Clave de sorted(), ascendente.

    Las ligas salían en el orden en que ESPN devolvía los partidos, y la
    plantilla sólo deja visibles las cinco primeras (MAX_VISIBLE_LEAGUES); el
    resto va detrás de "Mostrar más ligas".

    Medido en la portada el 16/10/2026: las cinco visibles eran Eredivisie,
    Liga 1 Perú, Bundesliga, Serie A y Ligue 1 — ligas europeas cuyos partidos
    ya habían acabado, o sea cinco cabeceras con un "Resultados" plegado y
    nada más. Los 16 partidos por jugar (NBA 9, americano universitario 3,
    NHL 2, MLB 1, Liga Argentina 1) estaban TODOS colapsados. Una portada que
    se llama "dónde ver" enseñaba un partido.

    Se ordena en Python y no en JavaScript para que el HTML salga bien de una
    vez — también para Googlebot, que no espera a que corra el script.

    ══ SEGUNDA CORRECCIÓN, 15/11/2026, VISTA EN LA PORTADA ══

    El arreglo anterior cambió "el orden de ESPN" por "más partidos por jugar
    primero". Fue mejor, pero el número de partidos no mide interés: mide
    cuántas eliminatorias ha metido una federación hoy.

    Lo que se veía ese domingo por la mañana:

        Coupe de France · 33 partidos · Chatou vs Les Ulis, Massay vs
        Montlouis, Rochefort FC vs Juventus Papus… eliminatorias regionales
        de clubes amateur franceses, ninguna con emisor conocido.

    Y detrás de "Mostrar más ligas", escondidos: los 4 partidos de Primera
    Federación y los 5 de Liga F. El día antes España hizo el 53 % de los
    clics de anuncio del sitio con el 27 % de las vistas (CTR 4,53 % contra
    1,50 % de México). La portada le daba el espacio a los franceses por
    volumen.

    La regla nueva NO es "España primero" —México sigue siendo el mercado de
    más vistas y no se le quita nada—. Es más simple y sale del nombre del
    sitio: una liga en la que NINGÚN partido de hoy tiene emisor conocido no
    contesta "dónde ver", así que va después de las que sí. Y va DESPUÉS del
    recuento de partidos en vivo, porque un partido que se está jugando
    interesa aunque no sepamos el canal.

    Vive aquí, a nivel de módulo, y no dentro de la ruta, para que el test
    pueda ordenar con ESTA función y no con una copia. La primera versión del
    test copiaba la lógica, y una copia puede seguir en verde mientras el
    original cambia.
    """
    juegos = item[1]["games"]
    en_vivo = sum(1 for g in juegos if g["status"]["state"] == "in")
    por_jugar = sum(1 for g in juegos if g["status"]["state"] == "pre")
    # ¿Sabemos el canal de ALGÚN partido de hoy de esta liga?
    sin_canal = 0 if any(g.get("channels") for g in juegos) else 1
    # El 0/1 manda al final las ligas sin nada por ver. Los negativos ordenan
    # de más partidos a menos, porque sorted() va ascendente.
    return (0 if (en_vivo or por_jugar) else 1, -en_vivo, sin_canal, -por_jugar)


# ── Web Routes ───────────────────────────────────────────

@app.get("/", response_class=HTMLResponse)
async def home(
    request: Request,
    date: Optional[str] = Query(None, description="Date YYYYMMDD"),
    sport: Optional[str] = Query(None),
    league: Optional[str] = Query(None),
):
    """Main page — today's games."""
    # Auto-trigger WhatsApp broadcast if server woke after 9 AM MX
    asyncio.ensure_future(_maybe_catchup_broadcast())

    games = await get_todays_games(
        date_str=date, sport_filter=sport, league_filter=league
    )

    # Qué partidos se pueden ver gratis aquí mismo. Va ANTES de agrupar: los
    # grupos guardan estos mismos diccionarios, así que una llamada marca la
    # portada entera. Ver _marcar_transmisiones.
    await _marcar_transmisiones(games)

    # Group games by sport
    sports_grouped = {}
    for game in games:
        sport_key = game["league_slug"].split("-")[0] if "-" in game["league_slug"] else game["league_slug"]
        # Use league_name for grouping
        league_name = game["league_name"]
        if league_name not in sports_grouped:
            sports_grouped[league_name] = {
                "emoji": game["emoji"],
                "slug": game["league_slug"],
                "games": [],
            }
        sports_grouped[league_name]["games"].append(game)

    # El orden lo decide _peso_liga, definido a nivel de módulo justo encima
    # de esta ruta (con la nota larga de por qué es así).
    sports_grouped = dict(sorted(sports_grouped.items(), key=_peso_liga))

    # ── Fetch odds for homepage games ────────────────────
    # Collect unique league slugs from upcoming AND live games (live betting)
    odds_leagues = set()
    for g in games:
        if g["status"]["state"] in ("pre", "in"):
            odds_leagues.add(g.get("league_slug", ""))
    # Fetch priority leagues first (MLB, NFL, NBA, etc.), then secondary
    from sports_api import ODDS_PRIORITY_LEAGUES
    sorted_leagues = sorted(
        odds_leagues,
        key=lambda ls: ODDS_PRIORITY_LEAGUES.index(ls) if ls in ODDS_PRIORITY_LEAGUES else 99
    )
    odds_by_league: dict[str, list] = {}
    # Fetch all odds in parallel instead of sequentially
    async def _fetch_one_odds(ls):
        try:
            ol = await fetch_odds(ls)
            return (ls, ol) if ol else None
        except Exception:
            return None
    _odds_results = await asyncio.gather(*[_fetch_one_odds(ls) for ls in sorted_leagues])
    for r in _odds_results:
        if r:
            odds_by_league[r[0]] = r[1]
    # Attach odds to each game (pre + live) + quick prediction from odds
    for g in games:
        ls = g.get("league_slug", "")
        if g["status"]["state"] in ("pre", "in") and ls in odds_by_league:
            g["odds"] = match_odds_to_game(g, odds_by_league[ls])
        else:
            g["odds"] = None
        g["prediction"] = _quick_prediction_from_odds(g) if g.get("odds") else None
        g["preview"] = generate_match_preview(g)

    # ── Interest scoring for all games ─────────────────
    for g in games:
        g["interest_score"] = score_game_interest(g)

    # ── El próximo partido del día, para cuando no hay nada en vivo ──
    #
    # Sin EN VIVO, la portada se quedaba sin nada arriba: filtros, clásicos y
    # directo al anuncio. "Entro y me salgo", en palabras del que la mira
    # todos los días. Esto le da un ancla — qué es lo siguiente y cuánto
    # falta— que además es la pregunta que trae a media audiencia.
    #
    # Es el más cercano en el tiempo, no el más interesante: quien entra y no
    # ve nada en vivo quiere saber cuándo se enciende algo, no cuál es el
    # mejor partido de la tarde.
    proximo_hoy = min(
        (g for g in games if g["status"]["state"] == "pre" and g.get("date")),
        key=lambda g: g["date"],
        default=None,
    )

    # ── Must-watch "Lo imperdible" — send 15, JS picks best 5 per user ──
    # Se eligen por interés, pero se MUESTRAN por hora: una lista que va 1:30 PM,
    # 6:05 PM y luego vuelve a 11:00 AM se lee como un error. Y 15 partidos no son
    # una curaduría: 8 sí.
    must_watch = sorted(
        [g for g in games if g["status"]["state"] == "pre" and g["interest_score"] >= 20],
        key=lambda g: g["interest_score"],
        reverse=True,
    )[:8]
    must_watch.sort(key=lambda g: g.get("date", ""))

    # ── Free games (TV abierta / streaming gratis) ─────
    free_games = [
        g for g in games
        if g["status"]["state"] == "pre"
        and any(_is_free_broadcast(_nombre_canal(b)) for b in g.get("broadcasts", []))
    ]
    for g in free_games:
        g["free_channels"] = [
            _nombre_canal(b) for b in g.get("broadcasts", [])
            if _is_free_broadcast(_nombre_canal(b))
        ]

    # ── Live games section ──────────────────────────────
    live_games = [g for g in games if g["status"]["state"] == "in"]

    # ── IDs ya mostrados arriba, para no repetirlos en las ligas ──
    #
    # Esta lista sólo puede contener partidos que la portada PINTA antes de la
    # sección por ligas. Si entra algo que no se pinta en ningún sitio, el
    # partido no se repite: desaparece.
    #
    # Eso es justo lo que pasó el 16/10/2026 al quitar "Lo imperdible". Los
    # hasta 15 candidatos de must_watch seguían entrando aquí, pero ya no se
    # pintaban. En ?sport=football los partidos de futbol americano del día
    # eran todos candidatos, así que la portada salió literalmente vacía: sin
    # ligas y sin el aviso de "no hay partidos" (porque para el servidor sí
    # había). free_games arrastraba el mismo problema desde que "Gratis hoy"
    # se mudó a su propia página: tampoco se pinta aquí.
    #
    # Queda sólo EN VIVO, que es la única sección que de verdad va arriba.
    _priority_ids = set()
    for g in live_games:
        _priority_ids.add(g["id"])

    # Pick del dia — best single game for the card
    pick_game = must_watch[0] if must_watch else (live_games[0] if live_games else None)

    # ── Dedup: collect IDs already shown in priority sections ──
    shown_ids = set(_priority_ids)

    # Available sports for filter
    sport_types = sorted(set(v[0] for v in LEAGUES.values()))

    today = datetime.now(TZ_MX)

    # Date navigation
    if date:
        try:
            viewing_date = datetime.strptime(date, "%Y%m%d").replace(tzinfo=TZ_MX)
        except ValueError:
            viewing_date = today
    else:
        viewing_date = today

    prev_date = (viewing_date - timedelta(days=1)).strftime("%Y%m%d")
    next_date = (viewing_date + timedelta(days=1)).strftime("%Y%m%d")

    # ── Día vacío: decir CUÁNDO son los próximos ────────────────────────
    #
    # El 07/10/2026 no hubo fútbol en ninguna de las 16 ligas que consulta
    # ESPN — fecha FIFA: los amistosos de selección ocuparon del 3 al 6, los
    # clubes volvieron el 9, y el 7 y 8 quedaron en blanco. Comprobado contra
    # la API, no es un fallo de datos.
    #
    # El problema era otro: la página decía "No hay juegos programados" y ahí
    # se acababa. Quien llegó buscando fútbol se iba, y si tocaba "Mañana"
    # también encontraba vacío: dos clics para nada.
    #
    # Ahora se busca hacia adelante el primer día CON partidos, respetando el
    # filtro activo, y se ofrece el salto directo.
    #
    # El coste se paga solo cuando la lista viene vacía, que es raro. Se miran
    # 7 días como mucho: más allá, decir "vuelve en dos semanas" no retiene a
    # nadie y sí cuesta llamadas.
    proximo_dia = None
    if not games:
        for salto in range(1, 8):
            d = viewing_date + timedelta(days=salto)
            try:
                futuros = await get_todays_games(
                    date_str=d.strftime("%Y%m%d"),
                    sport_filter=sport, league_filter=league, persist=False,
                )
            except Exception:
                break
            if futuros:
                proximo_dia = {
                    "fecha": d.strftime("%Y%m%d"),
                    "etiqueta": f"{_DAYS_ES_FULL[d.weekday()]} {d.day} de {_MONTHS_ES_FULL[d.month]}",
                    "total": len(futuros),
                    "ligas": sorted({
                        (LEAGUES.get(g.get("league_slug", ""), ("", "", g.get("league_name", "")))[2]
                         if g.get("league_slug") in LEAGUES else g.get("league_name", ""))
                        for g in futuros
                    } - {""})[:4],
                }
                break

    # ── Conteos del DÍA COMPLETO, no del filtro activo ──────────────────
    #
    # `games` ya viene filtrado: con ?sport=soccer trae solo fútbol, y
    # get_todays_games ni siquiera consulta las demás ligas. Calcular los
    # conteos sobre esa lista hacía que, al filtrar por un deporte, TODOS los
    # demás aparecieran en cero.
    #
    # El error estaba desde antes pero era invisible: la tarjeta simplemente no
    # pintaba número. Al atenuar las tarjetas sin partidos (07/10/2026) se
    # volvió un cartel: con ?sport=soccer, béisbol, básquet, NFL y NHL decían
    # "SIN JUEGOS" aunque en la portada sin filtro hubiera 4, 14, 2 y 3.
    #
    # Lo mismo valía para la fila de ligas: filtrar por una liga borraba el
    # resto de los chips, dejando al lector sin forma de cambiar de liga sin
    # volver atrás.
    #
    # La segunda llamada solo ocurre cuando hay filtro. La portada sin filtros
    # —el caso común y el que rastrea Google— no paga nada. persist=False
    # porque la escritura a la base ya la hizo la primera llamada.
    if sport or league:
        juegos_del_dia = await get_todays_games(date_str=date, persist=False)
    else:
        juegos_del_dia = games

    sport_counts: dict[str, int] = {"all": len(juegos_del_dia)}
    for g in juegos_del_dia:
        ls = g.get("league_slug", "")
        s = LEAGUES.get(ls, ("other",))[0] if ls in LEAGUES else "other"
        sport_counts[s] = sport_counts.get(s, 0) + 1

    # Aquí se calculaba league_chips para una fila de ligas propia. Se quitó
    # el 07/10/2026: el sitio YA tenía un filtro de ligas client-side
    # (#leagueChips en index.html) que hace lo mismo sin recargar la página.
    # Lo correcto era subirlo de sitio, no construir un tercero al lado.

    # ── Compact standings for home page ────────────────
    home_standings: dict = {}
    _STANDINGS_LEAGUES = [
        ("liga-mx", "soccer", "mex.1", "Liga MX", "⚽"),
        ("premier-league", "soccer", "eng.1", "Premier League", "⚽"),
        ("mlb", "baseball", "mlb", "MLB", "⚾"),
        ("nba", "basketball", "nba", "NBA", "🏀"),
    ]
    active_sports = set(sport_counts.keys()) - {"all"}
    standings_tasks = []
    standings_keys = []
    for ls, sp, lid, nm, em in _STANDINGS_LEAGUES:
        if sp in active_sports or "soccer" in active_sports:
            standings_tasks.append(get_league_standings(sp, lid, limit=5))
            standings_keys.append((ls, sp, nm, em))
    if standings_tasks:
        standings_results = await asyncio.gather(*standings_tasks, return_exceptions=True)
        for (ls, sp, nm, em), result in zip(standings_keys, standings_results):
            if isinstance(result, Exception) or not result:
                continue
            home_standings[ls] = {"name": nm, "emoji": em, "sport": sp, "entries": result}

    # Is this a non-today date page? (noindex for historical pages)
    is_historical = bool(date) and date != today.strftime("%Y%m%d")

    # El strip de eventos grandes (UFC PPV / GP / boxeo) se quitó de la portada para poner un anuncio;
    # los eventos siguen en /liga/ufc, /liga/boxeo, /liga/f1 y el buscador. Se deja vacío para no costar llamadas.
    big_events: list = []

    response = templates.TemplateResponse(
        request,
        "index.html",
        context={
            "games": games,
            "sports_grouped": sports_grouped,
            "sport_types": sport_types,
            "leagues": LEAGUES,
            # Enlaces reales (no chips de JS) a las páginas de rivalidad. Las
            # chips de liga se arman en el cliente y por eso no las ve el robot;
            # esta fila sí está en el HTML que llega.
            #
            # Uno por liga y hasta diez: con el catálogo completo serían más de
            # cincuenta enlaces en una línea de la portada, que no es una fila
            # de enlaces sino un muro. El resto se alcanza desde /clasicos.
            "clasicos_home": _clasicos_portada(),
            "current_sport": sport,
            "current_league": league,
            "current_date": date or today.strftime("%Y%m%d"),
            # Sufijo para conservar el día al cambiar de deporte. Vacío cuando
            # el visitante NO pidió una fecha: si se pegara siempre, los chips
            # de deporte apuntarían a "?sport=x&date=<hoy>", y las URLs con
            # ?date= llevan noindex — se desindexarían las páginas de deporte.
            "date_qs": f"&date={date}" if date else "",
            "today_display": format_date_es(viewing_date),
            "prev_date": prev_date,
            "next_date": next_date,
            "total_games": len(games),
            "pick_game": pick_game,
            "live_games": live_games,
            "must_watch": must_watch,
            "proximo_hoy": proximo_hoy,
            "big_events": big_events,
            "fmt_event_when": lambda iso: _fmt_local(iso, "America/Mexico_City", True),
            "free_games": free_games,
            "sport_counts": sport_counts,
            "proximo_dia": proximo_dia,
            "home_standings": home_standings,
            "is_historical": is_historical,
            "shown_ids": shown_ids,
            "default_league_channels": DEFAULT_LEAGUE_CHANNELS,
        },
    )
    # Short cache to prevent stale dates — 90s browser, 90s CDN
    response.headers["Cache-Control"] = "public, max-age=90, s-maxage=90"
    response.headers["Vary"] = "Accept-Encoding"
    return response


# ── Eventos: UFC / F1 / Boxeo (/evento/{slug}) ────────────
_EVENT_META = {
    "ufc": {"org": "UFC", "league_slug": "ufc", "sport": "Mixed Martial Arts", "kicker": "UFC"},
    "f1": {"org": "Fórmula 1", "league_slug": "f1", "sport": "Motorsport", "kicker": "Fórmula 1"},
    "boxing": {"org": "Boxeo", "league_slug": "boxeo", "sport": "Boxing", "kicker": "Boxeo"},
    "motogp": {"org": "MotoGP", "league_slug": "motogp", "sport": "Motorcycle Racing", "kicker": "MotoGP"},
    "nascar": {"org": "NASCAR", "league_slug": "nascar", "sport": "Motorsport", "kicker": "NASCAR Cup Series"},
    "indycar": {"org": "IndyCar", "league_slug": "indycar", "sport": "Motorsport", "kicker": "IndyCar"},
    # Tenis y golf son TORNEOS, no enfrentamientos: ESPN devuelve "US Open" con
    # la lista de competidores vacía, y tratarlos como partido generaba páginas
    # /partido/tbd-vs-tbd-…. Van por /evento/ como UFC, F1 y boxeo.
    "atp": {"org": "ATP", "league_slug": "atp", "sport": "Tennis", "kicker": "ATP"},
    "wta": {"org": "WTA", "league_slug": "wta", "sport": "Tennis", "kicker": "WTA"},
    "pga": {"org": "PGA Tour", "league_slug": "pga", "sport": "Golf", "kicker": "PGA Tour"},
}
_RACE_KINDS = ("f1", "motogp", "nascar", "indycar")
_TOURNAMENT_KINDS = ("atp", "wta", "pga")
from events_api import EVENT_CHANNELS as EVENT_CHANNELS_BY_KIND
# Texto de "dónde ver gratis" por categoría de motor (FAQ)
_RACE_FREE_FAQ = {
    "f1": ("¿Se puede ver la F1 gratis en México?",
           "Canal 5 transmite en TV abierta carreras selectas los domingos. El resto de sesiones van por Sky Sports (Sky e izzi) y F1 TV Pro."),
    "motogp": ("¿Dónde ver MotoGP en México?",
               "MotoGP se transmite en México y Latinoamérica por ESPN y Disney+ (todas las sesiones: prácticas, clasificación, sprint y carrera). En España por DAZN."),
    "nascar": ("¿Dónde ver NASCAR en México?",
               "La NASCAR Cup Series se ve en México y Latinoamérica por FOX Deportes. En Estados Unidos la temporada se reparte entre FOX, Prime Video, TNT/HBO Max y NBC/USA Network."),
    "indycar": ("¿Dónde ver IndyCar y a Pato O'Ward en México?",
                "IndyCar se transmite en México y Latinoamérica por ESPN y Disney+. En Estados Unidos por FOX."),
}
# Los países que salen en las páginas de evento, en orden de audiencia real
# (medida en GA, 28 días): MX 47%, VE 13%, US 9%, ES 5%, CO 4%, DO 3%, el resto
# 2% cada uno. Argentina estaba en esta lista y no aparece en la audiencia;
# República Dominicana, Perú, Panamá, Chile y Ecuador sí, y no estaban.
#
# Salir en esta lista NO significa que tengamos canal para ese país: significa
# que mostramos su hora local y, si hay canal verificado, el canal. Ver
# _canales_por_pais.
_EVENT_COUNTRIES = [
    ("MX", "México", "🇲🇽", "America/Mexico_City"),
    ("VE", "Venezuela", "🇻🇪", "America/Caracas"),
    ("US", "EE.UU. (Este)", "🇺🇸", "America/New_York"),
    ("ES", "España", "🇪🇸", "Europe/Madrid"),
    ("CO", "Colombia", "🇨🇴", "America/Bogota"),
    ("DO", "Rep. Dominicana", "🇩🇴", "America/Santo_Domingo"),
    ("PE", "Perú", "🇵🇪", "America/Lima"),
    ("PA", "Panamá", "🇵🇦", "America/Panama"),
    ("CL", "Chile", "🇨🇱", "America/Santiago"),
    ("EC", "Ecuador", "🇪🇨", "America/Guayaquil"),
    ("AR", "Argentina", "🇦🇷", "America/Argentina/Buenos_Aires"),
]
_DAYS_ES_SHORT = ["lun", "mar", "mié", "jue", "vie", "sáb", "dom"]
_MONTHS_ES_SHORT = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]


# ── Mercados de cada liga ────────────────────────────────────────────────────
# La plantilla de liga decía, en cinco sitios distintos y para TODAS las ligas,
# "para México, Estados Unidos y Latinoamérica". Así que:
#
#   /liga/la-liga      le decía a un español que su liga es para mexicanos
#   /liga/liga-endesa  lo mismo, y encima listaba canales españoles abajo
#   /liga/lvbp         le decía a un venezolano que la LVBP es para México
#   /liga/lidom        igual para un dominicano
#
# España es el 5% del tráfico y el mercado que mejor paga; Venezuela el 13%.
# Son dos de los tres primeros países y la página los trataba de visitantes.
#
# El orden importa: lo primero que se nombra es donde está la liga.
_MERCADOS_LIGA = {
    # México — la Liga de Expansión no estaba y caía al texto por defecto.
    # Su público medido no es sólo mexicano: la consulta que más clics nos
    # trae de ESTADOS UNIDOS es un partido suyo (Alebrijes vs Mineros, 18/11).
    # Es el caso de libro de "liga local → su país + diáspora".
    "liga-expansion": "México y Estados Unidos",
    # España
    "la-liga": "España, México y Latinoamérica",
    "liga-endesa": "España, México y Latinoamérica",
    # La WNBA es la página de liga con más clics del sitio y su público
    # no es sólo mexicano: hay consultas medidas desde Chile, Ecuador,
    # Argentina y Panamá.
    "wnba": "México, Estados Unidos y Latinoamérica",
    "copa-del-rey": "España, México y Latinoamérica",
    # Las de nicho español: fuera de España casi no se siguen, así que no se
    # les promete un mercado que no tienen.
    "primera-feb": "España",
    "segunda-feb": "España",
    "liga-femenina": "España",
    "primera-federacion-g1": "España",
    "primera-federacion-g2": "España",
    "liga-f": "España",
    # SEGUNDA: ESTABA SIN PONER Y LLEVABA ASÍ DESDE EL 04/11.
    #
    # Lo vi mirando /liga/primera-federacion-g1 en producción el 13/11: la
    # página decía "Todos los juegos de Primera Federación G1 con horarios,
    # canales de TV y opciones de streaming para México, Estados Unidos y
    # Latinoamérica". A un español le estábamos diciendo que su liga es para
    # México.
    #
    # Al venir a arreglarlo me encontré con que "segunda" tampoco estaba y
    # llevaba nueve días cayendo al valor por defecto. Se coló porque
    # "segunda-feb" SÍ está —es la de básquet— y al leer la lista el ojo da
    # la entrada por puesta. Dos ligas distintas con nombres casi iguales.
    #
    # Esto no se detecta con tests: la página renderiza perfecta, con un
    # texto que es correcto en castellano y falso en los hechos. Sólo se ve
    # entrando a mirarla.
    "segunda": "España, México y Latinoamérica",
    # Europa, pan-regional: España primero porque es el único mercado nuestro
    # donde estas competiciones son el deporte local.
    "champions": "España, México, Estados Unidos y Latinoamérica",
    "europa-league": "España, México, Estados Unidos y Latinoamérica",
    "premier-league": "México, España, Estados Unidos y Latinoamérica",
    "serie-a": "México, España, Estados Unidos y Latinoamérica",
    "bundesliga": "México, España, Estados Unidos y Latinoamérica",
    "ligue-1": "México, España, Estados Unidos y Latinoamérica",
    "liga-portugal": "España, México y Latinoamérica",
    "eredivisie": "México, España y Latinoamérica",
    # Caribe y Sudamérica: el país de la liga primero.
    "lvbp": "Venezuela, Estados Unidos y Latinoamérica",
    "futve": "Venezuela, Estados Unidos y Latinoamérica",
    "lidom": "República Dominicana, Estados Unidos y Latinoamérica",
    "liga-colombia": "Colombia, Estados Unidos y Latinoamérica",
    "liga-argentina": "Argentina, México y Latinoamérica",
    "liga-chile": "Chile y Latinoamérica",
    "liga-peru": "Perú y Latinoamérica",
    "liga-ecuador": "Ecuador y Latinoamérica",
    "liga-panama": "Panamá y Latinoamérica",
    # Motor y combate: se siguen en todas partes, y España es grande en motor.
    "f1": "México, España, Estados Unidos y Latinoamérica",
    "motogp": "España, México y Latinoamérica",
    "boxeo": "México, España, Estados Unidos y Latinoamérica",
    "ufc": "México, España, Estados Unidos y Latinoamérica",
}

# Lo de siempre, para las ligas que de verdad son de México y Estados Unidos:
# Liga MX, MLB, NFL, NBA, NHL, MLS, LMB, LMP, LNBP y las demás.
_MERCADOS_DEFECTO = "México, Estados Unidos y Latinoamérica"


def _mercados(liga_slug: str) -> str:
    """Los países que nombra la página de una liga, en orden de pertenencia."""
    return _MERCADOS_LIGA.get(liga_slug, _MERCADOS_DEFECTO)


# Nombre de liga → slug. Derivado de ALL_LEAGUES, no escrito a mano: así una
# liga nueva no hay que acordarse de apuntarla también aquí.
#
# PARA QUÉ HACE FALTA. La ficha de equipo sólo conoce el NOMBRE de su liga
# ("LVBP", "Liga MX"), porque es lo que trae POPULAR_TEAMS y lo que devuelve
# ESPN en league_name. Pero _mercados() y las URLs /liga/{slug} piden el SLUG.
# Sin este puente, la plantilla no podía decir de qué liga hablaba y acabó
# escribiendo la liga a mano según el deporte — de ahí el error que esto
# arregla: 39 fichas de béisbol decían "(MLB)" sin serlo (LMB, LMP, LVBP,
# LIDOM) y 43 de basquetbol decían "(NBA)" (Liga Endesa, WNBA, LNBP).
_SLUG_DE_LIGA = {
    str(_t[2]): _s for _s, _t in ALL_LEAGUES.items() if len(_t) >= 3 and _t[2]
}
# ALL_LEAGUES guarda el nombre largo de estas dos; POPULAR_TEAMS, la sigla.
# Las dos son mexicanas, así que el mercado por defecto ya era el correcto;
# el alias sirve para poder enlazar a /liga/lmb y /liga/lmp.
_SLUG_DE_LIGA.setdefault("LMB", "lmb")
_SLUG_DE_LIGA.setdefault("LMP", "lmp")


def _canales_por_pais(ev: dict) -> list:
    """Hora local y canal de cada país, distinguiendo el hueco del dato.

    AQUÍ VIVÍA UN ERROR FEO. La línea era:

        ev["channels"].get(c) or ev["channels"].get("MX", [])

    es decir: si no había canal para el país del lector, se le enseñaban los de
    MÉXICO. Un dominicano veía "Canal 5" y un chileno "Sky Sports" como si
    fueran sus canales. Eso no es un hueco, es una respuesta falsa — y en un
    sitio cuyo único producto es decir dónde ver algo, es el peor error posible.

    Ahora, si no hay canal verificado para ese país, se devuelve vacío y la
    plantilla escribe "por confirmar". Más vale un hueco honesto que una
    respuesta segura y equivocada.
    """
    salida = []
    for c, n, f, tz in _EVENT_COUNTRIES:
        chs = (ev.get("channels") or {}).get(c) or []
        salida.append({
            "code": c, "name": n, "flag": f,
            "time": _fmt_local(ev["date"], tz, True),
            "channels": chs,
            "confirmado": bool(chs),
        })
    return salida


def _fmt_local(iso: str, tz_name: str, with_day: bool = False) -> str:
    from zoneinfo import ZoneInfo as _ZI
    try:
        dt = datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(_ZI(tz_name))
        # La tercera de las tres. Ver _hora_segun_zona.
        # El replace solo pega en 12 h (":00 PM" → " PM"); en 24 h "20:00" no
        # lleva espacio detrás y queda intacto.
        t = _hora_segun_zona(dt).replace(":00 ", " ")
        return f"{_DAYS_ES_SHORT[dt.weekday()]} {dt.day} {_MONTHS_ES_SHORT[dt.month - 1]} · {t}" if with_day else t
    except Exception:
        return ""


def _event_seo(ev: dict) -> dict:
    """Title/H1/answer that resolve the query: dónde ver + a qué hora."""
    meta = _EVENT_META[ev["kind"]]
    t_mx = _fmt_local(ev["date"], "America/Mexico_City")
    day_mx = _fmt_local(ev["date"], "America/Mexico_City", with_day=True).split(" · ")[0]
    ch = ev["channels"].get("MX") or []
    ch1 = ch[0].replace(" (por confirmar)", "") if ch else ""
    ch_txt = " y ".join(ch[:2]) if ch else "canal por confirmar"
    approx = "" if ev.get("time_confirmed", True) else " (aprox.)"
    if ev["kind"] in _RACE_KINDS:
        race = next((s for s in ev["sessions"] if s["key"].lower() == "race"), None)
        qual = next((s for s in ev["sessions"] if s["key"].lower().startswith("qual") or s["key"] == "Q2"), None)
        sprint = next((s for s in ev["sessions"] if s["key"].lower() == "sprint"), None)
        r_t = _fmt_local(race["date"], "America/Mexico_City", True) if race else _fmt_local(ev["date"], "America/Mexico_City", True)
        q_t = _fmt_local(qual["date"], "America/Mexico_City", True) if qual else ""
        s_t = _fmt_local(sprint["date"], "America/Mexico_City", True) if sprint else ""
        if ev["kind"] == "f1":
            title = f"{ev['short_name']}: hora de carrera y qualy en México, dónde ver | DondeVer"
            h1 = f"Dónde ver el {ev['name']}: horarios en México y canal"
        elif ev["kind"] == "motogp":
            title = f"{ev['short_name']}: hora de carrera y sprint en México, dónde ver | DondeVer"
            h1 = f"Dónde ver el {ev['name']}: horarios en México y canal"
        elif ev["kind"] == "nascar":
            title = f"{ev['short_name']} {day_mx}: hora en México y dónde ver{' (Playoffs)' if ev.get('playoffs') else ''} | DondeVer"
            h1 = f"Dónde ver {ev['name']}: hora en México y canal"
        else:
            title = f"{ev['short_name']} {day_mx}: hora en México y dónde ver IndyCar | DondeVer"
            h1 = f"Dónde ver {ev['name']}: hora en México y canal"
        if ev["status"] == "post":
            title = f"{ev['short_name']}: resultados y próxima carrera | DondeVer"
            answer = (f"El <b>{ev['name']}</b> se corrió el <b>{r_t.split(' · ')[0]}</b> en {ev['venue'] or ev['city']}. "
                      f"Abajo están las próximas carreras de {_EVENT_META[ev['kind']]['org']}.")
        else:
            extra = ""
            if s_t:
                extra += f", la <b>sprint</b> el <b>{s_t}</b>"
            if q_t:
                extra += f" y la <b>clasificación</b> el <b>{q_t}</b>"
            answer = (f"La <b>carrera</b> del {ev['short_name']} es el <b>{r_t} hora de México</b>{extra}. "
                      f"En México se ve por <b>{ch_txt}</b>.")
        desc = (f"{ev['name']}: carrera {r_t} MX{(', sprint ' + s_t + ' MX') if s_t else ''}{(', clasificación ' + q_t + ' MX') if q_t else ''}. "
                f"Dónde ver en México ({ch_txt}), Venezuela, Colombia, Argentina y España. "
                f"{'Horarios de todas las sesiones en ' + (ev['venue'] or ev['city']) + '.' if len(ev['sessions']) > 1 else ''}").strip()
    else:
        main = next((f for f in ev["fights"] if f["is_main"]), None)
        fighters = " vs ".join(x["name"] for x in main["fighters"]) if main else ev["name"]
        pre = ""
        if ev["kind"] == "ufc" and len(ev["segments"]) > 1:
            pre = f" Las preliminares empiezan a las <b>{_fmt_local(ev['segments'][0]['date'], 'America/Mexico_City')}</b>."
        title = f"Dónde ver {ev['short_name']}: {day_mx} {t_mx}{approx} MX en {ch1} | Cartelera" if ev["status"] != "post" \
            else f"{ev['short_name']}: resultados y cartelera completa | DondeVer"
        h1 = f"Dónde ver {ev['name']}: hora en México, canal y cartelera"
        if ev["status"] == "post":
            winner = next((x["name"] for x in (main["fighters"] if main else []) if x.get("winner")), "")
            answer = (f"<b>{fighters}</b> se realizó el <b>{day_mx}</b> en {ev['venue'] or ev['city']}."
                      f"{(' Ganó <b>' + winner + '</b>.') if winner else ''} Cartelera y resultados abajo.")
        else:
            answer = (f"La <b>pelea estelar {fighters}</b> es el <b>{day_mx}</b> a las <b>{t_mx}{approx} hora de México</b>."
                      f"{pre} En México se ve por <b>{ch_txt}</b>.")
        desc = (f"{ev['name']} — {day_mx} {t_mx} hora de México por {ch_txt}. Cartelera completa, hora por país "
                f"(Venezuela, Colombia, Argentina, España) y dónde ver en vivo.")
    return {"title": title, "h1": h1, "answer": answer, "desc": desc}


def _event_faq(ev: dict) -> list:
    meta = _EVENT_META[ev["kind"]]
    ch = ev["channels"].get("MX") or []
    t_mx = _fmt_local(ev["date"], "America/Mexico_City", True)
    t_ve = _fmt_local(ev["date"], "America/Caracas", True)
    t_es = _fmt_local(ev["date"], "Europe/Madrid", True)
    faq = [(f"¿A qué hora es {ev['short_name']} en México?",
            f"{'La carrera' if ev['kind'] in _RACE_KINDS else 'La pelea estelar'} es el {t_mx} hora del centro de México."
            + ("" if ev.get("time_confirmed", True) else " El horario es estimado y se confirma la semana del evento.")),
           (f"¿En qué canal pasan {ev['short_name']} en México?",
            f"En México se transmite por {', '.join(ch) if ch else 'canal por confirmar'}."),
           (f"¿A qué hora es en Venezuela y España?",
            f"En Venezuela: {t_ve}. En España: {t_es}.")]
    if ev["kind"] == "ufc":
        faq.append(("¿Dónde ver las preliminares de UFC?",
                    "Las preliminares y la cartelera estelar se transmiten completas por Paramount+ en México y Latinoamérica."))
    if ev["kind"] in _RACE_FREE_FAQ:
        faq.append(_RACE_FREE_FAQ[ev["kind"]])
    if ev["kind"] == "boxing":
        faq.append(("¿La pelea es gratis en TV abierta?",
                    "Depende del evento: TV Azteca y Canal 5 transmiten peleas selectas de boxeadores mexicanos. Si no está confirmado, la opción segura es DAZN."))
    return faq


@app.get("/evento/{slug}", response_class=HTMLResponse)
async def evento_page(request: Request, slug: str):
    """Página de evento: UFC (cartelera), F1 (sesiones del GP), Boxeo (curado)."""
    from events_api import get_event_by_slug, fetch_events
    ev = await get_event_by_slug(slug)
    if not ev:
        return templates.TemplateResponse(request, "404.html", status_code=404,
                                          context={"message": "Evento no encontrado."})
    meta = _EVENT_META[ev["kind"]]
    seo = _event_seo(ev)
    tz_rows = [{"code": c, "name": n, "flag": f, "time": _fmt_local(ev["date"], tz),
                "day": _fmt_local(ev["date"], tz, True).split(" · ")[0]} for c, n, f, tz in _EVENT_COUNTRIES]
    countries = _canales_por_pais(ev)
    related = [e for e in await fetch_events(ev["kind"], days_back=0, days_ahead=90)
               if e["slug"] != ev["slug"] and not e.get("is_minor")][:6]
    competitor_names = []
    for f in ev["fights"][:2]:
        competitor_names += [x["name"] for x in f["fighters"] if x.get("name")]
    return templates.TemplateResponse(request, "evento.html", {
        "ev": ev, "seo_title": seo["title"], "seo_h1": seo["h1"], "seo_desc": seo["desc"], "answer": seo["answer"],
        "org_name": meta["org"], "league_slug": meta["league_slug"], "sport_name": meta["sport"], "kicker": meta["kicker"],
        "date_long_mx": _fmt_local(ev["date"], "America/Mexico_City", True),
        "tz_rows": tz_rows, "countries": countries, "faq": _event_faq(ev), "related": related,
        "competitor_names": competitor_names, "is_race": ev["kind"] in _RACE_KINDS,
        "motor_links": [(k, _EVENT_META[k]["org"], _EVENT_META[k]["league_slug"]) for k in _RACE_KINDS if k != ev["kind"]],
        # Para marcar "gratis" los canales de TV abierta, por país. Ya existía
        # la función; aquí solo se expone a la plantilla.
        "es_gratis": _is_free_broadcast,
        "fmt_day": lambda iso: _fmt_local(iso, "America/Mexico_City", True).split(" · ")[0],
        "fmt_time": lambda iso: _fmt_local(iso, "America/Mexico_City"),
        "year": datetime.now(TZ_MX).year,
    })


# ── Widget embebible (backlinks): /widget/equipo/{slug}, /widget/hoy, generador /widget ──
def _widget_row(g: dict) -> dict:
    sport = g.get("sport", "")
    home_left = sport in ("soccer", "boxing", "mma")
    first = g["home"] if home_left else g["away"]
    second = g["away"] if home_left else g["home"]
    state = g["status"]["state"]
    if state == "in":
        when, sub, live = f"{first.get('score', '')}-{second.get('score', '')}", "EN VIVO", True
    elif state == "post":
        when, sub, live = f"{first.get('score', '')}-{second.get('score', '')}", "Final", False
    else:
        when, sub, live = format_mx_time(g["date"]), format_mx_day_time(g["date"]).split(" · ")[0], False
    chans = [_nombre_canal(b) for b in (g.get("broadcasts") or [])[:2]]
    return {"title": f"{first['name']} vs {second['name']}", "league": g.get("league_name", ""),
            "channels": ", ".join(c for c in chans if c), "when": when, "sub": sub, "live": live,
            # El widget es lo que vive incrustado en sitios ajenos, donde nadie
            # puede entrar a corregirlo. Si el canal sale del default de la liga
            # tiene que decirlo ahí mismo.
            "channels_confirmed": g.get("channels_confirmed", True),
            "logo": first.get("logo", ""), "url": f"/partido/{_make_game_slug(g)}"}


@app.get("/widget/equipo/{team_slug}", response_class=HTMLResponse)
async def widget_team(request: Request, team_slug: str):
    """Widget para incrustar en blogs/foros: próximos partidos del equipo con hora MX y canal."""
    info = POPULAR_TEAMS.get(team_slug)
    if not info:
        return HTMLResponse("<p style='font-family:sans-serif;font-size:13px'>Equipo no encontrado.</p>", status_code=404)
    data = await api_mis_equipos(teams=team_slug)
    payload = json.loads(data.body) if hasattr(data, "body") else data
    rows = []
    for g in payload.get("today", []):
        soccer_like = g.get("emoji") in ("⚽", "🥊")
        first, second = (g["home_name"], g["away_name"]) if soccer_like else (g["away_name"], g["home_name"])
        sh, sa = g.get("score_home", ""), g.get("score_away", "")
        score = f"{sh}-{sa}" if soccer_like else f"{sa}-{sh}"
        rows.append({"title": f"{first} vs {second}", "league": g.get("league_name", ""), "channels": g.get("channels", ""),
                     "channels_confirmed": g.get("channels_confirmed", True),
                     "when": score if g["state"] != "pre" else g.get("time_mx", ""),
                     "sub": {"in": "EN VIVO", "post": "Final"}.get(g["state"], "Hoy"), "live": g["state"] == "in",
                     "logo": g.get("home_logo", ""), "url": g.get("url") or f"/equipo/{team_slug}"})
    for g in payload.get("upcoming", []):
        if len(rows) >= 4:
            break
        rows.append({"title": f"{g['home_name']} vs {g['away_name']}", "league": g.get("league_name", ""),
                     "channels": g.get("channels", ""), "channels_confirmed": g.get("channels_confirmed", True),
                     "when": format_mx_time(g["date"]) if g.get("date") else "",
                     "sub": format_mx_day_time(g["date"]).split(" · ")[0] if g.get("date") else "", "live": False,
                     "logo": g.get("home_logo", ""), "url": f"/equipo/{team_slug}"})
    resp = templates.TemplateResponse(request, "widget.html", {
        "title": f"Dónde ver {info['name']}", "rows": rows[:4], "more_url": f"/equipo/{team_slug}",
    })
    resp.headers["Cache-Control"] = "public, max-age=300"
    resp.headers["Content-Security-Policy"] = "frame-ancestors *"
    return resp


@app.get("/widget/hoy", response_class=HTMLResponse)
async def widget_hoy(request: Request, liga: str = ""):
    """Widget 'Dónde ver hoy' (o de una liga): 5 partidos con hora MX y canal."""
    if liga and liga not in ALL_LEAGUES:
        liga = ""
    games = await get_todays_games(league_filter=liga or None)
    games = [g for g in games if g["home"]["name"] != "TBD"]
    for g in games:
        g["interest_score"] = score_game_interest(g)
    live = [g for g in games if g["status"]["state"] == "in"]
    pre = sorted([g for g in games if g["status"]["state"] == "pre"], key=lambda g: -g["interest_score"])
    rows = [_widget_row(g) for g in (live[:2] + pre)[:5]]
    lname = ALL_LEAGUES[liga][2] if liga else ""
    resp = templates.TemplateResponse(request, "widget.html", {
        "title": f"{lname} hoy" if lname else "Dónde ver hoy", "rows": rows,
        "more_url": f"/liga/{liga}" if lname else "/",
    })
    resp.headers["Cache-Control"] = "public, max-age=120"
    resp.headers["Content-Security-Policy"] = "frame-ancestors *"
    return resp


@app.get("/widget", response_class=HTMLResponse)
async def widget_generator(request: Request):
    """Página para blogs/foros/peñas: elige equipo o liga y copia el código del widget."""
    teams = sorted(({"slug": s, "name": i["name"], "league": i.get("league", "")} for s, i in POPULAR_TEAMS.items()),
                   key=lambda t: (t["league"], t["name"]))
    leagues = [(slug, v[2]) for slug, v in LEAGUES.items()]
    return templates.TemplateResponse(request, "widget_generator.html", {
        "teams": teams, "leagues": leagues, "year": datetime.now(TZ_MX).year,
    })


@app.get("/playoffs-mlb", response_class=HTMLResponse)
async def playoffs_mlb(request: Request):
    """Hub estacional: 'dónde ver playoffs MLB' — octubre es el pico de Dodgers/Yankees (GSC)."""
    now = datetime.now(TZ_MX)
    year = now.year
    all_games = await get_todays_games()
    games = [g for g in all_games if g.get("league_slug") == "mlb"
             and g.get("home", {}).get("name") != "TBD" and g.get("away", {}).get("name") != "TBD"]
    is_postseason = any(g.get("season_type") == 3 or g.get("series_note") for g in games)
    games.sort(key=lambda g: ({"in": 0, "pre": 1, "post": 2}.get(g["status"]["state"], 3), g.get("date", "")))

    upcoming = []
    try:
        upcoming = await get_upcoming_league_games("baseball", "mlb", days=7, limit=16)
    except Exception:
        pass

    mlb_ch = LEAGUE_CHANNELS_BY_COUNTRY.get("MLB", {})
    countries = []
    for cs in ("mexico", "venezuela", "panama", "republica-dominicana", "estados-unidos", "colombia"):
        meta = TEAM_COUNTRY_SEO.get(cs, {})
        chs = mlb_ch.get(cs) or _DEFAULT_LATAM_CHANNELS
        countries.append({"slug": cs, "name": meta.get("name", cs), "flag": meta.get("flag", ""), "channels": chs})

    live = [g for g in games if g["status"]["state"] == "in"]
    pre = [g for g in games if g["status"]["state"] == "pre"]
    _sn = lambda n: _short_team_name(n, "MLB")
    if is_postseason and live:
        g = live[0]
        seo_title = f"Playoffs MLB {year} EN VIVO: {_sn(g['away']['name'])} vs {_sn(g['home']['name'])} | Dónde ver"
    elif is_postseason and pre:
        g = pre[0]
        t = format_mx_time(g.get("date", ""))
        ch = _nombre_canal((g.get("broadcasts") or [{}])[0])
        seo_title = f"Playoffs MLB {year} hoy: {_sn(g['away']['name'])} vs {_sn(g['home']['name'])} {t} MX{(' en ' + ch) if ch else ''}"
    else:
        seo_title = f"Dónde ver los playoffs MLB {year}: canales, horarios y calendario | DondeVer"
    seo_h1 = f"Dónde ver los playoffs de MLB {year} en vivo"
    seo_desc = (f"Postemporada MLB {year}: dónde ver cada juego en México (ESPN MX, Disney+, Fox Sports MX), "
                f"Venezuela, Panamá y República Dominicana. Serie de Comodines, Series Divisionales, "
                f"Series de Campeonato y Serie Mundial con horarios locales.")
    hero_text = (f"Todos los juegos de la postemporada {year} con canal y horario de México. "
                 f"Serie de Comodines, Divisionales, Series de Campeonato y Serie Mundial.")
    top_teams = [("dodgers", "Dodgers"), ("yankees", "Yankees"), ("phillies", "Phillies"), ("padres", "Padres"),
                 ("mets", "Mets"), ("red-sox", "Red Sox"), ("braves", "Braves"), ("astros", "Astros"),
                 ("cubs", "Cubs"), ("orioles", "Orioles"), ("blue-jays", "Blue Jays"), ("brewers", "Brewers")]
    faq = [
        (f"¿Cuándo empiezan los playoffs de MLB {year}?",
         "La postemporada arranca a inicios de octubre con la Serie de Comodines y termina con la Serie Mundial a finales de octubre. Aquí verás cada juego con su horario de México el mismo día."),
        ("¿En qué canal pasan los playoffs de MLB en México?",
         "ESPN MX y Disney+ transmiten la postemporada en México; Fox Sports MX tiene juegos selectos. MLB.TV ofrece todos los juegos en streaming."),
        ("¿Dónde ver la Serie Mundial en Venezuela, Panamá o República Dominicana?",
         "Por ESPN Latinoamérica y Disney+. En Panamá también TVMax cubre béisbol y en República Dominicana CDN Deportes."),
        ("¿A qué hora juegan los Dodgers y los Yankees en playoffs?",
         "Consulta la página de cada equipo: el título muestra la hora de México y el canal del juego de hoy, y puedes elegir tu país para ver la hora local."),
    ]

    return templates.TemplateResponse(request, "playoffs_mlb.html", {
        "seo_title": seo_title, "seo_h1": seo_h1, "seo_desc": seo_desc, "hero_text": hero_text,
        "year": year, "games": games, "upcoming": upcoming, "is_postseason": is_postseason,
        "countries": countries, "top_teams": top_teams, "faq": faq,
        "today_display": format_date_es(now),
        "format_mx_time": format_mx_time, "format_mx_day_time": format_mx_day_time,
    })


# ══════════════════════════════════════════════════════════════════════
#  RESULTADOS
# ══════════════════════════════════════════════════════════════════════
#
# De dónde sale esto. Un usuario le dijo a Alejandro: "yo entro a buscar
# resultados". Fui a comprobarlo a Search Console (90 días, 05/11/2026):
#
#     consultas que contienen "resultado"   0 clics · 54 impresiones
#     consultas que contienen "marcador"    0 clics ·  5 impresiones
#
# Un cero ahí NO significa que no haya demanda: Search Console sólo informa
# de consultas donde ya aparecemos, y no aparecíamos. Lo que sí demuestra es
# que de ese tráfico no capturábamos nada.
#
# Y el motivo estaba en casa: /?date=2026-11-04 ya generaba una página cuyo
# propio <title> decía "Resultados y horarios"… con noindex puesto por
# nosotros (tarea #42). El noindex era correcto para un calendario infinito
# de fechas; lo que faltaba era una sección acotada y enlazada.
#
# Acotada quiere decir: sólo hacia atrás, sólo 30 días, e indexables sólo
# los 7 últimos. Más allá son páginas delgadas que repiten el mismo molde,
# que es exactamente lo que el noindex original quería evitar.
_RES_DIAS_INDEXABLES = 7
_RES_DIAS_MAXIMO = 30


def _res_dia_valido(d):
    """La fecha cae dentro de la ventana permitida (hoy ... hoy-30)."""
    hoy = datetime.now(TZ_MX).date()
    return hoy - timedelta(days=_RES_DIAS_MAXIMO) <= d <= hoy


def _res_tira_dias(activa, base="/resultados"):
    """Los siete chips de arriba. Sólo pasado: 'resultados de mañana' no existe."""
    hoy = datetime.now(TZ_MX).date()
    salida = []
    for i in range(0, 7):
        d = hoy - timedelta(days=i)
        salida.append({
            # El de hoy NO dice "Hoy": esa palabra es de la pestaña de
            # arriba, que significa otra cosa (lo que se juega hoy). Aquí
            # todo son resultados, así que el chip lleva el día. "Ayer" se
            # queda porque es el que más se busca y no se confunde con nada.
            "nombre": "Ayer" if i == 1 else _DIAS_ES[d.weekday()][:3],
            "num": d.day,
            "mes": _MESES_ES[d.month - 1][:3],
            "url": "/resultados" if i == 0 else f"/resultados/{d.isoformat()}",
            "activo": d == activa,
        })
    return salida


async def _res_terminados(fechas):
    """Partidos ya jugados de una o varias fechas, agrupados por liga.

    Las fechas se piden en paralelo. get_todays_games cachea por fecha, así
    que pedir tres días aquí no son tres llamadas por visita: son las mismas
    que ya hace el resto del sitio para esos días.
    """
    import asyncio as _a
    listas = await _a.gather(*[
        get_todays_games(date_str=f.strftime("%Y%m%d"), persist=False) for f in fechas
    ], return_exceptions=True)

    juegos = []
    for l in listas:
        if isinstance(l, Exception):
            continue
        juegos.extend(l or [])

    grupos = {}
    vistos = set()
    for g in juegos:
        if not isinstance(g, dict):
            continue
        if (g.get("status") or {}).get("state") != "post":
            continue
        gid = g.get("id")
        if gid in vistos:          # un partido puede salir en dos fechas por zona horaria
            continue
        vistos.add(gid)
        g["slug"] = _make_game_slug(g)
        g["hora_texto"] = format_mx_day_time(g.get("date", "")) or ""
        nombre = g.get("league_name") or "Otros"
        if nombre not in grupos:
            grupos[nombre] = {
                "emoji": g.get("emoji", ""),
                "slug": g.get("league_slug", ""),
                # El deporte de la liga, para el filtro de arriba. Sale del
                # primer partido porque una liga no mezcla deportes.
                "sport": g.get("sport", ""),
                "games": [],
            }
        grupos[nombre]["games"].append(g)

    # La liga con más partidos arriba. En la portada manda lo que queda por
    # ver; aquí no queda nada por ver, así que manda el volumen.
    return dict(sorted(grupos.items(), key=lambda kv: -len(kv[1]["games"])))


def _res_enlaces_ligas(grupos):
    """Chips a /resultados/liga/{slug}, sólo de ligas que de verdad tenemos."""
    salida = []
    for nombre, d in grupos.items():
        if d.get("slug") and d["slug"] in LEAGUES:
            salida.append({"slug": d["slug"], "nombre": nombre, "emoji": d.get("emoji", "")})
    return salida[:14]


_DIRECTORIO_LIGAS_CACHE: list = []


def _directorio_ligas() -> list:
    """Las 70 ligas agrupadas por deporte, para enlazarlas todas.

    POR QUÉ: `/liga/{slug}` no tenía ningún índice. La portada solo enlaza
    las ligas con tabla cargada ESE día, y `/resultados` como mucho catorce,
    y solo las que tuvieron resultados recientes (ver `_res_enlaces_ligas`,
    que corta en [:14]). El resto quedaba sostenido por el sitemap, igual que
    les pasaba a 26 de los 39 canales.

    Son 70 páginas, el triple que los canales, y entre ellas está
    `/liga/lvbp`: 1.008 clics en 28 días, la cuarta del sitio.

    Se construye desde LEAGUES y LEAGUES_INDIVIDUAL, que son las mismas
    listas de las que depende la ruta `/liga/{slug}` para no devolver 404.
    """
    # Caché a mano y no @lru_cache: functools se importa 350 líneas más
    # abajo en este archivo, así que el decorador no existe todavía aquí.
    if _DIRECTORIO_LIGAS_CACHE:
        return _DIRECTORIO_LIGAS_CACHE

    _NOMBRE_DEPORTE = {
        "soccer": "Fútbol", "football": "Fútbol americano",
        "basketball": "Básquetbol", "baseball": "Béisbol",
        "hockey": "Hockey", "mma": "Artes marciales", "boxing": "Boxeo",
        "motor": "Motor", "racing": "Motor", "tennis": "Tenis",
        "golf": "Golf", "handball": "Balonmano",
    }
    por_deporte: dict = {}
    # ALL_LEAGUES = LEAGUES + LEAGUES_INDIVIDUAL (nascar, indycar, atp, wta,
    # pga). Se usa ALL_LEAGUES porque es exactamente el catálogo del que
    # depende la ruta /liga/{slug} para no devolver 404.
    fuentes = [ALL_LEAGUES]
    # /liga/asobal tiene ruta propia, declarada antes del comodín, así que no
    # está en ALL_LEAGUES. Era una de las páginas que el código ya
    # documentaba como huérfana (ver el comentario del sitemap): si no se
    # añade a mano aquí, este directorio la vuelve a dejar fuera.
    extra = {"asobal": ("handball", "", "Balonmano ASOBAL", "\U0001f93e")}
    for fuente in fuentes + [extra]:
        for slug, datos in fuente.items():
            try:
                deporte, _id, nombre, emoji = datos
            except (ValueError, TypeError):
                continue
            por_deporte.setdefault(deporte, []).append(
                {"slug": slug, "nombre": nombre, "emoji": emoji})
    for lista in por_deporte.values():
        lista.sort(key=lambda x: x["nombre"].lower())
    # Fútbol y béisbol primero: son el 46 de los 63 partidos de un día normal
    # y de donde sale el tráfico (LVBP, Liga MX, Copa del Rey).
    orden = ["soccer", "baseball", "basketball", "football", "hockey",
             "tennis", "golf", "motor", "racing", "mma", "boxing", "handball"]
    salida = [
        {"deporte": d, "nombre": _NOMBRE_DEPORTE.get(d, d.title()),
         "ligas": por_deporte[d]}
        for d in orden if d in por_deporte
    ]
    salida += [
        {"deporte": d, "nombre": _NOMBRE_DEPORTE.get(d, d.title()), "ligas": v}
        for d, v in por_deporte.items() if d not in orden
    ]
    # Asignación, no extend: con extend, dos llamadas que se entrelazaran
    # dejarían el doble de grupos en la caché. Hoy no puede pasar porque
    # entre el `if` de arriba y esta línea no hay ningún await, pero basta
    # con que alguien convierta una de estas rutas en `def` —FastAPI la
    # movería al threadpool— para que sí. Probado: con cuatro hilos
    # entrelazados a la fuerza salían 40 grupos en vez de 10.
    _DIRECTORIO_LIGAS_CACHE[:] = salida
    return _DIRECTORIO_LIGAS_CACHE


async def _res_render(request, fechas, *, activa, titulo_h1, subtitulo, seo_title,
                      seo_desc, canonical, noindex, cuando_texto="",
                      liga_nombre="", base_tira="/resultados"):
    grupos = await _res_terminados(fechas)
    return templates.TemplateResponse("resultados.html", {
        "request": request,
        "sports_grouped": grupos,
        "dias": _res_tira_dias(activa, base_tira),
        "ligas_enlaces": _res_enlaces_ligas(grupos) if not liga_nombre else [],
        "directorio_ligas": _directorio_ligas(),
        "h1": titulo_h1,
        "subtitulo": subtitulo,
        "seo_title": seo_title,
        "seo_desc": seo_desc,
        "canonical": canonical,
        "noindex": noindex,
        "cuando_texto": cuando_texto,
        "liga_nombre": liga_nombre,
        "now": datetime.now,
    })


@app.get("/resultados", response_class=HTMLResponse)
async def resultados_hub(request: Request):
    """Hub: lo que ya terminó hoy y lo de ayer, que es lo que se busca."""
    hoy = datetime.now(TZ_MX).date()
    ayer = hoy - timedelta(days=1)
    return await _res_render(
        request, [hoy, ayer], activa=hoy,
        titulo_h1='Resultados de <span class="accent">hoy y ayer</span>',
        subtitulo="Marcadores finales de futbol, beisbol, NFL, NBA y mas",
        seo_title="Resultados de hoy: marcadores finales de todos los deportes | DondeVer",
        seo_desc=("Marcadores finales de hoy y ayer: Liga MX, LaLiga, Champions, NFL, "
                  "NBA, MLB, LVBP y mas. Quien gano, con marcador y resumen."),
        canonical="/resultados", noindex=False,
        cuando_texto="hoy ni ayer")


@app.get("/resultados/liga/{league_slug}", response_class=HTMLResponse)
async def resultados_liga(request: Request, league_slug: str):
    """Resultados recientes de una liga. Tres dias: una jornada entera en
    casi todas, y acota el coste a tres peticiones que ya estan cacheadas."""
    if league_slug not in LEAGUES:
        raise HTTPException(status_code=404, detail="Liga no encontrada")
    _sport, _lid, nombre, emoji = LEAGUES[league_slug]
    hoy = datetime.now(TZ_MX).date()
    fechas = [hoy - timedelta(days=i) for i in range(0, 3)]

    grupos = await _res_terminados(fechas)
    grupos = {k: v for k, v in grupos.items() if v.get("slug") == league_slug}

    return templates.TemplateResponse("resultados.html", {
        "request": request,
        "sports_grouped": grupos,
        "dias": _res_tira_dias(hoy),
        "ligas_enlaces": [],
        "directorio_ligas": _directorio_ligas(),
        "h1": f'Resultados de <span class="accent">{nombre}</span>',
        "subtitulo": "Marcadores finales de los ultimos dias",
        "seo_title": f"Resultados de {nombre}: marcadores y quien gano | DondeVer",
        "seo_desc": (f"Resultados recientes de {nombre}. Marcador final de cada partido, "
                     f"con resumen y donde se transmitio."),
        "canonical": f"/resultados/liga/{league_slug}",
        # Sin partidos no hay contenido: que no entre al indice un molde vacio.
        "noindex": not grupos,
        "cuando_texto": "",
        "liga_nombre": nombre,
        "now": datetime.now,
    })


@app.get("/resultados/{fecha}", response_class=HTMLResponse)
async def resultados_fecha(request: Request, fecha: str):
    """Resultados de un dia concreto. YYYY-MM-DD y dentro de la ventana."""
    try:
        d = datetime.strptime(fecha, "%Y-%m-%d").date()
    except ValueError:
        raise HTTPException(status_code=404, detail="Fecha no valida")
    if not _res_dia_valido(d):
        raise HTTPException(status_code=404, detail="Fecha fuera de rango")

    hoy = datetime.now(TZ_MX).date()
    if d == hoy:
        return RedirectResponse(url="/resultados", status_code=301)

    largo = _fecha_es_larga(d)
    dias_atras = (hoy - d).days
    return await _res_render(
        request, [d], activa=d,
        titulo_h1=f'Resultados del <span class="accent">{d.day} de {_MESES_ES[d.month - 1]}</span>',
        subtitulo=largo.capitalize(),
        seo_title=f"Resultados del {d.day} de {_MESES_ES[d.month - 1]} de {d.year}: todos los marcadores | DondeVer",
        seo_desc=(f"Marcadores finales del {largo}. Futbol, beisbol, NFL, NBA y mas, "
                  f"con el resultado de cada partido."),
        canonical=f"/resultados/{d.isoformat()}",
        # Mas alla de una semana son paginas delgadas que repiten el molde.
        noindex=dias_atras > _RES_DIAS_INDEXABLES,
        cuando_texto=f"el {largo}")


@app.get("/gratis-hoy", response_class=HTMLResponse)
async def free_today(request: Request):
    """Landing page: free sports events today — TV abierta & free streaming."""
    games = await get_todays_games()

    # Attach odds to upcoming/live games
    odds_leagues = set()
    for g in games:
        if g["status"]["state"] in ("pre", "in"):
            odds_leagues.add(g.get("league_slug", ""))
    from sports_api import ODDS_PRIORITY_LEAGUES
    sorted_leagues = sorted(
        odds_leagues,
        key=lambda ls: ODDS_PRIORITY_LEAGUES.index(ls) if ls in ODDS_PRIORITY_LEAGUES else 99,
    )
    odds_by_league: dict[str, list] = {}

    async def _fetch_one_odds_gratis(ls):
        try:
            ol = await fetch_odds(ls)
            return (ls, ol) if ol else None
        except Exception:
            return None

    _odds_results = await asyncio.gather(
        *[_fetch_one_odds_gratis(ls) for ls in sorted_leagues]
    )
    for r in _odds_results:
        if r:
            odds_by_league[r[0]] = r[1]
    for g in games:
        ls = g.get("league_slug", "")
        if g["status"]["state"] in ("pre", "in") and ls in odds_by_league:
            g["odds"] = match_odds_to_game(g, odds_by_league[ls])
        else:
            g["odds"] = None
        g["prediction"] = _quick_prediction_from_odds(g) if g.get("odds") else None

    # Filter free games
    free_games = [
        g for g in games
        if g["status"]["state"] in ("pre", "in")
        and any(_is_free_broadcast(_nombre_canal(b)) for b in g.get("broadcasts", []))
    ]
    for g in free_games:
        g["free_channels"] = [
            _nombre_canal(b) for b in g.get("broadcasts", [])
            if _is_free_broadcast(_nombre_canal(b))
        ]
        g["interest_score"] = score_game_interest(g)

    # Group by sport
    free_by_sport: dict[str, list] = {}
    for g in free_games:
        s = g.get("sport", "other")
        free_by_sport.setdefault(s, []).append(g)

    today = datetime.now(TZ_MX)

    return templates.TemplateResponse(
        request,
        "gratis_hoy.html",
        context={
            "free_games": free_games,
            "free_by_sport": free_by_sport,
            "total_free": len(free_games),
            "today_display": format_date_es(today),
        },
    )


@app.get("/canales-tv", response_class=HTMLResponse)
async def canales_ads_page(request: Request):
    """Clean landing page for Google Ads — no betting/affiliate content."""
    games = await get_todays_games()

    sports_grouped = {}
    for game in games:
        league_name = game["league_name"]
        if league_name not in sports_grouped:
            sports_grouped[league_name] = {
                "emoji": game["emoji"],
                "games": [],
            }
        sports_grouped[league_name]["games"].append(game)

    return templates.TemplateResponse(
        request,
        "canales.html",
        context={
            "games": games,
            "sports_grouped": sports_grouped,
            "total_games": len(games),
        },
    )


async def get_todays_games(*args, **kwargs):
    """get_todays_games de sports_api, con los emisores ya saneados.

    Todas las rutas del sitio piden los partidos por aquí, así que éste es el
    único sitio donde hay que acordarse. Ver _normalizar_emisores para el
    porqué: la caída del 23/11/2026, en la que /canal/*, /canales y la
    portada se caían por un emisor que llegaba como texto plano.
    """
    return _normalizar_emisores(await _get_todays_games_crudo(*args, **kwargs))


def _normalizar_emisores(juegos):
    """Deja todos los `broadcasts` como diccionarios con clave "channel". In-place.

    LA RED DE LA CAÍDA DEL 23/11/2026. La causa concreta de aquel día está
    arreglada en su origen (_marcar_lvbp_lunes, sports_api); esto existe para
    que el siguiente emisor mal formado no vuelva a tumbar el sitio.

    Parchear los sitios que leen el emisor no bastaba: la portada seguía
    cayendo porque el fallo estaba también en la PLANTILLA, en el macro
    primary_channel_tag de index.html:

        {%- if ... not b.get('is_us_regional') -%}

    Jinja llama .get() sobre lo que le des, y si el emisor llegó como texto
    plano en vez de diccionario, revienta igual que en Python. Perseguir eso
    plantilla por plantilla —son diez— es garantizar que se vuelva a escapar
    una.

    Así que se normaliza UNA vez, en la puerta de entrada: a partir de aquí
    nadie más tiene que acordarse. Texto plano → {"channel": texto}. None y
    los que no tienen nombre → fuera. Diccionario sin "channel" pero con
    "name" → se le copia. Lo demás se respeta tal cual, incluidos "info",
    "logo" e "is_us_regional", que el resto del código sí usa.
    """
    for g in juegos or []:
        bcs = g.get("broadcasts")
        if not isinstance(bcs, list):
            continue
        limpios = []
        for b in bcs:
            nombre = _nombre_canal(b)
            if not nombre:
                continue              # None, {}, o un emisor sin nombre: no aporta nada
            if isinstance(b, dict):
                if b.get("channel") != nombre:
                    b = {**b, "channel": nombre}
                limpios.append(b)
            else:
                limpios.append({"channel": nombre})
        if limpios != bcs:
            g["broadcasts"] = limpios
    return juegos


def _nombre_canal(b) -> str:
    """El nombre de un emisor, venga como venga. Nunca lanza.

    CAÍDA EN PRODUCCIÓN, 23/11/2026. Todas las páginas /canal/* y /canales
    devolvían 503 mientras el resto del sitio respondía 200 en menos de 300 ms.
    El cuerpo del error era nuestro —{"error":"temporalmente no disponible"}—,
    o sea el manejador global de excepciones convirtiendo un fallo real.

    CAUSA RAÍZ, encontrada al revisar: _marcar_lvbp_lunes en sports_api metía
    el emisor del partido que la LVBP sube a YouTube con la clave "name" y sin
    "channel". Era el único sitio del código que creaba un emisor así, y sólo
    se ejecuta los LUNES y con la LVBP en temporada: por eso el domingo 22 el
    sitio funcionó y facturó 91,47 MXN, y el lunes 23 se cayó. Ya está
    corregido allí; esto se queda como red.

    Lo que reventaba eran las dos rutas que leían el nombre con corchetes:

        /canales        ch = b["channel"]              → KeyError
        /canal/{slug}   _slugify_channel(b["channel"]) → KeyError

    OJO, y esto lo dije mal en su momento: NO eran las únicas dos lecturas con
    corchetes del fichero, había siete. Las otras cinco iban detrás de un
    .get() que las protegía o viven en rutas de poco tráfico. Todas quedaron
    pasando por aquí de todos modos.

    No se reprodujo en local porque aquí las APIs están bloqueadas y los
    partidos llegan sin emisores: la línea no se ejecuta nunca.

    Por qué importa: /canal/azteca-7 mide 28,6 % de CTR desde Estados Unidos
    —el tráfico que paga RPM 81,35 contra los 13,61 de México— y llevaba
    caída. Un 503 sostenido además saca la página del índice.
    """
    if isinstance(b, dict):
        return (b.get("channel") or b.get("name") or "").strip()
    if isinstance(b, str):
        return b.strip()
    return ""


def _slugify_channel(name: str) -> str:
    """Turn a channel name into a URL-safe slug: 'ESPN MX' -> 'espn-mx', 'Disney+' -> 'disney', 'MLB.TV' -> 'mlbtv'.
    ÚNICA regla de slug de canal: la usan /canales, /canal/ y el filtro Jinja `channel_slug` de las cards."""
    import re, unicodedata
    s = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode()
    s = s.replace("+", " plus")            # ESPN+ → espn-plus (distinto de ESPN); Disney+ → disney-plus
    s = re.sub(r"[^\w\s-]", "", s).strip().lower()
    return re.sub(r"[\s_]+", "-", s)


_CHANNEL_SLUG_LEGACY = {
    "disney": "disney-plus", "paramount": "paramount-plus", "appletv": "apple-tv-plus", "apple-tv": "apple-tv-plus",
    "mlb.tv": "mlbtv", "mlb-tv": "mlbtv", "nba.tv": "nbatv", "nba-tv": "nbatv", "nfl.tv": "nfltv", "nhl.tv": "nhltv",
    "espnplus": "espn-plus", "star-plus": "disney-plus", "star": "disney-plus",
}


def _canon_channel_slug(slug: str) -> str:
    """Normaliza variantes viejas de URL a la canónica de _slugify_channel."""
    s = (slug or "").lower().strip().strip("-")
    return _CHANNEL_SLUG_LEGACY.get(s, s.replace(".", ""))


templates.env.filters["channel_slug"] = _slugify_channel


# ── Enlazar canales desde cualquier plantilla ────────────
# Las fichas de equipo y de liga pintaban el canal como texto plano. Resultado:
# las 122 páginas /canal/ no recibían ni un enlace interno desde las dos
# secciones más grandes del sitio (423 equipos, 57 ligas) y se quedaban en
# posición 20 pese a convertir al 3.6% contra 1.4% del promedio.
#
# La regla de abajo es la MISMA que usa la ruta /canal/ para decidir un 404.
# Tiene que serlo: si enlazáramos con un criterio distinto, estaríamos
# fabricando enlaces internos rotos, que es justo lo que queremos evitar.

# Excepciones al filtro de abajo. La regla `^[kw][a-z]{2,3}(-|\d|$)` busca
# afiliadas locales de EE. UU. (KFAA-TV, WXIX…), pero también atrapa por error
# a canales latinos que empiezan con W: "win-sports-plus" cae en la trampa
# porque "win-" encaja en el patrón. Cada entrada de aquí es un falso positivo
# comprobado, no una suposición.
_REGIONAL_OK = {"win-sports", "win-sports-plus", "win-play", "willow-tv",
                "wwe-network", "wapa-deportes",
                "mlb.tv", "nba.tv", "nfl.tv", "nhl.tv"}
_RE_REGIONAL_US = re.compile(
    r"(fanduel-sn|bally|nbc-sports-(?!mx)|root-sports|marquee|yes-network|^sny$|^nesn$|^masn|"
    r"^sportsnet|^[a-z]+\.tv$|fox\d{1,2}$|cbs\)|\(cbs|\(nbc|\(abc|\(fox)")


def _es_regional_us(channel_slug: str) -> bool:
    """Afiliada local o RSN de EE. UU.: inútil para la audiencia de LATAM."""
    if channel_slug in _REGIONAL_OK:
        return False
    return bool(re.match(r"^[kw][a-z]{2,3}(-|\d|$)", channel_slug)
                or _RE_REGIONAL_US.search(channel_slug))


def _pagina_curada(channel_slug: str):
    return CHANNEL_PAGES.get(channel_slug) or next(
        (v for k, v in CHANNEL_PAGES.items() if _canon_channel_slug(k) == channel_slug), None)


from functools import lru_cache


@lru_cache(maxsize=1)
def _slug_por_canal() -> dict:
    """Nombre exacto de canal → slug de su página.

    Lista blanca a propósito, en vez de enlazar cualquier cadena que venga en
    los datos. Dos razones medidas:

      · La página /canal/ muestra los partidos de HOY. Un canal desconocido sin
        partidos hoy devuelve 404 por diseño. Enlazarlo desde una ficha de
        equipo que muestra un partido de la semana pasada fabricaría un enlace
        roto.
      · El mismo canal llega con nombres distintos. "ESPN2" da /canal/espn2,
        que es la URL con tráfico real; "ESPN 2" daría /canal/espn-2, una URL
        gemela que partiría la señal en dos.

    Con 157 nombres en CHANNEL_ALIASES queda cubierto todo lo que tiene
    tráfico; lo raro se queda como texto, que es lo que ya era.

    Para los canales curados el slug sale de la CLAVE de CHANNEL_PAGES, no de
    slugificar el nombre: la entrada "espn2" se muestra como "ESPN 2", y
    slugificar ese nombre daría "espn-2", una URL gemela de la que sí tiene
    tráfico.
    """
    from config import CHANNEL_ALIASES as _CH_ALIAS
    mapa = {}
    for nombre in list(_CH_ALIAS) + list(STREAMING_AFFILIATES):
        if isinstance(nombre, str) and nombre.strip():
            mapa[nombre.strip()] = _canon_channel_slug(_slugify_channel(nombre))
    for slug, info in CHANNEL_PAGES.items():   # gana sobre lo anterior
        if info.get("name"):
            mapa[info["name"].strip()] = _canon_channel_slug(slug)
    return mapa


def canal_url(channel_name: str):
    """URL de la página del canal, o None si no deberíamos enlazarla.

    Devolver None es parte del diseño: la plantilla pinta texto plano y no un
    enlace roto.
    """
    if not channel_name or not isinstance(channel_name, str):
        return None
    slug = _slug_por_canal().get(channel_name.strip())
    if not slug or _es_regional_us(slug):
        return None
    return f"/canal/{slug}"


templates.env.globals["canal_url"] = canal_url
templates.env.filters["canal_url"] = canal_url


@app.get("/canales", response_class=HTMLResponse)
async def canales_index(request: Request):
    """Channel index — list all channels broadcasting today with game counts."""
    games = await get_todays_games()

    # Build channel -> games mapping
    channels: dict[str, dict] = {}
    for g in games:
        for b in g.get("broadcasts", []):
            ch = _nombre_canal(b)
            if not ch:
                continue
            slug = _slugify_channel(ch)
            if slug not in channels:
                saff = STREAMING_AFFILIATES.get(ch)
                channels[slug] = {
                    "name": ch,
                    "slug": slug,
                    "games": [],
                    "is_streaming": saff is not None,
                    "bg": saff["bg"] if saff else "#6b7280",
                    "color": saff["color"] if saff else "white",
                }
            channels[slug]["games"].append(g)

    # Sort: most games first
    sorted_channels = sorted(channels.values(), key=lambda c: len(c["games"]), reverse=True)

    # ── Directorio COMPLETO de canales, siempre ──────────────────────────
    #
    # Esta lista se construía solo con los canales que transmiten HOY. El
    # efecto, medido el 17/12/2026: 26 de los 39 canales curados no tenían NI
    # UN enlace interno fijo en todo el sitio. Entre ellos `ivc` y
    # `bym-sport`, que son la segunda y la tercera página del sitio por
    # tráfico orgánico (1.073 y 1.021 clics en 28 días, 2.094 entre las dos).
    #
    # Fuera de la temporada de su liga esas páginas quedaban sostenidas
    # únicamente por el sitemap: sin enlaces, Google las rastrea menos y les
    # reparte menos autoridad, justo cuando dejan de aparecer entre los
    # partidos del día.
    #
    # El directorio usa CHANNEL_PAGES, que es la misma lista blanca que
    # decide si /canal/{slug} devuelve 200 o 404 (ver _pagina_curada). Tiene
    # que ser la misma: enlazar con otro criterio sería fabricar enlaces
    # internos rotos, que es lo contrario de lo que se busca.
    _hoy = {c["slug"] for c in sorted_channels}
    _PAIS_NOMBRE = {
        "MX": "México", "US": "Estados Unidos", "VE": "Venezuela",
        "ES": "España", "AR": "Argentina", "CO": "Colombia", "PE": "Perú",
        "CL": "Chile", "DO": "República Dominicana", "PA": "Panamá",
        "LATAM": "Latinoamérica",
    }
    directorio: dict = {}
    for _slug, _info in CHANNEL_PAGES.items():
        _pais = _info.get("country", "LATAM")
        # El slug CANÓNICO, no la clave cruda. CHANNEL_PAGES tiene
        # "apple-tv" pero _canon_channel_slug lo manda a "apple-tv-plus", así
        # que enlazar la clave era enlazar internamente a un 301: un rastreo
        # de más y autoridad con descuento, justo en la página que este
        # cambio quiere rescatar.
        directorio.setdefault(_pais, []).append({
            "slug": _canon_channel_slug(_slug),
            "name": _info.get("name", _slug),
            "type": _info.get("type", "cable"),
            "hoy": _slug in _hoy,
        })
    for _lista in directorio.values():
        _lista.sort(key=lambda c: c["name"].lower())
    # México y Estados Unidos primero: son el mercado principal y el que más
    # paga (RPM 297 contra 11 de Venezuela, AdSense 10-16/12/2026).
    _orden = ["MX", "US", "VE", "ES", "AR", "CO", "PE", "CL", "DO", "PA",
              "LATAM"]
    directorio_ordenado = [
        {"pais": p, "nombre": _PAIS_NOMBRE.get(p, p), "canales": directorio[p]}
        for p in _orden if p in directorio
    ] + [
        {"pais": p, "nombre": _PAIS_NOMBRE.get(p, p), "canales": v}
        for p, v in directorio.items() if p not in _orden
    ]

    return templates.TemplateResponse(
        request,
        "canales_index.html",
        context={
            "channels": sorted_channels,
            "total_channels": len(sorted_channels),
            "total_games": len(games),
            "directorio": directorio_ordenado,
            "total_curados": len(CHANNEL_PAGES),
        },
    )


# Ruta de streaming oficial por canal, solo donde está verificada (ver /streaming, sept 2026).
# No inventamos números de cable ni listas de operadores: eso cambia por región y proveedor.
CHANNEL_STREAM_ROUTE = {
    "tudn": ("ViX Premium", "La programación de TUDN se ve en ViX Premium con suscripción."),
    "espn": ("Disney+", "En México, los canales ESPN se ven dentro de Disney+ (planes con ESPN)."),
    "espn2": ("Disney+", "En México, los canales ESPN se ven dentro de Disney+ (planes con ESPN)."),
    "espn-mx": ("Disney+", "En México, los canales ESPN se ven dentro de Disney+ (planes con ESPN)."),
    "espn-deportes": ("Disney+", "En México, los canales ESPN se ven dentro de Disney+ (planes con ESPN)."),
    "tnt-sports": ("HBO Max", "TNT Sports comparte derechos con HBO Max en México."),
    "canal-5": ("ViX", "Canal 5 es TV abierta; su señal también está en ViX."),
    "fox-sports-mx": ("Fox One", "Fox One es la app de streaming de Fox Sports México."),
}

# El país de cada canal, con nombre, para no afirmar fuera de él lo que sólo
# vale ahí.
#
# POR QUÉ EXISTE. /canal/azteca-7 decía "Es televisión abierta: se ve gratis
# con antena", y la FAQ remataba con "¿Azteca 7 es gratis? Sí". En México es
# cierto. En Estados Unidos no, y Estados Unidos es justo donde esa página
# convierte mejor de todo el sitio: 21,6 % de CTR en 28 días, medido el
# 26/11/2026 en Search Console. O sea, al paisano que llega —y llega casi
# todo el que nos ve— le dábamos la respuesta equivocada para donde está.
#
# No se arregla afirmando otra cosa: decir por qué operador se ve Azteca 7 en
# EE. UU. exigiría verificar derechos canal por canal. Se arregla dejando de
# afirmar. Donde no lo tenemos comprobado, se dice que no lo tenemos
# comprobado.
#
# LATAM queda fuera a propósito: no es un país, y "en LATAM se ve gratis con
# antena" no significa nada para nadie.
_PAIS_CANAL_NOMBRE = {
    "MX": "México", "US": "Estados Unidos", "VE": "Venezuela",
    "ES": "España", "DO": "República Dominicana", "PA": "Panamá",
}

_CHANNEL_TYPE_HOWTO = {
    "broadcast": "Es televisión abierta: se ve gratis con antena o en la señal digital de tu zona, sin suscripción.",
    "cable": "Es un canal de televisión de paga: necesitas un plan de cable o satélite que lo incluya, o la app oficial del canal iniciando sesión con tu proveedor.",
    "streaming": "Es una plataforma de streaming: se ve por internet con una suscripción, sin necesidad de cable.",
}


_SEMANA_DIAS = 7
_SEMANA_CACHE = _TTLCache(maxsize=2, ttl=1800)
_SEMANA_LOCK = asyncio.Lock()


async def _juegos_de_la_semana(days: int = _SEMANA_DIAS) -> list:
    """[(datetime, [juegos]), …] para los próximos `days` días.

    Se calcula UNA sola vez cada media hora para todo el sitio, no una vez por
    página de canal. Esto no es microoptimización: cada get_todays_games abre
    del orden de cuarenta peticiones a las APIs, así que siete días por ciento
    veintidós páginas de canal serían decenas de miles de llamadas. Con el
    índice compartido son siete, y las páginas solo filtran en memoria.

    El lock existe por la misma razón que los 520 de la semana pasada: si diez
    peticiones simultáneas encuentran el caché vacío, lo construyen diez veces
    y saturan la única CPU del plan. Con el lock lo construye una y las otras
    nueve esperan. El fetch de adentro es secuencial a propósito: en paralelo
    terminaría antes pero con siete ráfagas de cuarenta peticiones encima.
    """
    base = datetime.now(TZ_MX)
    clave = f"{base.strftime('%Y%m%d')}:{days}"
    hit = _SEMANA_CACHE.get(clave)
    if hit is not None:
        return hit
    async with _SEMANA_LOCK:
        # Otra petición pudo haberlo construido mientras esperábamos el lock.
        hit = _SEMANA_CACHE.get(clave)
        if hit is not None:
            return hit
        out = []
        for d in range(1, days + 1):
            dt = base + timedelta(days=d)
            try:
                out.append((dt, await get_todays_games(date_str=dt.strftime("%Y%m%d"))))
            except Exception:
                out.append((dt, []))
        _SEMANA_CACHE[clave] = out
        return out


async def _channel_week(channel_slug: str, days: int = _SEMANA_DIAS) -> list:
    """La semana del canal, agrupada por día: [{date, label, sub, games}, …].

    Solo aparecen los días que tienen algo. FotMob resuelve esto al revés —en
    su guía de TV mexicana enseña siete pestañas y seis dicen "No hay partidos
    en directo"—, y un muro de días vacíos no le sirve a nadie ni da contenido
    indexable. El rango se anuncia en el encabezado; lo que no está, no está.
    """
    semana = await _juegos_de_la_semana(days)
    base = datetime.now(TZ_MX).date()
    out = []
    for dt, juegos in semana:
        del_dia = [
            g for g in juegos
            if any(_slugify_channel(_nombre_canal(b)) == channel_slug
                   for b in g.get("broadcasts", []))
        ]
        if not del_dia:
            continue
        delta = (dt.date() - base).days
        out.append({
            "date": dt.strftime("%Y%m%d"),
            "label": "Mañana" if delta == 1 else f"{_DAYS_ES_FMT[dt.weekday()]} {dt.day}",
            "sub": f"{dt.day} de {_MONTHS_ES[dt.month]}",
            "games": del_dia,
        })
    return out


# Guías que responden "cómo ver ESTE canal", por slug de canal.
#
# Escrito a mano y corto a propósito: solo entra la guía que contesta la
# pregunta del que llega a /canal/<x>. Las guías de liga ("dónde ver la NFL en
# México") NO van aquí aunque el canal dé esa liga; serían ruido.
#
# El slug tiene que ser el canónico, el que deja _canon_channel_slug, porque
# esto se consulta DESPUÉS del redirect 301 de las variantes viejas.
_GUIAS_POR_CANAL: dict[str, list[tuple[str, str]]] = {
    "tudn": [
        ("Cómo ver TUDN desde Estados Unidos", "/guia/como-ver-tudn-en-usa"),
    ],
    "azteca-7": [
        ("Cómo ver Azteca 7 desde Estados Unidos", "/guia/como-ver-azteca-7-en-usa"),
    ],
    "fox-sports-mx": [
        ("Cómo ver Fox Sports en México", "/guia/como-ver-fox-sports-en-mexico"),
    ],
}


# Preguntas curadas por canal, delante de las genéricas de la plantilla.
#
# POR QUÉ EXISTE ESTO. El 09/12/2026 miramos en Search Console qué busca de
# verdad la gente que llega a nuestras tres fichas de canal más visitadas, y
# las tres preguntas que más volumen tienen NO estaban contestadas en ningún
# sitio de la página:
#
#   "ivc en vivo app"                                742 impresiones/mes
#   "bym sport 2 en vivo"                            515
#   "que canal es meridiano tv en señal abierta"     153 (su consulta nº 1)
#
# Y no lo estaban porque las respuestas no son las obvias: IVC no tiene app,
# ByM Sport 2 casi no existe, y el número de Meridiano no se puede publicar.
# Contestar eso con honestidad es contenido que no tiene nadie más.
#
# REGLA PARA AÑADIR AQUÍ: solo lo comprobado contra fuente primaria, con la
# fecha en que se comprobó. Un número de canal inventado es peor que no decir
# nada: el lector enciende la tele, no está, y no vuelve. Donde no hay dato,
# se dice que no hay dato y se ofrece el camino que sí funciona.
#
# Sin enlaces salientes: se nombran los sitios y que el lector los busque. No
# es por SEO, es porque un enlace que se rompe en una respuesta "verificada"
# envejece peor que un nombre.
_FAQ_POR_CANAL: dict[str, list[tuple[str, str]]] = {
    "ivc": [
        ("¿IVC tiene una app para ver en vivo?",
         "No. IVC es de Ole Interactive, y las únicas apps que esa empresa "
         "publica en Google Play y App Store son BeisbolPlay, BeisbolPlay TV "
         "y 1 Baseball Network (comprobado el 09/12/2026). "
         "<b>Cuidado:</b> en Google Play hay una aplicación llamada «IVC» que "
         "no tiene nada que ver con el canal: es una herramienta interna de "
         "ventas de Barcel (Grupo Bimbo), actualizada por última vez en 2022. "
         "No sirve para ver IVC."),
        ("¿Se puede ver IVC desde su página web?",
         "Hoy no: ivcnetworks.com no responde (comprobado el 09/12/2026). "
         "Las vías que sí funcionan son el canal de YouTube de IVC Networks, "
         "donde transmiten la Liga FUTVE en directo y gratis, y las apps de tu "
         "operadora —Simple Plus, InterGO o NetUno Go— con tus datos de "
         "suscriptor."),
    ],
    "meridiano-tv": [
        ("¿En qué canal es Meridiano TV en señal abierta?",
         "Meridiano TV sigue emitiendo gratis en señal abierta en Venezuela: "
         "lo confirmó el propio canal en enero de 2026. Pero <b>el número "
         "cambia según la ciudad y el transmisor, y Meridiano no publica una "
         "lista oficial</b>, así que no damos uno: los que circulan por ahí "
         "vienen de antes de la migración a TDT y te mandarían a una "
         "frecuencia vacía. Lo seguro es dejar que tu televisor haga la "
         "búsqueda automática de canales. "
         "Y si tienes internet, lo ves gratis en meridiano.net/meridianotv, "
         "sin registro ni suscripción."),
    ],
    "bym-sport": [
        ("¿Qué es ByM Sport 2 y en qué canal está?",
         "Es una señal alterna que ByM Sport usa cuando hay partidos a la "
         "misma hora. La emplearon en las eliminatorias sudamericanas de 2025 "
         "y se veía por Simple Plus e InterGO, no por un número de canal "
         "propio: <b>no tiene uno publicado</b>, no aparece en la web de ByM "
         "Sport y no hay registro de que se haya usado desde septiembre de "
         "2025 (comprobado el 09/12/2026). Para la LVBP, incluidos los "
         "segundos juegos de las dobles carteleras, la transmisión va por la "
         "señal principal."),
        ("¿En qué canal está ByM Sport?",
         "Según su propia página: Inter e Inter Go+ en el 111 y 111 HD, "
         "Simple y Simpletv+ en el 111 y el 1111 en alta definición, y "
         "Thundernet TV GO en el 150 y 150 HD (comprobado el 09/12/2026). "
         "Su web no menciona NetUno ni Supercable."),
    ],
}


@app.get("/canal/{channel_slug}", response_class=HTMLResponse)
async def canal_page(request: Request, channel_slug: str, date: Optional[str] = Query(None)):
    """Per-channel page — all games airing on a specific channel today."""
    # Una sola URL por canal: variantes viejas (disney-plus, mlb.tv, paramount-plus…) → 301 a la canónica
    _canon = _canon_channel_slug(channel_slug)
    if _canon != channel_slug:
        return RedirectResponse(url=f"/canal/{_canon}" + (f"?date={date}" if date else ""), status_code=301)
    games = await get_todays_games(date_str=date)

    today = datetime.now(TZ_MX)
    if date:
        try:
            viewing_date = datetime.strptime(date, "%Y%m%d").replace(tzinfo=TZ_MX)
        except ValueError:
            viewing_date = today
    else:
        viewing_date = today
    prev_date = (viewing_date - timedelta(days=1)).strftime("%Y%m%d")
    next_date = (viewing_date + timedelta(days=1)).strftime("%Y%m%d")

    # Find channel name from slug, and filter games
    channel_name = None
    channel_games = []
    for g in games:
        for b in g.get("broadcasts", []):
            _cn = _nombre_canal(b)
            if _cn and _slugify_channel(_cn) == channel_slug:
                if not channel_name:
                    channel_name = _cn
                if g not in channel_games:
                    channel_games.append(g)

    # ── Soft-404 guard (GSC: kfmb-8.1-(cbs), kmsp-tv, kunp-16, wxix-fox19, fanduel-sn-west…)
    # Regional US affiliates / RSNs are useless for our LATAM audience → real 404.
    # Unknown channel with no games today (not curated, no affiliate) → 404 too.
    _regional_us = _es_regional_us(channel_slug)
    _curated_page = _pagina_curada(channel_slug)
    _is_curated = bool(_curated_page) or (channel_name and channel_name in STREAMING_AFFILIATES) \
        or any(_slugify_channel(n) == channel_slug for n in STREAMING_AFFILIATES)
    if _regional_us and not _is_curated:
        return templates.TemplateResponse(
            request, "404.html", status_code=404,
            context={"message": "Canal regional no disponible en Latinoamérica."}
        )
    if not channel_name and not _is_curated:
        return templates.TemplateResponse(
            request, "404.html", status_code=404,
            context={"message": "Canal no encontrado."}
        )
    if not channel_name:
        channel_name = (_curated_page or {}).get("name") or next((n for n in STREAMING_AFFILIATES if _slugify_channel(n) == channel_slug), None) \
            or channel_slug.replace("-", " ").title()

    # Check if this is a streaming platform with affiliate
    saff = STREAMING_AFFILIATES.get(channel_name)

    # Group by league
    sports_grouped = {}
    for g in channel_games:
        ln = g["league_name"]
        if ln not in sports_grouped:
            sports_grouped[ln] = {"emoji": g["emoji"], "games": []}
        sports_grouped[ln]["games"].append(g)

    # Live / upcoming counts
    live_count = sum(1 for g in channel_games if g["status"]["state"] == "in")
    upcoming_count = sum(1 for g in channel_games if g["status"]["state"] == "pre")

    # ── Contenido permanente: cómo verlo, qué transmite y próximos días ──
    from config import CHANNEL_ALIASES as _CH_ALIAS
    _cinfo = _curated_page or _CH_ALIAS.get(channel_name) or {}
    ch_type = _cinfo.get("type", "")
    ch_country = _cinfo.get("country", "")
    ch_desc = _cinfo.get("desc", "")
    # Canal que dejó de existir: decirlo arriba y mandar al que lo reemplazó.
    # Quien busca "golperu en vivo" no quiere una parrilla vacía, quiere saber
    # dónde quedó su futbol.
    ch_cerrado = bool(_cinfo.get("cerrado"))
    ch_nota = _cinfo.get("nota", "")
    ch_reemplazo = None
    if _cinfo.get("reemplazo_slug"):
        ch_reemplazo = {"slug": _cinfo["reemplazo_slug"],
                        "nombre": _cinfo.get("reemplazo_nombre", _cinfo["reemplazo_slug"])}
    howto = _CHANNEL_TYPE_HOWTO.get(ch_type, "")
    stream_route = CHANNEL_STREAM_ROUTE.get(channel_slug)
    week_days = [] if date else await _channel_week(channel_slug)
    next_games = [g for d in week_days for g in d["games"]]
    # Ligas que realmente se transmiten en este canal (de nuestros propios datos, no inventadas)
    leagues_here = []
    for g in channel_games + next_games:
        ln = g.get("league_name", "")
        if ln and ln not in leagues_here:
            leagues_here.append(ln)

    # Si esta semana el canal no tiene nada, se mira el histórico de 12 meses.
    #
    # Sin esto, /canal/azteca-7 se quedaba en 307 palabras y su única sección
    # decía "No hay partidos hoy", mientras /canal/tudn tenía 809 porque hoy sí
    # juega. Y "azteca 7 en vivo" es una búsqueda PERMANENTE: el que la escribe
    # quiere ver su canal, no enterarse de si hoy hay fútbol. Esa página está
    # en la posición 47,4 con un CTR del 35,7 % — encuentra poquísima gente y
    # casi todos pulsan.
    #
    # El histórico sale de games.channels_json, que ya guardábamos. Si el canal
    # no transmitió nada en un año, la lista viene vacía y la sección no sale:
    # preferible a rellenar con texto inventado.
    leagues_hist = []
    if not leagues_here:
        try:
            from db import get_channel_leagues
            leagues_hist = [ln for ln, _ in await get_channel_leagues(channel_name)]
        except Exception as e:  # la base puede estar caída; la página no se cae con ella
            logger.warning("histórico de canal no disponible para %s: %s", channel_slug, e)

    # ── Guías del canal ──────────────────────────────────────────────────
    # POR QUÉ, medido el 05/12/2026: canal.html no enlazaba a NINGUNA guía.
    # Cero. Y templates/guides/ tiene 29, de las cuales UNA apunta a Estados
    # Unidos (como-ver-tudn-en-usa), que es el 41,4% de los ingresos con el
    # 7,2% de las visitas: RPM 304,36 contra los 18,36 de Venezuela.
    #
    # Esa guía recibía UN enlace interno, enterrado en la lista de
    # /donde-ver-en-estados-unidos. Mientras tanto /canal/tudn rankea en la
    # posición 51,5 para "ver tudn en vivo por internet" con 100% de CTR: la
    # página que sale en el buscador y la página que responde la pregunta no
    # se hablaban entre ellas. Es el mismo patrón que tumbó a la ASOBAL.
    #
    # El mapa es explícito a propósito. Enganchar guías por liga —"este canal
    # da NFL, le pongo la guía de NFL"— llenaría las fichas de enlaces que no
    # responden lo que vino a buscar el visitante.
    guias_canal = _GUIAS_POR_CANAL.get(channel_slug, [])

    _r = templates.TemplateResponse(
        request,
        "canal.html",
        context={
            "guias_canal": guias_canal,
            "faq_canal": _FAQ_POR_CANAL.get(channel_slug, []),
            "channel_name": channel_name,
            "channel_slug": channel_slug,
            "channel_games": channel_games,
            "sports_grouped": sports_grouped,
            "total_games": len(channel_games),
            "live_count": live_count,
            "upcoming_count": upcoming_count,
            "saff": saff,
            "ch_type": ch_type,
            "ch_country": ch_country,
            # Vacío cuando el canal es "LATAM" o no tiene país: la plantilla
            # usa eso como señal de "no hagas el cambio por país".
            "ch_pais_nombre": _PAIS_CANAL_NOMBRE.get(ch_country, ""),
            "ch_desc": ch_desc,
            "ch_cerrado": ch_cerrado,
            "ch_nota": ch_nota,
            "ch_reemplazo": ch_reemplazo,
            "howto": howto,
            "stream_route": stream_route,
            "next_games": next_games,
            "week_days": week_days,
            "week_total": len(next_games),
            "week_range": _SEMANA_DIAS,
            "leagues_here": leagues_here[:8],
            "leagues_hist": leagues_hist,
            "current_date": date or today.strftime("%Y%m%d"),
            # Sufijo para conservar el día al cambiar de deporte. Vacío cuando
            # el visitante NO pidió una fecha: si se pegara siempre, los chips
            # de deporte apuntarían a "?sport=x&date=<hoy>", y las URLs con
            # ?date= llevan noindex — se desindexarían las páginas de deporte.
            "date_qs": f"&date={date}" if date else "",
            "today_display": format_date_es(viewing_date),
            "prev_date": prev_date,
            "next_date": next_date,
            # ?date= sigue siendo duplicado delgado → noindex. La página sin partidos HOY ya no:
            # ahora lleva cómo verlo, qué transmite y los próximos días, así que es indexable.
            "noindex": bool(date) or (len(channel_games) == 0 and len(next_games) == 0),
        },
    )
    # Canal sin partidos hoy: lo único que muestra es el texto curado y los
    # próximos días. Nada de eso cambia en media hora.
    if not channel_games:
        _r.headers["x-dv-ttl"] = str(_TTL_LARGO)
    return _r


@app.get("/partido/{slug}", response_class=HTMLResponse)
async def game_semantic(request: Request, slug: str):
    """Semantic game URL: /partido/america-vs-cruz-azul-2026-08-11."""
    # Parse slug: everything before last 10 chars is teams, last 10 is date
    match = re.match(r"^(.+)-vs-(.+)-(\d{4}-\d{2}-\d{2})$", slug)
    if not match:
        return templates.TemplateResponse(
            request, "404.html", status_code=404,
            context={"message": "URL de partido no válida."}
        )

    slug_part_1 = match.group(1)
    slug_part_2 = match.group(2)
    date_str = match.group(3).replace("-", "")  # YYYYMMDD for API

    # Search across the target date and adjacent days
    game = None
    for delta in [0, 1, -1]:
        try:
            dt = datetime.strptime(date_str, "%Y%m%d") + timedelta(days=delta)
            try_date = dt.strftime("%Y%m%d")
        except ValueError:
            continue
        all_games = await get_todays_games(date_str=try_date)
        for g in all_games:
            g_slug = _make_game_slug(g)
            if g_slug == slug:
                game = g
                break
            # Fallback: match team slugs in either order (handles old URLs + tz edge cases)
            g_home = _slugify(g.get("home", {}).get("name", ""))
            g_away = _slugify(g.get("away", {}).get("name", ""))
            if (g_home == slug_part_1 and g_away == slug_part_2) or \
               (g_away == slug_part_1 and g_home == slug_part_2):
                game = g
                break
        if game:
            break

    # Try DB as last resort
    if not game:
        try:
            from sqlalchemy import text as sa_text
            from db import async_session
            async with async_session() as session:
                # ── Se piden también los nombres, y AHORA SE COMPRUEBAN ──
                #
                # Antes esto pedía solo `SELECT id`, recorría las 20 filas y
                # redirigía a la PRIMERA. Es decir: cualquier
                # /partido/{a}-vs-{b}-{fecha} cuyos equipos no casaran —un
                # slug viejo, un nombre de equipo que cambió, un enlace mal
                # copiado— mandaba al visitante y a Googlebot a un partido
                # ARBITRARIO de ese día, sin ninguna relación con el que
                # pedía.
                #
                # A escala del histórico de /partido/, eso es fabricar
                # redirecciones a contenido equivocado. En Search Console hay
                # 5.875 páginas en el cubo "Página con redirección"; parte de
                # ellas salen por aquí.
                # SIN LIMIT, y filtrando por equipo en el propio SQL.
                #
                # La primera versión de este arreglo pedía los 60 más
                # recientes del día y comparaba los equipos después, en
                # Python. Dos problemas medidos:
                #
                #   · El propio código dice que un día normal son 63
                #     partidos. 63 > 60: en un sábado grande, el partido
                #     bueno se queda fuera de la ventana y la URL devuelve
                #     410 teniendo fila en la base. Un 410 desindexa rápido
                #     y cuesta revertirlo.
                #   · `date_utc` es nullable, y en PostgreSQL
                #     `ORDER BY date_utc DESC` pone los NULL PRIMERO. Las
                #     filas sin fecha se comían la cabecera de la ventana.
                #     db.py ya se protege de esto a mano en otras consultas.
                #     Con el filtro en el SQL esto deja de importar: salen
                #     cero, una o dos filas (un doblete), no sesenta.
                #
                # El ILIKE acota en la base y deja a Python solo la
                # comparación por slug, que es la que SQL no sabe hacer.
                # db.py tiene índices por home_name y away_name.
                _t1 = slug_part_1.replace("-", "%")
                _t2 = slug_part_2.replace("-", "%")
                result = await session.execute(
                    sa_text("""
                        SELECT id, home_name, away_name FROM games
                        WHERE game_date = :gd
                          AND ((home_name ILIKE :t1 AND away_name ILIKE :t2)
                            OR (home_name ILIKE :t2 AND away_name ILIKE :t1))
                        ORDER BY date_utc DESC
                    """),
                    {"gd": date_str, "t1": f"%{_t1}%", "t2": f"%{_t2}%"}
                )
                for row in result.mappings().all():
                    h = _slugify(row["home_name"] or "")
                    a = _slugify(row["away_name"] or "")
                    # Los dos equipos, en cualquier orden: la fuente y
                    # nosotros no siempre coincidimos en quién es local.
                    if ((h == slug_part_1 and a == slug_part_2)
                            or (a == slug_part_1 and h == slug_part_2)):
                        return RedirectResponse(url=f"/juego/{row['id']}",
                                                status_code=302)
                # Si ninguna fila casa, NO se redirige. Cae al 410 de abajo,
                # que es la respuesta correcta: ese partido no existe aquí.
        except Exception:
            pass

    if not game:
        return templates.TemplateResponse(
            request, "404.html", status_code=410,
            # La URL lleva escritos los dos equipos: se los pasamos a la
            # plantilla para que ofrezca a dónde ir. Ver _salida_410.
            context={"message": "Este partido ya terminó.",
                     **_salida_410(slug_part_1, slug_part_2)}
        )

    # Canonical: ensure the URL matches the expected slug
    expected_slug = _make_game_slug(game)
    if slug != expected_slug:
        return RedirectResponse(url=f"/partido/{expected_slug}", status_code=301)

    # ── Reuse game_detail logic ──
    event_id = game["id"]

    # ── Parallel fetch: odds, stats, summary, recent, upcoming ──
    home_slug = _team_name_to_slug(game["home"]["name"])
    away_slug = _team_name_to_slug(game["away"]["name"])
    sport = game.get("sport", "")
    league_slug = game.get("league_slug", "")

    from config import ALL_LEAGUES
    league_info = ALL_LEAGUES.get(league_slug)
    espn_league = league_info[1] if isinstance(league_info, tuple) else league_slug

    async def _fetch_game_odds():
        if game["status"]["state"] not in ("pre", "in"):
            return None
        try:
            odds_list = await fetch_odds(league_slug)
            return match_full_odds_to_game(game, odds_list)
        except Exception as e:
            logger.warning(f"Odds fetch failed for game {event_id}: {e}")
            return None

    async def _fetch_home_stats():
        try:
            return await get_team_stats(home_slug) if home_slug else {}
        except Exception:
            return {}

    async def _fetch_away_stats():
        try:
            return await get_team_stats(away_slug) if away_slug else {}
        except Exception:
            return {}

    async def _fetch_summary():
        try:
            if sport and espn_league:
                return await fetch_espn_event_summary(sport, espn_league, event_id)
        except Exception as e:
            logger.warning(f"Summary fetch failed for game {event_id}: {e}")
        return {}

    async def _fetch_recent():
        try:
            if sport and espn_league:
                return await get_recent_league_results(sport, espn_league, days=10, limit=40)
        except Exception:
            pass
        return []

    async def _fetch_upcoming_games():
        try:
            if sport and espn_league:
                return await get_upcoming_league_games(sport, espn_league, days=10, limit=40)
        except Exception:
            pass
        return []

    odds, home_stats, away_stats, summary, all_recent, all_upcoming_games = await asyncio.gather(
        _fetch_game_odds(),
        _fetch_home_stats(),
        _fetch_away_stats(),
        _fetch_summary(),
        _fetch_recent(),
        _fetch_upcoming_games(),
    )

    # ── Forma reciente + próximos partidos de ambos equipos ──
    home_recent = []
    away_recent = []
    home_upcoming = []
    away_upcoming = []
    home_form = []
    away_form = []

    if sport and espn_league:
        try:

            home_name_lower = game["home"]["name"].lower()
            away_name_lower = game["away"]["name"].lower()

            for r in all_recent:
                if len(home_recent) < 5 and (home_name_lower in r["home"].lower() or home_name_lower in r["away"].lower()):
                    home_recent.append(r)
                if len(away_recent) < 5 and (away_name_lower in r["home"].lower() or away_name_lower in r["away"].lower()):
                    away_recent.append(r)

            for u in all_upcoming_games:
                if len(home_upcoming) < 3 and (home_name_lower in u["home"].lower() or home_name_lower in u["away"].lower()):
                    home_upcoming.append(u)
                if len(away_upcoming) < 3 and (away_name_lower in u["home"].lower() or away_name_lower in u["away"].lower()):
                    away_upcoming.append(u)

            # Build form guide (W/D/L) for each team
            for r in home_recent[:5]:
                h_s = int(r.get("home_score", 0) or 0)
                a_s = int(r.get("away_score", 0) or 0)
                is_home = home_name_lower in r.get("home", "").lower()
                ts, os_ = (h_s, a_s) if is_home else (a_s, h_s)
                home_form.append("W" if ts > os_ else ("L" if ts < os_ else "D"))

            for r in away_recent[:5]:
                h_s = int(r.get("home_score", 0) or 0)
                a_s = int(r.get("away_score", 0) or 0)
                is_home = away_name_lower in r.get("home", "").lower()
                ts, os_ = (h_s, a_s) if is_home else (a_s, h_s)
                away_form.append("W" if ts > os_ else ("L" if ts < os_ else "D"))

            # La racha de arriba sale de una ventana de 10 días del marcador, y
            # en ligas de un partido por semana da uno o dos juegos: el
            # 17/09/2026 el Toluca aparecía con "últimos 2 partidos" siendo
            # líder con 8 jugados. El calendario del equipo trae la temporada
            # completa en UNA petición, así que si responde, manda.
            try:
                _ids = [(home_stats or {}).get("team_id", ""), (away_stats or {}).get("team_id", "")]
                if any(_ids):
                    _f_home, _f_away = await asyncio.gather(
                        fetch_team_form(sport, espn_league, _ids[0]),
                        fetch_team_form(sport, espn_league, _ids[1]),
                        return_exceptions=True,
                    )
                    if isinstance(_f_home, list) and _f_home:
                        home_form = [x["result"] for x in _f_home]
                    if isinstance(_f_away, list) and _f_away:
                        away_form = [x["result"] for x in _f_away]
            except Exception as e:
                logger.warning(f"Racha por calendario falló para {event_id}: {e}")
        except Exception as e:
            logger.warning(f"Form/upcoming fetch failed for game {event_id}: {e}")

    # ── Canales por país (GatoTV) ──────────────────────────────────────────
    # El 38% de los clics viene de fuera de México (Venezuela 17%, Panamá 8%,
    # Dominicana 4%, Colombia 4%, Perú y Ecuador ~2%) y hasta ahora les
    # respondíamos con canales mexicanos. GatoTV publica la parrilla por país;
    # aquí buscamos ESTE partido en la de cada uno.
    #
    # Se hace en la ficha del partido y no en get_todays_games a propósito: la
    # portada arma decenas de juegos y no vale la pena, mientras que quien abre
    # la ficha es justo el que quiere saber su canal. Las parrillas se cachean
    # 6 h, así que son ~35 peticiones al día en total, no por visita.
    #
    # ══ SOLO SI EL PARTIDO NO HA TERMINADO. AÑADIDO EL 16/11/2026 ══
    #
    # Esa cuenta de "~35 peticiones al día" era cierta con una suposición que no
    # se cumplía: que todas las fichas piden la parrilla de HOY o de mañana. La
    # clave de la caché es canal+FECHA, y una ficha de un partido viejo pide la
    # fecha de ese partido. Visto en el log de Render:
    #
    #   15:06:53  gatotv.com/canal/espn_7_peru/2025-04-28
    #   15:06:53  gatotv.com/canal/golty_latinoamerica/2025-04-26
    #   15:06:53  gatotv.com/canal/teleamazonas/2025-04-26
    #   …unas treinta más en el MISMO segundo
    #
    # Abril de 2025. Año y medio atrás. Es Googlebot recorriendo fichas de
    # partidos terminados: cada una estrena fecha, así que son 41 pares
    # canal/país que NUNCA están en caché, descargados otra vez en cada visita.
    # _grid_cache tiene 400 huecos; con diez fechas viejas ya se desborda y deja
    # de servir también para las de hoy.
    #
    # El Semaphore(5) de gatotv.py no protege de esto: limita cuántas van a la
    # vez, no cuántas van en total ni cuánto se retiene. Por eso lo descarté
    # demasiado pronto al buscar la fuga de memoria.
    #
    # Y lo que más pesa: este trabajo NO SIRVE PARA NADA. A nadie le importa en
    # qué canal daban un partido de hace año y medio. Es la misma condición que
    # ya usa _fetch_game_odds unas líneas más arriba, por la misma razón.
    try:
        if game.get("status", {}).get("state") not in ("pre", "in"):
            raise _ParridaInnecesaria
        import gatotv as _gatotv
        _g_start = datetime.fromisoformat(str(game.get("date", "")).replace("Z", "+00:00"))
        # La parrilla es por día y en hora local de cada país; gatotv.py decide
        # qué día (o días) pedir a partir del horario del partido.
        _g_date = _gatotv.grid_date_for(_g_start)
        # Con la caché fría esto pide hasta 70 parrillas y medimos 12 s en la
        # ficha de un juego de MLB, que además no saca ni un canal de GatoTV.
        # Nadie espera 12 s. Damos 2.5 s: si llega, se muestra; si no, la página
        # sale sin el bloque y la tarea SIGUE VIVA llenando la caché, así que la
        # siguiente visita —incluida la de Google— ya lo trae.
        import epgshare as _epgshare
        _g_task = asyncio.ensure_future(_gatotv.channels_by_country_for_game(
            _g_date, game["home"]["name"], game["away"]["name"], _g_start,
            sport=game.get("sport"),
        ))
        # Segunda fuente, complementaria. epgshare01 publica XMLTV ya armado
        # (un archivo por país al día) y trae dos cosas que GatoTV no: béisbol
        # —MLB fuera de México estaba en blanco— y las ligas locales completas.
        # Van juntas y no en lugar de: GatoTV es el único que cubre Venezuela,
        # que es nuestro primer país de LATAM.
        _e_task = asyncio.ensure_future(_epgshare.channels_by_country_for_game(
            game["home"]["name"], game["away"]["name"], _g_start,
        ))
        _tareas = {_g_task, _e_task}
        _done, _ = await asyncio.wait(_tareas, timeout=2.5)
        _by_country = {}
        for _t in _tareas:
            if _t in _done:
                try:
                    _res = _t.result()
                except Exception:
                    _res = {}
                for _cc, _chs in (_res or {}).items():
                    _b = _by_country.setdefault(_cc, [])
                    for _ch in _chs:
                        if _ch not in _b:
                            _b.append(_ch)
            else:
                # Sin esto, si la tarea termina en excepción, asyncio la reporta
                # como "never retrieved" y ensucia los logs. La dejamos viva:
                # sigue llenando la caché para la siguiente visita.
                _t.add_done_callback(lambda t: t.exception() if not t.cancelled() else None)
        if _by_country:
            _merged = dict(game.get("channels_by_country") or {})
            for _cc, _chs in _by_country.items():
                _bucket = list(_merged.get(_cc) or [])
                for _ch in _chs:
                    if _ch not in _bucket:
                        _bucket.append(_ch)
                _merged[_cc] = _bucket
            game["channels_by_country"] = _merged

            # ── Esto es lo que vuelve el canal CONFIRMADO ──────────────────
            # ESPN nunca trae México: verificado el 05/10/2026 contra
            # site.api.espn.com — los geoBroadcasts de MLB traen region "us"
            # en TODAS las entradas, sin una sola de México. Por eso el canal
            # mexicano venía siempre del reparto de derechos de la liga, y por
            # eso todo el sitio dice "probable".
            #
            # GatoTV y epgshare son distintos: son la PARRILLA PUBLICADA de un
            # canal, y el match es por nombre de los dos equipos dentro de una
            # ventana de horario. Que "Dodgers vs Brewers" aparezca a las 19:00
            # en la parrilla de Fox Sports 2 México no es una estimación: es el
            # dato que buscaba quien entró a la página.
            #
            # Así que cuando la parrilla encuentra ESTE partido en México, el
            # canal pasa a broadcasts y channels_confirmed se vuelve verdadero.
            # Es el único camino que tenemos hoy para que deje de decir
            # "probable" sin mentir.
            _mx_grid = [c for c in (_merged.get("MX") or []) if c]
            if _mx_grid:
                from sports_api import CHANNEL_ALIASES as _ALIAS
                _bcs = list(game.get("broadcasts") or [])
                _ya = {_nombre_canal(b).lower() for b in _bcs}
                _nuevos = []
                for _ch in _mx_grid:
                    _info = dict(_ALIAS.get(_ch, {"name": _ch, "type": "cable"}))
                    # La parrilla es de un canal mexicano; si el alias no dice
                    # país, es México, no Estados Unidos.
                    _info.setdefault("country", "MX")
                    _disp = _info.get("name", _ch)
                    if _disp.lower() in _ya:
                        continue
                    _ya.add(_disp.lower())
                    _nuevos.append({"channel": _disp, "market": "National",
                                    "info": _info, "source": "grid_mx"})
                # Los de la parrilla van primero: son los únicos confirmados.
                # Los estimados que ya estaban se quedan abajo, no se borran:
                # un partido puede ir por cable y por streaming a la vez y la
                # parrilla solo ve los canales que consultamos.
                if _nuevos:
                    game["broadcasts"] = _nuevos + _bcs
                game["channels_confirmed"] = True
    except _ParridaInnecesaria:
        # Partido terminado: ni se pidió. No es un fallo, así que no se avisa.
        pass
    except Exception as e:
        logger.warning(f"GatoTV por país falló para {event_id}: {e}")

    # ── Implied probability from odds ──
    implied_probs = {}
    if odds:
        try:
            def _american_to_prob(odds_val):
                if odds_val is None:
                    return None
                o = float(str(odds_val).replace("+", ""))
                if o > 0:
                    return 100 / (o + 100) * 100
                elif o < 0:
                    return abs(o) / (abs(o) + 100) * 100
                return None

            hp = _american_to_prob(odds.get("home_odds"))
            ap = _american_to_prob(odds.get("away_odds"))
            dp = _american_to_prob(odds.get("draw_odds"))
            # Normalize to 100%
            total = (hp or 0) + (ap or 0) + (dp or 0)
            if total > 0:
                implied_probs = {
                    "home": round(hp / total * 100, 1) if hp else None,
                    "away": round(ap / total * 100, 1) if ap else None,
                    "draw": round(dp / total * 100, 1) if dp else None,
                }
        except Exception:
            pass

    # ── Generate editorial preview ──
    game["prediction"] = _quick_prediction_from_odds(game) if odds else None
    game["odds"] = odds
    match_preview = generate_match_preview(game)

    # Build richer preview using form data if available
    if match_preview and (home_form or away_form):
        extra = []
        if home_form:
            hw = home_form.count("W")
            hl = home_form.count("L")
            n = len(home_form)
            extra.append(f"{game['home']['name']} llega con {hw}G-{n-hw-hl}E-{hl}P en {'su último partido' if n == 1 else f'sus últimos {n} partidos'}")
        if away_form:
            aw = away_form.count("W")
            al_ = away_form.count("L")
            extra.append(f"{game['away']['name']} tiene marca de {aw}G-{len(away_form)-aw-al_}E-{al_}P")
        if extra:
            match_preview["full"] = match_preview["full"] + " " + ". ".join(extra) + "."

    # Mark TBD games as noindex — no real content for search engines
    noindex = (
        game.get("home", {}).get("name", "") == "TBD"
        or game.get("away", {}).get("name", "") == "TBD"
    )

    # ── Y los partidos que ya pasaron ─────────────────────────────────────
    #
    # Cada día se crean decenas de URLs /partido/<par>-<fecha> y hasta hoy no
    # se retiraba NINGUNA. El único noindex era el de arriba, para partidos sin
    # equipos definidos. Resultado, comprobado el 27/10/2026 con
    # site:dondever.app/partido/ en Google:
    #
    #   "Argentina vs Benin: dónde ver el mar 6 oct"        ← 3 semanas antes
    #   "Tigres UANL vs Toluca: dónde ver el vie 9 oct"
    #   "Liverpool vs Manchester City: dónde ver el dom 11 oct"
    #
    # Siguen indexadas. "Dónde ver" es una pregunta en PRESENTE: esas páginas
    # ya no le sirven a nadie que busque, y mientras tanto se comen presupuesto
    # de rastreo y diluyen el sitio. Es casi seguro el grueso de las 5.100
    # páginas que Search Console reporta sin indexar.
    #
    # El corte es "antes de HOY", no "ya terminó". Un partido que acabó hace
    # dos horas sigue recibiendo búsquedas esa noche —marcador, resumen—, así
    # que los de hoy se quedan indexados pase lo que pase. Se retiran los de
    # ayer hacia atrás.
    #
    # No se pierde cobertura: un partido pasado ya tiene su página propia en
    # /resultado/<slug>, que es la que corresponde a esa intención.
    #
    # La página sigue sirviéndose igual al usuario: noindex no la oculta, solo
    # le dice a Google que no la guarde. Y es reversible en un commit.
    try:
        _d = datetime.fromisoformat(
            (game.get("date") or "").replace("Z", "+00:00")).astimezone(TZ_MX).date()
        if _d < datetime.now(TZ_MX).date():
            noindex = True
    except (ValueError, TypeError, AttributeError):
        pass  # sin fecha fiable no se desindexa nada

    # ── Cuánto puede envejecer este HTML ──────────────────────────────────────
    # Se reportó que la portada mostraba Padres-Rockies en la alta de la novena
    # y esta página en la baja de la octava. La portada se cachea 60 s y esta
    # 300 s: podía ir cuatro minutos atrás. En un sitio de deportes, un marcador
    # viejo no es un detalle — el usuario deja de creerle al resto del sitio.
    #
    # En vivo: 15 s. A punto de empezar: 30 s, para que el cambio de "programado"
    # a "en vivo" no se quede atorado en una copia vieja. Lo demás no cambia.
    _estado = (game.get("status") or {}).get("state", "")
    _ttl_corto = 0
    if _estado == "in":
        _ttl_corto = 15
    elif _estado == "pre":
        try:
            _faltan = (datetime.fromisoformat(str(game.get("date", "")).replace("Z", "+00:00"))
                       - datetime.now(timezone.utc)).total_seconds()
            if -3600 < _faltan < 1800:
                _ttl_corto = 30
        except Exception:
            pass

    # ── ¿Este cruce es un clásico? ────────────────────────────────────────────
    # Solo entonces se consulta el H2H. La consulta usa ILIKE sobre home_name y
    # away_name, que no están indexados para búsqueda por subcadena; correrla en
    # cada partido del día sería pagar ese costo ~400 veces para usarla en ocho.
    _clasico = _clasico_de_partido(
        game.get("home", {}).get("name", ""),
        game.get("away", {}).get("name", ""),
        game.get("league_slug", ""),
    )
    clasico_banner = None
    if _clasico:
        _cl_slug, _cl_cfg = _clasico
        try:
            from db import get_h2h
            _h2h = await get_h2h(_cl_cfg["equipos"][0], _cl_cfg["equipos"][1], limit=30)
            _serie = _resumen_h2h(_h2h, _cl_cfg["equipos"][0], _cl_cfg["equipos"][1])
        except Exception:
            _serie = {"total": 0}
        clasico_banner = {
            "slug": _cl_slug, "nombre": _cl_cfg["nombre"],
            "tagline": _cl_cfg["tagline"],
            "color_a": _cl_cfg["color_a"], "color_b": _cl_cfg["color_b"],
            "serie": _serie if _serie.get("total") else None,
            "equipo_a": _cl_cfg["equipos"][0], "equipo_b": _cl_cfg["equipos"][1],
        }

    _resp = templates.TemplateResponse(
        request, "game.html", context={
            "game": game, "odds": odds,
            "clasico_banner": clasico_banner,
            "home_slug": home_slug, "away_slug": away_slug,
            "home_stats": home_stats, "away_stats": away_stats,
            "summary": summary,
            "home_recent": home_recent, "away_recent": away_recent,
            "home_upcoming": home_upcoming, "away_upcoming": away_upcoming,
            "home_form": home_form, "away_form": away_form,
            "implied_probs": implied_probs,
            "match_preview": match_preview,
            "faq_items": _build_match_faq(game),
            "video_oficial": await video_de_partido(game),
            "noindex": noindex,
        }
    )
    if _ttl_corto:
        _resp.headers["x-dv-ttl"] = str(_ttl_corto)
    return _resp


@app.get("/juego/{event_id}", response_class=HTMLResponse)
async def game_detail(request: Request, event_id: str, date: Optional[str] = Query(None)):
    """Redirect to semantic URL or show game if slug can't be built."""
    # IDs basura (no numéricos de ESPN) → 410 sin gastar 5 fetches
    if not re.fullmatch(r"\d{6,14}", event_id):
        return templates.TemplateResponse(request, "404.html", status_code=410,
                                          context={"message": "Este juego ya no existe.", **_salida_410()})

    # Partidos viejos (2,056 URLs /juego/ legacy en GSC): si está en la BD y ya terminó,
    # 301 a la página del equipo (conserva el valor del enlace) en vez de 410.
    #
    # `row` se inicializa FUERA del try: si la consulta revienta, el except se
    # come la excepción y más abajo la usamos para construir la salida del 410.
    # Sin esto, ese uso sería un NameError justo en la rama de error.
    row = None
    try:
        from sqlalchemy import text as sa_text
        from db import async_session
        async with async_session() as session:
            row = (await session.execute(
                sa_text("SELECT home_name, away_name, league_slug, game_date, state FROM games WHERE id = :id"),
                {"id": event_id})).mappings().first()
        if row and (row["state"] == "post" or (row["game_date"] or "") < (datetime.now(TZ_MX) - timedelta(days=1)).strftime("%Y%m%d")):
            tslug = _team_name_to_slug(row["home_name"]) or _team_name_to_slug(row["away_name"])
            if tslug:
                return RedirectResponse(url=f"/equipo/{tslug}", status_code=301)
            if row["league_slug"] in ALL_LEAGUES:
                return RedirectResponse(url=f"/liga/{row['league_slug']}", status_code=301)
    except Exception:
        pass

    # Try the requested date first, then today, then nearby dates
    all_games = await get_todays_games(date_str=date)
    game = next((g for g in all_games if g["id"] == event_id), None)

    # If not found with the given date, try today (in case date param is stale)
    if not game and date:
        all_games = await get_todays_games()
        game = next((g for g in all_games if g["id"] == event_id), None)

    # Still not found — try yesterday and tomorrow as fallback
    if not game:
        now = datetime.now(TZ_MX)
        for delta in [1, -1, 2, -2]:
            try_date = (now + timedelta(days=delta)).strftime("%Y%m%d")
            fallback_games = await get_todays_games(date_str=try_date)
            game = next((g for g in fallback_games if g["id"] == event_id), None)
            if game:
                break

    if not game:
        # 410 Gone: le dice a Google que la URL existio pero ya no.
        # Google desindexa mas rapido con 410 que con 404.
        #
        # Un id numérico no dice nada por sí solo, pero si la fila existía en
        # la base —y no entró en el 301 de arriba porque el partido aún no
        # estaba marcado como terminado— sí tenemos los nombres. Ver _salida_410.
        _s1 = _team_name_to_slug((row or {}).get("home_name") or "") if row else None
        _s2 = _team_name_to_slug((row or {}).get("away_name") or "") if row else None
        return templates.TemplateResponse(
            request, "404.html", status_code=410,
            context={"message": "Este juego ya terminó.", **_salida_410(_s1, _s2)}
        )

    # 301 redirect to the semantic URL
    return RedirectResponse(url=f"/partido/{_make_game_slug(game)}", status_code=301)


# ── Dynamic OG images ────────────────────────────────────
from og_image import generate_game_og, generate_team_og, _og_cache


@app.get("/og/partido/{slug}.png")
async def og_game_image(slug: str):
    """Generate a dynamic OG image for a game page."""
    cache_key = f"og:partido:{slug}"
    cached = _og_cache.get(cache_key)
    if cached:
        return Response(content=cached, media_type="image/png",
                        headers={"Cache-Control": "public, max-age=3600"})

    # Parse slug to find the game
    match = re.match(r"^(.+)-vs-(.+)-(\d{4}-\d{2}-\d{2})$", slug)
    if not match:
        return Response(status_code=404)

    slug_part_1 = match.group(1)
    slug_part_2 = match.group(2)
    date_str = match.group(3).replace("-", "")

    # Find the game
    game = None
    for delta in [0, 1, -1]:
        try:
            dt = datetime.strptime(date_str, "%Y%m%d") + timedelta(days=delta)
            try_date = dt.strftime("%Y%m%d")
        except ValueError:
            continue
        all_games = await get_todays_games(date_str=try_date)
        for g in all_games:
            g_home = _slugify(g.get("home", {}).get("name", ""))
            g_away = _slugify(g.get("away", {}).get("name", ""))
            if (g_home == slug_part_1 and g_away == slug_part_2) or \
               (g_away == slug_part_1 and g_home == slug_part_2):
                game = g
                break
        if game:
            break

    if not game:
        # Fallback: generate with slug parts only
        home_name = slug_part_1.replace("-", " ").title()
        away_name = slug_part_2.replace("-", " ").title()
        date_display = match.group(3)
        png = await generate_game_og(home_name, away_name, date_str=date_display)
    else:
        # Format date in Spanish
        try:
            dt = datetime.fromisoformat(game.get("date", "").replace("Z", "+00:00"))
            dt_mx = dt.astimezone(TZ_MX)
            MONTHS_ES_SHORT = ["ene", "feb", "mar", "abr", "may", "jun",
                               "jul", "ago", "sep", "oct", "nov", "dic"]
            date_display = f"{dt_mx.day} {MONTHS_ES_SHORT[dt_mx.month - 1]} {dt_mx.year} · {dt_mx.strftime('%H:%M')} hrs MX"
        except Exception:
            date_display = match.group(3)

        png = await generate_game_og(
            home_name=game["home"]["name"],
            away_name=game["away"]["name"],
            home_logo_url=game["home"].get("logo", ""),
            away_logo_url=game["away"].get("logo", ""),
            league_name=game.get("league_name", ""),
            date_str=date_display,
        )

    _og_cache[cache_key] = png
    return Response(content=png, media_type="image/png",
                    headers={"Cache-Control": "public, max-age=3600"})


@app.get("/og/equipo/{team_slug}.png")
async def og_team_image(team_slug: str):
    """Generate a dynamic OG image for a team page."""
    cache_key = f"og:equipo:{team_slug}"
    cached = _og_cache.get(cache_key)
    if cached:
        return Response(content=cached, media_type="image/png",
                        headers={"Cache-Control": "public, max-age=3600"})

    team_info = POPULAR_TEAMS.get(team_slug)
    if team_info:
        team_name = team_info["name"]
        team_league = team_info.get("league", "")
    else:
        team_name = team_slug.replace("-", " ").title()
        team_league = ""

    # Find logo from current games or stats
    search_term = TEAM_ALIASES.get(team_slug.replace("-", " "), team_slug.replace("-", " "))
    team_logo_url = ""
    try:
        games = await search_games(search_term, solo_equipos=True)
        for game in games:
            if search_term.lower() in game["home"]["name"].lower():
                team_logo_url = game["home"].get("logo", "")
                if not team_league:
                    team_league = game.get("league_name", "")
                break
            elif search_term.lower() in game["away"]["name"].lower():
                team_logo_url = game["away"].get("logo", "")
                if not team_league:
                    team_league = game.get("league_name", "")
                break
    except Exception:
        pass

    if not team_logo_url:
        try:
            stats = await get_team_stats(team_slug)
            team_logo_url = stats.get("team_logo", "")
        except Exception:
            pass

    png = await generate_team_og(
        team_name=team_name,
        team_logo_url=team_logo_url,
        league_name=team_league,
    )
    _og_cache[cache_key] = png
    return Response(content=png, media_type="image/png",
                    headers={"Cache-Control": "public, max-age=3600"})


# ── Affiliate click tracking ──────────────────────────────
import json as _json
from pathlib import Path as _Path
from datetime import date as _date

_CLICKS_FILE = os.getenv("CLICKS_FILE", os.path.join(
    os.path.dirname(os.getenv("SUBSCRIBERS_FILE", ".")), "affiliate_clicks.json"
))


def _track_click(affiliate: str, source: str, sport: str = "", league: str = "",
                 country: str = "", match: str = "", market: str = ""):
    """Cuenta clics por día, afiliado y origen.

    Antes la clave era solo "afiliado:origen", que responde "¿convierte más la
    tarjeta o el banner?" pero no "¿qué liga, qué deporte, qué país?". Ahora la
    clave lleva las cinco dimensiones y se sigue guardando la corta, para no
    romper el panel de admin ni perder la serie histórica.
    """
    try:
        _Path(_CLICKS_FILE).parent.mkdir(parents=True, exist_ok=True)
        try:
            with open(_CLICKS_FILE, "r") as f:
                data = _json.load(f)
        except (FileNotFoundError, _json.JSONDecodeError):
            data = {}
        today = _date.today().isoformat()
        data.setdefault(today, {})
        key = f"{affiliate}:{source}"
        data[today][key] = data[today].get(key, 0) + 1
        if sport or league or country:
            detalle = f"{affiliate}:{source}:{sport or '-'}:{league or '-'}:{country or '-'}"
            data[today][detalle] = data[today].get(detalle, 0) + 1
        # Clave por partido y mercado: responde "que encuentro y que mercado
        # convierte", que es distinto de "que posicion de la pagina convierte".
        if match or market:
            fino = f"{affiliate}:{source}:{match or '-'}:{market or '-'}"
            data[today][fino] = data[today].get(fino, 0) + 1
        with open(_CLICKS_FILE, "w") as f:
            _json.dump(data, f, indent=2)
    except Exception as e:
        logger.warning(f"Click tracking failed: {e}")


def get_click_stats(days: int = 7) -> dict:
    """Get click stats for the last N days."""
    try:
        with open(_CLICKS_FILE, "r") as f:
            data = _json.load(f)
    except (FileNotFoundError, _json.JSONDecodeError):
        data = {}
    from datetime import timedelta
    cutoff = (_date.today() - timedelta(days=days)).isoformat()
    result = {}
    for day, clicks in data.items():
        if day >= cutoff:
            for k, v in clicks.items():
                # Ignore junk written before hardening (sqlmap payloads, /go/styles.css…)
                if not re.fullmatch(r"[a-z0-9_-]{1,32}:[a-z0-9_-]{1,40}", k):
                    continue
                result[k] = result.get(k, 0) + v
    return result


def _purge_click_junk() -> int:
    """One-time cleanup of affiliate_clicks.json: drop keys that aren't slug:slug."""
    try:
        with open(_CLICKS_FILE, "r") as f:
            data = _json.load(f)
    except (FileNotFoundError, _json.JSONDecodeError):
        return 0
    removed = 0
    for day, clicks in list(data.items()):
        for k in list(clicks.keys()):
            if not re.fullmatch(r"[a-z0-9_-]{1,32}:[a-z0-9_-]{1,40}", k):
                del clicks[k]
                removed += 1
    if removed:
        with open(_CLICKS_FILE, "w") as f:
            _json.dump(data, f, indent=2)
    return removed


# Branded affiliate redirect — "dondever.app/go/betsson" en vez de links largos
@app.get("/go/{key}")
async def affiliate_redirect(key: str, s: str = "web", sport: str = "",
                             league: str = "", match: str = "", market: str = "",
                             request: Request = None):
    """
    Redirige a la URL del afiliado con tracking de source.
    Uso: /go/betsson?s=twitter  →  link afiliado real + sub1=twitter

    /go/bet = link geo-inteligente: decide el casino según el país
    del visitante (Cloudflare / Vercel header / Accept-Language).
    MX → Jubilee/Vivento, LATAM/resto → 1xBet.
    EE.UU. y tráfico en inglés: sin CTA de apuestas desde que Betsson
    terminó el programa (24-sep-2026). Ninguno de nuestros socios tiene
    licencia allá, y mandar a alguien a apostar sin licencia en su estado
    sería peor que no mandarlo a ningún lado.
    """
    from fastapi.responses import RedirectResponse
    from config import get_affiliate_url, AFFILIATES, STREAMING_AFFILIATES
    import random as _random
    # ── Hardening (admin dashboard showed sqlmap payloads in `s` and bots hitting
    #    /go/styles.css, /go/flag-global.svg). Whitelist both params, skip bots. ──
    key = (key or "").strip().lower()
    if not re.fullmatch(r"[a-z0-9_-]{1,32}", key):
        return Response(status_code=404)
    _known = key in ("bet", "strendus") or key in AFFILIATES or any(v.get("key") == key for v in STREAMING_AFFILIATES.values())
    if not _known:
        return Response(status_code=404)
    s = (s or "web").strip().lower()
    if not re.fullmatch(r"[a-z0-9_-]{1,40}", s):
        s = "other"
    sport = sport if re.fullmatch(r"[a-z0-9_-]{0,30}", sport or "") else ""
    # Hasta ahora solo se guardaba afiliado + origen, asi que no habia forma de
    # saber QUE LIGA convierte. Se valida igual que el resto: esto viene de la
    # URL y el panel de admin ya vio intentos de inyeccion por estos parametros.
    league = league if re.fullmatch(r"[a-z0-9_-]{0,40}", league or "") else ""
    # Partido y mercado: sin esto solo sabiamos "alguien toco los momios", no
    # QUE partido ni si fue el ganador, el handicap o el total.
    match = match if re.fullmatch(r"[a-z0-9_-]{0,80}", match or "") else ""
    market = market if re.fullmatch(r"[a-z0-9_-]{0,20}", market or "") else ""
    _ua = (request.headers.get("user-agent", "") if request is not None else "").lower()
    _is_bot = any(b in _ua for b in ("bot", "crawl", "spider", "whatsapp", "facebookexternalhit",
                                     "preview", "curl", "python-requests", "sqlmap", "scanner", "headless"))
    # Betsson terminó el programa de afiliados el 24 de septiembre de 2026.
    # Todo enlace suyo ya no paga nada, así que mandarle tráfico es regalar
    # clics. Los enlaces viejos (incluido strendus, que ya redirigía aquí) van
    # al comparador: el usuario llegó buscando dónde apostar y ahí lo
    # encuentra, en vez de caer en una casa que ya no es socia.
    if key in ("betsson", "strendus"):
        return RedirectResponse(url="/casinos", status_code=302)
    # Smart geo link: /go/bet
    if key == "bet":
        country = ""
        al = ""
        if request is not None:
            country = (request.headers.get("cf-ipcountry")
                       or request.headers.get("x-vercel-ip-country") or "").upper()
            al = (request.headers.get("accept-language") or "").lower()
        LATAM_COUNTRIES = {"VE","PA","DO","CO","NI","CL","AR","PE","CR","EC",
                           "GT","HN","SV","CU","BO","PY","UY","BR","ES","PR"}
        # Estados Unidos y el tráfico en inglés los cubría Betsson. Ahora no
        # hay con qué cubrirlos, y la salida fácil —mandarlos a 1xBet— sería
        # peor que no hacer nada: en EE.UU. las apuestas se licencian estado
        # por estado y 1xBet no es un operador licenciado ahí. Mandar a un
        # gringo a apostar en un sitio sin licencia en su estado es un
        # problema para él y para nosotros, con AdSense mirando.
        #
        # Así que ese tráfico no ve CTA de apuestas hasta que haya un socio
        # que sí opere legalmente allá. Se pierde el clic; se conserva el
        # sitio. `None` hace que la ruta mande a la home sin registrar nada.
        if country:
            if country == "MX":
                key = _random.choice(["jubilee", "vivento"])
            elif country == "US":
                return RedirectResponse(url="/", status_code=302)
            elif country in LATAM_COUNTRIES:
                key = "1xbet"
            else:
                key = "1xbet"  # default resto del mundo → 1xBet
        else:
            # Heurística por idioma
            if "es-mx" in al:
                key = _random.choice(["jubilee", "vivento"])
            elif "en-us" in al or "en-gb" in al or al.startswith("en"):
                return RedirectResponse(url="/", status_code=302)
            else:
                key = "1xbet"  # español genérico u otro → 1xBet
    if not _is_bot:
        # El pais sale del mismo header que ya usamos para elegir casa.
        _pais = ((request.headers.get("cf-ipcountry")
                  or request.headers.get("x-vercel-ip-country") or "").upper()
                 if request is not None else "")
        _track_click(key, s, sport=sport, league=league, country=_pais,
                     match=match, market=market)
    # El país decide el enlace, no solo la estadística: Disney+ tiene un
    # programa para México/LATAM y otro distinto para España. Mandar a un
    # español por el de LATAM no paga comisión — la venta cae fuera de la
    # región del programa. Se recalcula aquí porque el _pais de arriba solo
    # existe cuando el visitante no es un bot.
    _pais_destino = ((request.headers.get("cf-ipcountry")
                      or request.headers.get("x-vercel-ip-country") or "").upper()
                     if request is not None else "")
    target = get_affiliate_url(key, source=s, sport=sport, country=_pais_destino)
    if target == "#":
        return RedirectResponse(url="/", status_code=302)
    return RedirectResponse(url=target, status_code=302)


# Legacy URLs que Google sigue rastreando de versiones viejas del sitio
@app.get("/game/{old_id}")
async def legacy_game_redirect(request: Request, old_id: str):
    """Handle old /game/ URLs. ESPN numeric IDs → 301 to /juego/.
    Non-ESPN IDs (e.g. la_liga_apifb_*) → 410 Gone directly."""
    # ESPN IDs are purely numeric (e.g. "401654321")
    if old_id.isdigit():
        return RedirectResponse(url=f"/juego/{old_id}", status_code=301)
    # Non-numeric IDs are from old third-party APIs — they'll never resolve.
    # Return 410 Gone directly to speed up deindexing (skip the redirect chain).
    return templates.TemplateResponse(
        request, "404.html", status_code=410,
        context={"message": "Este juego ya no existe.", **_salida_410()}
    )


# ── League-specific SEO extra content ─────────────────────
def _seo_extra_con_ruta(league_slug: str):
    """Marca que ronda del calendario ya paso y cual es la siguiente.

    Se devuelve una COPIA. LEAGUE_SEO_EXTRA es un diccionario de modulo que
    comparten todas las peticiones: escribirle "pasada" o "proxima" encima
    dejaria el estado del dia pegado para siempre y, con varias peticiones a
    la vez, mezclado. Es el mismo error que ya me costo cinco paginas de
    equipo sin anuncios cuando mute templates.env.globals a mitad de un test.
    """
    extra = LEAGUE_SEO_EXTRA.get(league_slug)
    if not extra or not extra.get("calendario"):
        return extra
    hoy = datetime.now(TZ_MX).date().isoformat()
    rondas = []
    ya_marcada = False
    for r in extra["calendario"]["rondas"]:
        paso = bool(r.get("fecha")) and r["fecha"] < hoy
        # La "siguiente" es la primera que no ha pasado. Solo una.
        proxima = (not paso) and not ya_marcada
        if proxima:
            ya_marcada = True
        rondas.append({**r, "pasada": paso, "proxima": proxima})
    return {**extra, "calendario": {**extra["calendario"], "rondas": rondas}}


LEAGUE_SEO_EXTRA = {
    # ── Copa del Rey ────────────────────────────────────────────────────
    #
    # Por qué entra ahora: el 29/10/2026 fue el primer día sin MLB y España
    # pasó a ser el país número uno del sitio (280 de 727 clics, CTR 4,0 %
    # frente al 2,7 % del día). Casi todo venía de la primera ronda de la
    # Copa, en fichas de clubes diminutos que nadie más cubre:
    #
    #   /equipo/auriense-cented-academy   74 clics · 2.459 impr
    #   /equipo/poblense                  53       ·   699
    #   /equipo/ud-ourense                24       ·   299
    #   /equipo/cieza                     17       ·   376
    #
    # El problema es la caducidad: la primera ronda se jugó el 27, 28 y 29 de
    # octubre y hasta el 2 de diciembre no hay otra. Esas páginas se quedan
    # mudas cinco semanas. Por eso lo que se escribe aquí es el CALENDARIO
    # COMPLETO de las rondas que faltan: es la única respuesta que sigue
    # siendo verdad mañana, y es justo lo que busca quien llega tarde.
    #
    # Todo lo de abajo —formato, fechas y televisión— está verificado el
    # 30/10/2026 contra la guía de Sport Aragón del 27/10/2026:
    # https://www.sportaragon.com/futbol-aragon/copa-rey-2026-27-formato-calendario-fechas-todas-rondas-donde-verla/20261027101124161838.html
    # Las fechas son las de referencia de cada ronda; la RFEF fija los
    # horarios y el reparto por días después de cada sorteo. Eso se dice en
    # el texto en vez de fingir una precisión que no tenemos.
    "copa-del-rey": {
        "title": "Copa del Rey 2026/27: dónde verla y calendario de rondas | DondeVer",
        "meta_desc": "Dónde ver la Copa del Rey 2026/27 en España: Movistar Plus+, Orange y los partidos gratis de La 1 y Teledeporte. Calendario completo de rondas hasta la final del 24 de abril en La Cartuja.",
        "h2": "Donde ver la Copa del Rey en Espana",
        "paragraphs": [
            "Movistar Plus+ tiene los derechos de la Copa del Rey 2026/27 y emite el partido destacado de cada ronda; Orange TV da los mismos encuentros por su acuerdo con Telefonica. En abierto y gratis, TVE se suma en las rondas finales con partidos en La 1 y Teledeporte. En las primeras eliminatorias, ademas, varias televisiones autonomicas retransmiten los partidos de los clubes de su comunidad.",
            "El formato explica por que aparecen equipos que no se ven el resto del ano: participan 116 clubes de siete categorias y las rondas se juegan a partido unico en el campo del equipo de MENOR categoria. Si hay empate, hay prorroga y penaltis. Solo las semifinales son a ida y vuelta, y la final es a partido unico en sede neutral. Real Madrid, Barcelona, Atletico y Real Sociedad, clasificados para la Supercopa, estan exentos de las dos primeras rondas y debutan en dieciseisavos.",
        ],
        # El calendario y los canales van como DATOS, no como parrafo. Antes
        # estaban dentro del texto corrido y ahi no los lee nadie: la ficha de
        # un club de Copa recibe la visita el dia del partido o cinco semanas
        # despues, y en los dos casos lo que se busca es una fecha concreta.
        # La plantilla los pinta como bloque visual, con la proxima ronda
        # destacada y las ya jugadas apagadas.
        "calendario": {
            "titulo": "Camino a la final",
            "nota": "La RFEF suspendió los 24 partidos del 28 de octubre por el accidente ferroviario de Toledo: nueve se recuperaron el día 29 y los 16 restantes se juegan entre el 3 y el 13 de noviembre (el Mijas Las Lagunas - Real Jaén sigue sin fecha). Por eso el sorteo de la segunda ronda tampoco tiene día todavía. A partir de ahí son las fechas de referencia de cada ronda: la RFEF reparte los partidos en varios días y fija los horarios tras cada sorteo, y es entonces cuando se sabe qué canal lleva cada encuentro.",
            "rondas": [
                # CORREGIDO el 30/10/2026. Aqui ponia "27, 28 y 29 de octubre"
                # y la segunda ronda "el 2 de diciembre", porque la guia con la
                # que se escribio es del 27 — un dia ANTES de que la RFEF
                # suspendiera los 24 partidos del 28 por el accidente
                # ferroviario de Toledo. Nueve se recuperaron el jueves 29 y
                # los 16 que quedan se reparten entre el 3 y el 13 de
                # noviembre; el Mijas Las Lagunas - Real Jaen sigue sin fecha.
                #
                # La fecha de corte de la primera ronda es el 13/11 a
                # proposito: mientras queden partidos por jugar, la ronda NO
                # puede salir apagada como si hubiera terminado.
                #
                # Fuente, del 30/10/2026:
                # https://www.sportaragon.com/futbol-aragon/partidos-aplazados-copa-rey-cuando-juegan-cuando-es-sorteo-segunda-ronda/20261030101155162063.html
                {"ronda": "Primera ronda",       "fecha": "2026-11-13", "texto": "27-29 de octubre · aplazados hasta el 13 de noviembre"},
                # Rango, no un dia: la RFEF la tiene prevista entre el 1 y el 3
                # de diciembre y el sorteo ni siquiera tiene fecha todavia.
                # Poner "2 de diciembre" era darle al lector una precision que
                # nadie ha confirmado.
                {"ronda": "Segunda ronda",       "fecha": "2026-12-03", "texto": "Entre el 1 y el 3 de diciembre de 2026"},
                {"ronda": "Dieciseisavos",       "fecha": "2026-12-16", "texto": "16 de diciembre de 2026"},
                {"ronda": "Octavos de final",    "fecha": "2027-01-06", "texto": "6 de enero de 2027"},
                {"ronda": "Cuartos de final",    "fecha": "2027-01-13", "texto": "13 de enero de 2027"},
                {"ronda": "Semifinales (ida)",   "fecha": "2027-02-10", "texto": "10 de febrero de 2027"},
                {"ronda": "Semifinales (vuelta)", "fecha": "2027-03-03", "texto": "3 de marzo de 2027"},
                {"ronda": "Final",               "fecha": "2027-04-24", "texto": "24 de abril de 2027 · La Cartuja, Sevilla"},
            ],
        },
        "canales_pais": {
            "titulo": "Dónde verla en España",
            # OJO: la clave NO puede llamarse "items". En Jinja, dict.items es
            # el METODO del diccionario y gana sobre la clave: el for daba
            # "builtin_function_or_method object is not iterable" y tumbaba
            # la pagina entera con un 500.
            "lista": [
                {"nombre": "La 1 / RTVE Play", "gratis": True,
                 "nota": "TVE se suma en las rondas finales, en abierto"},
                {"nombre": "Teledeporte", "gratis": True,
                 "nota": "Partidos de Copa en abierto junto a La 1"},
                {"nombre": "Televisiones autonómicas", "gratis": True,
                 "nota": "En las primeras rondas, a los clubes de su comunidad"},
                {"nombre": "Movistar Plus+", "gratis": False,
                 "nota": "Tiene los derechos: el partido destacado de cada ronda"},
                {"nombre": "Orange TV", "gratis": False,
                 "nota": "Los mismos partidos, por su acuerdo con Telefónica"},
            ],
        },
        "links": [],
    },
    # ── España ──────────────────────────────────────────────────────────
    # La Liga y la Liga Endesa eran las dos únicas ligas españolas del sitio
    # SIN texto propio: caían en el genérico, que hablaba de México.
    # Reparto de derechos verificado el 15/10/2026 para la temporada 2026/27.
    "la-liga": {
        "title": "Donde ver LaLiga hoy en vivo — horarios y canales | DondeVer",
        "meta_desc": "Donde ver LaLiga EA Sports en vivo: horarios y canales en Espana (Movistar Plus+, DAZN, Orange, Vodafone) y en Mexico y Latinoamerica. Cada jornada hay un partido gratis. Real Madrid, Barcelona, Atletico y los 20 equipos.",
        "h2": "Donde ver LaLiga EA Sports en vivo",
        "paragraphs": [
            "En Espana los derechos de LaLiga 2026/27 estan repartidos entre Movistar Plus+ y DAZN: cada uno emite cinco partidos por jornada, y Movistar ademas tiene en exclusiva tres jornadas completas que no llegan a DAZN. Para ver TODOS los partidos hace falta Movistar u Orange, que tiene acuerdo con las dos plataformas; Vodafone da acceso a los cinco partidos de DAZN en 35 de las 38 jornadas.",
            # CORREGIDO el 30/10/2026. Aqui ponia que el partido gratis de cada
            # jornada se veia en Teledeporte. Eso fue cierto en 2025/26, por un
            # acuerdo de RTVE con DAZN, pero para 2026/27 no esta confirmado que
            # siga, y ademas chocaba con lo que decimos en la ficha de pais de
            # España, que ya hablaba de DAZN. Dos textos nuestros decian cosas
            # distintas sobre el mismo partido.
            #
            # Fuente: la propia DAZN, que es quien tiene los derechos, el
            # 30/10/2026: "en cada una de las 38 jornadas, DAZN emitira de forma
            # gratuita un partido". Da ademas el de la jornada 11 con nombre y
            # hora (Deportivo - Osasuna, lunes 2 de noviembre, 21:00).
            # https://www.dazn.com/es-ES/news/futbol/partido-abierto-puede-ver-jornada-laliga-donde-ver-gratis-primera-division/1omdzebxomviu1jdn5k0sr9zhb
            "Cada jornada hay un partido en abierto y gratuito: DAZN emite uno gratis en las 38 jornadas, y basta con crear una cuenta sin pagar para verlo. En Mexico y Latinoamerica LaLiga se sigue por otras plataformas: el canal exacto cambia segun el partido, asi que arriba te mostramos el confirmado para cada encuentro y tu pais.",
        ],
        "links": [],
    },
    "liga-endesa": {
        "title": "Donde ver la Liga Endesa (ACB) hoy en vivo | DondeVer",
        "meta_desc": "Donde ver la Liga Endesa ACB en vivo: horarios, canales y resultados. Real Madrid, Barca, Unicaja, Valencia Basket y todos los equipos del baloncesto espanol.",
        "h2": "Donde ver la Liga Endesa (ACB) en vivo",
        "paragraphs": [
            "La Liga Endesa es la primera division del baloncesto espanol y una de las ligas mas fuertes de Europa. Real Madrid y Barca son los dos clubes con mas titulos, y varios equipos compiten tambien en la Euroliga.",
            "En Espana los partidos se reparten habitualmente entre DAZN, Movistar Plus+, Orange TV y Teledeporte, segun el encuentro y la jornada. El canal exacto varia partido a partido: arriba te mostramos el confirmado para cada uno.",
        ],
        "links": [],
    },
    "lmp": {
        "title": "Donde ver LMP hoy en vivo — Liga Mexicana del Pacifico | DondeVer",
        "meta_desc": "Donde ver la LMP (Liga Mexicana del Pacifico) en vivo hoy: horarios, canales y resultados. Tomateros, Naranjeros, Yaquis, Aguilas y todos los equipos. TUDN, ESPN y Canal 5.",
        "h2": "Donde ver la Liga Mexicana del Pacifico (LMP) en vivo",
        "paragraphs": [
            "La Liga Mexicana del Pacifico (LMP) es la liga de beisbol invernal de Mexico, con temporada de octubre a enero. Cuenta con 10 equipos de los estados del noroeste: Tomateros de Culiacan, Naranjeros de Hermosillo, Yaquis de Obregon, Aguilas de Mexicali, Venados de Mazatlan, Caneros de Los Mochis, Mayos de Navojoa, Algodoneros de Guasave, Charros de Jalisco y Sultanes de Monterrey.",
            "Los partidos de la LMP se transmiten por TUDN, ESPN Mexico y Canal 5. El campeon de la LMP representa a Mexico en la Serie del Caribe. En DondeVer.app te mostramos donde ver cada juego de la LMP con horarios de Mexico.",
        ],
        "links": [],
    },
    "lmb": {
        "title": "Donde ver LMB hoy en vivo — Liga Mexicana de Beisbol | DondeVer",
        "meta_desc": "Donde ver la LMB (Liga Mexicana de Beisbol) en vivo hoy: horarios, canales y resultados. Diablos Rojos, Tigres, Leones, Sultanes y mas. ESPN y TUDN.",
        "h2": "Donde ver la Liga Mexicana de Beisbol (LMB) en vivo",
        "paragraphs": [
            "La Liga Mexicana de Beisbol (LMB) es la liga de beisbol de verano en Mexico, con temporada de abril a agosto. Cuenta con 16 equipos divididos en Zona Norte y Zona Sur, incluyendo los historicos Diablos Rojos del Mexico, Tigres de Quintana Roo, Leones de Yucatan y Sultanes de Monterrey.",
            "Los juegos de la LMB se transmiten por ESPN Mexico y TUDN. La LMB es la liga Triple-A de MLB en Mexico y varios jugadores han dado el salto a las Grandes Ligas. En DondeVer.app te decimos en que canal pasan cada partido de la LMB.",
        ],
        "links": [],
    },
    "liga-mx-femenil": {
        "title": "Donde ver Liga MX Femenil hoy en vivo — Futbol femenil Mexico | DondeVer",
        "meta_desc": "Donde ver la Liga MX Femenil en vivo hoy: horarios, canales y resultados. Tigres, America, Chivas, Monterrey y todos los equipos. TUDN, Canal 5 y Vix.",
        "h2": "Donde ver la Liga MX Femenil en vivo hoy",
        "paragraphs": [
            "La Liga MX Femenil es la primera division del futbol femenil profesional en Mexico. Cuenta con 18 equipos que compiten en torneos Apertura y Clausura. Tigres UANL Femenil, America Femenil y Monterrey Femenil (Rayadas) son los equipos mas ganadores del torneo.",
            "Los partidos de la Liga MX Femenil se transmiten por TUDN, Canal 5, Vix y ESPN Mexico. El futbol femenil mexicano ha crecido enormemente en popularidad y varias jugadoras han dado el salto a ligas europeas. En DondeVer.app te mostramos donde ver cada partido de la Liga MX Femenil con horarios de Mexico.",
        ],
        "links": [],
    },
    "lvbp": {
        # Título reescrito el 19/10/2026 con las consultas reales de Search
        # Console (últimos 30 días, 352 impresiones con "lvbp"):
        #
        #   lvbp en vivo                 11 clics ·  61 impr · 18,0 % · pos 16,3
        #   transmisión de la lvbp hoy    1       ·  52      ·  1,9 % · pos  3,5
        #   ver lvbp en vivo gratis       3       ·  32      ·  9,4 % · pos 17,2
        #   lvbp en vivo hoy              4       ·  20      · 20,0 % · pos 14,2
        #   lvbp en vivo gratis           1       ·  10      · 10,0 % · pos 27,6
        #
        # Dos lecturas. La primera: cuando aparecemos, nos pulsan — 18% y 20%
        # de CTR es altísimo. La segunda es el problema: "transmisión de la
        # lvbp hoy" está en posición 3,5 con 1,9% de CTR. Estar tercero y que
        # casi nadie entre significa que el título no dice lo que buscaron, y
        # "transmisión" no aparecía ni en el título ni en la descripción.
        #
        # "gratis" tampoco estaba en el título, y es nuestro mejor argumento:
        # la LVBP se ve por señal abierta en Venezuela. Es cierto y nadie más
        # lo pone delante.
        #
        # El nuevo título cubre las cinco formas en que se busca esto: lvbp,
        # en vivo, hoy, dónde ver, transmisión y gratis.
        # ── ACTUALIZADO EL 10/11/2026: los lunes es gratis en TODO el mundo ──
        #
        # El párrafo de abajo decía "si estás fuera de Venezuela, BeisbolPlay
        # es la única opción". Eso dejó de ser cierto: el canal oficial de la
        # liga en YouTube (@LVBP_Oficial, "Mastercard LVBP") publica el juego
        # completo de los lunes, en abierto y sin bloqueo geográfico.
        # Verificado mirando sus cuatro transmisiones de temporada: 9 nov
        # (449K visualizaciones), 2 nov (301K), 26 oct (546K), 19 oct (679K).
        # Cuatro de cuatro en lunes.
        #
        # Por qué esto va en el TEXTO FIJO y no solo en los datos del partido.
        # El canal se añade a los juegos de lunes (ver _marcar_lvbp_lunes en
        # sports_api), pero eso solo se ve los lunes. Y la gente busca esto
        # los siete días:
        #
        #   ver lvbp en vivo GRATIS    24 clics en 28 días
        #   lvbp en vivo GRATIS        15
        #   lvbp GRATIS                 6
        #
        # Seis de las diez consultas principales de LVBP llevan "gratis". Si
        # Google rastrea esta página un martes y no encuentra la respuesta,
        # seis de cada siete veces nos quedamos fuera.
        "title": "LVBP en vivo hoy: dónde ver la transmisión gratis | DondeVer",
        "meta_desc": "LVBP hoy en vivo: los lunes el juego va gratis en el canal oficial de la liga en YouTube, desde cualquier país. El resto, Meridiano, Televen y BeisbolPlay.",
        "h2": "Donde ver la LVBP (beisbol venezolano) en vivo",
        "paragraphs": [
            "La LVBP (Liga Venezolana de Beisbol Profesional) es la liga de beisbol invernal de Venezuela, una de las mas importantes del Caribe. Cuenta con 8 equipos: Navegantes del Magallanes, Leones del Caracas, Tigres de Aragua, Cardenales de Lara, Aguilas del Zulia, Tiburones de La Guaira, Caribes de Anzoategui y Bravos de Margarita.",
            "Ocho canales transmiten la LVBP en Venezuela. En senal abierta y gratis: Meridiano TV, Televen, Venevision, TVES y Canal i. Por cable: IVC, ByM Sport y 1 Baseball. Tambien esta BeisbolPlay, que es la plataforma de streaming con todos los juegos de la temporada. Ojo con una confusion habitual: Inter y Simple TV son las operadoras de cable, no canales con derechos; quien las tiene ve la LVBP por Meridiano, IVC o ByM Sport. Los LUNES el juego se transmite GRATIS en el canal oficial de la liga en YouTube, que se llama Mastercard LVBP: es el partido completo, en abierto y sin bloqueo por pais, asi que sirve igual en Caracas, en Miami o en Madrid. El resto de los dias, si estas fuera de Venezuela, la via es BeisbolPlay, que se declara la unica plataforma digital autorizada para transmitir la liga via streaming en cualquier parte del mundo, con suscripcion mensual de 7,99 USD segun su web. La temporada 2026-2027 arranca el lunes 12 de octubre, la ronda regular termina el 27 de diciembre, el Round Robin empieza el 2 de enero y la Serie Final el 23 de enero. El campeon representa a Venezuela en la Serie del Caribe.",
        ],
        "links": [],
    },
    "futve": {
        # La FUTVE no entra por volumen de búsqueda: entra porque es la única
        # liga donde podemos pasar de "dónde ver" a "verlo aquí". IVC la
        # transmite gratis en YouTube con la inserción habilitada (comprobado
        # el 24/10/2026 con la IFrame API desde dondever.app) y nadie la
        # agrega. Por eso "gratis" y "online" van al frente del título.
        "title": "Liga FUTVE en vivo hoy: dónde verla gratis y online | DondeVer",
        "meta_desc": "Liga FUTVE hoy en vivo: calendario, horarios y dónde ver cada partido. IVC transmite gratis por YouTube. Caracas, Deportivo Táchira, La Guaira, Zamora y Carabobo.",
        "h2": "Dónde ver la Liga FUTVE (fútbol venezolano) en vivo",
        "paragraphs": [
            "La Liga FUTVE es la primera división del fútbol profesional de Venezuela y la juegan 14 equipos: Caracas, Deportivo Táchira, Deportivo La Guaira, Academia Puerto Cabello, Carabobo, Monagas, Zamora FC, Portuguesa FC, Metropolitanos, Estudiantes de Mérida, Deportivo Rayo Zuliano, Universidad Central, Trujillanos y Anzoátegui.",
            "IVC Networks transmite partidos de la FUTVE en directo y gratis por su canal de YouTube, sin suscripción ni cable. Es la forma más sencilla de verla dentro y fuera de Venezuela. En esta página publicamos el calendario con la hora de cada partido y, cuando IVC publica la transmisión, el reproductor queda aquí mismo. DondeVer no retransmite señales: lo que se ve es el video del propio canal oficial, con su reproductor y sus anuncios.",
        ],
        "links": [],
    },
    # Tenis y golf: son TORNEOS, no jornadas. El texto responde a lo que la gente
    # escribe ("donde ver el US Open", "a que hora juega Alcaraz") y no a "partidos
    # de hoy", que en estos deportes casi nunca existe como pregunta.
    "atp": {
        "title": "Donde ver tenis ATP: torneos, horarios y canales | DondeVer",
        "meta_desc": "Tenis ATP en vivo: calendario de torneos con hora de Mexico, canales y streaming. US Open, Roland Garros, Wimbledon, Abierto de Australia y Masters 1000.",
        "h2": "Donde ver el tenis ATP en vivo: proximos torneos",
        "paragraphs": [
            "El circuito ATP agrupa el tenis masculino profesional: los cuatro Grand Slams (Abierto de Australia, Roland Garros, Wimbledon y US Open), los nueve Masters 1000, los ATP 500 y 250, y las ATP Finals de noviembre. A diferencia del futbol, el tenis se organiza por torneos de una o dos semanas, no por jornadas: por eso aqui veras el calendario de torneos con su fecha de inicio y de cierre, y no un listado de partidos sueltos.",
            "En Mexico y Latinoamerica el tenis ATP se transmite habitualmente por ESPN y Disney+. En Espana va por Movistar Plus+ y en Estados Unidos se reparte entre ESPN y Tennis Channel. Los derechos de los Grand Slams cambian de manos con frecuencia, asi que en cada torneo confirmamos el canal contra la parrilla real de tu pais antes de afirmarlo.",
        ],
        "links": [],
    },
    "wta": {
        "title": "Donde ver tenis WTA: torneos, horarios y canales | DondeVer",
        "meta_desc": "Tenis WTA en vivo: calendario de torneos con hora de Mexico, canales y streaming. Guadalajara Open, US Open, Roland Garros y WTA Finals.",
        "h2": "Donde ver el tenis WTA en vivo: proximos torneos",
        "paragraphs": [
            "El circuito WTA es el tenis femenino profesional. Incluye los cuatro Grand Slams, los WTA 1000, los WTA 500 y 250, y las WTA Finals. Para Mexico tiene un torneo propio: el Guadalajara Open, un WTA 500 que se juega en septiembre en el Panamericano de Zapopan y que suele ser el evento de tenis mas visto del ano en el pais.",
            "En Mexico y Latinoamerica la WTA se transmite habitualmente por ESPN y Disney+. En Espana por Movistar Plus+ y en Estados Unidos entre ESPN y Tennis Channel. Como los torneos duran varios dias, en cada uno mostramos cuando empieza y cuando termina, con hora del centro de Mexico.",
        ],
        "links": [],
    },
    "pga": {
        "title": "Donde ver golf PGA Tour: torneos y horarios | DondeVer",
        "meta_desc": "PGA Tour en vivo: calendario de torneos con hora de Mexico, canales y streaming. El Masters de Augusta, PGA Championship, US Open y The Open.",
        "h2": "Donde ver el PGA Tour en vivo: proximos torneos",
        "paragraphs": [
            "El PGA Tour es el circuito principal del golf profesional masculino. Su temporada se arma alrededor de cuatro majors: el Masters de Augusta en abril, el PGA Championship en mayo, el US Open en junio y The Open Championship (el British Open) en julio. Cada torneo se juega de jueves a domingo, asi que la pregunta util no es que partido hay hoy, sino que torneo esta en curso y cuando son las rondas.",
            "En Mexico y Latinoamerica el golf del PGA Tour se transmite habitualmente por ESPN y Disney+. En Estados Unidos se reparte entre Golf Channel, CBS y NBC segun la ronda y el torneo, y en Espana va por Movistar Plus+. Los majors se negocian aparte del resto del calendario, asi que conviene confirmar el canal torneo por torneo.",
        ],
        "links": [],
    },
    "lidom": {
        "title": "Donde ver LIDOM hoy en vivo — Liga Dominicana de Beisbol | DondeVer",
        "meta_desc": "Donde ver la LIDOM en vivo hoy: horarios, canales y resultados del beisbol dominicano. Licey, Aguilas, Escogido, Estrellas, Gigantes y Toros. CDN Deportes, Teleantillas.",
        "h2": "Donde ver la LIDOM (beisbol dominicano) en vivo",
        "paragraphs": [
            "La LIDOM (Liga de Beisbol Profesional de la Republica Dominicana) es la liga invernal mas prestigiosa del Caribe. Cuenta con 6 equipos: Tigres del Licey, Aguilas Cibaenas, Leones del Escogido, Estrellas Orientales, Gigantes del Cibao y Toros del Este.",
            "Los juegos de LIDOM se transmiten en Republica Dominicana por CDN Deportes (cable), Teleantillas Canal 10, Coral 39, Digital 15 y VTV Canal 32 (TV abierta). La temporada va de octubre a enero, seguida del round robin y la final. El campeon va a la Serie del Caribe. En DondeVer.app te mostramos los canales actualizados.",
        ],
        "links": [],
    },
    # La WNBA es la página de liga con más clics del sitio —420 de 596 en tres
    # meses— y era la única del top 10 sin texto propio. El canal NO se
    # inventa: League Pass está verificado contra support.wnba.com y los
    # blackouts de EE.UU. y Canadá no afectan a México ni a LATAM.
    "wnba": {
        # "online" y "gratis", que es como se busca la WNBA. Medido el
        # 19/10/2026, 90 días, filtro "online" — 816 impresiones en total y la
        # WNBA se lleva la mayoría:
        #
        #   wnba en vivo online           203 impr · 3,9 %  · pos  8,1
        #   ver wnba en vivo online gratis 42      · 4,8 %  · pos  9,3
        #   wnba ver online                39      · 12,8 % · pos  9,9
        #   wnba en vivo gratis online     30      · 10,0 % · pos 10,4
        #   ver wnba online                18      · 33,3 % · pos 11,7
        #
        # Las dos palabras van casi siempre juntas ("online gratis"), y
        # "gratis" es cierto aquí: la WNBA tiene juegos libres en LATAM. Ya
        # rinde 8,3 % en "wnba en vivo gratis"; lo que faltaba era "online".
        # ── 01/11/2026: LA TEMPORADA ACABÓ ANOCHE Y LA PÁGINA NO LO DECÍA ──
        #
        # /liga/wnba fue la página más clicada del sitio el 31/10 (23 clics,
        # 265 impresiones) y /equipo/valkyries la cuarta (16 y 315). No era
        # casualidad: se estaba jugando el SÉPTIMO juego de las Finales.
        # Mientras tanto la página mostraba "No hay juegos de WNBA hoy".
        #
        # Verificado el 01/11/2026 contra dos fuentes de ESPN:
        #   · scoreboard, los siete juegos con su nota "WNBA Finals - Game N"
        #   · news, "How the Golden State Valkyries won the 2026 WNBA title"
        #
        # OJO AL CADUCAR ESTO: el bloque `campeon` y este title hablan de un
        # hecho con fecha. Cuando arranque la temporada 2027 hay que volver al
        # title de "en vivo online y gratis" —que estaba bien medido, ver los
        # datos de abajo— y mover este campeón al histórico. ESPN da el 12 de
        # abril de 2027 como inicio de la temporada 2027; ese campo incluye
        # pretemporada, así que la regular empieza algunas semanas después.
        "title": "Campeon WNBA 2026: Golden State Valkyries | DondeVer",
        "meta_desc": "Las Golden State Valkyries son campeonas de la WNBA 2026: ganaron la serie 4-3 a las Atlanta Dream con un 68-63 en el séptimo juego. Resultado juego por juego y cuándo vuelve la WNBA.",
        "h2": "Donde ver la WNBA en vivo desde Mexico y Latinoamerica",
        # El campeón va en estructura, no en prosa, para que la plantilla lo
        # pueda pintar como tarjeta. Nada de esto es estimado: los siete
        # marcadores salen del scoreboard de ESPN.
        "campeon": {
            "titulo": "Campeonas de la WNBA 2026",
            # `frase` va dentro del H1, detrás del nombre del equipo, así que
            # se escribe ya en minúscula inicial. Antes se sacaba del `titulo`
            # con el filtro |lower de Jinja y salía "campeonas de la wnba
            # 2026": el filtro no distingue una sigla de una palabra normal.
            "frase": "campeonas de la WNBA 2026",
            "equipo": "Golden State Valkyries",
            "equipo_slug": "valkyries",
            "rival": "Atlanta Dream",
            "rival_slug": "dream",
            "serie": "4-3",
            "resumen": ("Las Golden State Valkyries ganaron su primer titulo de la WNBA al vencer "
                        "68-63 a las Atlanta Dream en el septimo juego de las Finales. Es su segunda "
                        "temporada desde que entraron a la liga."),
            "cierre": ("La temporada 2026 termino. ESPN marca el 12 de abril de 2027 como arranque "
                       "de la temporada 2027; el calendario de temporada regular se publica antes."),
            # `propio` = lo ganó el campeón. La plantilla no sabe de equipos
            # concretos; sólo pinta en verde lo que venga marcado aquí.
            "juegos": [
                {"n": "Juego 1", "texto": "Golden State 68 - 64 Atlanta", "propio": True},
                {"n": "Juego 2", "texto": "Golden State 65 - 79 Atlanta", "propio": False},
                {"n": "Juego 3", "texto": "Atlanta 97 - 71 Golden State", "propio": False},
                {"n": "Juego 4", "texto": "Atlanta 62 - 67 Golden State", "propio": True},
                {"n": "Juego 5", "texto": "Golden State 64 - 55 Atlanta", "propio": True},
                {"n": "Juego 6", "texto": "Atlanta 80 - 69 Golden State", "propio": False},
                {"n": "Juego 7", "texto": "Golden State 68 - 63 Atlanta", "propio": True},
            ],
        },
        "paragraphs": [
            "La WNBA es la liga profesional de basquetbol femenino de Estados Unidos. En 2026 son 15 equipos, dos de ellos de estreno: Portland Fire y Toronto Tempo, el primero fuera de Estados Unidos. La temporada regular va de mayo a septiembre y los playoffs terminan en octubre.",
            "Desde Mexico y Latinoamerica, la forma de ver TODOS los partidos en vivo es WNBA League Pass, que se contrata en wnba.com o a traves de Prime Video. El soporte oficial de la WNBA confirma que los bloqueos por television local solo aplican en Estados Unidos y Canada, asi que desde Mexico no hay partidos bloqueados. En DondeVer.app te mostramos el horario de cada juego en hora del centro de Mexico y que opcion tienes en tu pais.",
        ],
        "links": [],
    },
    "lnbp": {
        "title": "Donde ver LNBP hoy en vivo — Liga Nacional de Baloncesto Profesional | DondeVer",
        "meta_desc": "Donde ver la LNBP (Liga Nacional de Baloncesto Profesional) en vivo hoy: horarios, canales y resultados. Fuerza Regia, Capitanes, Soles y mas. ESPN MX y Claro Sports.",
        "h2": "Donde ver la LNBP (basquetbol mexicano) en vivo",
        "paragraphs": [
            "La LNBP (Liga Nacional de Baloncesto Profesional) es la maxima liga de basquetbol en Mexico. Cuenta con equipos como Fuerza Regia de Monterrey, Capitanes de la Ciudad de Mexico (afiliados a la NBA G League), Soles de Mexicali, Astros de Jalisco y Abejas de Leon.",
            "Los juegos de la LNBP se transmiten por ESPN Mexico, Claro Sports y TUDN. La temporada regular va de febrero a junio, seguida de playoffs. En DondeVer.app te decimos en que canal pasan cada partido de la LNBP con horario de Mexico.",
        ],
        "links": [],
    },
    "f1": {
        "title": "Donde ver F1 hoy en vivo — Formula 1 en Mexico | DondeVer",
        "meta_desc": "Donde ver la Formula 1 (F1) en vivo hoy en Mexico: horarios, canales y resultados de cada Gran Premio. Checo Perez, Verstappen, Hamilton. Sky Sports, Canal 5, F1 TV Pro.",
        "h2": "Donde ver Formula 1 en vivo hoy",
        "paragraphs": [
            "La Formula 1 (F1) es la maxima categoria del automovilismo mundial. La temporada 2026 cuenta con 24 Grandes Premios incluyendo el Gran Premio de Mexico en el Autodromo Hermanos Rodriguez (noviembre). Sergio 'Checo' Perez es el piloto mexicano que compite en la grilla junto a Max Verstappen, Lewis Hamilton y Carlos Sainz.",
            "En Mexico, la F1 se transmite por Sky Sports (cable, en Sky e izzi), Canal 5 (gratis en TV abierta en carreras selectas) y F1 TV Pro (streaming oficial). Desde 2026 los derechos son de TelevisaUnivision: Fox Sports ya no transmite la F1 en Mexico. Cada fin de semana de carrera incluye practicas libres (viernes), clasificacion (sabado) y la carrera (domingo). En DondeVer.app te mostramos donde ver cada sesion del Gran Premio con horarios de Mexico.",
        ],
        "links": [],
    },
    "motogp": {
        "title": "Dónde ver MotoGP hoy: horarios en México, calendario y canales | DondeVer",
        "meta_desc": "Calendario MotoGP 2026 con hora de México: prácticas, clasificación, sprint y carrera de cada Gran Premio. Dónde ver en ESPN y Disney+ en México y Latinoamérica.",
        "h2": "Dónde ver MotoGP en vivo: próximas carreras",
        "paragraphs": [
            "MotoGP es el campeonato mundial de motociclismo. Cada fin de semana de Gran Premio tiene prácticas (viernes), clasificación y carrera sprint (sábado) y la carrera principal (domingo). Marc Márquez, Pecco Bagnaia, Jorge Martín y Pedro Acosta encabezan la parrilla.",
            "En México y Latinoamérica MotoGP se transmite por ESPN y Disney+; en España por DAZN. En DondeVer.app publicamos cada Gran Premio con la hora de México de todas las sesiones, el canal por país y la próxima carrera del calendario.",
        ],
        "links": [],
    },
    "nascar": {
        "title": "Dónde ver NASCAR hoy: próxima carrera, hora en México y canal | DondeVer",
        "meta_desc": "Calendario NASCAR Cup Series 2026 con hora de México: próxima carrera, playoffs y canales (FOX Deportes en México y LATAM; FOX, Prime Video, TNT y NBC en EE.UU.). Daniel Suárez y más.",
        "h2": "Dónde ver la NASCAR Cup Series en vivo",
        "paragraphs": [
            "La NASCAR Cup Series es la máxima categoría del automovilismo de stock cars en Estados Unidos, con 36 carreras entre febrero y noviembre y playoffs de 10 carreras que definen al campeón en Phoenix. El regiomontano Daniel Suárez es el piloto mexicano de la categoría.",
            "En México y Latinoamérica las carreras se ven por FOX Deportes. En Estados Unidos la temporada se reparte entre FOX y FS1, Prime Video, TNT/HBO Max y NBC/USA Network. Aquí encuentras cada carrera con su hora de México y el canal confirmado.",
        ],
        "links": [],
    },
    "indycar": {
        "title": "Dónde ver IndyCar hoy: Pato O'Ward, hora en México y canal | DondeVer",
        "meta_desc": "Calendario IndyCar 2026 con hora de México: próxima carrera, Indy 500 y canales (ESPN y Disney+ en México; FOX en EE.UU.). Sigue a Pato O'Ward en cada carrera.",
        "h2": "Dónde ver IndyCar en vivo: próximas carreras",
        "paragraphs": [
            "IndyCar es la principal categoría de monoplazas de Estados Unidos y la casa de las 500 Millas de Indianápolis. El mexicano Pato O'Ward (Arrow McLaren) pelea el campeonato cada temporada, que corre de marzo a septiembre.",
            "En México y Latinoamérica IndyCar se transmite por ESPN y Disney+; en Estados Unidos por FOX. En DondeVer.app publicamos cada carrera con su hora de México y canal, incluyendo la Indy 500 en mayo.",
        ],
        "links": [],
    },
    "boxeo": {
        "title": "Dónde ver boxeo hoy: próximas peleas, Canelo, horarios y canales | DondeVer",
        "meta_desc": "Calendario de boxeo 2026: próximas peleas con hora de México y canal (DAZN, TV Azteca, Netflix, Paramount+). Canelo Álvarez, Pitbull Cruz, Mayweather vs Pacquiao y más. Cartelera y horarios por país.",
        "h2": "Dónde ver boxeo en vivo: próximas peleas",
        "paragraphs": [
            "El boxeo en México se vive en TV abierta y streaming. TV Azteca y Canal 5 transmiten peleas selectas de boxeadores mexicanos, mientras que DAZN concentra la mayoría de las carteleras internacionales y Paramount+ transmite los eventos de Zuffa Boxing. Netflix ha entrado con eventos especiales como Mayweather vs Pacquiao.",
            "En DondeVer.app publicamos cada pelea importante con su hora en México, Venezuela, Colombia, Argentina y España, el canal por país y la cartelera completa. Toca un evento para ver los detalles. Las horas se confirman la semana de la pelea.",
        ],
        "links": [],
    },
    "ufc": {
        "title": "Donde ver UFC hoy en vivo — Peleas MMA en Mexico | DondeVer",
        "meta_desc": "Donde ver la UFC en vivo hoy en Mexico y Latinoamerica: horarios y cartelera completa. Desde 2026 en exclusiva por Paramount+, sin pago por evento.",
        "h2": "Donde ver UFC en vivo hoy",
        "paragraphs": [
            "La UFC (Ultimate Fighting Championship) es la organizacion de MMA (artes marciales mixtas) mas importante del mundo. Realiza eventos casi cada semana entre UFC Fight Night (carteleras regulares) y eventos numerados PPV (UFC 324, 325, etc.) con peleas de campeonato. Peleadores mexicanos como Brandon Moreno y Alexa Grasso compiten regularmente.",
            "Desde 2026, la UFC se transmite en Mexico y Latinoamerica EN EXCLUSIVA por Paramount+ (streaming), incluidos los eventos numerados y las Fight Nights, sin pago adicional por evento. Las carteleras suelen iniciar los sabados por la tarde (horario Mexico) con las preliminares, seguidas de la cartelera estelar por la noche. En DondeVer.app te mostramos donde ver cada evento de la UFC con horarios de Mexico.",
        ],
        "links": [],
    },
    "nfl": {
        "h2": "Donde ver NFL en Mexico 2026: Canales y Streaming",
        "paragraphs": [
            "La temporada 2026 de la NFL arranca el 9 de septiembre con el kickoff game. La temporada regular consta de 18 semanas (17 juegos por equipo), seguida de los playoffs en enero y el Super Bowl LXI en febrero de 2027.",
            "Los canales para ver NFL en Mexico incluyen Canal 5 (gratis, senal abierta), FOX y FOX One, ESPN a traves de Disney+, DAZN con NFL Game Pass, y Netflix con juegos selectos. La pretemporada se puede ver gratis en DAZN sin suscripcion.",
            "Los equipos mas populares de la NFL en Mexico son los Dallas Cowboys, Kansas City Chiefs, Las Vegas Raiders, Seattle Seahawks y Miami Dolphins. DondeVer.app te muestra en que canal pasan cada partido de tu equipo favorito.",
        ],
        "links": [
            {"text": "Guia: NFL en Mexico", "url": "/guia/donde-ver-nfl-en-mexico"},
            {"text": "Pronosticos NFL", "url": "/pronosticos-hoy"},
        ],
    },
    "champions": {
        "title": "Donde ver Champions League hoy en vivo — Canales en Mexico | DondeVer",
        "meta_desc": "Donde ver la Champions League en vivo hoy en Mexico y Espana: horarios, canal confirmado por partido y resultados. Real Madrid, Barcelona, City, Bayern y mas.",
        "h2": "Donde ver la Champions League en Mexico",
        "paragraphs": [
            # OJO — texto rebajado a propósito el 15/10/2026.
            #
            # Aquí se afirmaba: "En Mexico se transmite por ViX Premium y TUDN
            # (mayoria de partidos), Amazon Prime Video (partidos selectos de
            # martes), Fox Sports MX (partidos selectos) y Canal 5". Ese era el
            # reparto de un ciclo ANTERIOR. Las fuentes que encontré hoy hablan
            # de HBO Max, Fox One y TNT Sports para 2026-27, y de Paramount+ más
            # ESPN/Disney+ a partir de 2027-28 — pero no coinciden entre ellas
            # ni en las fechas, así que no sirven para afirmar nada.
            #
            # Antes que publicar un reparto equivocado con nombres concretos,
            # se dice lo que sí es verdad y se remite al canal confirmado de
            # cada partido, que es el dato que de verdad tenemos. Hay que
            # cerrarlo contra fuente primaria (UEFA o la cadena) y volver a
            # escribir este párrafo con nombres.
            "La UEFA Champions League es el torneo de clubes mas prestigioso del mundo. Los derechos en Mexico cambiaron de manos recientemente y vuelven a cambiar en 2027, asi que el canal depende del partido y de la temporada: arriba te mostramos el confirmado para cada encuentro. Suele haber un partido por jornada en television abierta.",
            "Los partidos se juegan martes y miercoles a las 12:45 PM y 3:00 PM hora del centro de Mexico. Real Madrid, Barcelona, Manchester City, Bayern Munich y los clubes mas grandes de Europa compiten por el titulo. En DondeVer.app te mostramos el canal exacto para cada partido con horario de Mexico.",
        ],
        "links": [
            {"text": "Guia completa: Champions en Mexico", "url": "/guia/donde-ver-champions-en-mexico"},
        ],
    },
    "copa-libertadores": {
        "title": "Donde ver Copa Libertadores hoy en vivo — Canales en Mexico | DondeVer",
        "meta_desc": "Donde ver la Copa Libertadores en vivo hoy en Mexico y Latinoamerica: horarios, canales y resultados. ESPN y Disney+. Boca, River, Flamengo y mas.",
        "h2": "Donde ver la Copa Libertadores en Mexico",
        "paragraphs": [
            "La Copa CONMEBOL Libertadores es el torneo de clubes mas importante de Sudamerica. En Mexico y Latinoamerica se transmite por ESPN (cable) y Disney+ (streaming). Boca Juniors, River Plate, Flamengo, Palmeiras y los mejores equipos del continente compiten por el titulo.",
            "Los partidos se juegan martes, miercoles y jueves entre las 5:00 PM y 8:00 PM hora de Mexico. El campeon clasifica al Mundial de Clubes de la FIFA. En DondeVer.app te mostramos donde ver cada partido de Libertadores con horario de Mexico.",
        ],
        "links": [
            {"text": "Guia completa: Libertadores en Mexico", "url": "/guia/donde-ver-copa-libertadores-en-mexico"},
        ],
    },
}


def _titulo_reciente(team_slug: str, liga_slug: str):
    """El título que acaba de ganar (o perder) este equipo, si lo hay.

    Lee el bloque `campeon` de LEAGUE_SEO_EXTRA de SU liga y sólo devuelve
    algo si el equipo es uno de los dos finalistas. Devuelve una COPIA: el
    dict del módulo no se toca, que es el error que ya cometí una vez con
    LEAGUE_SEO_EXTRA y el calendario de la Copa del Rey.

    Por qué no se deduce de los resultados: ganar el último partido de una
    temporada no es ganar un campeonato. Un equipo eliminado en semifinales
    puede cerrar su año con victoria. El campeón se cura a mano o no se dice.
    """
    if not team_slug or not liga_slug:
        return None
    camp = (LEAGUE_SEO_EXTRA.get(liga_slug) or {}).get("campeon")
    if not camp:
        return None
    es_campeon = team_slug == camp.get("equipo_slug")
    es_finalista = team_slug == camp.get("rival_slug")
    if not (es_campeon or es_finalista):
        return None
    salida = dict(camp)
    salida["es_campeon"] = es_campeon
    return salida


# ── NFL team-specific SEO content for popular teams in Mexico ──
NFL_TEAM_EXTRA = {
    "cowboys": {
        "division": "NFC Este",
        "conference": "NFC",
        "stadium": "AT&T Stadium, Arlington, TX",
        "channels_mx": "Canal 5 (abierta), FOX Sports, ESPN (Disney+), DAZN (NFL Game Pass)",
        "seo_h2": "Donde ver a los Dallas Cowboys en Mexico 2026",
        "seo_p": "Los Dallas Cowboys son el equipo mas popular de la NFL en Mexico. Sus juegos se transmiten frecuentemente por Canal 5 en senal abierta, FOX Sports y ESPN. Dallas compite en la Division Este de la NFC y juega de local en el AT&T Stadium en Arlington, Texas. En DondeVer.app te mostramos el canal exacto para cada partido de los Cowboys con horario de Mexico.",
        "fun_fact": "Los Cowboys son conocidos como 'America's Team' y tienen una de las aficiones mas grandes en Mexico, donde se les llama carinosamente 'Los Vaqueros'.",
    },
    "chiefs": {
        "division": "AFC Oeste",
        "conference": "AFC",
        "stadium": "GEHA Field at Arrowhead Stadium, Kansas City, MO",
        "channels_mx": "Canal 5 (abierta), FOX Sports, ESPN (Disney+), DAZN (NFL Game Pass)",
        "seo_h2": "Donde ver a los Kansas City Chiefs en Mexico 2026",
        "seo_p": "Los Kansas City Chiefs, liderados por Patrick Mahomes, son uno de los equipos mas seguidos en Mexico tras ganar multiples Super Bowls recientes. Sus partidos se transmiten por Canal 5, FOX Sports y ESPN. Kansas City juega en la Division Oeste de la AFC. En DondeVer.app encuentras el canal confirmado para cada juego de los Chiefs.",
        "fun_fact": "Los Chiefs han jugado partidos de temporada regular en el Estadio Azteca de la Ciudad de Mexico como parte del programa NFL Mexico.",
    },
    "raiders": {
        "division": "AFC Oeste",
        "conference": "AFC",
        "stadium": "Allegiant Stadium, Las Vegas, NV",
        "channels_mx": "Canal 5 (abierta), FOX Sports, ESPN (Disney+), DAZN (NFL Game Pass)",
        "seo_h2": "Donde ver a los Las Vegas Raiders en Mexico 2026",
        "seo_p": "Los Las Vegas Raiders tienen una de las aficiones mas fieles en Mexico, herencia de sus anos como Oakland Raiders. Juegan en la Division Oeste de la AFC en el moderno Allegiant Stadium de Las Vegas. Sus partidos se transmiten por Canal 5, FOX y ESPN. DondeVer.app te dice en que canal pasan cada juego de los Raiders.",
        "fun_fact": "Los Raiders fueron el primer equipo de la NFL en jugar un partido de temporada regular en Mexico (2005) y mantienen una enorme base de fans en el pais.",
    },
    "seahawks": {
        "division": "NFC Oeste",
        "conference": "NFC",
        "stadium": "Lumen Field, Seattle, WA",
        "channels_mx": "Canal 5 (abierta), FOX Sports, ESPN (Disney+), DAZN (NFL Game Pass)",
        "seo_h2": "Donde ver a los Seattle Seahawks en Mexico 2026",
        "seo_p": "Los Seattle Seahawks son muy populares en Mexico gracias a su estilo de juego agresivo. Juegan en la Division Oeste de la NFC en el Lumen Field de Seattle. Sus juegos se transmiten por FOX Sports, ESPN y ocasionalmente Canal 5. Consulta DondeVer.app para saber en que canal pasan cada partido de los Seahawks.",
        "fun_fact": "El Lumen Field es famoso por el ruido de sus fans — los '12s' — que han provocado temblores registrados por sismografos cercanos.",
    },
    "dolphins": {
        "division": "AFC Este",
        "conference": "AFC",
        "stadium": "Hard Rock Stadium, Miami Gardens, FL",
        "channels_mx": "Canal 5 (abierta), FOX Sports, ESPN (Disney+), DAZN (NFL Game Pass)",
        "seo_h2": "Donde ver a los Miami Dolphins en Mexico 2026",
        "seo_p": "Los Miami Dolphins, conocidos como 'Los Delfines', cuentan con una gran aficion en Mexico. Juegan en la Division Este de la AFC en el Hard Rock Stadium de Miami. Sus partidos se transmiten por Canal 5, FOX, CBS y ESPN. En DondeVer.app te decimos donde ver cada juego de los Dolphins con horario de Mexico.",
        "fun_fact": "Los Dolphins son el unico equipo en la historia de la NFL en completar una temporada perfecta (1972), incluyendo el Super Bowl.",
    },
    "patriots": {
        "division": "AFC Este",
        "conference": "AFC",
        "stadium": "Gillette Stadium, Foxborough, MA",
        "channels_mx": "Canal 5 (abierta), FOX Sports, ESPN (Disney+), DAZN (NFL Game Pass)",
        "seo_h2": "Donde ver a los New England Patriots en Mexico 2026",
        "seo_p": "Los New England Patriots, con su legado de 6 Super Bowls en la era Brady-Belichick, mantienen una fuerte presencia en Mexico. Juegan en la Division Este de la AFC en el Gillette Stadium. Sus partidos se ven por Canal 5, FOX y ESPN. DondeVer.app te muestra el canal de cada juego de los Patriots.",
        "fun_fact": "Los Patriots ganaron 6 Super Bowls entre 2001 y 2018, convirtiendose en una de las dinastias mas grandes del deporte profesional.",
    },
    "49ers": {
        "division": "NFC Oeste",
        "conference": "NFC",
        "stadium": "Levi's Stadium, Santa Clara, CA",
        "channels_mx": "Canal 5 (abierta), FOX Sports, ESPN (Disney+), DAZN (NFL Game Pass)",
        "seo_h2": "Donde ver a los San Francisco 49ers en Mexico 2026",
        "seo_p": "Los San Francisco 49ers son uno de los equipos con mas tradicion en la NFL, con 5 titulos de Super Bowl. Juegan en la Division Oeste de la NFC en el Levi's Stadium. Sus partidos se transmiten por FOX, Canal 5 y ESPN. En DondeVer.app encuentras el canal confirmado para cada juego de los 49ers.",
        "fun_fact": "Los 49ers dominaron la NFL en los anos 80 y 90 con Joe Montana y Steve Young, y siguen siendo uno de los equipos mas populares en la costa oeste de Mexico.",
    },
    "eagles": {
        "division": "NFC Este",
        "conference": "NFC",
        "stadium": "Lincoln Financial Field, Philadelphia, PA",
        "channels_mx": "Canal 5 (abierta), FOX Sports, ESPN (Disney+), DAZN (NFL Game Pass)",
        "seo_h2": "Donde ver a los Philadelphia Eagles en Mexico 2026",
        "seo_p": "Los Philadelphia Eagles, conocidos como 'Las Aguilas', han ganado popularidad en Mexico tras sus recientes apariciones en el Super Bowl. Juegan en la Division Este de la NFC en el Lincoln Financial Field. Sus juegos se ven por FOX, Canal 5 y ESPN. DondeVer.app te dice donde ver cada partido de los Eagles.",
        "fun_fact": "La aficion de los Eagles es considerada una de las mas apasionadas y exigentes de toda la NFL.",
    },
    "steelers": {
        "division": "AFC Norte",
        "conference": "AFC",
        "stadium": "Acrisure Stadium, Pittsburgh, PA",
        "channels_mx": "Canal 5 (abierta), CBS, FOX Sports, ESPN (Disney+), DAZN",
        "seo_h2": "Donde ver a los Pittsburgh Steelers en Mexico 2026",
        "seo_p": "Los Pittsburgh Steelers, con sus 6 titulos de Super Bowl, son un equipo historico de la NFL con seguidores en todo Mexico. Juegan en la Division Norte de la AFC. Sus partidos se transmiten por CBS, FOX y ESPN. En DondeVer.app te decimos donde ver cada juego de los Steelers.",
        "fun_fact": "Los Steelers poseen el record de mas Super Bowls ganados (6) empatados con los Patriots.",
    },
    "packers": {
        "division": "NFC Norte",
        "conference": "NFC",
        "stadium": "Lambeau Field, Green Bay, WI",
        "channels_mx": "Canal 5 (abierta), FOX Sports, ESPN (Disney+), DAZN (NFL Game Pass)",
        "seo_h2": "Donde ver a los Green Bay Packers en Mexico 2026",
        "seo_p": "Los Green Bay Packers son el unico equipo de propiedad comunitaria en la NFL y juegan en el legendario Lambeau Field. Compiten en la Division Norte de la NFC. Sus partidos se transmiten por FOX, Canal 5 y ESPN. Consulta DondeVer.app para ver en que canal pasan cada juego de los Packers.",
        "fun_fact": "El Lambeau Field, conocido como 'The Frozen Tundra', es uno de los estadios mas iconicos del deporte mundial.",
    },
}


@app.get("/liga/asobal", response_class=HTMLResponse)
async def liga_asobal(request: Request):
    """Liga ASOBAL — página curada, sin calendario.

    Va ANTES de /liga/{league_slug} a propósito: FastAPI casa las rutas en
    orden de declaración y el comodín se tragaría "asobal".

    Era la única liga del sitio que se explicaba a mano. El 17/10/2026
    TheSportsDB tenía 240 partidos de 2025-26 y CERO de 2026-27, así que una
    página de liga normal habría enseñado los partidos del año pasado; se
    respondió lo que trae al lector —dónde se ve y cuánto cuesta— y se dejó
    el calendario "para cuando lo haya".

    YA LO HAY. Comprobado el 27/11/2026: la temporada 2026-27 tiene 249
    partidos cargados, 16 equipos, del 11/09/2026 al 05/06/2027, con 80 ya
    jugados y con marcador. O sea que la causa del parche desapareció.

    Lo que NO se hace aquí, a propósito: convertir el balonmano en un deporte
    más del sitio. Eso significaría un noveno valor de `sport` recorriendo
    unos ochenta condicionales de plantilla, dieciséis fichas de equipo y la
    colisión de "FC Barcelona Handbol" con el Barça de fútbol. ASOBAL todavía
    no ha traído una sola visita medida; gastar eso antes de saberlo es al
    revés. Con el calendario aquí ya se responde "qué hay hoy", que es lo que
    faltaba. Si trae tráfico, se promueve a liga completa.
    """
    # Las dos funciones son genéricas y ya existían para las ligas de
    # TheSportsDB; comprobado que responden para balonmano (20 próximos y 15
    # jugados el 27/11). Si alguna falla, la página sigue siendo la de antes.
    try:
        from sports_api import fetch_sportsdb_next_events, fetch_sportsdb_past_events
        _prox, _ult = await asyncio.gather(
            fetch_sportsdb_next_events("4534"),
            fetch_sportsdb_past_events("4534"),
        )
    except Exception as e:
        logger.warning("calendario ASOBAL no disponible: %s", e)
        _prox, _ult = [], []
    # Un partido sin marcador llega con None y pintaría "null-null"
    # (visto en CD Bidasoa vs Barcelona del 21/11). Fuera.
    _ult = [r for r in _ult
            if str(r.get("home_score")) not in ("None", "", "null")
            and str(r.get("away_score")) not in ("None", "", "null")]
    # La fecha se formatea aquí y no en la plantilla: es una liga española y
    # el horario que importa es el de Madrid, no el de México.
    # format_local_time vive dentro de la ruta de país, no es global.
    from zoneinfo import ZoneInfo as _ZI
    _tz_es = _ZI("Europe/Madrid")
    for _p in _prox:
        try:
            _d = datetime.fromisoformat(str(_p.get("date", "")).replace("Z", "+00:00")).astimezone(_tz_es)
            _p["cuando"] = f"{_DIAS_ES[_d.weekday()][:3]} {_d.day} · {_d.strftime('%H:%M')}"
        except Exception:
            _p["cuando"] = ""
    _r = templates.TemplateResponse(
        request, "asobal.html",
        {"year": datetime.now(TZ_MX).year,
         "proximos": _prox[:12], "ultimos": _ult[:8]}
    )
    # Sin próximos partidos esta página no responde a lo que viene a buscar
    # el lector. Puede ser real (fin de temporada) o un fallo pasajero de la
    # API, y desde aquí no se distinguen — pero en los dos casos es mejor que
    # el siguiente visitante lo vuelva a pedir que heredar el hueco cinco
    # minutos. Ver el "NEGATIVO = no guardar" en HTMLCacheMiddleware.
    if not _prox:
        _r.headers["x-dv-ttl"] = "-1"
    return _r


async def _marcar_transmisiones(games: list[dict], liga: str = "") -> int:
    """Marca con `tiene_video` los partidos con transmisión gratuita encontrada.

    Para qué: hasta ahora, el único sitio donde se veía que un partido se puede
    ver gratis aquí mismo era la propia ficha de /partido/. Nadie que llegara
    a /liga/futve o a la portada se enteraba. Esto lo pone en el listado.

    `liga` fija la liga de todos los partidos (página de liga). Vacía, se toma
    la de cada partido, que es el caso de la portada: ahí vienen 50 partidos de
    20 ligas y sólo dos tienen canal.

    La regla dura: se marca SÓLO si el emparejador devuelve un video real con
    su youtube_id. No se adivina por liga, ni por canal, ni porque suela haber
    transmisión los sábados. Un distintivo de "se ve aquí" en un partido sin
    reproductor es el peor error posible en este sitio: manda al lector a una
    página que no tiene lo que le prometimos.

    Marca los propios diccionarios, así que en la portada basta llamarla una
    vez sobre la lista plana: sports_grouped, destacados y "gratis hoy" guardan
    esos mismos objetos, no copias.

    Devuelve cuántos marcó, para poder afirmarlo en los tests.
    """
    if not games:
        return 0
    # Filtro barato primero: sin esto, la portada llamaría al emparejador 50
    # veces para que 48 devolvieran None.
    pendientes = [
        g for g in games
        if liga_con_transmision(liga or (g.get("league_slug") or ""))
    ]
    if not pendientes:
        return 0
    n = 0
    for g in pendientes:
        try:
            v = await video_de_partido(g)
        except Exception as e:   # el distintivo es un extra: nunca tumba la página
            logger.warning("marcado de transmisión falló (%s): %s", g.get("id"), e)
            continue
        if v and v.get("youtube_id"):
            g["tiene_video"] = True
            n += 1
    return n


@app.get("/liga/{league_slug}", response_class=HTMLResponse)
async def league_page(request: Request, league_slug: str):
    """
    Permanent league landing page — always has content for Google to index.
    e.g. /liga/liga-mx, /liga/nfl, /liga/nba
    """
    if league_slug in ("boxing",):
        return RedirectResponse(url="/liga/boxeo", status_code=301)
    if league_slug not in ALL_LEAGUES:
        return templates.TemplateResponse(
            request, "404.html", status_code=404
        )

    sport, league_id, display_name, emoji = ALL_LEAGUES[league_slug]

    # UFC / F1 / Boxeo: eventos con página propia (/evento/{slug})
    upcoming_events = []
    recent_events = []
    event_faq = []
    _EVENT_KIND = {"ufc": "ufc", "f1": "f1", "boxeo": "boxing", "motogp": "motogp",
                   "nascar": "nascar", "indycar": "indycar",
                   "atp": "atp", "wta": "wta", "pga": "pga"}
    _ev_kind = _EVENT_KIND.get(league_slug)
    if _ev_kind:
        try:
            from events_api import fetch_events
            _is_race = _ev_kind in _RACE_KINDS
            # Carreras: calendario completo de lo que queda de temporada ("calendario motogp 2026");
            # combate: próximos 90 días. Recientes: últimos 30 días (resultados / "quién ganó").
            _all = [e for e in await fetch_events(_ev_kind, days_back=30, days_ahead=200 if _is_race else 90)
                    if not e.get("is_minor")]
            upcoming_events = [e for e in _all if e["status"] != "post"][: 30 if _is_race else 10]
            recent_events = [e for e in _all if e["status"] == "post"][-5:][::-1]
        except Exception as _e:
            logger.warning(f"events for {league_slug} failed: {_e}")

    # Title/H1 dinámicos con el próximo evento ("UFC 331 (19 sep): dónde ver…")
    event_seo = None
    nxt = next((e for e in upcoming_events if e["status"] != "post"), None)
    if nxt:
        _t = _fmt_local(nxt["date"], "America/Mexico_City", True)
        _ch = (nxt["channels"].get("MX") or [""])[0].replace(" (por confirmar)", "")
        _today = _fmt_local(nxt["date"], "America/Mexico_City", True).split(" · ")[0] == \
            _fmt_local(datetime.now(timezone.utc).isoformat(), "America/Mexico_City", True).split(" · ")[0]
        if league_slug == "f1":
            title = (f"F1 hoy: {nxt['short_name']} {_t.split(' · ')[-1]} MX en {_ch} — dónde ver la carrera" if _today
                     else f"Próxima carrera de F1: {nxt['short_name']} {_t} MX — horarios y dónde ver")
            h1 = f"Fórmula 1: {nxt['short_name']} — dónde ver y horarios en México"
            desc = (f"Próxima carrera de F1: {nxt['name']}, carrera {_t} hora de México por {_ch}. "
                    f"Calendario completo con prácticas, clasificación y carrera, canales en México y Latinoamérica.")
        elif league_slug == "motogp":
            _gp = nxt['short_name'].replace("MotoGP ", "GP de ")
            title = (f"MotoGP hoy: {_gp} {_t.split(' · ')[-1]} MX en {_ch} — dónde ver la carrera" if _today
                     else f"Próxima carrera de MotoGP: {_gp} {_t} MX — horarios y dónde ver")
            h1 = f"MotoGP: {_gp} — dónde ver y horarios en México"
            desc = (f"Próxima carrera de MotoGP: {nxt['name']}, carrera {_t} hora de México por {_ch}. "
                    f"Calendario 2026 con prácticas, clasificación, sprint y carrera; canales en México y Latinoamérica.")
        elif league_slug == "nascar":
            title = (f"NASCAR hoy: {nxt['short_name']} {_t.split(' · ')[-1]} MX en {_ch} — dónde ver" if _today
                     else f"Próxima carrera de NASCAR: {nxt['short_name']} {_t} MX — dónde ver y calendario")
            h1 = f"NASCAR Cup Series: {nxt['short_name']} — dónde ver y hora en México"
            desc = (f"Próxima carrera de la NASCAR Cup Series: {nxt['name']}, {_t} hora de México por {_ch}. "
                    f"Calendario, playoffs y canales en México, Latinoamérica y Estados Unidos.")
        elif league_slug == "indycar":
            title = (f"IndyCar hoy: {nxt['short_name']} {_t.split(' · ')[-1]} MX en {_ch} — dónde ver" if _today
                     else f"Próxima carrera de IndyCar: {nxt['short_name']} {_t} MX — dónde ver a Pato O'Ward")
            h1 = f"IndyCar: {nxt['short_name']} — dónde ver y hora en México"
            desc = (f"Próxima carrera de IndyCar: {nxt['name']}, {_t} hora de México por {_ch}. "
                    f"Calendario completo, Pato O'Ward y canales en México y Latinoamérica.")
        elif league_slug in _TOURNAMENT_KINDS:
            # Un torneo dura días: la pregunta es "¿ya empezó?" y "¿hasta cuándo?",
            # no "¿a qué hora es el partido?". Por eso el title lleva el rango y
            # no una hora suelta, y dice "en curso" cuando ya arrancó.
            _org = {"atp": "Tenis ATP", "wta": "Tenis WTA", "pga": "Golf PGA Tour"}[league_slug]
            _ini = _fmt_local(nxt.get("start_date") or nxt["date"], "America/Mexico_City", True).split(" · ")[0]
            _fin = _fmt_local(nxt.get("end_date") or nxt["date"], "America/Mexico_City", True).split(" · ")[0]
            _rango = _ini if _ini == _fin else f"{_ini} al {_fin}"
            _curso = nxt.get("status") == "in"
            title = (f"{_org}: {nxt['name']} en vivo — dónde ver y horarios en México" if _curso
                     else f"{_org}: {nxt['name']} ({_rango}) — dónde ver y horarios en México")
            h1 = f"{nxt['name']}: dónde ver{' en vivo' if _curso else ''} y horarios en México"
            desc = (f"{nxt['name']}{' está en curso' if _curso else f': del {_rango}'}. "
                    f"Dónde verlo en México por {_ch}, horarios por país y calendario de los próximos torneos.")
        elif league_slug == "ufc":
            title = f"UFC {'hoy' if _today else 'próximo evento'}: {nxt['short_name']} {_t} MX en {_ch} — cartelera y dónde ver"
            h1 = f"UFC: {nxt['name']} — dónde ver, hora en México y cartelera"
            desc = (f"{nxt['name']}: {_t} hora de México por {_ch}. Cartelera completa, preliminares y estelar, "
                    f"horarios por país y próximos eventos de UFC.")
        else:
            title = f"Boxeo{' hoy' if _today else ''}: {nxt['short_name']} {_t} MX en {_ch} — próximas peleas y dónde ver"
            h1 = f"Boxeo: {nxt['name']} — dónde ver, hora en México y próximas peleas"
            desc = (f"Próxima pelea: {nxt['name']}, {_t} hora de México por {_ch}. Calendario de boxeo con Canelo, "
                    f"Pitbull Cruz y más: horarios por país, canales y cartelera.")
        event_seo = {"title": title, "h1": h1, "desc": desc}

    # FAQ (visible + JSON-LD) para ligas de eventos: responde "a qué hora / en qué canal / próxima"
    if _ev_kind:
        _org = _EVENT_META[_ev_kind]["org"]
        _mx_ch = ", ".join(EVENT_CHANNELS_BY_KIND.get(_ev_kind, {}).get("MX", [])) or "canal por confirmar"
        _what = "carrera" if _ev_kind in _RACE_KINDS else ("pelea" if _ev_kind == "boxing" else "evento")
        if nxt:
            event_faq.append((f"¿Cuándo es la próxima {_what} de {_org}?",
                              f"{nxt['name']}: {_fmt_local(nxt['date'], 'America/Mexico_City', True)} hora del centro de México"
                              f"{' (hora estimada)' if not nxt.get('time_confirmed', True) else ''}."))
            event_faq.append((f"¿En qué canal pasan {nxt['short_name']} en México?",
                              f"En México se transmite por {', '.join(nxt['channels'].get('MX') or []) or _mx_ch}. "
                              f"En Venezuela, Colombia y Argentina por {', '.join(nxt['channels'].get('CO') or []) or 'ESPN Latinoamérica'}; en España por {', '.join(nxt['channels'].get('ES') or []) or 'DAZN'}."))
        event_faq.append((f"¿Dónde ver {_org} en México?",
                          f"{_org} se ve en México por {_mx_ch}. En DondeVer.app publicamos cada {_what} con hora de México, canal por país y "
                          f"{'todas las sesiones del fin de semana' if _ev_kind in _RACE_KINDS else 'la cartelera completa'}."))
        if _ev_kind in _RACE_KINDS and len(upcoming_events) > 1:
            _rest = "; ".join(f"{e['short_name']} ({_fmt_local(e['date'], 'America/Mexico_City', True).split(' · ')[0]})" for e in upcoming_events[:8])
            event_faq.append((f"¿Cuál es el calendario de {_org} {datetime.now(TZ_MX).year}?",
                              f"Próximas carreras: {_rest}{'…' if len(upcoming_events) > 8 else ''}. Fechas en hora de México."))
        if recent_events:
            _last = recent_events[0]
            event_faq.append((f"¿Cuál fue la última {_what} de {_org}?",
                              f"{_last['name']}, el {_fmt_local(_last['date'], 'America/Mexico_City', True).split(' · ')[0]} en {_last['venue'] or _last['city'] or 'sede por confirmar'}."))

    # Parallel fetch: games, standings, recent results, upcoming, leaders — all independent
    games_task = get_todays_games(league_filter=league_slug)
    standings_task = get_league_standings(sport, league_id, limit=50)
    results_task = get_recent_league_results(sport, league_id, days=10, limit=10)
    upcoming_task = get_upcoming_league_games(sport, league_id, days=14, limit=10)
    leaders_task = fetch_league_leaders(sport, league_id, top_n=5)

    games, standings, recent_results, upcoming_games, league_leaders = await asyncio.gather(
        games_task, standings_task, results_task, upcoming_task, leaders_task,
        return_exceptions=True,
    )
    # Graceful fallback on errors
    if isinstance(games, Exception):
        games = []
    if isinstance(standings, Exception):
        standings = []
    if isinstance(recent_results, Exception):
        recent_results = []
    if isinstance(upcoming_games, Exception):
        upcoming_games = []
    if isinstance(league_leaders, Exception):
        league_leaders = []

    # ── ¿Esta liga está parada? ───────────────────────────────────────────
    #
    # De las 61 ligas configuradas, muchas son torneos con ventana: Copa
    # América, Mundial, Eurocopa, Copa Oro, Leagues Cup, Libertadores… Fuera
    # de su ventana la página seguía diciendo "en vivo hoy". Medido en
    # producción el 24/10/2026 en /liga/copa-america:
    #
    #   title  "Copa America en vivo hoy: transmisión y canales"
    #   h1     "Copa America en vivo hoy — Partidos y resultados"
    #   bloque "Líder Uruguay · 3G 0E 0P · 9 pts"   ← edición de 2024
    #   bloque "¿Quieres apostar en Copa America?"
    #
    # El torneo terminó hace más de dos años. La tabla de aquella edición se
    # mostraba sin ninguna marca de que es vieja, así que quien llega la lee
    # como actual: no es que falte información, es que la que hay engaña.
    #
    # La señal no cuesta ninguna petición extra: ya tenemos los partidos de
    # hoy, los próximos 14 días y los resultados de los últimos 10. Si los
    # tres están vacíos, la liga no está activa.
    liga_inactiva = not games and not upcoming_games and not recent_results

    # Estado intermedio: la liga está activa pero HOY no juega. `liga_inactiva`
    # solo se enciende si los tres huecos están vacíos, así que este caso caía
    # en la rama de "en vivo hoy". Visto el 26/10/2026 en /liga/futve, con la
    # jornada empezando al día siguiente:
    #
    #   h1  "⚽ Liga FUTVE en vivo hoy — Partidos y resultados"
    #   sub "Todos los juegos de Liga FUTVE con horarios, canales…"
    #
    # No hay ningún juego hoy. El <title> se deja como está a propósito: "en
    # vivo hoy" es la frase con la que se busca y la página sí responde la
    # pregunta (hoy no hay, el próximo es tal día). Lo que no puede decir eso
    # es el H1, que es lo que lee la persona cuando ya entró.
    sin_partidos_hoy = not games and not liga_inactiva

    # País de la liga, cuando no es México. La fila de canales de la próxima
    # jornada imprime "MX:" primero y a mano, así que en una liga local el
    # emisor del propio país caía al montón sin etiquetar. Visto el 26/10/2026
    # en /liga/futve:
    #
    #   📺 MX: por confirmar · IVC
    #
    # IVC es el que transmite la FUTVE en Venezuela, gratis. Sale sin etiqueta
    # y detrás de un "por confirmar" de otro país. Son 8 ligas: LVBP, LIDOM,
    # FUTVE, BetPlay, Liga Argentina, LigaPro, Liga 1 y Primera Chile — varias
    # de ellas en los países que más crecen (Chile +329 %, Dominicana +221 %,
    # Colombia +154 % en 30 días).
    # 04/11/2026: _PAIS_DE_LIGA no tiene las competiciones de copa, así que la
    # Copa del Rey caía al valor por defecto —México— y /liga/copa-del-rey le
    # enseñaba al lector español "SKY" como primer canal y los horarios en
    # "hora centro de México (CDMX)". En la competición más española que hay.
    #
    # No se añade a _PAIS_DE_LIGA porque ese diccionario decide OTRA cosa: qué
    # páginas equipo×país se publican (ver _paises_de_equipo, que ya costó una
    # vez 154 páginas delgadas de FUTVE en el sitemap). Mezclar las dos
    # decisiones en un solo mapa es pedir una sorpresa.
    #
    # Aquí sólo entra la competición cuyo público es inequívoco: una copa
    # doméstica. En las primeras rondas juegan clubes regionales —Portugalete,
    # Amorebieta, CD Minera— que fuera de España no busca nadie. La Liga, la
    # Champions o la Premier NO van aquí: esas sí se siguen en los once países
    # y poner España por defecto sería el mismo error al revés.
    _MERCADO_PAGINA_LIGA = {
        "Copa del Rey": "espana",
    }
    _pais_slug = _MERCADO_PAGINA_LIGA.get(display_name) or _PAIS_DE_LIGA.get(display_name)
    pais_liga = None
    if isinstance(_pais_slug, str) and _pais_slug != "mexico":
        _pc = TEAM_COUNTRY_SEO.get(_pais_slug)
        if _pc and _pc.get("code"):
            pais_liga = {"code": _pc["code"], "name": _pc["name"], "flag": _pc.get("flag", "")}

    # Tenis y golf: ESPN devuelve TORNEOS, no enfrentamientos. Su scoreboard trae
    # el evento ("Guadalajara Open") con competitions vacío, así que el parser
    # produce "TBD vs TBD" y /liga/wta terminaba enlazando a tres
    # /partido/tbd-vs-tbd-…, que no le sirven a nadie y se comen presupuesto de
    # rastreo. Se ocultan hasta que tenis y golf se traten como eventos
    # (/evento/), igual que ya se hace con UFC, F1 y boxeo.
    def _sin_tbd(lista):
        return [g for g in lista
                if (g.get("home") or {}).get("name") != "TBD"
                and (g.get("away") or {}).get("name") != "TBD"]
    games = _sin_tbd(games)
    recent_results = [r for r in recent_results
                      if r.get("home") != "TBD" and r.get("away") != "TBD"]
    upcoming_games = [u for u in upcoming_games
                      if u.get("home") != "TBD" and u.get("away") != "TBD"]

    # Equipos de esta liga, para enlazarlos desde la página de liga.
    #
    # La condición era `info.get("league") == league_slug`, y nunca se cumplía:
    # league_slug vale "lmp", "mlb" o "liga-mx", mientras que POPULAR_TEAMS
    # guarda el nombre para mostrar — "LMP", "MLB", "Liga MX".
    #
    # Resultado medido en producción el 08/10/2026: CERO enlaces a equipos en
    # /liga/mlb, /liga/liga-mx, /liga/nfl, /liga/nba y las cuatro de béisbol.
    # En todas. Y no es un detalle: las páginas de equipo son el 83% de tus
    # clics (491,512 impresiones) y las de liga, que tienen el mejor CTR del
    # sitio (3.70%), no les mandaban un solo enlace — ni para Google ni para
    # el lector.
    #
    # _LIGA_DE_EQUIPO resuelve el cruce normalizando (sin acentos, sin
    # espacios, minúsculas) y aceptando tanto el slug como el nombre de la
    # liga. Cubre 29 de los 30 valores; el que falta lleva alias explícito.
    league_teams = {
        slug: info for slug, info in POPULAR_TEAMS.items()
        if _LIGA_DE_EQUIPO.get(_norm_liga(info.get("league", ""))) == league_slug
    }

    # Collect actual channels from today's games for this league
    league_channels_today = []
    for g in games:
        for b in g.get("broadcasts", []):
            ch = _nombre_canal(b)
            if ch and ch not in league_channels_today:
                league_channels_today.append(ch)
    # Fallback to default channels if no games today
    from sports_api import DEFAULT_LEAGUE_CHANNELS
    default_channels = DEFAULT_LEAGUE_CHANNELS.get(league_slug, [])

    # Derive league stats summary from standings
    league_stats = {}
    if standings:
        leader = standings[0]
        league_stats["leader"] = leader.get("team_name", "")
        league_stats["leader_logo"] = leader.get("team_logo", "")
        league_stats["total_teams"] = len(standings)
        if sport == "soccer":
            league_stats["leader_pts"] = leader.get("points", "")
            league_stats["leader_record"] = f'{leader.get("wins","0")}G {leader.get("ties","0")}E {leader.get("losses","0")}P'
        else:
            league_stats["leader_record"] = f'{leader.get("wins","0")}-{leader.get("losses","0")}'
        # Best streak
        best_streak = ""
        best_streak_team = ""
        for t in standings:
            s = str(t.get("streak", ""))
            if s.startswith("W"):
                try:
                    n = int(s[1:])
                    if not best_streak or n > int(best_streak[1:]):
                        best_streak = s
                        best_streak_team = t.get("team_short", t.get("team_name", ""))
                except ValueError:
                    pass
        if best_streak:
            league_stats["best_streak"] = best_streak
            league_stats["best_streak_team"] = best_streak_team

    # NFL-specific: Power Rankings & Picks
    power_rankings = []
    nfl_picks = []
    if league_slug == "nfl":
        try:
            pr_task = generate_nfl_power_rankings()
            pk_task = generate_nfl_picks(upcoming_games, standings)
            pr_res, pk_res = await asyncio.gather(pr_task, pk_task, return_exceptions=True)
            if not isinstance(pr_res, Exception):
                power_rankings = pr_res
            if not isinstance(pk_res, Exception):
                nfl_picks = pk_res
        except Exception:
            pass

    # Qué partidos de hoy se pueden ver gratis aquí mismo. Ver _marcar_transmisiones.
    await _marcar_transmisiones(games, league_slug)

    _r = templates.TemplateResponse(
        request, "league.html", context={
            "league_slug": league_slug,
            "league_name": display_name,
            "emoji": emoji,
            "sport": sport,
            # Los países que nombra la página. Ver _MERCADOS_LIGA.
            "mercados": _mercados(league_slug),
            # Rivalidades de esta liga (vacío en las que no tienen ninguna).
            "clasicos_liga": _clasicos_de_liga(league_slug),
            "games": games,
            "total_games": len(games),
            "standings": standings,
            "league_stats": league_stats,
            "league_teams": league_teams,
            "recent_results": recent_results,
            "upcoming_games": upcoming_games,
            # True cuando no hay partidos hoy, ni en 14 días, ni resultados en
            # los últimos 10. La plantilla deja entonces de prometer "hoy",
            # marca la tabla como de la edición pasada y esconde el bloque de
            # apuestas. Ver el comentario de liga_inactiva más arriba.
            "liga_inactiva": liga_inactiva,
            "sin_partidos_hoy": sin_partidos_hoy,
            "pais_liga": pais_liga,
            "league_channels_today": league_channels_today[:8],
            "default_channels": default_channels,
            "league_leaders": league_leaders,
            "league_seo_extra": _seo_extra_con_ruta(league_slug),
            # Escudo oficial de la liga. Hasta ahora /liga/ era la unica
            # pagina del sitio sin una sola imagen: emoji y texto. Sale del
            # mismo sitio que los escudos de equipo (ver fetch_league_logo);
            # si no hay, la plantilla no pinta nada.
            "liga_logo": await fetch_league_logo(sport, league_id),
            "video_oficial": await video_de_liga(league_slug),
            "power_rankings": power_rankings,
            "nfl_picks": nfl_picks,
            "upcoming_events": upcoming_events,
            "recent_events": recent_events,
            "event_faq": event_faq,
            "event_kind": _ev_kind,
            "is_race": bool(_ev_kind) and _ev_kind in _RACE_KINDS,
            "motor_links": [(k, _EVENT_META[k]["org"], _EVENT_META[k]["league_slug"]) for k in _RACE_KINDS if k != _ev_kind],
            "event_seo": event_seo,
            # ── Versión en inglés de esta liga, si existe ──────────────────
            #
            # Hasta el 19/12/2026 las tres páginas de /en/baseball/ solo se
            # enlazaban entre ellas: ningún enlace entraba desde el español.
            # Aun así son lo único en inglés que funciona —medido en Search
            # Console ese día, USA, 28 días:
            #
            #   /en/baseball/dominican-winter-league  1.088 impr · 12 clics · pos 9,3
            #
            # frente a /en/phillies (1.172 impr, 0 clics, pos 24,5) y
            # /en/cowboys (643, 0, pos 30,2), que pelean contra ESPN y CBS
            # Sports por "cowboys game today" y no entran. La ventaja de las
            # ligas de invierno es la de siempre: ESPN no publica la tabla de
            # la LVBP ni la de LIDOM, nosotros sí.
            #
            # _EN_WINTER_LEAGUES se define más abajo en el archivo; esto se
            # evalúa en cada petición, no al importar, así que no hay problema
            # de orden.
            "pagina_en": next(
                (s for s, c in _EN_WINTER_LEAGUES.items() if c["liga"] == league_slug),
                None),
            # Cómo verla desde fuera. Sólo existe para las tres ligas de
            # invierno; para el resto es None y la plantilla no pinta nada.
            # Ver ACCESO_INVIERNO en config.py, que explica por qué cada liga
            # tiene un estado distinto y por qué el de LIDOM dice "no lo
            # tenemos" en vez de rellenarse con prensa.
            "acceso": ACCESO_INVIERNO.get(league_slug),
        }
    )
    # Liga sin partidos hoy: tabla de posiciones y calendario no cambian en
    # media hora. La mayoría de las 57 ligas está así casi todos los días.
    if not games:
        _r.headers["x-dv-ttl"] = str(_TTL_LARGO)
    return _r


# ── Sport-Today Pages (SEO) ────────────────────────────────

# Clave de deporte de ESPN → etiqueta en español que usa POPULAR_TEAMS['sport']
_DEPORTE_ES_POR_CLAVE = {
    "soccer": "futbol",
    "football": "futbol americano",
    "baseball": "beisbol",
    "basketball": "basketball",
    "hockey": "hockey",
    "mma": "MMA",
    "boxing": "boxeo",
    "racing": "motor",
}

# Config: slug → (sport_key, display_name, emoji, seo_channels_mx, seo_channels_us, seo_streaming)
SPORT_TODAY_PAGES = {
    "futbol-hoy": (
        "soccer", "Futbol", "⚽",
        "Los canales de futbol en Mexico cambian segun la liga y el partido. Consulta arriba las opciones confirmadas para cada juego de hoy.",
        "En Estados Unidos los derechos de futbol estan repartidos entre varias cadenas y plataformas. Revisa cada partido para ver el canal confirmado.",
        "DondeVer actualiza los canales de cada partido en tiempo real. Arriba puedes ver las opciones de streaming confirmadas para los juegos de hoy.",
    ),
    "futbol-americano-hoy": (
        "football", "Futbol Americano", "🏈",
        "Los canales de NFL en Mexico varian por juego y semana. Consulta arriba las transmisiones confirmadas para cada partido de hoy.",
        "En Estados Unidos la NFL reparte sus juegos entre varias cadenas y plataformas de streaming. Revisa cada partido para ver donde se transmite.",
        "DondeVer muestra el canal confirmado de cada juego. Arriba puedes ver las opciones de streaming disponibles para los partidos de hoy.",
    ),
    "basquetbol-hoy": (
        "basketball", "Basquetbol", "🏀",
        "Los canales de NBA en Mexico varian por partido. Consulta arriba las transmisiones confirmadas para cada juego de hoy.",
        "En Estados Unidos los derechos de NBA estan repartidos entre varias cadenas. Revisa cada partido para ver el canal confirmado.",
        "DondeVer muestra el canal confirmado de cada juego en tiempo real. Arriba puedes ver las opciones de streaming para los partidos de hoy.",
    ),
    "beisbol-hoy": (
        "baseball", "Beisbol", "⚾",
        "Los canales de MLB en Mexico varian segun el partido. Consulta arriba las transmisiones confirmadas para cada juego de hoy.",
        "En Estados Unidos la MLB reparte sus juegos entre cadenas nacionales y canales regionales por equipo. Revisa cada partido para ver donde se transmite.",
        "DondeVer muestra el canal confirmado de cada juego. Arriba puedes ver las opciones de streaming disponibles para los partidos de hoy.",
    ),
    "hockey-hoy": (
        "hockey", "Hockey", "🏒",
        "La NHL tiene cobertura limitada en Mexico. Consulta arriba los canales confirmados para cada juego de hoy.",
        "En Estados Unidos los juegos de NHL se transmiten por diferentes cadenas segun el partido. Revisa cada juego para ver el canal confirmado.",
        "DondeVer muestra el canal de cada juego en tiempo real. Arriba puedes ver las opciones de streaming para los partidos de hoy.",
    ),
}


async def _render_sport_today(request: Request, sport_slug: str):
    """
    Sport-specific landing page — /futbol-hoy, /beisbol-hoy, etc.
    Always has content for Google to index (SEO text even with no games).
    """
    sport_key, sport_display, sport_emoji, seo_mx, seo_us, seo_stream = SPORT_TODAY_PAGES[sport_slug]

    # Get today's games filtered by sport
    games = await get_todays_games(sport_filter=sport_key)

    # Group games by league for organized display
    games_by_league = {}
    for g in games:
        ls = g["league_slug"]
        if ls not in games_by_league:
            league_info = ALL_LEAGUES.get(ls, (sport_key, ls, ls, ""))
            games_by_league[ls] = {
                "name": league_info[2],
                "emoji": league_info[3],
                "games": [],
            }
        games_by_league[ls]["games"].append(g)

    # Related teams for this sport (from POPULAR_TEAMS).
    # POPULAR_TEAMS guarda 'sport' en español ("futbol", "beisbol") mientras que
    # sport_key es la clave de ESPN ("soccer", "baseball"), así que hay que
    # traducir: comparar directo dejaba la sección vacía en todos los deportes
    # menos basketball y hockey, donde las dos cadenas coinciden por casualidad.
    _dep_es = _DEPORTE_ES_POR_CLAVE.get(sport_key, sport_key)
    related_teams = {
        slug: info for slug, info in POPULAR_TEAMS.items()
        if info.get("sport") == _dep_es
    }

    # Leagues for this sport
    sport_leagues = {
        slug: {"name": info[2], "emoji": info[3]}
        for slug, info in ALL_LEAGUES.items()
        if info[0] == sport_key
    }

    total_games = len(games)

    return templates.TemplateResponse(
        request, "sport_today.html", context={
            "page_slug": sport_slug,
            "page_title": f"Donde ver {sport_display} en vivo hoy - Canales Mexico y USA",
            "meta_description": f"{total_games} juegos de {sport_display} en vivo hoy. Horarios y canales de TV para Mexico y Estados Unidos. TUDN, ESPN, Fox Sports y mas.",
            "hero_text": f"Todos los juegos de {sport_display} de hoy con horarios, canales de TV y opciones de streaming para Mexico y Estados Unidos.",
            "sport_key": sport_key,
            "sport_display": sport_display,
            "sport_emoji": sport_emoji,
            "games": games,
            "games_by_league": games_by_league,
            "total_games": total_games,
            "related_teams": related_teams,
            "sport_leagues": sport_leagues,
            "seo_channels_mx": seo_mx,
            "seo_channels_us": seo_us,
            "seo_streaming": seo_stream,
        }
    )


# Explicit routes for each sport page (avoids catch-all /{slug} conflicts)
@app.get("/futbol-hoy", response_class=HTMLResponse)
async def futbol_hoy(request: Request):
    return await _render_sport_today(request, "futbol-hoy")

@app.get("/futbol-americano-hoy", response_class=HTMLResponse)
async def futbol_americano_hoy(request: Request):
    return await _render_sport_today(request, "futbol-americano-hoy")

@app.get("/basquetbol-hoy", response_class=HTMLResponse)
async def basquetbol_hoy(request: Request):
    return await _render_sport_today(request, "basquetbol-hoy")

@app.get("/beisbol-hoy", response_class=HTMLResponse)
async def beisbol_hoy(request: Request):
    return await _render_sport_today(request, "beisbol-hoy")

@app.get("/hockey-hoy", response_class=HTMLResponse)
async def hockey_hoy(request: Request):
    return await _render_sport_today(request, "hockey-hoy")


# ── Pronósticos / Apuestas Landing ────────────────────────

_DIAS_ES = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
_MESES_ES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto",
             "septiembre", "octubre", "noviembre", "diciembre"]


def _fecha_es_larga(d) -> str:
    """'martes 15 de septiembre de 2026' (sin depender del locale del servidor)."""
    return f"{_DIAS_ES[d.weekday()]} {d.day} de {_MESES_ES[d.month - 1]} de {d.year}"


def _fecha_larga(ymd: str, con_anio: bool = True, con_dia: bool = True) -> str:
    """'2027-02-19' → 'viernes 19 de febrero de 2027'.

    Para las fechas de statsapi, que llegan como officialDate en texto. Se usa
    officialDate y NO gameDate a propósito: en pretemporada 30 de los 32
    partidos traen startTimeTBD y gameDate es un relleno (08:33 UTC, las 2:33
    de la mañana en México). La fecha es cierta; la hora, no.

    con_dia=False quita el día de la semana ('19 de febrero'). Es la forma que
    se usa en title y description: con el día de la semana, "Programación de
    Philadelphia Phillies: vuelve el viernes 19 de febrero" son 70 caracteres
    y Google lo recorta justo donde está el dato que hace falta.
    """
    try:
        d = _date.fromisoformat((ymd or "")[:10])
    except (ValueError, TypeError):
        return ""
    base = f"{d.day} de {_MESES_ES[d.month - 1]}"
    if con_dia:
        base = f"{_DIAS_ES[d.weekday()]} {base}"
    return f"{base} de {d.year}" if con_anio else base


@app.get("/pronosticos-hoy", response_class=HTMLResponse)
async def pronosticos_hoy(request: Request):
    """SEO landing page for betting queries: pronósticos, momios, picks del día."""
    today = datetime.now(TZ_MX)
    today_str = today.strftime("%Y%m%d")
    all_games = await get_todays_games()

    games_with_odds = []
    for game in all_games:
        if game["status"]["state"] not in ("pre", "in"):
            continue
        try:
            league_slug = game.get("league_slug", "")
            odds_list = await fetch_odds(league_slug)
            odds = match_odds_to_game(game, odds_list)
            if odds:
                game["prediction"] = _quick_prediction_from_odds(game)
                game["odds"] = odds
                game["preview"] = generate_match_preview(game)
                games_with_odds.append(game)
        except Exception:
            pass

    upcoming = sum(1 for g in all_games if g.get("status", {}).get("state") in ("pre", "in"))
    return templates.TemplateResponse(request, "pronosticos.html", context={
        "games": games_with_odds,
        "today": today,
        "today_es": _fecha_es_larga(today),
        "total_games": len(all_games),
        "upcoming_games": upcoming,
        "odds_configured": bool(_sports_api_mod.ODDS_API_KEY),
    })


@app.get("/api/internal/odds-diag")
async def odds_diag(request: Request):
    """Diagnóstico del feed de cuotas (the-odds-api): key, cuota restante, último error."""
    token = request.query_params.get("token", "")
    if not token or token != os.getenv("ADMIN_TOKEN", ""):
        return JSONResponse(status_code=403, content={"error": "forbidden"})
    all_games = await get_todays_games()
    leagues_today = sorted({g.get("league_slug", "") for g in all_games if g.get("status", {}).get("state") in ("pre", "in")})
    mapped = [l for l in leagues_today if l in _sports_api_mod.ODDS_SPORT_MAP]
    sample = {}
    for slug in mapped[:6]:
        odds_list = await fetch_odds(slug)
        matched = 0
        for g in all_games:
            if g.get("league_slug") == slug and g.get("status", {}).get("state") in ("pre", "in"):
                if match_odds_to_game(g, odds_list):
                    matched += 1
        sample[slug] = {"events_from_api": len(odds_list), "matched_games": matched}
    return {"diag": _sports_api_mod.ODDS_DIAG, "leagues_today": leagues_today, "leagues_with_odds_map": mapped,
            "sample": sample, "cache_keys": [k for k in _sports_api_mod._odds_cache.keys()]}


@app.get("/momios-hoy", response_class=HTMLResponse)
async def momios_hoy_redirect(request: Request):
    """Redirect /momios-hoy → /pronosticos-hoy for SEO consolidation."""
    return RedirectResponse(url="/pronosticos-hoy", status_code=301)


@app.get("/apuestas-deportivas-hoy", response_class=HTMLResponse)
async def apuestas_hoy_redirect(request: Request):
    """Redirect /apuestas-deportivas-hoy → /pronosticos-hoy."""
    return RedirectResponse(url="/pronosticos-hoy", status_code=301)


@app.get("/nfl-hoy")
async def nfl_hoy_redirect():
    """Redirect /nfl-hoy → /liga/nfl for SEO consolidation."""
    return RedirectResponse(url="/liga/nfl", status_code=301)


@app.get("/nfl-en-vivo")
async def nfl_en_vivo_redirect():
    """Redirect /nfl-en-vivo → /liga/nfl for SEO consolidation."""
    return RedirectResponse(url="/liga/nfl", status_code=301)


# ── LMP SEO redirects ──
@app.get("/lmp-hoy")
async def lmp_hoy_redirect():
    return RedirectResponse(url="/liga/lmp", status_code=301)

@app.get("/lmp-en-vivo")
async def lmp_en_vivo_redirect():
    return RedirectResponse(url="/liga/lmp", status_code=301)

@app.get("/donde-ver-lmp")
async def donde_ver_lmp_redirect():
    return RedirectResponse(url="/liga/lmp", status_code=301)

@app.get("/liga-mexicana-del-pacifico")
async def liga_pacifico_redirect():
    return RedirectResponse(url="/liga/lmp", status_code=301)


# ── LMB SEO redirects ──
@app.get("/lmb-hoy")
async def lmb_hoy_redirect():
    return RedirectResponse(url="/liga/lmb", status_code=301)

@app.get("/lmb-en-vivo")
async def lmb_en_vivo_redirect():
    return RedirectResponse(url="/liga/lmb", status_code=301)

@app.get("/donde-ver-lmb")
async def donde_ver_lmb_redirect():
    return RedirectResponse(url="/liga/lmb", status_code=301)

@app.get("/liga-mexicana-de-beisbol")
async def liga_beisbol_redirect():
    return RedirectResponse(url="/liga/lmb", status_code=301)

# ── Liga MX Femenil SEO redirects ──
@app.get("/liga-mx-femenil-hoy")
async def femenil_hoy_redirect():
    return RedirectResponse(url="/liga/liga-mx-femenil", status_code=301)

@app.get("/liga-mx-femenil-en-vivo")
async def femenil_en_vivo_redirect():
    return RedirectResponse(url="/liga/liga-mx-femenil", status_code=301)

@app.get("/donde-ver-liga-mx-femenil")
async def donde_ver_femenil_redirect():
    return RedirectResponse(url="/liga/liga-mx-femenil", status_code=301)

@app.get("/futbol-femenil-mexico")
async def futbol_femenil_redirect():
    return RedirectResponse(url="/liga/liga-mx-femenil", status_code=301)

# ── LNBP SEO redirects ──
@app.get("/wnba-hoy")
async def wnba_hoy_redirect():
    return RedirectResponse(url="/liga/wnba", status_code=301)

@app.get("/wnba-en-vivo")
async def wnba_en_vivo_redirect():
    return RedirectResponse(url="/liga/wnba", status_code=301)

@app.get("/donde-ver-wnba")
async def donde_ver_wnba_redirect():
    return RedirectResponse(url="/liga/wnba", status_code=301)

@app.get("/lnbp-hoy")
async def lnbp_hoy_redirect():
    return RedirectResponse(url="/liga/lnbp", status_code=301)

@app.get("/lnbp-en-vivo")
async def lnbp_en_vivo_redirect():
    return RedirectResponse(url="/liga/lnbp", status_code=301)

@app.get("/donde-ver-lnbp")
async def donde_ver_lnbp_redirect():
    return RedirectResponse(url="/liga/lnbp", status_code=301)

@app.get("/basquetbol-mexico")
async def basquetbol_mexico_redirect():
    return RedirectResponse(url="/liga/lnbp", status_code=301)

# ── LVBP SEO redirects ──
@app.get("/lvbp-hoy")
async def lvbp_hoy_redirect():
    return RedirectResponse(url="/liga/lvbp", status_code=301)

@app.get("/lvbp-en-vivo")
async def lvbp_en_vivo_redirect():
    return RedirectResponse(url="/liga/lvbp", status_code=301)

@app.get("/donde-ver-lvbp")
async def donde_ver_lvbp_redirect():
    return RedirectResponse(url="/liga/lvbp", status_code=301)

@app.get("/beisbol-venezuela")
async def beisbol_venezuela_redirect():
    return RedirectResponse(url="/liga/lvbp", status_code=301)

# ── LIDOM SEO redirects ──
@app.get("/lidom-hoy")
async def lidom_hoy_redirect():
    return RedirectResponse(url="/liga/lidom", status_code=301)

@app.get("/lidom-en-vivo")
async def lidom_en_vivo_redirect():
    return RedirectResponse(url="/liga/lidom", status_code=301)

@app.get("/donde-ver-lidom")
async def donde_ver_lidom_redirect():
    return RedirectResponse(url="/liga/lidom", status_code=301)

@app.get("/beisbol-dominicano")
async def beisbol_dominicano_redirect():
    return RedirectResponse(url="/liga/lidom", status_code=301)

# ── F1 SEO redirects ──
@app.get("/f1-hoy")
async def f1_hoy_redirect():
    return RedirectResponse(url="/liga/f1", status_code=301)

@app.get("/f1-en-vivo")
async def f1_en_vivo_redirect():
    return RedirectResponse(url="/liga/f1", status_code=301)

@app.get("/donde-ver-f1")
async def donde_ver_f1_redirect():
    return RedirectResponse(url="/liga/f1", status_code=301)

@app.get("/formula-1-hoy")
async def formula_1_hoy_redirect():
    return RedirectResponse(url="/liga/f1", status_code=301)

@app.get("/donde-ver-formula-1")
async def donde_ver_formula_1_redirect():
    return RedirectResponse(url="/liga/f1", status_code=301)

# ── MotoGP / NASCAR / IndyCar SEO redirects ──
@app.get("/motogp-hoy")
async def motogp_hoy_redirect():
    return RedirectResponse(url="/liga/motogp", status_code=301)

@app.get("/donde-ver-motogp")
async def donde_ver_motogp_redirect():
    return RedirectResponse(url="/liga/motogp", status_code=301)

@app.get("/nascar-hoy")
async def nascar_hoy_redirect():
    return RedirectResponse(url="/liga/nascar", status_code=301)

@app.get("/donde-ver-nascar")
async def donde_ver_nascar_redirect():
    return RedirectResponse(url="/liga/nascar", status_code=301)

@app.get("/indycar-hoy")
async def indycar_hoy_redirect():
    return RedirectResponse(url="/liga/indycar", status_code=301)

@app.get("/donde-ver-indycar")
async def donde_ver_indycar_redirect():
    return RedirectResponse(url="/liga/indycar", status_code=301)

@app.get("/indy-500")
async def indy_500_redirect():
    """'Indy 500' sin año → la edición vigente (o /liga/indycar fuera de temporada)."""
    return await _next_event_redirect("indycar", "/liga/indycar", match="indy-500")

@app.get("/daytona-500")
async def daytona_500_redirect():
    return await _next_event_redirect("nascar", "/liga/nascar", match="daytona")

# ── UFC SEO redirects ──
# Tenis y golf: las formas en que la gente busca estos deportes en español. Van
# como 301 a la página de liga, igual que /f1-hoy o /ufc-hoy, para no partir la
# autoridad entre varias URLs con el mismo contenido.
#
# Se registran una por una a propósito. Una ruta comodín /{slug} habría tapado
# cualquier ruta de un solo segmento declarada más abajo, porque FastAPI resuelve
# por orden de registro: habría roto media web para ahorrar diez líneas.
def _hub_301(path: str, destino: str) -> None:
    async def _redir():
        return RedirectResponse(url=destino, status_code=301)
    app.add_api_route(f"/{path}", _redir, methods=["GET"], include_in_schema=False)


for _p, _d in (
    ("tenis-hoy", "/liga/atp"), ("tenis-en-vivo", "/liga/atp"),
    ("donde-ver-tenis", "/liga/atp"), ("atp-hoy", "/liga/atp"),
    ("wta-hoy", "/liga/wta"), ("tenis-femenil-hoy", "/liga/wta"),
    ("guadalajara-open", "/liga/wta"),
    ("golf-hoy", "/liga/pga"), ("golf-en-vivo", "/liga/pga"),
    ("donde-ver-golf", "/liga/pga"), ("pga-hoy", "/liga/pga"),
):
    _hub_301(_p, _d)


@app.get("/ufc-hoy")
async def ufc_hoy_redirect():
    return RedirectResponse(url="/liga/ufc", status_code=301)

@app.get("/ufc-en-vivo")
async def ufc_en_vivo_redirect():
    return RedirectResponse(url="/liga/ufc", status_code=301)

@app.get("/donde-ver-ufc")
async def donde_ver_ufc_redirect():
    return RedirectResponse(url="/liga/ufc", status_code=301)

@app.get("/pelea-ufc-hoy")
async def pelea_ufc_hoy_redirect():
    return RedirectResponse(url="/liga/ufc", status_code=301)

# ── Boxeo SEO redirects ──
@app.get("/boxeo-hoy")
async def boxeo_hoy_redirect():
    return RedirectResponse(url="/liga/boxeo", status_code=301)

@app.get("/donde-ver-boxeo")
async def donde_ver_boxeo_redirect():
    return RedirectResponse(url="/liga/boxeo", status_code=301)

async def _next_event_redirect(kind: str, fallback: str, match: str = ""):
    """Redirige a la página del próximo evento (evergreen: /f1/proxima-carrera, /ufc/proximo-evento…)."""
    from events_api import fetch_events
    try:
        for e in await fetch_events(kind, days_back=0, days_ahead=200):
            if e["status"] == "post" or e.get("is_minor"):
                continue
            if match and match not in e["slug"]:
                continue
            return RedirectResponse(url=f"/evento/{e['slug']}", status_code=302)
    except Exception:
        pass
    return RedirectResponse(url=fallback, status_code=302)


@app.get("/f1/proxima-carrera")
async def f1_proxima_carrera():
    return await _next_event_redirect("f1", "/liga/f1")

@app.get("/gp-de-mexico")
async def gp_de_mexico():
    """'GP de México' sin año → la edición vigente (o /liga/f1 fuera de temporada)."""
    return await _next_event_redirect("f1", "/liga/f1", match="gp-de-mexico")

@app.get("/motogp/proxima-carrera")
async def motogp_proxima_carrera():
    return await _next_event_redirect("motogp", "/liga/motogp")

@app.get("/nascar/proxima-carrera")
async def nascar_proxima_carrera():
    return await _next_event_redirect("nascar", "/liga/nascar")

@app.get("/indycar/proxima-carrera")
async def indycar_proxima_carrera():
    return await _next_event_redirect("indycar", "/liga/indycar")

@app.get("/ufc/proximo-evento")
async def ufc_proximo_evento():
    return await _next_event_redirect("ufc", "/liga/ufc")

@app.get("/boxeo/proxima-pelea")
async def boxeo_proxima_pelea():
    return await _next_event_redirect("boxing", "/liga/boxeo")

@app.get("/pelea-de-canelo")
async def pelea_canelo_redirect():
    """Canelo es la búsqueda #1 de box en México → su próxima pelea."""
    from events_api import load_boxing_events
    for e in load_boxing_events(days_back=1, days_ahead=200):
        if "canelo" in e["slug"]:
            return RedirectResponse(url=f"/evento/{e['slug']}", status_code=302)
    return RedirectResponse(url="/liga/boxeo", status_code=302)

# ── Copa America SEO redirects ──
@app.get("/copa-america-hoy")
async def copa_america_hoy_redirect():
    return RedirectResponse(url="/guia/donde-ver-copa-america-en-mexico", status_code=301)

@app.get("/donde-ver-copa-america")
async def donde_ver_copa_america_redirect():
    return RedirectResponse(url="/guia/donde-ver-copa-america-en-mexico", status_code=301)

# ── Copa Libertadores SEO redirects ──
@app.get("/libertadores-hoy")
async def libertadores_hoy_redirect():
    return RedirectResponse(url="/guia/donde-ver-copa-libertadores-en-mexico", status_code=301)

@app.get("/donde-ver-libertadores")
async def donde_ver_libertadores_redirect():
    return RedirectResponse(url="/guia/donde-ver-copa-libertadores-en-mexico", status_code=301)

# ── Mundial SEO redirects ──
@app.get("/mundial-2026")
async def mundial_2026_redirect():
    return RedirectResponse(url="/guia/donde-ver-mundial-2026-gratis", status_code=301)

@app.get("/donde-ver-mundial")
async def donde_ver_mundial_redirect():
    return RedirectResponse(url="/guia/donde-ver-mundial-2026-gratis", status_code=301)


# ── API Routes ───────────────────────────────────────────

@app.get("/api/games")
async def api_games(
    date: Optional[str] = None,
    sport: Optional[str] = None,
    league: Optional[str] = None,
    q: Optional[str] = None,
):
    """JSON API for games."""
    if q:
        games = await search_games(q, date_str=date)
    else:
        games = await get_todays_games(
            date_str=date, sport_filter=sport, league_filter=league
        )
    return JSONResponse({"games": games, "count": len(games)})


@app.get("/api/live-scores")
async def api_live_scores():
    """Lightweight endpoint for live score polling — only returns games in progress or recently finished."""
    games = await get_todays_games()
    live = []
    for g in games:
        state = g["status"]["state"]
        if state in ("in", "post"):
            lv = g.get("live") or {}
            live.append({
                "id": g["id"],
                "home_score": g["home"]["score"],
                "away_score": g["away"]["score"],
                "state": state,
                "clock": g["status"].get("clock", ""),
                "period": g["status"].get("period", 0),
                "detail": g["status"].get("detail", ""),
                "live": {k: lv.get(k) for k in ("situation_text", "possession", "period_label", "last_play") if lv.get(k) is not None},
            })
    return JSONResponse({"games": live, "ts": datetime.now(TZ_MX).isoformat()},
                        headers={"Cache-Control": "public, max-age=15"})


@app.get("/api/tira-vivo")
async def api_tira_vivo():
    """Partidos para la tira horizontal que va en las fichas.

    Por qué existe y no se reusa /api/live-scores: ese devuelve SOLO ids y
    marcadores, porque su trabajo es parchear tarjetas que el servidor ya
    pintó en la portada. Aquí no hay tarjeta previa que parchear — la tira se
    construye entera en el cliente, así que hace falta nombre, enlace y hora.

    Y se hace en el cliente a propósito. /equipo/ está en _HTML_CACHE_PREFIXES
    con 5 minutos de vida: un marcador renderizado en el servidor saldría
    congelado hasta cinco minutos, que en un partido en vivo es una mentira.
    Pintarlo con JS sobre HTML cacheado resuelve las dos cosas a la vez.

    El orden es el del interés real: lo que se juega AHORA, luego lo que está
    por empezar, y al final lo que acabó. 20 como tope: es una tira que se
    desplaza de lado, no un listado.
    """
    games = await get_todays_games()
    orden = {"in": 0, "pre": 1, "post": 2}
    vivos, proximos, acabados = [], [], []

    for g in games:
        if not isinstance(g, dict):
            continue
        estado = (g.get("status") or {}).get("state")
        if estado not in orden:
            continue
        home = (g.get("home") or {})
        away = (g.get("away") or {})
        # Sin nombres no hay chip que pintar, y los TBD no se enlazan (la
        # ficha de un partido sin rival confirmado no existe).
        if not home.get("name") or not away.get("name"):
            continue
        if "TBD" in (home.get("name"), away.get("name")):
            continue

        if estado == "in":
            etiqueta = (g.get("status") or {}).get("clock") or "EN VIVO"
        elif estado == "post":
            etiqueta = "FINAL"
        else:
            etiqueta = format_mx_time(g.get("date", "")) or ""

        chip = {
            "url": _game_url(g),
            "liga": g.get("league_name", ""),
            "estado": estado,
            "etiqueta": etiqueta,
            # La fecha cruda viaja para que el chip pueda llevar data-utc y
            # timezone.js le ajuste la hora como al resto del sitio. Sin esto
            # la tira diría hora de México a todo el mundo mientras el bloque
            # de arriba dice la del país del visitante: el mismo desfase que
            # ya pasó en la ficha de Magallanes (7:00 PM arriba, 5:00 PM
            # abajo). Hoy España es el 36% de las vistas, así que no es un
            # caso raro.
            "fecha_utc": g.get("date", "") if estado == "pre" else "",
            # NOMBRE COMPLETO, no la abreviatura de ESPN.
            #
            # La primera versión usaba `short` y la tira salía así en la ficha
            # del Barça (visto en producción el 08/11/2026):
            #
            #     TIG/LEO   INT/COMO   OLD/SHW   CEL/LEV   RSG/VLL   UDG/DUR
            #
            # Está visible y es invisible a la vez: nadie sabe qué es "OLD/SHW",
            # así que el ojo pasa por encima sin registrar nada. Es exactamente
            # lo contrario de lo que la tira viene a hacer, que es dar un sitio
            # al que ir. Sofascore pone "Man Utd" y "Aston Villa", no códigos.
            #
            # El recorte visual lo hace el CSS con puntos suspensivos, que es
            # legible ("Atlético M…"), al revés que una sigla.
            "local": home.get("name") or home.get("short", ""),
            "visita": away.get("name") or away.get("short", ""),
            "marcador_local": home.get("score", ""),
            "marcador_visita": away.get("score", ""),
        }
        (vivos if estado == "in" else proximos if estado == "pre" else acabados).append(chip)

    return JSONResponse(
        {"partidos": (vivos + proximos + acabados)[:20]},
        # 30 s: suficiente para que un gol aparezca casi al instante y para
        # que la tira no genere una petición por visitante y segundo.
        headers={"Cache-Control": "public, max-age=30"},
    )


@app.get("/api/live/{game_id}")
async def api_live_game(game_id: str):
    """Situación completa de un partido (campo NFL, diamante MLB, goles, línea por periodo) para /partido/."""
    games = await get_todays_games()
    g = next((x for x in games if str(x.get("id")) == str(game_id)), None)
    if not g:
        return JSONResponse({"error": "not_found"}, status_code=404)
    return JSONResponse({
        "id": g["id"], "state": g["status"]["state"], "detail": g["status"].get("detail", ""),
        "home": {"name": g["home"]["name"], "short": g["home"].get("short", ""), "score": g["home"]["score"]},
        "away": {"name": g["away"]["name"], "short": g["away"].get("short", ""), "score": g["away"]["score"]},
        "live": g.get("live") or {}, "ts": datetime.now(TZ_MX).isoformat(),
    }, headers={"Cache-Control": "public, max-age=15"})


@app.get("/api/instagram-image")
async def api_instagram_image(date: Optional[str] = None):
    """Generate Instagram daily image and return public URL.
    The image is saved to /static/instagram/ so it's publicly accessible
    (required by Meta Content Publishing API).
    """
    from generate_instagram import generate_images
    from social_games import normalize_game, select_games

    now = datetime.now(TZ_MX)
    if date:
        date_str = date.replace("-", "")
    else:
        date_str = now.strftime("%Y%m%d")

    date_nice = f"{date_str[:4]}-{date_str[4:6]}-{date_str[6:]}"

    # Use the same DondeVer event feed and audience ranking as Instagram Reels
    # and the X publisher. This keeps the coordinated posts about the same
    # confirmed, upcoming games instead of building a second ESPN-only list.
    raw_games = await get_todays_games(date_str=date_str, persist=False)
    now_for_selection = now
    if date_nice != now.strftime("%Y-%m-%d"):
        target_day = datetime.strptime(date_str, "%Y%m%d").date()
        now_for_selection = datetime.combine(target_day, datetime.min.time(), tzinfo=TZ_MX)
    games = []
    weekday_names = ("LUN", "MAR", "MIÉ", "JUE", "VIE", "SÁB", "DOM")
    for raw_game in raw_games:
        try:
            game = normalize_game(raw_game)
            starts = datetime.fromisoformat(game["starts_at"].replace("Z", "+00:00"))
            game["date_label"] = f"{weekday_names[starts.astimezone(TZ_MX).weekday()]} {starts.astimezone(TZ_MX).day:02d}"
            game["league"] = raw_game.get("league_name") or game.get("league") or "Partido"
            if game.get("display_zone") == "VENEZUELA":
                cdmx_time = game["time"]
                game["time"] = game.get("display_time") or cdmx_time
                game["timezone"] = f"HORA VENEZUELA · UTC−4 · {cdmx_time} CDMX"
            else:
                game["timezone"] = game.get("time_label") or "Hora CDMX (UTC−6)"
            game["channel"] = ""  # Never fall back to an unlabelled channel.
            game["open_channels"] = list(dict.fromkeys(
                str(b.get("channel") or "").strip()
                for b in raw_game.get("broadcasts", [])
                if isinstance(b, dict)
                and b.get("source") not in {"rights_estimate", "league_default"}
                and (b.get("info") or {}).get("country") == "MX"
                and (b.get("info") or {}).get("type") == "free"
                and str(b.get("channel") or "").strip()
            ))
            games.append(game)
        except (KeyError, TypeError, ValueError):
            continue
    games = select_games(games, now_for_selection)
    if not games:
        return JSONResponse({"error": "No games found", "date": date_nice}, status_code=404)

    selected = games[:7]

    # Generate same-league carousel slides (max 3 games per image).
    filename = f"juegos_{date_nice}.png"
    static_path = os.path.join("static", "instagram", filename)
    os.makedirs(os.path.dirname(static_path), exist_ok=True)
    slide_paths = await generate_images(selected, date_str, static_path)
    slide_urls = [f"{APP_URL}/static/instagram/{os.path.basename(path)}" for path in slide_paths]
    public_url = slide_urls[0]

    # Keep the caption short; verified channel detail is in the image.
    # Add only league hashtags represented in this day's actual games.
    hashtags = ["#DondeVer", "#DeportesEnVivo"]
    for game in selected:
        league = game.get("league", "")
        normalized = unicodedata.normalize("NFKD", league).encode("ascii", "ignore").decode()
        tag = "#" + "".join(re.findall(r"[A-Za-z0-9]+", normalized))
        if tag != "#" and tag not in hashtags:
            hashtags.append(tag)
        if len(hashtags) == 5:  # Brand plus at most three relevant leagues.
            break
    hashtag_line = " ".join(hashtags)
    if len(selected) == 1:
        game = selected[0]
        away = game.get("away", {}).get("name", "")
        home = game.get("home", {}).get("name", "")
        question = f"¿A quién apoyas: {away} o {home}? Cuéntanos desde qué país lo sigues."
        caption = f"{question}\nGuarda esta publicación para consultar horarios y canales en DondeVer.app 📺\n\n{hashtag_line}"
    else:
        leagues = list(dict.fromkeys(g["league"] for g in selected))
        question = "¿Cuál de estos partidos vas a ver? Comenta tu equipo y desde qué país nos sigues."
        caption = f"{question}\nGuarda la agenda para consultar horarios y canales en DondeVer.app 📺\n\n{hashtag_line}"

    return JSONResponse({
        "image_url": public_url,
        "image_urls": slide_urls,
        "filename": filename,
        "date": date_nice,
        "games_count": len(selected),
        "caption": caption,
        "games": [
            {"time": g["time"], "league": g["league"],
             "away": g["away"]["name"], "home": g["home"]["name"],
             "channel": g.get("channel", "")}
            for g in selected
        ],
    })


@app.get("/api/pais")
async def api_pais(request: Request):
    """País del visitante, según la cabecera que ya pone Cloudflare.

    POR QUÉ EXISTE
    El país decide tres cosas en la ficha: la hora, el orden de los canales y
    el aviso de diáspora. Hasta ahora las tres dependían de ipapi.co, un
    servicio de terceros con tope de 1.000 peticiones al día en el plan
    gratuito. El sitio hace muchas más que eso, así que a partir de cierta
    hora todo el mundo era mexicano por omisión: la hora, el orden y el aviso.

    El dato ya lo tenemos. El sitio está detrás de Cloudflare (comprobado el
    25/11/2026: `server: cloudflare`, `cf-ray: …-QRO`) y /go/bet lee
    `cf-ipcountry` desde hace meses para elegir casa de apuestas. Esto no
    añade una fuente nueva; deja de ir a buscar fuera lo que llega en la
    petición.

    `no-store` es obligatorio. La respuesta cambia por visitante, y esta ruta
    NO está en _HTML_CACHE_PREFIXES, pero Cloudflare está delante: sin la
    cabecera podría guardar la respuesta de un español y servírsela a un
    venezolano, que es exactamente el error que el aviso intenta evitar.

    Devuelve `{"pais": ""}` cuando la cabecera no llega (por ejemplo si se
    desactivara la geolocalización en Cloudflare). El cliente trata la cadena
    vacía como "no sé" y cae a su plan B, igual que si la petición fallara.
    """
    pais = ((request.headers.get("cf-ipcountry")
             or request.headers.get("x-vercel-ip-country") or "").upper().strip())
    # Cloudflare manda "XX" para clientes sin país conocido y "T1" para Tor.
    if pais in ("XX", "T1") or len(pais) != 2 or not pais.isalpha():
        pais = ""
    return JSONResponse({"pais": pais},
                        headers={"Cache-Control": "no-store, private",
                                 "CDN-Cache-Control": "no-store"})


@app.get("/api/leagues")
async def api_leagues():
    """List available leagues."""
    return JSONResponse({
        "leagues": [
            {"slug": slug, "sport": sport, "league": league, "name": name, "emoji": emoji}
            for slug, (sport, league, name, emoji) in LEAGUES.items()
        ]
    })


@app.get("/api/standings/{league_slug}")
async def api_standings(league_slug: str, limit: int = 5):
    """Top N de la tabla de una liga, para pintarla en la portada al filtrar.

    POR QUÉ EXISTE
    --------------
    La portada ya traía las tablas de cuatro ligas fijas (Liga MX, Premier,
    MLB, NBA) en `home_standings`, pero la plantilla sólo pintaba el NOMBRE
    como enlace y tiraba las posiciones. Y al filtrar una liga cualquiera
    —Bundesliga, pongamos— el bloque seguía ofreciendo esas cuatro, ninguna
    la que estabas viendo.

    El servidor no puede precargar las veintidós: serían veintidós llamadas
    a ESPN en cada carga de la portada. Así que se pide sólo la que haga
    falta, cuando el usuario filtra.
    """
    cfg = ALL_LEAGUES.get(league_slug)
    if not cfg:
        return JSONResponse({"error": "liga desconocida"}, status_code=404)
    sport, league_id, name, emoji = cfg[0], cfg[1], cfg[2], cfg[3]
    try:
        entries = await get_league_standings(sport, league_id, limit=max(1, min(limit, 10)))
    except Exception:
        entries = []
    return JSONResponse(
        {"slug": league_slug, "name": name, "emoji": emoji,
         "sport": sport, "entries": entries or []},
        # Una tabla de posiciones cambia como mucho una vez por jornada.
        headers={"Cache-Control": "public, max-age=900"},
    )


@app.get("/api/team/{team_slug}")
async def api_team_quick(team_slug: str):
    """
    Rich team info for the smart search panel — mini team page.
    Returns: stats, next/live games, upcoming list, last result, shop products.
    """
    from config import HOME_LEFT_SPORTS, TEAM_SHOP_MELI, MELI_AFF_PARAM
    from sports_api import TEAM_LEAGUE_MAP

    team_info = POPULAR_TEAMS.get(team_slug)
    if not team_info:
        return JSONResponse({"found": False})

    team_name = team_info["name"]
    search_term = TEAM_ALIASES.get(team_slug.replace("-", " "), team_slug.replace("-", " "))

    # Fetch games and stats in parallel
    games_task = search_games(search_term, solo_equipos=True)
    stats_task = get_team_stats(team_slug)

    games, stats = await asyncio.gather(games_task, stats_task, return_exceptions=True)
    if isinstance(games, Exception): games = []
    if isinstance(stats, Exception): stats = {}

    # Find team logo
    team_logo = ""
    team_league = team_info.get("league", "")
    for g in games:
        if search_term.lower() in g["home"]["name"].lower():
            team_logo = g["home"].get("logo", "")
            if not team_league: team_league = g.get("league_name", "")
            break
        elif search_term.lower() in g["away"]["name"].lower():
            team_logo = g["away"].get("logo", "")
            if not team_league: team_league = g.get("league_name", "")
            break

    # ── Stats block (mirrors team page) ──
    stats_block = {}
    if stats:
        sport_type = stats.get("sport_type", "")
        w = stats.get("wins", "")
        l = stats.get("losses", "")
        t = stats.get("ties", "")
        stats_block = {
            "rank": stats.get("rank", ""),
            "wins": w, "losses": l, "ties": t,
            "points": stats.get("points", ""),
            "goals_for": stats.get("goals_for", ""),
            "goals_against": stats.get("goals_against", ""),
            "goal_diff": stats.get("goal_diff", ""),
            "games_played": stats.get("games_played", ""),
            "win_pct": stats.get("win_pct", ""),
            "streak": stats.get("streak", ""),
            "sport_type": sport_type,
        }
        # Build G-E-P or W-L record string
        if sport_type == "soccer" and w and l:
            stats_block["record_display"] = f"{w}-{t}-{l}" if t else f"{w}-{l}"
        elif w and l:
            stats_block["record_display"] = f"{w}-{l}"
        else:
            stats_block["record_display"] = ""

    # ── Games: upcoming, live, completed ──
    upcoming = [g for g in games if g["status"]["state"] == "pre"]
    live_list = [g for g in games if g["status"]["state"] == "in"]
    completed = [g for g in games if g["status"]["state"] == "post"]

    def _format_game(g, include_odds=False):
        sport = g.get("sport", "")
        home_left = sport in HOME_LEFT_SPORTS
        first = g["home"]["name"] if home_left else g["away"]["name"]
        second = g["away"]["name"] if home_left else g["home"]["name"]
        channels = [c for c in (_nombre_canal(b) for b in g.get("broadcasts", [])[:4]) if c]
        result = {
            "id": g["id"],
            "first": first, "second": second,
            "first_logo": g["home"].get("logo", "") if home_left else g["away"].get("logo", ""),
            "second_logo": g["away"].get("logo", "") if home_left else g["home"].get("logo", ""),
            "date": g["date"],
            "time_mx": format_mx_time(g["date"]),
            "league": g.get("league_name", ""),
            "channels": channels,
            # El panel de equipo de la portada se arma en JS con esto; sin el
            # dato pintaba el default de la liga como canal confirmado.
            "channels_confirmed": g.get("channels_confirmed", True),
            "state": g["status"]["state"],
            "status_display": g["status"].get("display", ""),
        }
        # Scores for live/completed
        if g["status"]["state"] in ("in", "post"):
            result["score_first"] = g["home"].get("score", "") if home_left else g["away"].get("score", "")
            result["score_second"] = g["away"].get("score", "") if home_left else g["home"].get("score", "")
        return result

    # Next game with odds
    next_game = None
    if upcoming:
        next_game = _format_game(upcoming[0])
        try:
            ls = upcoming[0].get("league_slug", "")
            odds_list = await fetch_odds(ls)
            next_game["odds"] = match_odds_to_game(upcoming[0], odds_list)
        except Exception:
            next_game["odds"] = None

    # More upcoming (up to 3 total)
    upcoming_list = [_format_game(g) for g in upcoming[1:3]]

    # Live game
    live_game = _format_game(live_list[0]) if live_list else None

    # Last result
    last_result = _format_game(completed[0]) if completed else None

    # ── Shop products ──
    shop = TEAM_SHOP.get(team_slug, {})
    amz_tag = AFFILIATES.get("amazon", "dondever0f-20")
    products = []
    if shop.get("jersey"):
        j = shop["jersey"]
        products.append({
            "type": "jersey", "name": j.get("name", "Jersey"),
            "brand": j.get("brand", ""),
            "img": j.get("img", ""),
            "url": f"https://www.amazon.com/dp/{j['asin']}?tag={amz_tag}",
            "store": "Amazon",
        })
    if shop.get("gorra"):
        g = shop["gorra"]
        products.append({
            "type": "gorra", "name": g.get("name", "Gorra"),
            "brand": g.get("brand", ""),
            "img": g.get("img", ""),
            "url": f"https://www.amazon.com/dp/{g['asin']}?tag={amz_tag}",
            "store": "Amazon",
        })
    # MercadoLibre curated link
    meli_curated = TEAM_SHOP_MELI.get(team_slug)
    if meli_curated:
        products.append({
            "type": "meli", "name": f"Jerseys en MercadoLibre",
            "brand": "", "img": "",
            "url": f"{meli_curated}{MELI_AFF_PARAM}",
            "store": "MercadoLibre",
        })

    return JSONResponse({
        "found": True,
        "slug": team_slug,
        "name": team_name,
        "logo": team_logo,
        "league": team_league,
        "stats": stats_block,
        "next_game": next_game,
        "upcoming": upcoming_list,
        "live_game": live_game,
        "last_result": last_result,
        "products": products,
        "has_shop": bool(shop),
    })


# ── Mis Equipos API ─────────────────────────────────────

@app.get("/api/mis-equipos")
async def api_mis_equipos(teams: str = Query("", description="Comma-separated team slugs")):
    """
    Return today's games + upcoming 7-day games for a list of followed teams.
    Used by the "Mis equipos" section on the homepage and /mis-equipos page.
    """
    from sports_api import TEAM_LEAGUE_MAP, get_upcoming_league_games
    slugs = [s.strip() for s in teams.split(",") if s.strip()]
    if not slugs:
        return JSONResponse({"ok": False, "error": "no_teams"}, status_code=400)
    if len(slugs) > 30:
        slugs = slugs[:30]

    # Resolve team info and search terms
    team_map = {}  # slug -> {name, search_term, sport, league_key}
    for slug in slugs:
        info = POPULAR_TEAMS.get(slug)
        if not info:
            continue
        search_term = TEAM_ALIASES.get(slug.replace("-", " "), slug.replace("-", " "))
        league_info = TEAM_LEAGUE_MAP.get(slug)
        team_map[slug] = {
            "name": info["name"],
            "search_term": search_term.lower(),
            "sport": league_info[0] if league_info else "",
            "league_key": league_info[1] if league_info else "",
            "league_name": info.get("league", ""),
            "logo": info.get("logo", ""),
        }

    if not team_map:
        return JSONResponse({"ok": True, "teams": [], "today": [], "upcoming": []})

    # 1) Get today's games (one fetch, shared for all teams)
    all_today = await get_todays_games()
    today_games = []
    seen_today = set()
    for g in all_today:
        searchable = f"{g['home']['name']} {g['away']['name']}".lower()
        for slug, tm in team_map.items():
            if tm["search_term"] in searchable and g["id"] not in seen_today:
                seen_today.add(g["id"])
                sport = g.get("sport", "")
                home_left = sport in ("soccer", "boxing", "mma")
                first = g["home"] if home_left else g["away"]
                second = g["away"] if home_left else g["home"]
                channels = [c for c in (_nombre_canal(b) for b in g.get("broadcasts", [])[:4]) if c]
                channels_str = ", ".join(channels) if channels else ""
                today_games.append({
                    "id": g["id"],
                    "team_slug": slug,
                    "home_name": g["home"]["name"],
                    "away_name": g["away"]["name"],
                    "home_logo": g["home"].get("logo", ""),
                    "away_logo": g["away"].get("logo", ""),
                    "date": g["date"],
                    "time_mx": format_mx_time(g["date"]),
                    "state": g["status"]["state"],
                    "status_display": g["status"].get("display", ""),
                    "status_detail": g["status"].get("detail", ""),
                    "score_home": g["home"].get("score", "") if g["status"]["state"] != "pre" else "",
                    "score_away": g["away"].get("score", "") if g["status"]["state"] != "pre" else "",
                    "league_name": g.get("league_name", ""),
                    "league_slug": g.get("league_slug", ""),
                    "emoji": g.get("emoji", ""),
                    "channels": channels_str,
                    # Viaja hasta el widget y hasta "Mis equipos". Sin esto, el
                    # canal del default de la liga llega a los dos sitios como
                    # si estuviera confirmado.
                    "channels_confirmed": g.get("channels_confirmed", True),
                    "url": f"/partido/{_make_game_slug(g)}",
                })
                break

    # 2) Get upcoming games (deduplicate by sport/league, then filter)
    unique_leagues = {}
    for slug, tm in team_map.items():
        if tm["sport"] and tm["league_key"]:
            key = f"{tm['sport']}:{tm['league_key']}"
            if key not in unique_leagues:
                unique_leagues[key] = {"sport": tm["sport"], "league": tm["league_key"], "slugs": []}
            unique_leagues[key]["slugs"].append(slug)

    upcoming_games = []
    if unique_leagues:
        async def _fetch_upcoming(sport, league):
            try:
                return await get_upcoming_league_games(sport, league, days=7, limit=50)
            except Exception:
                return []

        league_results = await asyncio.gather(*[
            _fetch_upcoming(v["sport"], v["league"])
            for v in unique_leagues.values()
        ])

        seen_upcoming = set()
        for (key, league_data), games_list in zip(unique_leagues.items(), league_results):
            for g in games_list:
                g_id = g.get("id", f"{g['home']}-{g['away']}-{g['date']}")
                if g_id in seen_upcoming:
                    continue
                home_lower = g["home"].lower()
                away_lower = g["away"].lower()
                matched_slug = None
                for slug in league_data["slugs"]:
                    st = team_map[slug]["search_term"]
                    if st in home_lower or st in away_lower:
                        matched_slug = slug
                        break
                if not matched_slug:
                    continue
                seen_upcoming.add(g_id)
                # Parse channels
                channels = []
                if g.get("channels"):
                    for ch in g["channels"]:
                        if isinstance(ch, dict):
                            channels.append(ch.get("name", ""))
                        else:
                            channels.append(str(ch))
                upcoming_games.append({
                    "id": g_id,
                    "team_slug": matched_slug,
                    "home_name": g["home"],
                    "away_name": g["away"],
                    "home_logo": g.get("home_logo", ""),
                    "away_logo": g.get("away_logo", ""),
                    "date": g.get("date", ""),
                    "state": "pre",
                    "channels": ", ".join(channels[:4]) if channels else "",
                    "channels_confirmed": g.get("channels_confirmed", True),
                    "league_name": team_map[matched_slug]["league_name"],
                    "url": "",
                })

    # Sort upcoming by date
    upcoming_games.sort(key=lambda x: x.get("date", ""))

    # Build team summary
    teams_info = []
    for slug, tm in team_map.items():
        teams_info.append({
            "slug": slug,
            "name": tm["name"],
            "league": tm["league_name"],
            "logo": tm.get("logo", ""),
        })

    return JSONResponse({
        "ok": True,
        "teams": teams_info,
        "today": today_games,
        "upcoming": upcoming_games[:50],
    })


# ── WhatsApp Webhook ─────────────────────────────────────

@app.post("/webhook/whatsapp")
async def whatsapp_webhook(
    Body: str = Form(""),
    From: str = Form(""),
):
    """Twilio WhatsApp webhook — receives messages, responds with game info."""
    logger.info(f"WhatsApp from {From}: {Body!r}")

    try:
        response_text = await handle_whatsapp_message(Body, From)
        if not response_text:
            logger.warning(f"WhatsApp handler returned empty response for body={Body!r}")
            response_text = (
                "Hmm, no entendi. Escribe *ayuda* para ver comandos, "
                "*hoy* para juegos, o *picks* para el pick del dia."
            )
    except Exception as e:
        logger.exception(f"WhatsApp handler crashed on body={Body!r}: {e}")
        response_text = (
            "Tuvimos un problema procesando tu mensaje. Intenta de nuevo o escribe *ayuda*."
        )

    logger.info(f"WhatsApp reply to {From}: {response_text[:100]}...")

    if response_text == "__SENT_DIRECTLY__":
        # Already sent via Meta API — return empty TwiML
        twiml = MessagingResponse()
        return HTMLResponse(content=str(twiml), media_type="application/xml")

    twiml = MessagingResponse()
    twiml.message(response_text)
    return HTMLResponse(content=str(twiml), media_type="application/xml")


@app.get("/webhook/whatsapp")
async def whatsapp_verify():
    """Health check for Twilio webhook verification."""
    return {"status": "ok", "service": "dondever-whatsapp"}


# ── Meta WhatsApp Cloud API Webhook ────────────────────────

WELCOME_BUTTONS = [
    {"id": "btn_hoy", "title": "📺 Juegos de hoy"},
    {"id": "btn_picks", "title": "🎯 Pick del día"},
    {"id": "btn_suscribir", "title": "🔔 Resumen diario"},
]

WELCOME_BODY = (
    "Hola! Soy *DondeVer* - tu guia de deportes en vivo.\n\n"
    "Elige una opcion o escribe el nombre de un equipo:"
)


@app.get("/webhook/meta-whatsapp")
async def meta_whatsapp_verify(request: Request):
    """Meta webhook verification — responds to hub.challenge."""
    params = request.query_params
    mode = params.get("hub.mode", "")
    token = params.get("hub.verify_token", "")
    challenge = params.get("hub.challenge", "")

    verify_token = os.getenv("WHATSAPP_VERIFY_TOKEN", "")
    if mode == "subscribe" and token == verify_token and verify_token:
        logger.info("Meta WhatsApp webhook verified successfully")
        return PlainTextResponse(content=challenge, status_code=200)

    logger.warning(f"Meta webhook verification failed: mode={mode}, token_match={token == verify_token}")
    return PlainTextResponse(content="Forbidden", status_code=403)


_seen_wamids = _TTLCache(maxsize=4000, ttl=900)  # dedupe de webhooks entrantes de Meta


@app.post("/webhook/meta-whatsapp")
async def meta_whatsapp_webhook(request: Request):
    """Meta WhatsApp Cloud API webhook — receives messages and replies.

    CRITICAL: Meta has a ~20s webhook timeout. If we don't respond in time,
    Meta retries (causing duplicates) and may deactivate the webhook entirely.
    Solution: acknowledge immediately, process + reply in background.
    """
    try:
        payload = await request.json()
    except Exception:
        return {"status": "ok"}

    # Estados de entrega (sent/delivered/read/failed + código de error) → DELIVERY_LOG
    try:
        for st in meta_whatsapp.parse_status_webhook(payload):
            if st.get("status") == "failed" or st.get("errors"):
                logger.warning(f"Meta WA status {st.get('status')} → {st.get('to')}: {st.get('errors')}")
    except Exception:
        pass

    messages = meta_whatsapp.parse_inbound_webhook(payload)
    if not messages:
        return {"status": "ok"}

    async def _process_message(msg: dict):
        """Process a single inbound WhatsApp message in background."""
        from_number = msg["from"]
        body = msg["body"]
        message_id = msg.get("message_id")

        logger.info(f"Meta WA from {from_number}: {body!r}")
        meta_whatsapp.record_inbound(from_number, float(msg.get("timestamp") or 0) or None)

        # Mark as read (blue check)
        if message_id:
            meta_whatsapp.mark_as_read(message_id)

        try:
            response_text = await handle_whatsapp_message(body, from_number)
        except Exception as e:
            logger.exception(f"WhatsApp handler error: {e}")
            response_text = "Tuvimos un problema. Intenta de nuevo o escribe *ayuda*."

        if not response_text:
            response_text = (
                "No entendi. Escribe *ayuda* para ver comandos, "
                "*hoy* para juegos, o *picks* para el pick del dia."
            )

        # Special markers — already handled or need special treatment
        if response_text == "__SENT_DIRECTLY__":
            logger.info(f"Meta WA: picks being sent in background to {from_number}")
            return

        # Special marker: send interactive buttons instead of plain text
        if response_text == "__BUTTONS_WELCOME__":
            result = meta_whatsapp.send_interactive_buttons(
                to=from_number,
                body=WELCOME_BODY,
                buttons=WELCOME_BUTTONS,
                header="DondeVer.app",
                footer="dondever.app — Todo GRATIS",
            )
            logger.info(f"Meta WA buttons to {from_number}: {result.get('ok')}")
        else:
            # Toda respuesta lleva botones (Juegos de hoy / Pick del día / Mis equipos):
            # el usuario ve qué hace el bot sin escribir y cada toque mantiene la ventana de 24 h.
            from whatsapp_bot import buttons_for as _wa_buttons_for
            result = meta_whatsapp.send_text_with_buttons(from_number, response_text, buttons=_wa_buttons_for(body))
            logger.info(f"Meta WA reply to {from_number}: ok={result.get('ok')}")

    # Fire-and-forget: process all messages in background, respond to Meta immediately.
    # Dedupe: Meta entrega el mismo webhook 2 veces (reintento o doble suscripción del WABA)
    # → el usuario recibía la respuesta duplicada. Ignoramos wamid ya vistos (15 min).
    for msg in messages:
        mid = msg.get("message_id") or f"{msg.get('from')}:{msg.get('timestamp')}:{msg.get('body')}"
        if mid in _seen_wamids:
            logger.info(f"Meta WA duplicado ignorado: {mid[:40]}")
            continue
        _seen_wamids[mid] = True
        task = asyncio.create_task(_process_message(msg))
        _background_tasks.add(task)
        task.add_done_callback(_background_tasks.discard)

    return {"status": "ok"}


# ── Email Newsletter Endpoints ──────────────────────────────


@app.post("/api/email-subscribe")
async def api_email_subscribe(request: Request):
    """Alta al correo diario.

    Acepta JSON (el camino normal, por JS) y TAMBIEN un formulario clasico.
    Se reporto que el formulario no tenia respaldo: si el JS fallaba, el campo
    no llevaba atributo name y el navegador mandaba un GET vacio a la portada,
    asi que el visitante creia haberse suscrito y no pasaba nada. Ahora degrada:
    sin JS el navegador hace POST normal y responde una pagina de gracias.
    """
    email_addr = ""
    origen = ""
    es_formulario = False
    try:
        data = await request.json()
        email_addr = (data.get("email") or "").strip().lower()
        origen = (data.get("source") or "").strip()[:40]
    except Exception:
        try:
            form = await request.form()
            email_addr = (form.get("email") or "").strip().lower()
            origen = (form.get("source") or "").strip()[:40]
            es_formulario = True
        except Exception:
            return JSONResponse({"ok": False, "error": "invalid_request"}, status_code=400)

    if not email_addr:
        if es_formulario:
            return RedirectResponse(url="/?email=falta#email-subscribe", status_code=303)
        return JSONResponse({"ok": False, "error": "email_required"}, status_code=400)

    result = email_subscribers.subscribe(email_addr)
    if origen:
        logger.info(f"Alta de correo desde: {origen}")
    if not result["success"]:
        if es_formulario:
            return RedirectResponse(url="/?email=error#email-subscribe", status_code=303)
        return JSONResponse({"ok": False, "error": result.get("error", "failed")}, status_code=400)

    if es_formulario:
        return RedirectResponse(
            url=f"/?email={'listo' if result['is_new'] else 'ya'}#email-subscribe",
            status_code=303)
    return {"ok": True, "is_new": result["is_new"]}


@app.get("/email-unsubscribe")
async def email_unsubscribe(request: Request, token: str = ""):
    """Unsubscribe from email newsletter via token link."""
    if not token:
        return HTMLResponse(
            "<html><body style='font-family:sans-serif;text-align:center;padding:60px;'>"
            "<h2>Link invalido</h2><p>No se pudo cancelar la suscripcion.</p>"
            "</body></html>",
            status_code=400,
        )

    success = email_subscribers.unsubscribe(token=token)
    if success:
        return HTMLResponse(
            "<html><body style='font-family:sans-serif;text-align:center;padding:60px;'>"
            "<h2>Listo!</h2><p>Te desuscribiste del newsletter de DondeVer.</p>"
            "<p>Si cambias de opinion, suscribete de nuevo en "
            "<a href='https://dondever.app'>dondever.app</a></p>"
            "</body></html>"
        )
    return HTMLResponse(
        "<html><body style='font-family:sans-serif;text-align:center;padding:60px;'>"
        "<h2>No encontramos tu suscripcion</h2>"
        "<p>Es posible que ya estuvieras desuscrito.</p>"
        "</body></html>"
    )


@app.get("/api/email-subscribers/count")
async def api_email_subscriber_count():
    """Get email subscriber count (for admin)."""
    return {"count": email_subscribers.get_subscriber_count()}


@app.get("/api/internal/whatsapp-subscribers")
async def internal_whatsapp_subscribers(key: str = ""):
    """Internal endpoint for cron jobs to fetch WhatsApp subscriber list."""
    internal_key = os.getenv("INTERNAL_API_KEY", "")
    if not internal_key or key != internal_key:
        return JSONResponse(status_code=403, content={"error": "forbidden"})
    from subscribers import get_active_subscribers
    return {"subscribers": get_active_subscribers()}


@app.get("/api/internal/email-subscribers")
async def internal_email_subscribers(key: str = ""):
    """Internal endpoint for cron jobs to fetch email subscriber list."""
    internal_key = os.getenv("INTERNAL_API_KEY", "")
    if not internal_key or key != internal_key:
        return JSONResponse(status_code=403, content={"error": "forbidden"})
    return {"subscribers": email_subscribers.get_active_subscribers()}


@app.get("/whatsapp/debug")
async def whatsapp_debug():
    """Diagnostico unificado: Meta Cloud API + Twilio + subscribers."""
    import os as _os
    from subscribers import get_active_subscribers, get_subscriber_count
    from meta_whatsapp import is_configured as meta_ok

    # Meta Cloud API (current system for broadcasts + incoming)
    meta_token = _os.getenv("WHATSAPP_ACCESS_TOKEN", "")
    meta_phone_id = _os.getenv("WHATSAPP_PHONE_NUMBER_ID", "")
    meta_verify = _os.getenv("WHATSAPP_VERIFY_TOKEN", "")

    # Twilio (legacy — may still handle some incoming)
    sid = _os.getenv("TWILIO_ACCOUNT_SID", "")
    twilio_token = _os.getenv("TWILIO_AUTH_TOKEN", "")
    wa_num = _os.getenv("TWILIO_WHATSAPP_NUMBER", "whatsapp:+15715463202")

    info = {
        "meta_cloud_api": {
            "configured": meta_ok(),
            "access_token_set": bool(meta_token),
            "phone_number_id": meta_phone_id[:6] + "..." if meta_phone_id else None,
            "verify_token_set": bool(meta_verify),
            "webhook_url": "https://dondever.app/webhook/meta-whatsapp (GET=verify, POST=messages)",
            "note": "Check Meta Developer Console → WhatsApp → Configuration to verify webhook URL is set",
        },
        "twilio_legacy": {
            "sid_set": bool(sid),
            "sid_prefix": sid[:6] + "..." if sid else None,
            "token_set": bool(twilio_token),
            "whatsapp_number": wa_num,
            "webhook_url": "https://dondever.app/webhook/whatsapp (POST)",
        },
        "subscribers": {"total": 0, "active": 0},
        "last_broadcast": _last_broadcast,
    }
    try:
        info["subscribers"]["total"] = get_subscriber_count()
        info["subscribers"]["active"] = len(get_active_subscribers())
    except Exception as e:
        info["subscribers"]["error"] = str(e)
    return info


@app.get("/api/internal/memoria")
async def memoria_diag(token: str = ""):
    """Memoria del proceso AHORA. Protegido por ADMIN_TOKEN.

    Para no tener que esperar a un pico: devuelve el RSS actual, el máximo que
    ha visto el vigía y cuántas entradas tiene cada caché. Ver memoria.py para
    por qué existe esto y qué tres teorías equivocadas lo provocaron.

    Lo que hay que mirar: si el RSS sube entre dos consultas y los números de
    las cachés NO, el problema no son las cachés.
    """
    if not token or token != os.getenv("ADMIN_TOKEN", ""):
        return JSONResponse(status_code=403, content={"error": "forbidden"})
    if _memoria is None:
        return JSONResponse(status_code=503, content={"error": "memoria.py no cargó"})
    return _memoria.informe()


@app.get("/api/internal/events-diag")
async def events_diag(token: str = ""):
    """Diagnóstico de fuentes de eventos (UFC/F1/MotoGP/NASCAR/IndyCar). Protegido por ADMIN_TOKEN."""
    if not token or token != os.getenv("ADMIN_TOKEN", ""):
        return JSONResponse(status_code=403, content={"error": "forbidden"})
    import events_api as _E
    from config import SPORTSDB_KEY as _SK, SPORTSDB_BASE as _SB
    out = {"sportsdb_key_len": len(_SK or ""), "sportsdb_key_prefix": (_SK or "")[:2], "kinds": {}}
    for k in _E.ALL_KINDS:
        try:
            evs = await _E.fetch_events(k, days_back=30, days_ahead=200)
            out["kinds"][k] = {"n": len(evs), "next": [e["slug"] for e in evs if e["status"] != "post"][:3]}
        except Exception as e:
            out["kinds"][k] = {"error": str(e)}
    try:
        import httpx as _hx
        async with _hx.AsyncClient(timeout=25) as client:
            r = await client.get(f"{_SB}/eventsseason.php", params={"id": _E.SPORTSDB_MOTOGP_ID, "s": str(datetime.now(TZ_MX).year)})
            try:
                body = r.json()
            except Exception:
                body = {}
            out["motogp_raw"] = {"status": r.status_code, "ctype": r.headers.get("content-type", ""),
                                 "n": len((body or {}).get("events") or []), "text_head": r.text[:200],
                                 "sample": [(e.get("strEvent"), e.get("dateEvent")) for e in ((body or {}).get("events") or [])[-3:]]}
    except Exception as e:
        out["motogp_raw"] = {"error": f"{type(e).__name__}: {e}"}
    try:
        _E._events_cache.pop(f"sportsdb:{_E.SPORTSDB_MOTOGP_ID}:{datetime.now(TZ_MX).year}", None)
        raw = await _E._fetch_sportsdb_season(_E.SPORTSDB_MOTOGP_ID, str(datetime.now(TZ_MX).year))
        out["motogp_fetch_fn"] = {"n": len(raw), "grouped": len(_E._group_motogp(raw, datetime.now(timezone.utc)))}
    except Exception as e:
        out["motogp_fetch_fn"] = {"error": f"{type(e).__name__}: {e}"}
    return out


@app.get("/api/internal/whatsapp-diag")
async def whatsapp_diagnostics(key: str = ""):
    """Diagnostic endpoint: subscribe app to WABA + check templates."""
    import os as _os
    import httpx
    internal_key = _os.getenv("INTERNAL_API_KEY", "")
    if not internal_key or key != internal_key:
        return JSONResponse(status_code=403, content={"error": "forbidden"})

    token = _os.getenv("WHATSAPP_ACCESS_TOKEN", "")
    waba_id = "1224835083125902"
    results = {}

    async with httpx.AsyncClient(timeout=15) as client:
        # 1. Subscribe app to WABA
        try:
            r = await client.post(
                f"https://graph.facebook.com/v25.0/{waba_id}/subscribed_apps",
                headers={"Authorization": f"Bearer {token}"},
            )
            results["subscribe_app"] = r.json()
        except Exception as e:
            results["subscribe_app_error"] = str(e)

        # 2. Get message templates
        try:
            r = await client.get(
                f"https://graph.facebook.com/v25.0/{waba_id}/message_templates",
                headers={"Authorization": f"Bearer {token}"},
                params={"fields": "name,language,status,category", "limit": 50},
            )
            results["templates"] = r.json()
        except Exception as e:
            results["templates_error"] = str(e)

        # 3. Check WABA details
        try:
            r = await client.get(
                f"https://graph.facebook.com/v25.0/{waba_id}",
                headers={"Authorization": f"Bearer {token}"},
                params={"fields": "name,account_review_status,messaging_limit_tier,on_behalf_of_business_info"},
            )
            results["waba_info"] = r.json()
        except Exception as e:
            results["waba_info_error"] = str(e)

        # 4. Check phone number quality
        phone_id = _os.getenv("WHATSAPP_PHONE_NUMBER_ID", "")
        if phone_id:
            try:
                r = await client.get(
                    f"https://graph.facebook.com/v25.0/{phone_id}",
                    headers={"Authorization": f"Bearer {token}"},
                    params={"fields": "verified_name,quality_rating,display_phone_number,status,messaging_limit_tier"},
                )
                results["phone_info"] = r.json()
            except Exception as e:
                results["phone_info_error"] = str(e)

    return results


@app.post("/api/whatsapp/subscribe")
async def api_whatsapp_subscribe(request: Request):
    """Public endpoint for WhatsApp opt-in from the website."""
    try:
        body = await request.json()
        phone = body.get("phone", "").strip()
        if not phone:
            return {"ok": False, "error": "Ingresa tu numero de telefono."}
        # Normalize: ensure + prefix, remove spaces
        phone = phone.replace(" ", "").replace("-", "")
        if not phone.startswith("+"):
            phone = "+" + phone
        # Basic validation: must be 10-15 digits after +
        digits = phone[1:]
        if not digits.isdigit() or len(digits) < 10 or len(digits) > 15:
            return {"ok": False, "error": "Numero invalido. Usa formato +521XXXXXXXXXX"}
        from subscribers import subscribe
        is_new = subscribe(phone)
        logger.info(f"WhatsApp subscribe from web: {phone} (new={is_new})")
        return {"ok": True, "new": is_new}
    except Exception as e:
        logger.error(f"WhatsApp subscribe error: {e}")
        return {"ok": False, "error": "Error interno. Intenta de nuevo."}


# ── User Favorites (by phone) ──────────────────────────────


@app.post("/api/favs/save")
async def api_favs_save(request: Request):
    """Save user favorites linked to WhatsApp phone number."""
    try:
        data = await request.json()
        phone = data.get("phone", "").strip()
        favs = data.get("favs", [])
    except Exception:
        return JSONResponse({"ok": False, "error": "invalid_request"}, status_code=400)

    if not phone:
        return JSONResponse({"ok": False, "error": "phone_required"}, status_code=400)

    result = user_favs.save_favs(phone, favs)
    if not result["success"]:
        return JSONResponse({"ok": False, "error": result.get("error", "failed")}, status_code=400)

    return {"ok": True, "count": result["count"]}


@app.get("/api/favs/load")
async def api_favs_load(phone: str = ""):
    """Load user favorites by phone number."""
    if not phone:
        return JSONResponse({"ok": False, "error": "phone_required"}, status_code=400)

    result = user_favs.load_favs(phone)
    if not result["success"]:
        return JSONResponse({"ok": False, "error": result.get("error", "failed")}, status_code=400)

    return {"ok": True, "favs": result["favs"], "found": result.get("found", False)}


@app.get("/admin/subscribers")
async def admin_subscribers(token: str = ""):
    """
    Lista detallada de suscriptores. Protegido por ADMIN_TOKEN.
    Uso: https://dondever.app/admin/subscribers?token=TU_TOKEN
    """
    admin_token = os.getenv("ADMIN_TOKEN", "")
    if not admin_token or token != admin_token:
        return {"ok": False, "error": "token invalido"}
    from subscribers import _load
    data = _load()
    subs = data.get("subscribers", {})
    active = [(p, info) for p, info in subs.items() if info.get("active", True)]
    inactive = [(p, info) for p, info in subs.items() if not info.get("active", True)]

    def mask(phone: str) -> str:
        # Muestra +52155***1234 para privacidad en logs
        if len(phone) > 6:
            return phone[:5] + "***" + phone[-4:]
        return phone

    return {
        "ok": True,
        "total": len(subs),
        "active_count": len(active),
        "inactive_count": len(inactive),
        "active": [
            {
                "phone": mask(p),
                "subscribed_at": info.get("subscribed_at"),
                "last_active": info.get("last_active"),
            }
            for p, info in active
        ],
        "inactive": [
            {"phone": mask(p), "subscribed_at": info.get("subscribed_at")}
            for p, info in inactive
        ],
    }


@app.get("/admin/dashboard", response_class=HTMLResponse)
async def admin_dashboard(request: Request, token: str = ""):
    """Dashboard admin con métricas clave de DondeVer."""
    admin_token = os.getenv("ADMIN_TOKEN", "")
    if not admin_token or token != admin_token:
        return HTMLResponse("<h1>Token inválido</h1><p>Usa ?token=TU_ADMIN_TOKEN</p>", status_code=403)

    from subscribers import _load, get_subscriber_count, get_active_subscribers
    from twitter_bot import _tweet_timestamps, _posted_games, MAX_TWEETS_PER_DAY

    # Subscribers
    subs_data = _load()
    all_subs = subs_data.get("subscribers", {})
    active_subs = [(p, i) for p, i in all_subs.items() if i.get("active", True)]
    inactive_subs = [(p, i) for p, i in all_subs.items() if not i.get("active", True)]

    # Today's tweets
    now_ts = __import__("time").time()
    tweets_today = len(_tweet_timestamps)
    tweets_last_hour = sum(1 for t in _tweet_timestamps if t > now_ts - 3600)

    # Games posted today
    today_key = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    games_posted = len(_posted_games.get(today_key, set()))

    # Affiliate clicks
    clicks_7d = get_click_stats(7)
    clicks_today = get_click_stats(1)

    # Group clicks by affiliate and source
    def group_clicks(raw: dict) -> dict:
        by_aff = {}
        by_src = {}
        total = 0
        for k, v in raw.items():
            aff, src = k.split(":", 1) if ":" in k else (k, "unknown")
            by_aff[aff] = by_aff.get(aff, 0) + v
            by_src[src] = by_src.get(src, 0) + v
            total += v
        return {"by_affiliate": by_aff, "by_source": by_src, "total": total}

    clicks_7d_grouped = group_clicks(clicks_7d)
    clicks_today_grouped = group_clicks(clicks_today)

    # Today's games count
    try:
        games = await get_todays_games()
        total_games = len(games)
        live_games = sum(1 for g in games if g["status"]["state"] == "in")
    except Exception:
        total_games = 0
        live_games = 0

    return templates.TemplateResponse(request, "dashboard.html", {
        "active_count": len(active_subs),
        "inactive_count": len(inactive_subs),
        "active_subs": active_subs,
        "tweets_today": tweets_today,
        "tweets_max": MAX_TWEETS_PER_DAY,
        "tweets_last_hour": tweets_last_hour,
        "games_posted": games_posted,
        "total_games": total_games,
        "live_games": live_games,
        "clicks_today": clicks_today_grouped,
        "clicks_7d": clicks_7d_grouped,
        "token": token,
    })


@app.post("/whatsapp/test-send")
async def whatsapp_test_send(to: str):
    """Enviar un mensaje de prueba a un numero via Twilio. ej: /whatsapp/test-send?to=+521XXXXXXXXXX"""
    import os as _os
    from twilio.rest import Client as TwilioClient
    sid = _os.getenv("TWILIO_ACCOUNT_SID", "")
    token = _os.getenv("TWILIO_AUTH_TOKEN", "")
    wa_num = _os.getenv("TWILIO_WHATSAPP_NUMBER", "whatsapp:+15715463202")
    if not sid or not token:
        return {"ok": False, "error": "TWILIO_ACCOUNT_SID / TWILIO_AUTH_TOKEN no configurados"}
    if not to.startswith("whatsapp:"):
        to = f"whatsapp:{to}"
    try:
        client = TwilioClient(sid, token)
        msg = client.messages.create(
            body="Test de DondeVer.app — si recibes este mensaje, el webhook de salida funciona. Responde *suscribir* para probar el flujo de entrada.",
            from_=wa_num,
            to=to,
        )
        return {"ok": True, "message_sid": msg.sid, "status": msg.status, "to": to, "from": wa_num}
    except Exception as e:
        return {"ok": False, "error": str(e), "type": type(e).__name__}


# (duplicate /whatsapp/debug removed — unified endpoint is above)


# Store last broadcast result for diagnostics + deduplication
_last_broadcast = {"ran_at": None, "result": None, "error": None, "date": None}
_PROCESS_STARTED = datetime.now(TZ_MX).isoformat(timespec="seconds")  # para detectar reinicios entre envíos
# Keep strong reference to background tasks so GC doesn't collect them mid-execution
_background_tasks: set = set()
_catchup_checked = {"date": None}


def _broadcast_already_ran_today() -> bool:
    """Check if broadcast already ran today (MX time) to prevent duplicates."""
    today = datetime.now(TZ_MX).strftime("%Y-%m-%d")
    return _last_broadcast.get("date") == today and _last_broadcast.get("result") is not None


async def _maybe_catchup_broadcast():
    """Auto-trigger broadcast if server woke up after 9 AM MX and hasn't sent today.
    Called once per day on first request after 9 AM MX (15:00 UTC)."""
    now = datetime.now(TZ_MX)
    today = now.strftime("%Y-%m-%d")
    if _catchup_checked.get("date") == today:
        return  # Already checked today
    _catchup_checked["date"] = today
    if now.hour < 9:
        return  # Too early
    if _broadcast_already_ran_today():
        return  # Already ran
    logger.info("Catch-up broadcast: server woke after 9 AM MX, triggering broadcast")
    try:
        from send_whatsapp_daily import send_daily_broadcast
        result = await send_daily_broadcast()
        _last_broadcast["ran_at"] = now.isoformat()
        _last_broadcast["date"] = today
        _last_broadcast["result"] = result
        _last_broadcast["error"] = None
        _last_broadcast["source"] = "catchup"
        logger.info(f"Catch-up broadcast completed: {result}")
    except Exception as e:
        _last_broadcast["ran_at"] = now.isoformat()
        _last_broadcast["result"] = None
        _last_broadcast["error"] = str(e)
        _last_broadcast["source"] = "catchup"
        logger.error(f"Catch-up broadcast FAILED: {e}")


@app.api_route("/whatsapp/broadcast-now", methods=["GET", "POST"])
async def whatsapp_broadcast_now(
    request: Request, token: str = "", force: str = "", sync: str = ""
):
    """Disparar el broadcast diario ahora mismo a todos los suscriptores.
    Acepta GET y POST para compatibilidad con cron externos (cron-job.org, etc.).
    Usa Meta Cloud API (send_whatsapp_daily.py).
    Añade &force=1 para ignorar la deduplicación diaria.
    Por defecto corre en background (no timeout). Añade &sync=1 para esperar."""
    admin_token = os.getenv("ADMIN_TOKEN", "")
    if not admin_token or token != admin_token:
        return {"ok": False, "error": "token invalido"}
    # Deduplication: skip if already ran today (unless force=1)
    if _broadcast_already_ran_today() and force != "1":
        return {
            "ok": True,
            "skipped": True,
            "reason": f"Broadcast already ran today at {_last_broadcast['ran_at']}",
            "result": _last_broadcast["result"],
        }

    async def _run_broadcast():
        try:
            from send_whatsapp_daily import send_daily_broadcast
            result = await send_daily_broadcast()
            now = datetime.now(TZ_MX)
            _last_broadcast["ran_at"] = now.isoformat()
            _last_broadcast["date"] = now.strftime("%Y-%m-%d")
            _last_broadcast["result"] = result
            _last_broadcast["error"] = None
            _last_broadcast["source"] = "endpoint"
            logger.info(f"Broadcast endpoint completed: {result}")
        except Exception as e:
            _last_broadcast["ran_at"] = datetime.now(TZ_MX).isoformat()
            _last_broadcast["result"] = None
            _last_broadcast["error"] = str(e)
            logger.error(f"Broadcast endpoint FAILED: {e}")

    if sync == "1":
        # Synchronous — wait for result (may timeout on slow hosts)
        await _run_broadcast()
        return {"ok": True, "result": _last_broadcast["result"], "error": _last_broadcast["error"]}
    else:
        # Fire-and-forget — respond immediately, run in background
        # Keep strong reference so GC doesn't collect the task mid-execution
        task = asyncio.create_task(_run_broadcast())
        _background_tasks.add(task)
        task.add_done_callback(_background_tasks.discard)
        return {
            "ok": True,
            "queued": True,
            "message": "Broadcast started in background. Check /whatsapp/broadcast-status for results.",
        }


@app.get("/whatsapp/test-send")
async def whatsapp_test_send(token: str = "", to: str = "", mode: str = "template",
                              tpl: str = "dondever_picks_diarios", lang: str = "en"):
    """Enviar UN mensaje de prueba a un número específico.
    mode=template (default): usa template (configurable via tpl= y lang=)
    mode=hello: usa hello_world template (no params, en_US)
    mode=freeform: usa mensaje de texto libre (solo funciona en ventana 24h)
    mode=both: prueba template + freeform
    mode=all: prueba picks_diarios + hello_world + freeform"""
    admin_token = os.getenv("ADMIN_TOKEN", "")
    if not admin_token or token != admin_token:
        return {"ok": False, "error": "token invalido"}
    if not to:
        return {"ok": False, "error": "Falta parametro 'to' con numero (ej: 528118001161)"}
    try:
        from meta_whatsapp import send_template, send_text, _normalize_to
        normalized = _normalize_to(to)
        results = {}

        if mode in ("template", "both", "all"):
            results["template"] = send_template(
                to,
                template_name=tpl,
                language=lang,
                components=[{
                    "type": "body",
                    "parameters": [
                        {"type": "text", "text": "⚾ Test mensaje de prueba. Responde VER. https://dondever.app/"},
                    ],
                }],
            )

        if mode in ("hello", "all"):
            results["hello_world"] = send_template(
                to,
                template_name="hello_world",
                language="en_US",
            )

        if mode in ("freeform", "both", "all"):
            results["freeform"] = send_text(
                to,
                "🏆 *Test DondeVer* — Este es un mensaje de prueba.\n\n📱 dondever.app",
            )

        return {
            "ok": True,
            "original_number": to,
            "normalized": normalized,
            "mode": mode,
            "tpl": tpl,
            "lang": lang,
            "results": results,
        }
    except Exception as e:
        import traceback
        return {"ok": False, "error": str(e), "traceback": traceback.format_exc()}


@app.get("/whatsapp/debug-waba")
async def whatsapp_debug_waba(token: str = ""):
    """Debug: show phone number info, its WABA, and templates on that WABA."""
    admin_token = os.getenv("ADMIN_TOKEN", "")
    if not admin_token or token != admin_token:
        return {"ok": False, "error": "token invalido"}
    import httpx as _httpx
    wa_token = os.getenv("WHATSAPP_ACCESS_TOKEN", "")
    phone_id = os.getenv("WHATSAPP_PHONE_NUMBER_ID", "")
    business_id = "879031608444232"
    results = {}
    try:
        with _httpx.Client(timeout=15) as c:
            # 1. Phone number details
            r = c.get(f"https://graph.facebook.com/v25.0/{phone_id}",
                      params={"fields": "id,display_phone_number,verified_name,quality_rating,name_status",
                              "access_token": wa_token})
            results["phone_number"] = {"phone_id": phone_id, "data": r.json()}

            # 2. List WABAs owned by business
            r = c.get(f"https://graph.facebook.com/v25.0/{business_id}/owned_whatsapp_business_accounts",
                      params={"fields": "id,name,currency,message_template_namespace",
                              "access_token": wa_token})
            wabas = r.json()
            results["business_wabas"] = wabas

            # 3. For each WABA, list phone numbers
            for waba in (wabas.get("data") or []):
                waba_id = waba["id"]
                r = c.get(f"https://graph.facebook.com/v25.0/{waba_id}/phone_numbers",
                          params={"fields": "id,display_phone_number,verified_name,quality_rating",
                                  "access_token": wa_token})
                waba[f"phone_numbers"] = r.json()
                # Also list templates on this WABA
                r = c.get(f"https://graph.facebook.com/v25.0/{waba_id}/message_templates",
                          params={"fields": "name,language,status", "limit": "20",
                                  "access_token": wa_token})
                waba["templates"] = r.json()

            return {"ok": True, "results": results}
    except Exception as e:
        import traceback
        return {"ok": False, "error": str(e), "traceback": traceback.format_exc(), "partial": results}


@app.get("/whatsapp/list-templates")
async def whatsapp_list_templates(token: str = ""):
    """Debug: list all WABA templates with their language codes."""
    admin_token = os.getenv("ADMIN_TOKEN", "")
    if not admin_token or token != admin_token:
        return {"ok": False, "error": "token invalido"}
    import httpx as _httpx
    wa_token = os.getenv("WHATSAPP_ACCESS_TOKEN", "")
    waba_id = "1224835083125902"  # Distribuciones Arobe (real WABA)
    url = f"https://graph.facebook.com/v25.0/{waba_id}/message_templates"
    params = {"fields": "name,language,status,category,components", "limit": "50", "access_token": wa_token}
    try:
        with _httpx.Client(timeout=15) as c:
            resp = c.get(url, params=params)
            return {"ok": True, "status": resp.status_code, "data": resp.json()}
    except Exception as e:
        return {"ok": False, "error": str(e)}


@app.api_route("/whatsapp/broadcast-preview", methods=["GET"])
async def whatsapp_broadcast_preview():
    """Preview del mensaje diario sin enviarlo."""
    try:
        from send_whatsapp_daily import compose_daily_message
        msg = await compose_daily_message()
        if msg:
            return {"ok": True, "message": msg, "chars": len(msg)}
        return {"ok": True, "message": None, "note": "No games today"}
    except Exception as e:
        return {"ok": False, "error": str(e)}


@app.get("/whatsapp/broadcast-status")
async def whatsapp_broadcast_status():
    """Ver el resultado del ultimo broadcast (sin auth)."""
    from subscribers import get_active_subscribers
    from meta_whatsapp import is_configured as wa_configured
    active = get_active_subscribers()
    try:
        from send_whatsapp_daily import sent_today as _wa_sent_today, _LEDGER_FILE as _wa_ledger
        ledger = {"sent_today": len(_wa_sent_today()), "file": str(_wa_ledger)}
    except Exception as e:
        ledger = {"error": str(e)}
    return {
        "last_broadcast": _last_broadcast,
        "ledger": ledger,
        "process_started": _PROCESS_STARTED,
        "active_subscribers": len(active),
        "meta_whatsapp_configured": wa_configured(),
        "hint": "Usa Meta Cloud API. Set WHATSAPP_ACCESS_TOKEN y WHATSAPP_PHONE_NUMBER_ID en env vars."
    }


@app.get("/whatsapp/create-utility-template")
async def whatsapp_create_utility_template(token: str = ""):
    """Crea 'dondever_resumen_diario' (UTILITY) en el WABA. Ver estado en /whatsapp/list-templates."""
    if not token or token != os.getenv("ADMIN_TOKEN", ""):
        return JSONResponse(status_code=403, content={"error": "forbidden"})
    return meta_whatsapp.create_daily_utility_template()


@app.get("/whatsapp/window-status")
async def whatsapp_window_status(token: str = ""):
    """Qué suscriptores están dentro de la ventana de 24 h (freeform) y qué plantilla se usaría."""
    if not token or token != os.getenv("ADMIN_TOKEN", ""):
        return JSONResponse(status_code=403, content={"error": "forbidden"})
    from subscribers import get_active_subscribers
    subs = [s.get("phone", s) if isinstance(s, dict) else s for s in get_active_subscribers()]
    name, lang, cat = meta_whatsapp.pick_daily_template()
    return {"template": {"name": name, "lang": lang, "category": cat},
            "in_window": [p for p in subs if meta_whatsapp.in_24h_window(str(p))],
            "outside_window": [p for p in subs if not meta_whatsapp.in_24h_window(str(p))],
            "templates": [{k: t.get(k) for k in ("name", "language", "status", "category")} for t in meta_whatsapp.list_templates()]}


@app.get("/whatsapp/delivery-log")
async def whatsapp_delivery_log(token: str = "", to: str = ""):
    """Estados de entrega que Meta reporta por webhook (sent → delivered → read, o failed + error).
    Úsalo justo después de /whatsapp/test-send para ver por qué no llega una plantilla."""
    if not token or token != os.getenv("ADMIN_TOKEN", ""):
        return JSONResponse(status_code=403, content={"error": "forbidden"})
    rows = list(meta_whatsapp.DELIVERY_LOG)
    if to:
        rows = [r for r in rows if (r.get("to") or "").endswith(to[-10:])]
    # Agrupar por message id: último estado + errores
    by_id: dict = {}
    for r in rows:
        cur = by_id.setdefault(r["id"], {"id": r["id"], "to": r["to"], "states": [], "errors": [], "category": r.get("category")})
        cur["states"].append(f"{r['status']}@{r['ts']}")
        cur["errors"] += r.get("errors") or []
    return {"ok": True, "n": len(rows), "messages": list(by_id.values())[:50],
            "hint": "Si la plantilla queda en 'sent' sin 'delivered' o sale 'failed', el código de error dice la causa "
                    "(130472 = Meta retiene marketing a ese usuario por experimento; 131049 = límite de marketing por usuario; "
                    "131026 = no entregable; 131047 = fuera de ventana 24h sin plantilla)."}


@app.get("/whatsapp/check-delivery")
async def whatsapp_check_delivery():
    """Verifica el estado de entrega de los ultimos mensajes enviados por Twilio."""
    from whatsapp_broadcast import get_twilio_client
    from config import TWILIO_WA_NUMBER
    client = get_twilio_client()
    if not client:
        return {"ok": False, "error": "Twilio no configurado"}
    try:
        # Get last 10 outbound messages
        messages = client.messages.list(
            from_=TWILIO_WA_NUMBER or None,
            limit=10
        )
        results = []
        for m in messages:
            results.append({
                "sid": m.sid[:12] + "...",
                "to": m.to,
                "status": m.status,  # queued, sent, delivered, read, failed, undelivered
                "error_code": m.error_code,
                "error_message": m.error_message,
                "date_sent": str(m.date_sent) if m.date_sent else None,
                "date_created": str(m.date_created),
                "direction": m.direction,
            })
        return {"ok": True, "messages": results}
    except Exception as e:
        return {"ok": False, "error": str(e), "type": type(e).__name__}


@app.post("/whatsapp/broadcast-to")
async def whatsapp_broadcast_to(to: str):
    """Mandar el broadcast diario a un solo numero. ej: /whatsapp/broadcast-to?to=+521XXXXXXXXXX"""
    try:
        from whatsapp_broadcast import compose_daily_broadcast, get_twilio_client, CONTENT_SID
        from config import TWILIO_WA_NUMBER
        msg = await compose_daily_broadcast()
        if not msg:
            return {"ok": False, "error": "No hay juegos hoy"}
        client = get_twilio_client()
        if not client:
            return {"ok": False, "error": "Twilio no configurado"}
        from whatsapp_broadcast import _ensure_wa_number
        to_num = _ensure_wa_number(to)

        if CONTENT_SID:
            import json as _json
            m = client.messages.create(content_sid=CONTENT_SID, content_variables=_json.dumps({"1": msg}), from_=TWILIO_WA_NUMBER, to=to_num)
        else:
            m = client.messages.create(body=msg, from_=TWILIO_WA_NUMBER, to=to_num)

        return {
            "ok": True, "sid": m.sid, "status": m.status, "to": to_num,
            "used_template": bool(CONTENT_SID),
            "preview": msg[:200],
        }
    except Exception as e:
        error_msg = str(e)
        hint = ""
        if "63016" in error_msg or "63032" in error_msg or "outside" in error_msg.lower():
            hint = "El usuario esta fuera de la ventana de 24h. Necesitas un Content Template aprobado en Twilio."
        elif "21408" in error_msg:
            hint = "El numero no tiene sesion activa de WhatsApp. El usuario debe mandar un mensaje primero."
        elif "credentials" in error_msg.lower() or "auth" in error_msg.lower():
            hint = "Credenciales de Twilio invalidas. Revisa TWILIO_ACCOUNT_SID y TWILIO_AUTH_TOKEN."
        return {"ok": False, "error": error_msg, "type": type(e).__name__, "hint": hint}


# ── Twitter Bot Scheduler ────────────────────────────────

import os
try:
    from apscheduler.schedulers.asyncio import AsyncIOScheduler
    from apscheduler.triggers.cron import CronTrigger
    from twitter_bot import setup_twitter_scheduler
    from facebook_bot import setup_facebook_scheduler
    from send_whatsapp_daily import send_daily_broadcast as _meta_broadcast
    from tiktok_generator import generate_daily_video, generate_daily_images
    from whatsapp_alerts import send_pregame_alerts
    from push_notifications import check_and_send_pregame_pushes, send_daily_push_summary
    from apscheduler.triggers.interval import IntervalTrigger

    async def _tracked_broadcast():
        """Wrapper that logs broadcast results — now uses Meta Cloud API.
        Includes deduplication: skips if broadcast already ran today."""
        if _broadcast_already_ran_today():
            logger.info("Scheduled broadcast SKIPPED — already ran today")
            return
        try:
            result = await _meta_broadcast()
            now = datetime.now(TZ_MX)
            _last_broadcast["ran_at"] = now.isoformat()
            _last_broadcast["date"] = now.strftime("%Y-%m-%d")
            _last_broadcast["result"] = result
            _last_broadcast["error"] = None
            _last_broadcast["source"] = "scheduler"
            logger.info(f"Scheduled broadcast completed: {result}")
        except Exception as e:
            _last_broadcast["ran_at"] = datetime.now(TZ_MX).isoformat()
            _last_broadcast["result"] = None
            _last_broadcast["error"] = str(e)
            _last_broadcast["source"] = "scheduler"
            logger.error(f"Scheduled broadcast FAILED: {e}")

    async def _keep_alive_ping():
        """Ping self every 13 min to prevent Render free-tier sleep."""
        import urllib.request
        try:
            ping_url = os.getenv("RENDER_EXTERNAL_URL", "https://dondever.app")
            urllib.request.urlopen(f"{ping_url}/health", timeout=10)
        except Exception:
            pass

    scheduler = AsyncIOScheduler()

    @app.on_event("startup")
    async def start_scheduler():
        # ── Init database tables ──
        try:
            await init_db()
            logger.info("Database initialized")
        except Exception as e:
            logger.warning(f"DB init failed (non-fatal): {e}")

        # One-time cleanup of junk in affiliate clicks (sqlmap payloads, bot keys)
        try:
            _n = _purge_click_junk()
            if _n:
                logger.info(f"Purged {_n} junk affiliate click keys")
        except Exception as e:
            logger.warning(f"Click junk purge failed: {e}")

        # Seed admin subscriber (ensure owner always gets broadcasts)
        try:
            from subscribers import subscribe
            admin_phone = os.getenv("ADMIN_WHATSAPP", "528118001161")
            subscribe(admin_phone)
            logger.info(f"Admin subscriber seeded: {admin_phone}")
        except Exception as e:
            logger.warning(f"Failed to seed admin subscriber: {e}")

        # Twitter can run here (legacy mode) or as a separate Render Cron.
        # In cron mode, this prevents the web process from duplicating posts.
        twitter_scheduler_mode = os.getenv("TWITTER_SCHEDULER_MODE", "web").strip().lower()
        if os.getenv("TWITTER_API_KEY") and twitter_scheduler_mode == "web":
            setup_twitter_scheduler(scheduler)
        elif twitter_scheduler_mode == "cron":
            logger.info("Twitter scheduler disabled in web service; Render Cron owns X publishing")

        # Facebook bot (only if credentials set)
        if os.getenv("FB_PAGE_ACCESS_TOKEN"):
            setup_facebook_scheduler(scheduler)

        # WhatsApp daily broadcast at 9:00 AM MX (15:00 UTC)
        scheduler.add_job(
            _tracked_broadcast,
            CronTrigger(hour=15, minute=0),
            id="whatsapp_daily_broadcast",
            name="Daily WhatsApp picks broadcast",
            replace_existing=True,
        )
        logger.info("WhatsApp broadcast scheduled at 9:00 AM MX")

        # WhatsApp pre-game alerts every 5 minutes
        scheduler.add_job(
            send_pregame_alerts,
            IntervalTrigger(minutes=5),
            id="whatsapp_pregame_alerts",
            name="Pre-game WhatsApp alerts",
            replace_existing=True,
        )
        logger.info("Pre-game alerts scheduled every 5 min")

        # Web Push notifications (only if OneSignal configured)
        if os.getenv("ONESIGNAL_APP_ID") and os.getenv("ONESIGNAL_API_KEY"):
            async def _push_pregame_check():
                """Check for games starting soon and send push notifications (solo a seguidores)."""
                try:
                    games = await get_todays_games()
                    await check_and_send_pregame_pushes(games, _push_targets_for, _push_url_for)
                except Exception as e:
                    logger.error(f"Push pre-game check failed: {e}")

            # Alertas en vivo (inicio / anotación / final) cada 60 s
            scheduler.add_job(
                _push_live_check,
                IntervalTrigger(seconds=60),
                id="push_live_alerts",
                name="Live push notifications",
                replace_existing=True,
                max_instances=1,
                coalesce=True,
            )

            async def _push_daily_summary():
                """Send daily summary push at 8:00 AM MX."""
                try:
                    games = await get_todays_games()
                    await send_daily_push_summary(games)
                except Exception as e:
                    logger.error(f"Push daily summary failed: {e}")

            # Pre-game push alerts every 5 minutes
            scheduler.add_job(
                _push_pregame_check,
                IntervalTrigger(minutes=5),
                id="push_pregame_alerts",
                name="Pre-game push notifications",
                replace_existing=True,
            )
            # Daily push summary at 8:00 AM MX (14:00 UTC)
            scheduler.add_job(
                _push_daily_summary,
                CronTrigger(hour=14, minute=0),
                id="push_daily_summary",
                name="Daily push summary",
                replace_existing=True,
            )
            logger.info("Push notifications scheduled (pre-game every 5 min + daily at 8AM MX)")

        # ── Índice de la semana para las páginas de canal ──
        # Se refresca solo cada 20 min (el caché vive 30), así que cuando llega
        # un visitante el índice ya está caliente y su petición no paga los
        # siete fetches. Sin esto, el primer visitante después de cada
        # expiración se come varios segundos y, si llegan varios a la vez, la
        # CPU única del plan se satura —que es exactamente de dónde salían
        # los 520.
        async def _calentar_semana():
            try:
                await _juegos_de_la_semana()
            except Exception as e:
                logger.warning(f"No se pudo calentar el índice de la semana: {e}")

        scheduler.add_job(
            _calentar_semana,
            IntervalTrigger(minutes=20),
            id="warm_week_index",
            name="Warm 7-day channel index",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )

        # TikTok/Reels daily video + images at 7:30 AM MX (13:30 UTC)
        scheduler.add_job(
            generate_daily_video,
            CronTrigger(hour=13, minute=30),
            id="tiktok_daily_video",
            name="Daily TikTok video generation",
            replace_existing=True,
        )
        scheduler.add_job(
            generate_daily_images,
            CronTrigger(hour=13, minute=30),
            id="tiktok_daily_images",
            name="Daily TikTok images generation",
            replace_existing=True,
        )
        logger.info("TikTok video generation scheduled at 7:30 AM MX")

        # Keep-alive ping every 13 min (prevents Render free-tier sleep at 15 min)
        scheduler.add_job(
            _keep_alive_ping,
            IntervalTrigger(minutes=13),
            id="keep_alive_ping",
            name="Keep-alive self-ping",
            replace_existing=True,
        )
        logger.info("Keep-alive ping scheduled every 13 min")

        scheduler.start()
        logger.info("Scheduler started")

    @app.on_event("shutdown")
    async def stop_scheduler():
        scheduler.shutdown()

except ImportError:
    logger.warning("APScheduler not installed, scheduled jobs disabled")


# ── SEO: Sitemap & Robots ───────────────────────────────

@app.get("/tiktokVCdYT0dv6jrqTL4pncMRP6dXaRB54Aka.txt", response_class=PlainTextResponse)
async def tiktok_verification_old():
    """TikTok domain verification file (legacy — sandbox)."""
    return "tiktok-developers-site-verification=VCdYT0dv6jrqTL4pncMRP6dXaRB54Aka"


@app.get("/tiktokaCYk4BWSaFsTrBg1sjS4kQ1JZjaIpTRg.txt", response_class=PlainTextResponse)
async def tiktok_verification_prod():
    """TikTok domain verification file (production)."""
    return "tiktok-developers-site-verification=aCYk4BWSaFsTrBg1sjS4kQ1JZjaIpTRg"


@app.get("/ads.txt", response_class=PlainTextResponse)
async def ads_txt():
    """Serve ads.txt for Google AdSense verification."""
    return "google.com, pub-2576227882415709, DIRECT, f08c47fec0942fa0\n"


# El fichero de verificación de IndexNow: https://dondever.app/{clave}.txt
#
# El protocolo exige la clave publicada en la raíz con ese nombre exacto y ese
# contenido: así comprueba que quien manda las URLs es el dueño del sitio.
#
# Se registra como ruta LITERAL, no como "/{clave}.txt". Esa versión
# paramétrica fue mi primer intento y habría roto el sitio: Starlette resuelve
# por orden de declaración, así que "/{clave}.txt" se habría tragado
# /robots.txt —declarado justo debajo— y le habría devuelto 404 a todos los
# rastreadores. Construyendo la ruta con el valor de la clave no hay comodín
# que pueda capturar nada más.
#
# Si no hay INDEXNOW_KEY en el entorno, no se registra nada y el sitio queda
# exactamente como estaba: esto es una mejora, no una dependencia.
_INDEXNOW_KEY = (os.getenv("INDEXNOW_KEY", "") or "").strip()
if _INDEXNOW_KEY:
    @app.get(f"/{_INDEXNOW_KEY}.txt", response_class=PlainTextResponse,
             include_in_schema=False)
    async def indexnow_key_file():
        return _INDEXNOW_KEY


@app.get("/api/internal/indexnow")
async def api_indexnow(token: str = "", dry: int = 0):
    """Avisa a IndexNow de las páginas que cambian HOY. Para un cron externo.

    `dry=1` arma la lista y la devuelve SIN enviarla. Sirve para revisar qué
    se mandaría antes de mandarlo, que es como hay que probar esto: una vez
    enviada una URL, no se puede retirar el aviso.

    Qué entra, y por qué solo esto:
      · la portada, que cambia cada día entero;
      · /partido/ de los juegos de hoy, que es donde se confirma el canal;
      · /equipo/ de los que juegan hoy — su propio <title> lleva la hora y el
        canal del partido de hoy, así que caduca a diario;
      · /canal/ de los que transmiten hoy, que es el caso que nos reventó el
        fragmento en el buscador;
      · /liga/ de las ligas con partido hoy.

    Qué NO entra: las ~5.000 páginas del sitemap. /sobre-nosotros no cambia
    porque sea martes, y mandar lo que no ha cambiado es la forma conocida de
    que IndexNow deje de hacerte caso.
    """
    if not token or token != os.getenv("ADMIN_TOKEN", ""):
        return JSONResponse(status_code=403, content={"error": "forbidden"})

    import indexnow as _in
    from urllib.parse import urlparse

    host = urlparse(APP_URL).netloc
    urls: list[str] = [f"{APP_URL}/"]

    try:
        games = await get_todays_games()
    except Exception as e:
        logger.warning("IndexNow: no se pudieron leer los juegos de hoy: %s", e)
        return JSONResponse(status_code=200,
                            content={"ok": False, "razon": f"{type(e).__name__}", "enviadas": 0})

    equipos: set[str] = set()
    canales: set[str] = set()
    ligas: set[str] = set()

    for g in (games or []):
        if not isinstance(g, dict):
            continue
        # Sin rival confirmado no hay página que valga la pena anunciar: es
        # justo la ficha delgada que ya nos costó presupuesto de rastreo.
        _h = (g.get("home") or {}).get("name", "")
        _a = (g.get("away") or {}).get("name", "")
        if not _h or not _a or _h == "TBD" or _a == "TBD":
            continue

        urls.append(f"{APP_URL}{_game_url(g)}")

        for _n in (_h, _a):
            _s = _slugify_team(_n)
            if _s and _s in POPULAR_TEAMS:
                equipos.add(_s)

        for _b in (g.get("broadcasts") or []):
            _c = _nombre_canal(_b)
            if _c:
                _cs = _slugify_channel(_c)
                if _cs:
                    canales.add(_cs)

        _lg = g.get("league_slug") or g.get("league") or ""
        if isinstance(_lg, str) and _lg:
            ligas.add(_lg)

    urls += [f"{APP_URL}/equipo/{s}" for s in sorted(equipos)]
    urls += [f"{APP_URL}/canal/{s}" for s in sorted(canales)]
    urls += [f"{APP_URL}/liga/{s}" for s in sorted(ligas) if s in LEAGUES]

    if dry:
        return {"ok": True, "dry_run": True, "total": len(urls), "urls": urls}

    return await _in.submit(urls, host=host)


@app.get("/robots.txt", response_class=PlainTextResponse)
async def robots_txt():
    """Robots.txt for search engine crawlers."""
    return (
        "User-agent: *\n"
        "Allow: /\n"
        "Allow: /partido/\n"
        "Allow: /pronosticos-hoy\n"
        "Allow: /nfl-hoy\n"
        "Allow: /lmp-hoy\n"
        "Allow: /lmb-hoy\n"
        "Allow: /liga-mx-femenil-hoy\n"
        "Allow: /lnbp-hoy\n"
        "Allow: /lvbp-hoy\n"
        "Allow: /lidom-hoy\n"
        "Allow: /liga/\n"
        "Disallow: /api/\n"
        "Disallow: /webhook/\n"
        f"\nSitemap: {APP_URL}/sitemap.xml\n"
    )


@app.get("/tiktok/hoy")
async def tiktok_today():
    """Show today's TikTok video and images for easy download."""
    from pathlib import Path
    from datetime import datetime
    date_tag = datetime.now(TZ_MX).strftime("%Y%m%d")
    video_path = f"/static/tiktok/dondever_picks_{date_tag}.mp4"
    images_dir = Path(f"static/tiktok/images/{date_tag}")
    images = []
    if images_dir.exists():
        images = sorted([f"/static/tiktok/images/{date_tag}/{f.name}" for f in images_dir.glob("*.png")])
    return {
        "date": date_tag,
        "video": video_path,
        "images": images,
        "instructions": "Descarga el video y subelo a TikTok/Reels/Shorts. Las imagenes sirven para carrusel de Instagram.",
    }


@app.get("/twitter/debug")
async def twitter_debug():
    """Diagnostico del bot de Twitter — para saber por que no tweetea."""
    from twitter_bot import (
        twitter_credentials_valid, get_twitter_client,
        _tweet_timestamps, MAX_TWEETS_PER_HOUR, MAX_TWEETS_PER_DAY,
        MIN_SECONDS_BETWEEN_TWEETS, _can_post_now,
    )
    from sports_api import get_todays_games
    from datetime import datetime, timezone
    import time as _time

    info = {
        "credentials_set": twitter_credentials_valid(),
        "tweets_posted_last_24h": len(_tweet_timestamps),
        "limits": {
            "per_hour": MAX_TWEETS_PER_HOUR,
            "per_day": MAX_TWEETS_PER_DAY,
            "min_seconds_between": MIN_SECONDS_BETWEEN_TWEETS,
        },
        "can_post_now": None,
        "rate_limit_reason": None,
        "auth_check": None,
        "upcoming_games_20min": [],
        "games_today": 0,
    }

    allowed, reason = _can_post_now()
    info["can_post_now"] = allowed
    info["rate_limit_reason"] = reason or None

    # Verifica que los tokens funcionen (sin postear)
    try:
        client = get_twitter_client()
        if client:
            me = client.get_me()
            info["auth_check"] = {"ok": True, "username": me.data.username if me.data else None}
        else:
            info["auth_check"] = {"ok": False, "error": "no client (credentials missing)"}
    except Exception as e:
        info["auth_check"] = {"ok": False, "error": str(e)}

    # Juegos próximos en los siguientes 20 min
    try:
        games = await get_todays_games()
        info["games_today"] = len(games)
        now = datetime.now(timezone.utc)
        for g in games:
            if g["status"]["state"] != "pre":
                continue
            try:
                gt = datetime.fromisoformat(g["date"].replace("Z", "+00:00"))
                diff_min = (gt - now).total_seconds() / 60
                if 0 < diff_min <= 20:
                    info["upcoming_games_20min"].append({
                        "name": g["name"], "in_minutes": round(diff_min, 1),
                    })
            except Exception:
                pass
    except Exception as e:
        info["games_error"] = str(e)

    return info


@app.post("/twitter/test-tweet")
async def twitter_test_tweet():
    """Postea un tweet de prueba MANUALMENTE. Solo usar para verificar que funciona."""
    from twitter_bot import post_tweet
    from datetime import datetime
    text = f"Test de DondeVer.app — {datetime.utcnow().strftime('%Y-%m-%d %H:%M')} UTC. Juegos de hoy en https://dondever.app"
    result = post_tweet(text)
    return result


@app.post("/twitter/trigger/{job_type}")
async def twitter_trigger_job(job_type: str):
    """Disparar manualmente un job de Twitter: summary, poll, pick, games."""
    from twitter_bot import (
        compose_daily_summary_tweet, post_tweet, post_daily_poll,
        post_pick_del_dia, post_game_tweets,
    )
    from sports_api import get_todays_games

    if job_type == "summary":
        games = await get_todays_games()
        if not games:
            return {"status": "no_games", "message": "No hay juegos hoy"}
        tweet = compose_daily_summary_tweet(games)
        result = post_tweet(tweet)
        return {"status": "ok", "type": "summary", "tweet": tweet, "result": result}
    elif job_type == "poll":
        result = await post_daily_poll()
        return {"status": "ok", "type": "poll", "result": result}
    elif job_type == "pick":
        result = await post_pick_del_dia()
        return {"status": "ok", "type": "pick", "result": result}
    elif job_type == "games":
        result = await post_game_tweets(minutes_before=240, max_tweets=2)
        return {"status": "ok", "type": "games", "result": result}
    else:
        return {"status": "error", "message": f"Tipo '{job_type}' no valido. Usa: summary, poll, pick, games"}


@app.get("/tiktok/generar")
async def tiktok_generate_now(images: bool = False):
    """Manually trigger TikTok video generation. Pass ?images=true para generar carrusel tambien."""
    try:
        from tiktok_generator import generate_daily_video, generate_daily_images
        from sports_api import get_todays_games

        # Verificar primero que si hay juegos (para distinguir no_games vs error ffmpeg)
        games_check = await get_todays_games()
        if not games_check:
            return JSONResponse({"status": "no_games", "message": "No hay juegos hoy"})

        logger.info(f"[generar] {len(games_check)} juegos encontrados, generando video...")
        video = await generate_daily_video()

        if not video:
            # Hay juegos pero el video no se genero → error en ffmpeg/PIL
            return JSONResponse(
                {"status": "error", "error": "Video generation returned empty (ffmpeg/PIL error)", "games_found": len(games_check)},
                status_code=500,
            )

        img_count = 0
        if images:
            img_list = await generate_daily_images()
            img_count = len(img_list) if img_list else 0

        return JSONResponse({
            "video": video,
            "images_count": img_count,
            "games_used": len(games_check),
            "status": "ok",
        })
    except Exception as e:
        logger.exception("tiktok_generate_now failed")
        return JSONResponse(
            {"status": "error", "error": str(e), "type": type(e).__name__},
            status_code=500,
        )


def _sitemap_hreflang(loc: str) -> str:
    """Generate xhtml:link hreflang entries for a sitemap <url>."""
    lines = []
    for locale in HREFLANG_LOCALES:
        lines.append(f'    <xhtml:link rel="alternate" hreflang="{locale}" href="{loc}"/>')
    lines.append(f'    <xhtml:link rel="alternate" hreflang="es" href="{loc}"/>')
    lines.append(f'    <xhtml:link rel="alternate" hreflang="x-default" href="{loc}"/>')
    return "\n".join(lines)


def _sm_url(loc: str, lastmod: str, freq: str, priority: str, hreflang: bool = False) -> str:
    hl = f'\n{_sitemap_hreflang(loc)}' if hreflang else ""
    return (f'  <url>\n    <loc>{loc}</loc>{hl}\n'
            f'    <lastmod>{lastmod}</lastmod>\n'
            f'    <changefreq>{freq}</changefreq>\n'
            f'    <priority>{priority}</priority>\n  </url>')


def _sm_wrap(urls: list) -> Response:
    xml = ('<?xml version="1.0" encoding="UTF-8"?>\n'
           '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"'
           ' xmlns:xhtml="http://www.w3.org/1999/xhtml">\n'
           + "\n".join(urls) + '\n</urlset>')
    return Response(content=xml, media_type="application/xml",
                    headers={"Cache-Control": "public, max-age=1800"})


# Honest lastmod helpers — Google ignores sitemaps where every lastmod == today.
def _sm_dates():
    today = datetime.now(TZ_MX)
    week_start = (today - timedelta(days=today.weekday())).strftime("%Y-%m-%d")
    month_start = today.strftime("%Y-%m-01")
    return today.strftime("%Y-%m-%d"), week_start, month_start


_SM_STATIC_LASTMOD = "2026-09-12"  # bump when legal/guide copy changes


@app.get("/sitemap.xml")
async def sitemap_index():
    """Sitemap index → 4 sub-sitemaps (core / partidos / equipos / equipos-paises)."""
    today_str, week_start, month_start = _sm_dates()
    parts = [
        ("sitemap-core.xml", today_str),
        ("sitemap-partidos.xml", today_str),
        ("sitemap-equipos.xml", today_str),
        ("sitemap-equipos-paises.xml", month_start),
        ("sitemap-eventos.xml", today_str),
    ]
    xml = ('<?xml version="1.0" encoding="UTF-8"?>\n'
           '<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
           + "\n".join(f'  <sitemap>\n    <loc>{APP_URL}/{p}</loc>\n    <lastmod>{lm}</lastmod>\n  </sitemap>'
                       for p, lm in parts)
           + '\n</sitemapindex>')
    return Response(content=xml, media_type="application/xml",
                    headers={"Cache-Control": "public, max-age=1800"})


@app.get("/sitemap-partidos.xml")
async def sitemap_partidos():
    """Partidos de hoy Y de los próximos 7 días — cambia cada hora.

    Los días futuros se añadieron el 07/11/2026. Hasta entonces este sitemap
    publicaba SOLO los partidos de hoy, así que la ficha del Clásico de mañana
    no entraba en ningún sitemap hasta la mañana del propio Clásico. Medido en
    Search Console con la cohorte del domingo 1 nov (~50 fichas):

        31 oct (víspera)      4 impresiones
        1 nov  (el partido)   1.123

    Y "dónde ver X vs Y" se busca la víspera y la mañana del partido. Llegábamos
    tarde a nuestra propia demanda. /evento/ (UFC, F1, boxeo) ya se publicaba con
    120 días de antelación; esto solo aplica el mismo criterio al fútbol.

    7 días y no 30: ESPN confirma el calendario con poca antelación y más allá
    de una semana muchos partidos salen con hora provisional o rival TBD, que
    es exactamente lo que no queremos publicar.

    persist=False en los días futuros a propósito. Escribir en `games` filas
    con state='pre' de partidos que aún no se juegan crea las filas zombi que
    describe get_team_upcoming en db.py: si nadie las reescribe el día del
    partido, se quedan en 'pre' para siempre con su channels_json caduco. El
    sitemap no tiene por qué alimentar la base; solo lee.

    El mismo patrón —asyncio.gather sobre varias fechas— ya está probado en
    producción en _res_terminados, que lo usa hacia atrás para /resultados.

    ─────────────────────────────────────────────────────────────────────
    POR QUÉ ESTA RUTA ESTÁ CACHEADA (y por qué era obligatorio cachearla)

    get_todays_games sin filtros recorre las 62 ligas de LEAGUES, y por cada
    una pide el marcador a ESPN más hasta dos llamadas a TheSportsDB (horario
    y transmisiones). Son del orden de 150 peticiones POR FECHA.

    Con los 7 días nuevos eso pasa de ~150 a ~1.200 peticiones por cada visita
    a este sitemap. Y esta ruta NO entra en el caché de HTML: el middleware
    solo mira _HTML_CACHE_PREFIXES, _HTML_CACHE_HUBS y la portada, y
    /sitemap-partidos.xml no es ninguna de las tres. Sin caché, cada vez que
    Googlebot lo pidiera —y lo pide seguido, el changefreq es hourly— se
    disparaban 1.200 peticiones salientes.

    Las fechas pasadas no tenían este problema porque /resultados ya las
    calienta. Las futuras no las pide nadie más: el caché está siempre frío.

    Seis horas de vida es de sobra: el calendario de dentro de tres días no
    cambia cada hora, y el lastmod que emitimos es una FECHA, así que dentro
    del mismo día no envejece. Si un canal se confirma, entra en la siguiente
    reconstrucción y la ficha del partido ya lo muestra al instante de todos
    modos: el sitemap solo dice qué URLs existen, no qué contienen.
    """
    # Se cachea la LISTA de urls, no el objeto Response: devolver el mismo
    # Response a varias peticiones es compartir estado mutable entre ellas.
    # Rearmarlo es un join de cadenas, no cuesta nada.
    _cacheado = _SITEMAP_PARTIDOS_CACHE.get("urls")
    if _cacheado is not None:
        return _sm_wrap(_cacheado)

    today_str, _, _ = _sm_dates()
    _hoy_mx = datetime.now(TZ_MX)
    _futuras = await asyncio.gather(*[
        get_todays_games(
            date_str=(_hoy_mx + timedelta(days=_d)).strftime("%Y%m%d"),
            persist=False,
        ) for _d in range(1, 8)
    ], return_exceptions=True)

    games = await get_todays_games()
    _vistos = {g.get("id") for g in games if isinstance(g, dict)}
    futuros = []
    for _lista in _futuras:
        if isinstance(_lista, Exception):
            continue
        for _g in (_lista or []):
            # Un partido puede salir en dos fechas por la zona horaria. Sin
            # deduplicar, la misma URL aparecería dos veces en el sitemap.
            if not isinstance(_g, dict) or _g.get("id") in _vistos:
                continue
            _vistos.add(_g.get("id"))
            futuros.append(_g)

    def _sin_rival(g):
        return (g.get("home", {}).get("name", "") == "TBD"
                or g.get("away", {}).get("name", "") == "TBD")

    urls = []
    for game in games:
        if _sin_rival(game):
            continue
        urls.append(_sm_url(f'{APP_URL}{_game_url(game)}', today_str, "hourly", "0.8", hreflang=True))
        home_slug = _slugify_team(game["home"]["name"])
        away_slug = _slugify_team(game["away"]["name"])
        if home_slug and away_slug:
            urls.append(_sm_url(f'{APP_URL}/donde-ver/{away_slug}-vs-{home_slug}', today_str, "daily", "0.7"))
        if game.get("status", {}).get("state") == "post":
            urls.append(_sm_url(f'{APP_URL}/resultado/{_make_game_slug(game)}', today_str, "never", "0.5"))

    # Los días futuros emiten SOLO la ficha del partido.
    #
    # /donde-ver/{a}-vs-{b} no lleva fecha: es la página perenne del cruce, y
    # ya la emiten los partidos de hoy. Sacarla también para los 7 días
    # siguientes no añadiría ni una URL nueva la mayoría de las veces, y
    # cuando la añadiera sería la de un cruce que todavía no ha ocurrido:
    # justo el tipo de página fina que alimenta los "soft 404" y las
    # "descubiertas: sin indexar" que ya arrastramos en Search Console.
    #
    # /resultado/ tampoco, evidentemente: un partido que no se ha jugado no
    # tiene resultado. El estado de los futuros es 'pre', así que la condición
    # de abajo nunca se cumpliría, pero se deja explícito para que nadie lo
    # "arregle" metiéndolos en el bucle de arriba.
    #
    # prioridad 0.7 y no 0.8: hoy vale más que pasado mañana. changefreq
    # "daily" porque el canal y la hora de un partido futuro sí se mueven.
    for game in futuros:
        if _sin_rival(game):
            continue
        urls.append(_sm_url(f'{APP_URL}{_game_url(game)}', today_str, "daily", "0.7", hreflang=True))

    _SITEMAP_PARTIDOS_CACHE["urls"] = urls
    return _sm_wrap(urls)


@app.get("/sitemap-equipos.xml")
async def sitemap_equipos():
    """Team pages. lastmod = today only if the team plays today, else start of week."""
    today_str, week_start, _ = _sm_dates()
    games = await get_todays_games()
    playing_today = set()
    for game in games:
        for side in ("home", "away"):
            playing_today.add(_slugify_team(game[side]["name"]))
    playing_today.discard("")
    urls = [_sm_url(f'{APP_URL}/equipos', today_str, "daily", "0.8")]
    from config import POPULAR_TEAMS as _CFG_TEAMS
    _athletes = {k for k, v in _CFG_TEAMS.items() if v.get("league") in _ATHLETE_LEAGUES}
    all_team_slugs = set(POPULAR_TEAMS.keys()) | playing_today | _athletes
    for team_slug in sorted(all_team_slugs):
        plays = team_slug in playing_today
        t_priority = "0.9" if plays else ("0.8" if team_slug in NFL_TEAM_EXTRA else "0.7")
        urls.append(_sm_url(f'{APP_URL}/equipo/{team_slug}', today_str if plays else week_start,
                            "daily", t_priority))
    # Versiones en inglés para equipos de EE.UU. (hreflang recíproco con /equipo/{slug})
    for team_slug in _en_team_list():
        urls.append(_sm_url(f'{APP_URL}/en/{team_slug}', today_str, "daily", "0.7"))
    # Béisbol invernal en inglés. Prioridad alta porque, a diferencia de las
    # fichas de equipos de EE.UU., aquí sí tenemos algo que la competencia no:
    # ESPN no publica la tabla de la LVBP y nosotros sí.
    for _wl in _EN_WINTER_LEAGUES:
        urls.append(_sm_url(f'{APP_URL}/en/baseball/{_wl}', today_str, "daily", "0.8"))
    # Clásicos: permanentes, así que cambian poco pero valen mucho. Van aquí y
    # no en sitemap-core porque son páginas de equipos.
    for _cl in _CLASICOS:
        urls.append(_sm_url(f'{APP_URL}/clasico/{_cl}', week_start, "weekly", "0.8"))
    # /equipo/{slug}/calendario se quitó del sitemap (GSC 28 d: 5,013 impresiones, 0 clics,
    # posición ~44). Duplica los próximos partidos que ya trae /equipo/{slug} y se lleva
    # presupuesto de rastreo. Las páginas siguen accesibles para el usuario, pero con noindex.
    return _sm_wrap(urls)


@app.get("/sitemap-eventos.xml")
async def sitemap_eventos():
    """UFC / F1 / Boxeo event pages (próximos 120 días + recientes)."""
    today_str, _, _ = _sm_dates()
    from events_api import fetch_all_events
    urls = []
    try:
        for e in await fetch_all_events(days_ahead=120):
            if e.get("is_minor"):
                continue
            lm = today_str if e["status"] != "post" else mx_date_str(e["date"])
            urls.append(_sm_url(f'{APP_URL}/evento/{e["slug"]}', lm, "daily", "0.8", hreflang=True))
    except Exception as e:
        logger.warning(f"sitemap-eventos failed: {e}")
    return _sm_wrap(urls)


def mx_date_str(iso: str) -> str:
    try:
        return datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(TZ_MX).strftime("%Y-%m-%d")
    except Exception:
        return (iso or "")[:10]


# ── Qué combinaciones equipo × país tienen sentido ───────────────────────────
# El sitemap publicaba TODOS los equipos por TODOS los países: 423 × 11 = 4.653
# URLs. Es casi exactamente el número de páginas sin indexar que diagnosticamos
# (~5.100), y no es casualidad: nadie busca "dónde ver Rieleros de
# Aguascalientes en Ecuador". Google las rastrea, no las indexa, y mientras
# tanto diluyen la autoridad del sitio entre miles de páginas vacías.
#
# Una página equipo × país sólo tiene sentido en dos casos:
#
#   1. El país de la liga. Un mexicano buscando Liga MX en México.
#   2. Donde hay diáspora de ese país. Un ecuatoriano en España buscando
#      Emelec, o un dominicano en Estados Unidos buscando al Licey. Ahí no
#      compites con nadie: Marca no va a escribir "dónde ver la LVBP en
#      España", y los medios locales de cada país no escriben para fuera.
#
# Los dos destinos de diáspora son España y Estados Unidos, que además son el
# 5% y el 9% de la audiencia y pagan mejor por impresión que el resto.
_PAIS_DE_LIGA = {
    "Liga MX": "mexico", "Liga MX Femenil": "mexico", "LMB": "mexico",
    "LMP": "mexico", "LNBP": "mexico",
    # Añadida el 18/11/2026. Faltaba desde siempre, y el precio se puede medir:
    # la consulta que MÁS clics nos trae de Estados Unidos en 28 días es
    #
    #   "dónde mirar alebrijes de oaxaca contra mineros de zacatecas"
    #   4 clics · 103 impresiones · CTR 3,9 % · posición 5,5
    #
    # Los dos son clubes de esta liga. Rankeamos QUINTOS sin que la liga esté
    # enganchada a ninguno de estos mapas: lo único que existe son las fichas
    # /partido/ que se autogeneran de la API. Sin entrada aquí no hay páginas
    # equipo×país, que es justo donde vive la diáspora mexicana en EE.UU.
    "Liga Expansión MX": "mexico",
    "LVBP": "venezuela", "LIDOM": "republica-dominicana",
    # Faltaba, y el fallo no era silencioso: sin entrada aquí la liga caía al
    # escape de _TODOS —pensado para equipos autodescubiertos— y el sitemap
    # publicó 154 páginas de FUTVE (14 equipos × 11 países). Medido el
    # 24/10/2026 en sitemap-equipos-paises.xml, contra 3 por equipo que tiene
    # la LVBP. Entre ellas /equipo/academia-puerto-cabello/en/argentina y
    # /en/panama: nadie en esos países busca eso. Son exactamente las páginas
    # delgadas de las 5.100 "descubiertas: sin indexar" que ya nos costaron
    # presupuesto de rastreo. Con esto baja de 154 a 42.
    "Liga FUTVE": "venezuela",
    "Liga BetPlay": "colombia", "Liga Argentina": "argentina",
    "LigaPro Ecuador": "ecuador", "Liga 1 Perú": "peru", "Primera Chile": "chile",
    # La Segunda española es una liga LOCAL, no un deporte global: va a su
    # país más la diáspora (España + EE. UU.), como la Liga MX o la LVBP, y
    # no a los once. Nadie en Panamá busca al Eldense. Esto la deja en 22
    # equipos × 2 países = 44 páginas, en vez de 242.
    #
    # Ojo a la diferencia con La Liga: esa sí está en _MERCADOS_FICHA con los
    # once países, y _MERCADOS_FICHA tiene prioridad sobre este diccionario.
    "LaLiga Hypermotion": "espana",
    # Primera Federación, por el mismo motivo y con más razón todavía: si la
    # Segunda no le interesa a nadie en Panamá, el Barakaldo menos. Dos
    # grupos × 20 equipos × 2 países = 80 páginas, en vez de 440.
    "Primera Federación G1": "espana",
    "Primera Federación G2": "espana",
    # Liga F: 16 equipos x 2 países = 32 páginas, en vez de 176.
    "Liga F": "espana",
    # Liga Femenina Endesa: añadida el 23/11/2026 junto con sus 16 equipos.
    # Mismo criterio que la Primera FEB — el baloncesto femenino español no se
    # busca fuera de España.
    "Liga Femenina": "espana",
    # Primera FEB: la segunda categoría del baloncesto español. Mismo criterio
    # que la Primera Federación de fútbol: nadie fuera de España busca al CB
    # Tizona. 18 equipos × 2 países = 36 páginas, en vez de 198. Ojo a la
    # diferencia con la Liga Endesa, que sí tiene mercados declarados en
    # México, EE.UU. y Argentina en _MERCADOS_FICHA.
    "Primera FEB": "espana",
}
# Donde vive la gente que busca su liga desde fuera.
_DIASPORA = ("espana", "estados-unidos")

# Excepciones: ligas cuya diáspora NO está sólo donde dice la regla general.
#
# Esto existe porque la regla de arriba se escribió mirando el caso mexicano y
# dominicano, donde España y EE. UU. sí son los dos destinos, y se aplicó a
# todas las ligas locales por igual. Para la LVBP eso es falso, y el aviso
# estaba a diez líneas de distancia: el comentario de _TODOS dice, desde que se
# escribió, que "Chile y Perú tienen clics en Tigres de Aragua y Leones del
# Caracas". Se usó ese dato para justificar los once países en los deportes
# globales y no se volvió sobre la LVBP, que es justo la liga de la que
# hablaba.
#
# Medido el 18/11/2026 en Search Console, Chile, últimos 3 meses:
#
#   /equipo/navegantes-del-magallanes   18 clics · 414 impresiones · pos. 8,1
#   /liga/lvbp                          17 clics · 117 impresiones · CTR 14,5 %
#
# Ese 14,5 % es el CTR más alto de las diez páginas que Chile más pulsa, en un
# país que mide 2,2 % de media. Es decir: la página que mejor convierte en
# Chile no tenía versión para Chile, porque este diccionario no existía.
#
# Perú NO entra todavía. El comentario de _TODOS lo nombra junto a Chile, pero
# eso no lo he medido yo y aquí no se escribe nada sin haberlo mirado.
_DIASPORA_POR_LIGA = {
    "LVBP": ("espana", "estados-unidos", "chile"),
}
# Los once países, escritos a mano y no como list(TEAM_COUNTRY_SEO).
#
# Aquí había exactamente eso, list(TEAM_COUNTRY_SEO), y TEAM_COUNTRY_SEO se
# define 2.250 líneas más abajo: al importar el módulo esta línea reventaba con
# NameError y el servidor no arrancaba. La sintaxis era correcta, así que
# compilaba y el commit pasaba; sólo fallaba al ejecutarse. Es la causa de que
# la página se cayera "al hacer push": Render levantaba la instancia nueva, el
# import moría, y como el disco montado impide el despliegue sin cortes, la
# vieja ya se había bajado.
#
# La guarda de abajo, junto a la definición de TEAM_COUNTRY_SEO, evita que las
# dos listas se separen en silencio si algún día añadimos un país.
_TODOS = ["mexico", "estados-unidos", "venezuela", "panama",
          "republica-dominicana", "argentina", "colombia", "chile",
          "peru", "ecuador", "espana"]
#
# Medido en Search Console, clics en /equipo/*/en/* (15 jul – 14 oct 2026):
#
#   Venezuela 827 · México 779 · EE.UU. 368 · Colombia 255 · R.Dominicana 215
#   Argentina 168 · Chile 161 · España 159 · Ecuador 145 · Panamá 110 · Perú 96
#
# Suman 3.283 de los 3.290 clics del filtro /en/: los once países reciben
# clics y ninguno es cero. El más pequeño, Perú, trae 96 en tres meses.
#
# Eso desmonta la primera versión de esta poda, que recortaba por país. El
# problema de las 4.653 páginas nunca fue el eje "país": era suponer que un
# chileno no busca "warriors vs clippers donde ver" o un ecuatoriano "donde
# ver partidos del inter de miami". Sí lo hacen, y esos clics venían
# precisamente de las ligas que habíamos cortado de esos países: NBA, WNBA,
# MLS, NFL y la propia LVBP (Chile y Perú tienen clics en Tigres de Aragua y
# Leones del Caracas).
#
# Lo que sí se sostiene es la otra mitad del razonamiento: una liga local no
# se busca fuera de su país. Nadie en Chile busca "Alebrijes de Oaxaca". Así
# que la regla queda en dos casos:
#
#   deporte global (NBA, MLB, NFL, futbol europeo, MLS) → los once países
#   liga local (Liga MX, LVBP, LigaPro, LNBP, LMB…)     → su país + diáspora
#
# Diáspora = España y Estados Unidos, donde un dominicano buscando al Licey o
# un ecuatoriano buscando a Emelec no compite con ningún medio local.
_MERCADOS_FICHA = {
    # Futbol europeo: se sigue en todo el mundo hispano.
    "Premier League": _TODOS, "La Liga": _TODOS, "Serie A": _TODOS,
    "Bundesliga": _TODOS, "Ligue 1": _TODOS,
    # Ligas de Estados Unidos. Las cuatro tienen clics medidos fuera de México
    # y EE.UU.: NBA en los once, MLB en Chile y España, NFL en Dominicana y
    # Argentina, MLS en Argentina, Ecuador y Panamá.
    "MLB": _TODOS, "NFL": _TODOS, "NBA": _TODOS, "MLS": _TODOS,
    # WNBA: hasta hoy caía en el caso "liga sin mapear". Tiene clics
    # medidos en Chile, Ecuador, Argentina y Panamá, así que va a los once.
    "WNBA": _TODOS,
    # El hockey es la única excepción real: no aparece en ninguna consulta de
    # GSC fuera de Estados Unidos y México.
    "NHL": ["estados-unidos", "mexico"],
    # Ligas europeas menores para nuestra audiencia.
    "Liga Portugal": ["espana", "mexico", "estados-unidos"],
    "Eredivisie": ["espana", "mexico", "estados-unidos"],
    "Liga Endesa": ["espana", "mexico", "estados-unidos", "argentina"],
}


def _paises_de_equipo(team_slug: str) -> list:
    """Países en los que la página de este equipo responde a una búsqueda real."""
    liga = (POPULAR_TEAMS.get(team_slug) or {}).get("league", "")
    # Canelo, Checo y los pilotos no son equipos: /equipo/{slug} les redirige a
    # su ficha de atleta, así que una página "equipo × país" para ellos es una
    # URL que no lleva a lo que promete. Tienen sus propias páginas y las de
    # /evento/, que es donde está el "dónde verlo" por país.
    if liga in _ATHLETE_LEAGUES:
        return []
    if liga in _MERCADOS_FICHA:
        return _MERCADOS_FICHA[liga]
    propio = _PAIS_DE_LIGA.get(liga)
    if not propio:
        # Liga que no está en POPULAR_TEAMS: equipos descubiertos desde los
        # juegos del día (WNBA, futbol americano universitario, torneos).
        # Estas fichas no entran en el sitemap, así que estos enlaces son la
        # única puerta que tienen. Y la WNBA, que cae aquí, tiene clics
        # medidos en Chile, Ecuador, Argentina y Panamá: cortarla a tres
        # países cerraba la puerta justo donde se abría.
        return _TODOS
    return [propio, *(p for p in _DIASPORA_POR_LIGA.get(liga, _DIASPORA) if p != propio)]


def _paises_diaspora(team_slug: str) -> list:
    """Países para el aviso de diáspora de la ficha, con su código ISO.

    Sale de _paises_de_equipo, que es la MISMA lista que alimenta el sitemap y
    los enlaces del pie. Importa que sea la misma: la plantilla tenía diez
    países escritos a mano y enlazaba a combinaciones que el sitemap ya no
    publica, así que el aviso podía prometer una página delgada que nadie
    mantiene.

    Se quitan dos:
    · el país propio de la liga, porque a un español en la ficha de un equipo
      español no hay que mandarlo a otra parte — esta página ya es la suya;
    · México, por lo mismo: el sitio se escribe desde México y para México, y
      el JS tampoco enseña el aviso a un mexicano.

    Devuelve el código ISO porque el aviso se pinta en el cliente: la caché de
    HTML lleva la ruta como llave y no el país (ver _HTML_CACHE_PREFIXES), así
    que decidir el país en el servidor le serviría a un venezolano la versión
    de un español. Se pintan todos ocultos y el navegador enseña el que toca.
    """
    liga = (POPULAR_TEAMS.get(team_slug) or {}).get("league", "")
    fuera = {"mexico"}
    _propio = _PAIS_DE_LIGA.get(liga)
    if isinstance(_propio, str):
        fuera.add(_propio)
    salida = []
    for cs in _paises_de_equipo(team_slug):
        if cs in fuera:
            continue
        c = TEAM_COUNTRY_SEO.get(cs)
        if c and c.get("code"):
            salida.append({"slug": cs, "code": c["code"],
                           "name": c["name"], "flag": c.get("flag", "")})
    return salida


@app.get("/sitemap-equipos-paises.xml")
async def sitemap_equipos_paises():
    """Team × country pages — evergreen, monthly lastmod.

    Sólo las combinaciones con sentido. Ver _paises_de_equipo: pasamos de 4.653
    URLs a unas pocas cientos. La ruta sigue respondiendo para cualquier
    combinación —no rompemos enlaces que ya existan— pero dejamos de pedirle a
    Google que rastree miles de páginas que nunca va a indexar.
    """
    _, _, month_start = _sm_dates()
    urls = []
    for team_slug in sorted(POPULAR_TEAMS.keys()):
        for c_slug in _paises_de_equipo(team_slug):
            urls.append(_sm_url(f'{APP_URL}/equipo/{team_slug}/en/{c_slug}', month_start, "weekly", "0.6"))
    return _sm_wrap(urls)


@app.get("/sitemap-core.xml")
async def sitemap_core():
    """Home, leagues, sport hubs, channels, countries, guides, legal."""
    today_str, week_start, month_start = _sm_dates()

    urls = [_sm_url(APP_URL, today_str, "hourly", "1.0", hreflang=True)]

    # Static pages (legal + guides)
    static_pages = [
        ("sobre-nosotros", "monthly", "0.5"),
        ("app", "monthly", "0.6"),
        ("privacidad", "monthly", "0.3"),
        ("terminos", "monthly", "0.3"),
        ("clasicos", "weekly", "0.8"),
        # /liga/asobal existía desde el 17/10 y NO estaba aquí, ni se
        # enlazaba desde ninguna plantilla del sitio (comprobado con grep el
        # 27/11: cero resultados fuera de su propia ruta). O sea: Google
        # nunca supo que existe y nadie podía llegar navegando.
        #
        # Esto corrige una conclusión que yo mismo había dado por buena hace
        # un rato: "ASOBAL no ha traído una sola visita medida". Cierto, y
        # no dice nada de la liga — una página huérfana no puede traer
        # visitas. El experimento nunca llegó a correr.
        ("liga/asobal", "weekly", "0.7"),
        ("guia/donde-ver-liga-mx", "weekly", "0.8"),
        ("guia/donde-ver-nfl-en-mexico", "weekly", "0.8"),
        ("guia/donde-ver-nba-en-mexico", "weekly", "0.8"),
        ("guia/mejores-streaming-deportes-mexico", "weekly", "0.8"),
        # donde-ver-champions-league redirects 301 → donde-ver-champions-en-mexico
        ("guia/como-ver-tudn-en-usa", "weekly", "0.8"),
        ("guia/como-ver-azteca-7-en-usa", "weekly", "0.8"),
        ("pronosticos-hoy", "daily", "0.9"),
        # *-hoy hubs de ligas ahora son 301 → /liga/{slug} (ya listadas abajo); no van en sitemap
        ("gratis-hoy", "daily", "0.9"),
        ("playoffs-mlb", "daily", "0.9"),
        # Resultados (05/11/2026). Van el hub y los SEIS dias anteriores, no
        # mas: a partir de ahi la ruta pone noindex y meterlos en el sitemap
        # seria pedirle a Google que rastree lo que le decimos que no indexe.
        # Las de liga se anaden justo debajo, junto a las ligas.
        ("resultados", "hourly", "0.9"),
        ("guia/mejores-casas-apuestas-liga-mx", "weekly", "0.9"),
        ("guia/donde-ver-champions-en-mexico", "weekly", "0.8"),
        ("guia/donde-ver-copa-america-en-mexico", "weekly", "0.8"),
        ("guia/donde-ver-copa-libertadores-en-mexico", "weekly", "0.8"),
        # New "Como ver" guides
        ("guia/como-ver-premier-league-en-mexico", "weekly", "0.8"),
        ("guia/como-ver-la-liga-en-mexico", "weekly", "0.8"),
        ("guia/como-ver-serie-a-en-mexico", "weekly", "0.8"),
        ("guia/como-ver-bundesliga-en-mexico", "weekly", "0.8"),
        ("guia/como-ver-ligue-1-en-mexico", "weekly", "0.8"),
        ("guia/como-ver-mlb-en-mexico", "weekly", "0.8"),
        ("guia/como-ver-nhl-en-mexico", "weekly", "0.8"),
        ("guia/como-ver-mls-en-mexico", "weekly", "0.8"),
        ("guia/como-ver-ufc-en-mexico", "weekly", "0.8"),
        ("guia/como-ver-liga-mx-femenil", "weekly", "0.8"),
        ("guia/como-ver-europa-league-en-mexico", "weekly", "0.8"),
        # Caribbean / LatAm MLB guides
        ("guia/donde-ver-mlb-en-venezuela", "weekly", "0.8"),
        ("guia/donde-ver-mlb-en-republica-dominicana", "weekly", "0.8"),
        ("guia/donde-ver-mlb-en-panama", "weekly", "0.8"),
        # Evergreen high-volume guides (Jul 2026)
        ("guia/donde-ver-mundial-2026-gratis", "daily", "0.9"),
        ("guia/mejores-apps-ver-futbol-en-vivo", "weekly", "0.8"),
        ("guia/como-ver-fox-sports-en-mexico", "weekly", "0.8"),
        ("guia/donde-ver-futbol-gratis-por-internet", "weekly", "0.8"),
        ("guia/guia-canales-deportivos-mexico", "weekly", "0.8"),
    ]
    for page, freq, priority in static_pages:
        # "-hoy" hubs change daily; guides/legal only when edited
        lm = today_str if page.endswith("-hoy") else _SM_STATIC_LASTMOD
        urls.append(_sm_url(f'{APP_URL}/{page}', lm, freq, priority, hreflang=True))

    # Resultados por dia: los seis anteriores a hoy. El septimo ya cae fuera
    # de _RES_DIAS_INDEXABLES y la ruta le pone noindex.
    _hoy_res = datetime.now(TZ_MX).date()
    for _i in range(1, _RES_DIAS_INDEXABLES):
        _d = _hoy_res - timedelta(days=_i)
        urls.append(_sm_url(f'{APP_URL}/resultados/{_d.isoformat()}',
                            _d.isoformat(), "daily" if _i < 3 else "weekly", "0.7"))

    # Permanent league landing pages (daily content)
    for slug in LEAGUES:
        urls.append(_sm_url(f'{APP_URL}/liga/{slug}', today_str, "daily", "0.9", hreflang=True))
        urls.append(_sm_url(f'{APP_URL}/resultados/liga/{slug}', today_str, "daily", "0.7"))
    urls.append(_sm_url(f'{APP_URL}/widget', _SM_STATIC_LASTMOD, "monthly", "0.5"))
    urls.append(_sm_url(f'{APP_URL}/contacto', _SM_STATIC_LASTMOD, "monthly", "0.4"))
    urls.append(_sm_url(f'{APP_URL}/whatsapp', _SM_STATIC_LASTMOD, "monthly", "0.6"))
    # Ligas de LEAGUES_INDIVIDUAL: no salen en la portada (son deportes sin
    # "equipo local vs visitante") pero tienen página propia y hay que indexarla.
    for slug in ("nascar", "indycar", "atp", "wta", "pga"):
        urls.append(_sm_url(f'{APP_URL}/liga/{slug}', today_str, "daily", "0.8", hreflang=True))

    # Sport-today hubs
    for sport_slug in SPORT_TODAY_PAGES:
        urls.append(_sm_url(f'{APP_URL}/{sport_slug}', today_str, "daily", "0.9"))

    # Curated channel pages ("qué pasan hoy en ESPN")
    for ch_slug in sorted({_canon_channel_slug(k) for k in CHANNEL_PAGES}):
        urls.append(_sm_url(f'{APP_URL}/canal/{ch_slug}', today_str, "daily", "0.8"))

    # Country pages (evergreen)
    for c_slug in COUNTRY_PAGES:
        urls.append(_sm_url(f'{APP_URL}/donde-ver-en-{c_slug}', month_start, "monthly", "0.8"))

    urls.append(_sm_url(f'{APP_URL}/streaming', month_start, "monthly", "0.8"))
    urls.append(_sm_url(f'{APP_URL}/casinos', week_start, "weekly", "0.9"))

    return _sm_wrap(urls)


# ── Static Pages (Legal + Guides for AdSense) ───────────

@app.get("/sobre-nosotros", response_class=HTMLResponse)
async def about_page(request: Request):
    return templates.TemplateResponse(request, "about.html")


@app.get("/publicidad", response_class=HTMLResponse)
async def publicidad_page(request: Request):
    """Media kit: cifras de audiencia para quien quiera anunciarse.

    Va sin indexar (noindex en la plantilla) y fuera del sitemap a propósito.
    Nadie la va a encontrar buscando en Google, y AdSense ya rechazó el sitio
    una vez por "contenido de poco valor": no conviene sumar páginas delgadas
    al índice por una que no trae tráfico. Se llega por el enlace del pie.
    """
    return templates.TemplateResponse(request, "publicidad.html")


# ── Contacto: publicidad, ideas, opiniones, correcciones ──
_CONTACT_FILE = os.path.join(os.path.dirname(os.getenv("SUBSCRIBERS_FILE", ".")), "contact_messages.json")
_contact_rate: dict = {}   # ip → [timestamps]
_contact_last_email: dict = {}   # diagnóstico del último intento de envío por Resend


def _contact_ctx(**kw) -> dict:
    base = {"year": datetime.now(TZ_MX).year, "ts": str(int(datetime.now(timezone.utc).timestamp())),
            "sent": False, "error": "", "motivo": "", "nombre": "", "email": "", "mensaje": ""}
    base.update(kw)
    return base


@app.get("/whatsapp", response_class=HTMLResponse)
async def whatsapp_guide(request: Request):
    """Instrucciones del bot de WhatsApp: cómo empezar, botones, comandos, por qué hay que responder."""
    return templates.TemplateResponse(request, "whatsapp_guide.html", {"year": datetime.now(TZ_MX).year})


@app.get("/app", response_class=HTMLResponse)
async def app_install_page(request: Request):
    """Cómo instalar la PWA (iPhone Safari / Android / escritorio). Se enlaza desde el header móvil y el bot."""
    return templates.TemplateResponse(request, "app_install.html", {"year": datetime.now(TZ_MX).year})


@app.get("/contacto", response_class=HTMLResponse)
async def contacto_page(request: Request, motivo: str = ""):
    return templates.TemplateResponse(request, "contacto.html", _contact_ctx(motivo=motivo))


@app.post("/contacto", response_class=HTMLResponse)
async def contacto_submit(request: Request, motivo: str = Form("otro"), nombre: str = Form(""), email: str = Form(""),
                          mensaje: str = Form(""), website: str = Form(""), ts: str = Form("")):
    """Guarda el mensaje en contact_messages.json y lo manda por email (Resend) a CONTACT_EMAIL."""
    ip = (request.headers.get("x-forwarded-for", "") or (request.client.host if request.client else "")).split(",")[0].strip()
    now = datetime.now(timezone.utc).timestamp()
    ctx = dict(motivo=motivo, nombre=nombre.strip()[:80], email=email.strip()[:120], mensaje=mensaje.strip()[:3000])
    # Anti-spam: honeypot, formulario llenado en <3 s, más de 3 envíos por hora por IP
    if website:
        return templates.TemplateResponse(request, "contacto.html", _contact_ctx(sent=True, email=ctx["email"]))
    try:
        if now - float(ts or 0) < 3:
            return templates.TemplateResponse(request, "contacto.html", _contact_ctx(error="Espera un momento y vuelve a enviar.", **ctx))
    except ValueError:
        pass
    hits = [t for t in _contact_rate.get(ip, []) if now - t < 3600]
    if len(hits) >= 3:
        return templates.TemplateResponse(request, "contacto.html", _contact_ctx(error="Ya recibimos varios mensajes desde tu conexión. Inténtalo más tarde o escribe a contacto@dondever.app.", **ctx))
    if not ctx["nombre"] or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", ctx["email"]) or len(ctx["mensaje"]) < 10:
        return templates.TemplateResponse(request, "contacto.html", _contact_ctx(error="Revisa nombre, email y mensaje (mínimo 10 caracteres).", **ctx))
    _contact_rate[ip] = hits + [now]

    rec = {"ts": datetime.now(TZ_MX).isoformat(timespec="seconds"), "ip": ip, "ua": request.headers.get("user-agent", "")[:160], **ctx}
    try:
        data = []
        if os.path.exists(_CONTACT_FILE):
            with open(_CONTACT_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
        data.append(rec)
        with open(_CONTACT_FILE, "w", encoding="utf-8") as f:
            json.dump(data[-500:], f, ensure_ascii=False, indent=1)
    except Exception as e:
        logger.warning(f"contact save failed: {e}")
    try:
        from send_email_daily import send_email
        import html as _html
        to = os.getenv("CONTACT_EMAIL", "contacto@arobegroup.com")
        labels = {"publicidad": "📣 Publicidad", "idea": "💡 Idea", "opinion": "💬 Opinión", "correccion": "🛠️ Corrección",
                  "widget": "🔗 Widget/colaboración", "otro": "Otro"}
        body = (f"<p><b>{labels.get(motivo, motivo)}</b> — {_html.escape(ctx['nombre'])} &lt;{_html.escape(ctx['email'])}&gt;</p>"
                f"<p style='white-space:pre-wrap'>{_html.escape(ctx['mensaje'])}</p><hr><p style='color:#888;font-size:12px'>{rec['ts']} · {ip}</p>")
        r = send_email(to, f"[DondeVer contacto] {labels.get(motivo, motivo)}: {ctx['nombre']}", body)
        if not r.get("ok"):
            logger.warning(f"contact email not sent: {r}")
        _contact_last_email.update({"ts": rec["ts"], "to": to, "result": r})
    except Exception as e:
        logger.warning(f"contact email failed: {e}")
        _contact_last_email.update({"ts": rec["ts"], "error": str(e)})
    return templates.TemplateResponse(request, "contacto.html", _contact_ctx(sent=True, email=ctx["email"]))


@app.get("/api/internal/contact-messages")
async def contact_messages(token: str = ""):
    if not token or token != os.getenv("ADMIN_TOKEN", ""):
        return JSONResponse(status_code=403, content={"error": "forbidden"})
    diag = {"resend_key_configured": bool(os.getenv("RESEND_API_KEY")), "from": os.getenv("RESEND_FROM_EMAIL", "DondeVer Picks <picks@dondever.app>"),
            "to": os.getenv("CONTACT_EMAIL", "contacto@arobegroup.com"), "last_email": _contact_last_email}
    try:
        with open(_CONTACT_FILE, "r", encoding="utf-8") as f:
            return {"ok": True, "email": diag, "messages": list(reversed(json.load(f)))[:100]}
    except Exception:
        return {"ok": True, "email": diag, "messages": []}

@app.get("/privacidad", response_class=HTMLResponse)
async def privacy_page(request: Request):
    return templates.TemplateResponse(request, "privacy.html")

@app.get("/terminos", response_class=HTMLResponse)
async def terms_page(request: Request):
    return templates.TemplateResponse(request, "terms.html")

@app.get("/casinos", response_class=HTMLResponse)
async def casinos_page(request: Request):
    """Casino comparison landing — for SEO + affiliate conversion."""
    from config import get_affiliate_url
    return templates.TemplateResponse(request, "casinos.html", {
        "jubilee_url": get_affiliate_url("jubilee", source="casinos"),
        "vivento_url": get_affiliate_url("vivento", source="casinos"),
    })

GUIDE_REDIRECTS = {
    # Consolidate duplicate Champions League guides — avoid keyword cannibalization
    "donde-ver-champions-league": "donde-ver-champions-en-mexico",
    # Copa America / Libertadores variants
    "donde-ver-copa-america": "donde-ver-copa-america-en-mexico",
    "copa-america-en-vivo": "donde-ver-copa-america-en-mexico",
    "donde-ver-libertadores": "donde-ver-copa-libertadores-en-mexico",
    "copa-libertadores-en-vivo": "donde-ver-copa-libertadores-en-mexico",
}

@app.get("/guia/{guide_slug}", response_class=HTMLResponse)
async def guide_page(request: Request, guide_slug: str):
    """Original content guides for SEO + AdSense."""
    if guide_slug in GUIDE_REDIRECTS:
        return RedirectResponse(
            url=f"/guia/{GUIDE_REDIRECTS[guide_slug]}",
            status_code=301,
        )
    template_name = f"guides/{guide_slug}.html"
    try:
        return templates.TemplateResponse(request, template_name)
    except Exception:
        return templates.TemplateResponse(request, "404.html", status_code=404)


# ── Channel Pages (SEO: "que pasan hoy en ESPN") ────────

CHANNEL_PAGES = {
    # Mexico
    "tudn":          {"name": "TUDN",          "country": "MX", "type": "cable",     "desc": "TUDN es el canal deportivo mas importante de Mexico. Transmite Liga MX, Champions League, Liga de Naciones y mas."},
    "canal-5":       {"name": "Canal 5",       "country": "MX", "type": "broadcast", "desc": "Canal 5 de Televisa transmite partidos selectos de Liga MX en television abierta, gratis para toda Mexico."},
    "azteca-7":      {"name": "Azteca 7",      "country": "MX", "type": "broadcast", "desc": "Azteca 7 transmite partidos de futbol mexicano y eventos de la Seleccion Mexicana en TV abierta."},
    "fox-sports-mx": {"name": "Fox Sports MX", "country": "MX", "type": "cable",     "desc": "Fox Sports Mexico cubre Liga MX, MLB, NFL y UFC. Disponible en los principales sistemas de cable."},
    "vix":           {"name": "ViX",           "country": "MX", "type": "streaming", "desc": "ViX es la plataforma de streaming de TelevisaUnivision. Ofrece partidos de Liga MX, MLS, Champions y mas."},
    "espn-mx":       {"name": "ESPN MX",       "country": "MX", "type": "cable",     "desc": "ESPN Mexico transmite Premier League, La Liga, Serie A, NBA, NFL y mas deportes internacionales."},
    "claro-sports":  {"name": "Claro Sports",  "country": "MX", "type": "cable",     "desc": "Claro Sports cubre eventos deportivos selectos incluyendo Juegos Olimpicos y liga mexicana."},
    # USA
    "espn":          {"name": "ESPN",          "country": "US", "type": "cable",     "desc": "ESPN es el canal deportivo numero uno en Estados Unidos. Transmite NFL, NBA, MLB, MLS y mas."},
    "espn-plus":     {"name": "ESPN+",         "country": "US", "type": "streaming", "desc": "ESPN+ es el servicio de streaming deportivo de Disney. Incluye La Liga, Bundesliga, UFC y mas."},
    "fox":           {"name": "FOX",           "country": "US", "type": "broadcast", "desc": "FOX transmite NFL, MLB World Series, NASCAR y eventos deportivos premium en TV abierta en EE.UU."},
    "fs1":           {"name": "FS1",           "country": "US", "type": "cable",     "desc": "Fox Sports 1 cubre MLB, NASCAR, USFL y eventos de UFC en cable."},
    "nbc":           {"name": "NBC",           "country": "US", "type": "broadcast", "desc": "NBC transmite Sunday Night Football de la NFL, Premier League y Juegos Olimpicos."},
    "peacock":       {"name": "Peacock",       "country": "US", "type": "streaming", "desc": "Peacock de NBCUniversal ofrece Premier League, Sunday Night Football y eventos en vivo."},
    "paramount-plus":{"name": "Paramount+",    "country": "US", "type": "streaming", "desc": "Paramount+ transmite Champions League, Europa League, Serie A, NWSL y CBS Sports."},
    "tnt":           {"name": "TNT",           "country": "US", "type": "cable",     "desc": "TNT transmite NBA, NHL y AEW Wrestling en Estados Unidos."},
    "abc":           {"name": "ABC",           "country": "US", "type": "broadcast", "desc": "ABC transmite NBA Finals, College Football Playoff y Saturday Night Football."},
    "prime-video":   {"name": "Prime Video",   "country": "US", "type": "streaming", "desc": "Amazon Prime Video tiene Thursday Night Football de la NFL y partidos selectos de MLS."},
    "apple-tv":      {"name": "Apple TV+",     "country": "US", "type": "streaming", "desc": "Apple TV+ tiene MLS Season Pass con todos los partidos de la MLS y Friday Night Baseball de MLB."},
    "univision":     {"name": "Univision",     "country": "US", "type": "broadcast", "desc": "Univision transmite Liga MX, Concacaf y la Seleccion Mexicana para la audiencia hispana en EE.UU."},
    "telemundo":     {"name": "Telemundo",     "country": "US", "type": "broadcast", "desc": "Telemundo cubre Premier League, Copa del Mundo y eventos deportivos en espanol en EE.UU."},
    # Streaming con afiliado / muy buscados (no deben dar 404 aunque hoy no tengan partidos)
    "disney-plus":   {"name": "Disney+",       "country": "MX", "type": "streaming", "desc": "Disney+ (antes Star+) incluye ESPN en Mexico y Latinoamerica: Premier League, La Liga, Champions, NBA, MLB, F1 y UFC segun el pais."},
    "mlbtv":         {"name": "MLB.TV",        "country": "US", "type": "streaming", "desc": "MLB.TV transmite todos los juegos de la temporada regular de las Grandes Ligas en streaming (con bloqueos locales en EE.UU.; en Mexico sin bloqueos)."},
    "tnt-sports":    {"name": "TNT Sports",    "country": "MX", "type": "cable",     "desc": "TNT Sports Mexico transmite Champions League, Europa League y Conference League por cable y en HBO Max."},
    "hbo-max":       {"name": "HBO Max",       "country": "MX", "type": "streaming", "desc": "HBO Max transmite en Mexico la Champions League y competencias UEFA de TNT Sports."},
    "nba-league-pass": {"name": "NBA League Pass", "country": "MX", "type": "streaming", "desc": "NBA League Pass ofrece todos los partidos de la NBA en vivo y bajo demanda en Mexico y Latinoamerica."},
    # Peru — /canal/golperu es la pagina de canal con mas trafico del sitio (108
    # clics en 3 meses) y hasta hoy no tenia contenido curado: el canal lleva
    # meses cerrado y la pagina no lo decia. Verificado el 8 de octubre de 2026.
    "golperu": {
        "name": "GOLPERU", "country": "PE", "type": "cable",
        "cerrado": True,
        "reemplazo_slug": "liga1-max", "reemplazo_nombre": "L1 MAX",
        "nota": ("GOLPERU ya no existe. Movistar TV retiro la senal el 1 de enero de 2026 "
                 "y los partidos de la Liga 1 pasaron a L1 MAX."),
        "desc": ("GOLPERU transmitio la Liga 1 peruana hasta diciembre de 2025. Movistar retiro "
                 "el canal (14 SD y 714 HD) de su parrilla y el futbol peruano se mudo a L1 MAX, "
                 "operado por 1190 Sports con la Federacion Peruana de Futbol."),
    },
    # Colombia — Win Sports aparece en las fichas de partido pero /canal/win-sports
    # y /canal/win-sports-plus daban 404. Colombia es el 7º mercado del sitio
    # (488 clics en 3 meses) y este es EL canal del futbol colombiano.
    # Verificado el 9 de octubre de 2026.
    "win-sports": {
        "name": "Win Sports", "country": "CO", "type": "cable",
        "desc": ("Win Sports es el canal del futbol profesional colombiano. La Dimayor negocia "
                 "los derechos en bloque y los tiene un solo operador, asi que la Liga BetPlay no "
                 "se transmite por television abierta. El canal basico pasa cinco partidos de Liga, "
                 "uno de Torneo y uno de Copa por fecha hasta cuartos de final; el resto es exclusivo "
                 "de Win+ Futbol. Se contrata con el operador de cable o se ve por internet en Win Play."),
    },
    "win-sports-plus": {
        "name": "Win Sports+", "country": "CO", "type": "cable",
        "desc": ("Win+ Futbol es el canal premium del futbol colombiano: ahi estan TODOS los partidos "
                 "de la Liga BetPlay de cada fecha, incluidos los que no pasa el canal basico Win Sports. "
                 "Se pide al operador de television de paga o se ve por internet en Win Play. "
                 "Si quieres la liga completa, este es el canal, no el basico."),
    },
    # Resto del top 10 de /canal/ que estaba sin curar. Verificado el 8 de
    # octubre de 2026. A propósito NO se ponen números de canal: las fuentes se
    # contradicen entre sí y cambian por proveedor y por ciudad.
    "espn2": {
        "name": "ESPN 2", "country": "MX", "type": "cable",
        "desc": ("ESPN 2 se ve por TV de paga en Mexico y buena parte de Latinoamerica "
                 "(Argentina, Colombia, Peru, Chile, Ecuador, Venezuela, Uruguay, Paraguay, "
                 "Bolivia, Panama, Centroamerica y Republica Dominicana) y tambien dentro de "
                 "Disney+ con el plan que incluye ESPN. Su parrilla es sobre todo futbol, tenis "
                 "y rugby, ademas de Formula 1 y beisbol. El numero de canal cambia segun el "
                 "operador: Sky, Dish, Izzi, Megacable, Totalplay y Star TV lo ubican distinto."),
    },
    "espn-deportes": {
        "name": "ESPN Deportes", "country": "US", "type": "cable",
        "desc": ("ESPN Deportes es la senal en espanol de ESPN en Estados Unidos, de television "
                 "de paga. Transmite LaLiga —ESPN tiene los derechos exclusivos en EE. UU. hasta "
                 "la temporada 2028-29 con cada partido en ingles y espanol—, la Copa del Rey y "
                 "la UEFA Women's Champions League en espanol, ademas de WNBA y NBA. Se ve con un "
                 "proveedor de cable o con servicios como DirecTV Stream, Fubo, Hulu + Live TV, "
                 "Sling TV o YouTube TV. No es lo mismo que ESPN+, que se contrata aparte."),
    },
    "tv-azteca": {
        "name": "TV Azteca", "country": "MX", "type": "broadcast",
        "desc": ("TV Azteca transmite deporte en television abierta mexicana, sin suscripcion. "
                 "Sus partidos van principalmente por Azteca 7 y Azteca Uno, y tambien en vivo "
                 "por el canal oficial de TV Azteca Deportes en YouTube y en su propia app."),
    },
    "liga1-max": {
        "name": "L1 MAX", "country": "PE", "type": "cable",
        "desc": ("L1 MAX transmite los partidos de la Liga 1 peruana desde 2026, en reemplazo de "
                 "GOLPERU. Esta en Movistar TV en los canales 11 y 14 (SD) y 711 y 714 (HD), sin "
                 "costo adicional para los clientes de la parrilla estandar, y en la Movistar TV App."),
    },

    # ── VENEZUELA (01/11/2026) ─────────────────────────────────────────────
    #
    # POR QUÉ ESTÁN AQUÍ, QUE NO ES UN CAPRICHO.
    #
    # Las SIETE páginas de canal más vistas del sitio son venezolanas y
    # ninguna estaba curada. GA4, 28 días (4-31 oct 2026):
    #
    #   /canal/ivc           566 vistas
    #   /canal/bym-sport     439
    #   /canal/meridiano-tv  316
    #   /canal/1-baseball    199
    #   /canal/televen       165
    #   /canal/venevision    161
    #   /canal/beisbolplay   124      → 1.970 vistas entre las siete
    #
    # Una página de canal SIN curar sólo existe mientras hay un partido de hoy
    # que la mencione. Con la LVBP en temporada las siete responden 200; el día
    # que no hay béisbol venezolano, las siete se caen a 404 "Canal no
    # encontrado" — que el 01/11/2026 fue de las páginas más vistas del día,
    # con 346 vistas. O sea que nuestro mayor tráfico de canales era también el
    # más frágil. Curarlas las vuelve permanentes.
    #
    # Las descripciones NO son nuevas: salen del bloque ya verificado de
    # LEAGUE_SEO_EXTRA["lvbp"], que se investigó contra fuente primaria en
    # octubre. A propósito NO se ponen números de canal por operadora: cambian
    # entre Inter, Simple TV y DirecTV, y es justo lo que no podemos sostener.
    #
    # Quedan fuera TVES y Canal i, que también llevan LVBP en señal abierta
    # pero no aparecen con tráfico medido. Si asoman en GA4, van aquí mismo.
    "ivc": {
        "name": "IVC", "country": "VE", "type": "cable",
        "desc": ("IVC es uno de los canales que transmite la LVBP (beisbol venezolano) por "
                 "television de paga. Cuidado con una confusion habitual: Inter y Simple TV son "
                 "las operadoras de cable, no los dueños de los derechos; quien las contrata ve "
                 "la LVBP por IVC, ByM Sport o Meridiano. Ademas, IVC Networks transmite partidos "
                 "de la FUTVE en directo y gratis por su canal oficial de YouTube, sin cable ni "
                 "suscripcion."),
    },
    "bym-sport": {
        "name": "ByM Sport", "country": "VE", "type": "cable",
        "desc": ("ByM Sport transmite la LVBP (Liga Venezolana de Beisbol Profesional) por "
                 "television de paga en Venezuela. Se ve a traves de las operadoras de cable del "
                 "pais, como Inter y Simple TV. La temporada de la LVBP va de octubre a febrero."),
    },
    "meridiano-tv": {
        "name": "Meridiano TV", "country": "VE", "type": "broadcast",
        "desc": ("Meridiano TV es el canal deportivo de television abierta de Venezuela y uno de "
                 "los que pasan la LVBP gratis, sin cable ni suscripcion. Junto con Televen, "
                 "Venevision, TVES y Canal i forma el grupo de señal abierta que transmite el "
                 "beisbol venezolano."),
    },
    "televen": {
        "name": "Televen", "country": "VE", "type": "broadcast",
        "desc": ("Televen es un canal de television abierta venezolana y transmite partidos de la "
                 "LVBP gratis, sin suscripcion. Al ser señal abierta se ve con antena en todo el "
                 "pais."),
    },
    "venevision": {
        "name": "Venevisión", "country": "VE", "type": "broadcast",
        "desc": ("Venevision es uno de los canales de television abierta de Venezuela que "
                 "transmite la LVBP gratis. No hace falta cable ni suscripcion: es señal abierta."),
    },
    "1-baseball": {
        "name": "1 Baseball", "country": "VE", "type": "cable",
        "desc": ("1 Baseball transmite beisbol de la LVBP por television de paga en Venezuela, a "
                 "traves de las operadoras de cable del pais."),
    },
    "beisbolplay": {
        "name": "BeisbolPlay", "country": "VE", "type": "streaming",
        "desc": ("BeisbolPlay es la plataforma de streaming de la LVBP y lleva TODOS los juegos de "
                 "la temporada. Es ademas la unica opcion si estas fuera de Venezuela: transmite a "
                 "nivel nacional e internacional, mientras que Meridiano, Televen, IVC o ByM Sport "
                 "solo se ven dentro del pais."),
    },
}


# OJO: esta función ya no es una ruta. Declaraba el mismo path que canal_page
# (línea ~1791); FastAPI atiende con la primera que se registra, así que esta
# nunca se ejecutaba. Peor: solo servía los 25 canales de CHANNEL_PAGES, y
# /canal/golperu —la página de canal con más tráfico del sitio— no está entre
# ellos, así que de haberse ejecutado habría devuelto 404.
# Se deja el cuerpo como referencia histórica, sin decorador.
async def channel_page(request: Request, channel_slug: str):
    """Channel page — what's on today for a specific channel. SEO goldmine."""
    channel = CHANNEL_PAGES.get(channel_slug)
    if not channel:
        return templates.TemplateResponse(
            request, "404.html", status_code=404,
            context={"message": "Canal no encontrado."}
        )

    all_games = await get_todays_games()

    # Filter games that broadcast on this channel
    channel_name = channel["name"]
    channel_games = []
    for g in all_games:
        if g.get("broadcasts"):
            for b in g["broadcasts"]:
                # Match by normalized name or raw name
                raw = _nombre_canal(b)
                info = b.get("info", {})
                norm = info.get("name", raw) if info else raw
                if norm == channel_name or raw == channel_name:
                    channel_games.append(g)
                    break

    today = datetime.now(TZ_MX)
    return templates.TemplateResponse(
        request, "canal.html",
        context={
            "channel": channel,
            "channel_slug": channel_slug,
            "games": channel_games,
            "total_games": len(channel_games),
            "today_display": format_date_es(today),
        },
    )


# ── Country Pages (SEO: "donde ver deportes en venezuela") ──

COUNTRY_PAGES = {
    "mexico": {
        "name": "México",
        "flag": "🇲🇽",
        "desc": "Guía completa de dónde ver deportes en vivo en México. Canales de TV abierta, cable y streaming disponibles.",
        "channels": [
            {"name": "Canal 5 / Las Estrellas", "type": "TV Abierta (gratis)", "sports": "Liga MX selectos, Selección Mexicana"},
            {"name": "Azteca 7", "type": "TV Abierta (gratis)", "sports": "Liga MX, Selección Mexicana"},
            {"name": "TUDN", "type": "Cable", "sports": "Liga MX, Champions, Selección, Liga de Naciones"},
            {"name": "ESPN MX", "type": "Cable", "sports": "Premier League, La Liga, Serie A, NBA, NFL"},
            {"name": "Fox Sports MX", "type": "Cable", "sports": "Liga MX, MLB, NFL, UFC"},
            {"name": "Claro Sports", "type": "Cable", "sports": "Eventos selectos, Olímpicos"},
            {"name": "ViX Premium", "type": "Streaming", "sports": "Liga MX, MLS, Champions, Selección"},
            {"name": "ESPN+ (con VPN)", "type": "Streaming", "sports": "La Liga, Bundesliga, UFC, MLB"},
            {"name": "MLB.TV", "type": "Streaming", "sports": "Todos los juegos de MLB"},
            {"name": "NFL Game Pass", "type": "Streaming", "sports": "Todos los juegos de NFL"},
        ],
        "tip": "La mayoría de partidos de Liga MX se transmiten por TUDN (cable) y ViX (streaming). Los partidos de la Selección Mexicana se pasan por TV abierta en Canal 5 o Azteca 7.",
    },
    "venezuela": {
        "name": "Venezuela",
        "flag": "🇻🇪",
        "desc": "Dónde ver deportes en vivo desde Venezuela. Canales disponibles, streaming y opciones gratuitas para béisbol LVBP, MLB, fútbol y más.",
        "channels": [
            {"name": "Televen", "type": "TV Abierta (gratis)", "sports": "LVBP selectos, eventos deportivos"},
            {"name": "IVC (Inter)", "type": "Cable", "sports": "Béisbol LVBP en vivo"},
            {"name": "ByM Sport", "type": "Cable", "sports": "LVBP, béisbol venezolano"},
            {"name": "SimpleTV", "type": "Cable/Satélite", "sports": "Deportes, LVBP, eventos internacionales"},
            {"name": "ESPN Caribe/Latam", "type": "Cable", "sports": "MLB, NBA, NFL, Premier League, La Liga"},
            {"name": "DirecTV Sports / DSports", "type": "Cable/Satélite", "sports": "Liga MX, Premier League, Champions"},
            {"name": "MLB.TV", "type": "Streaming", "sports": "Todos los juegos de MLB"},
            {"name": "Disney+ / Star+", "type": "Streaming", "sports": "ESPN content, La Liga, Serie A"},
            {"name": "DirecTV GO", "type": "Streaming", "sports": "Deportes en vivo, canales de cable"},
            {"name": "Paramount+", "type": "Streaming", "sports": "Champions League, Europa League"},
        ],
        "tip": "La LVBP (béisbol venezolano, oct-feb) se transmite por IVC, ByM Sport y Televen. Para MLB, la opción más completa es MLB.TV. Para fútbol europeo, Disney+ tiene la mayoría de ligas.",
    },
    "republica-dominicana": {
        "name": "República Dominicana",
        "flag": "🇩🇴",
        "desc": "Guía de dónde ver deportes en vivo en República Dominicana. Canales de TV y streaming para béisbol LIDOM, MLB, fútbol y más.",
        "channels": [
            {"name": "CDN Deportes", "type": "Cable/TV", "sports": "LIDOM (béisbol dominicano) en vivo"},
            {"name": "Teleantillas", "type": "TV Abierta", "sports": "Deportes selectos, eventos locales"},
            {"name": "Coral 39", "type": "TV Abierta", "sports": "Deportes dominicanos, LIDOM selectos"},
            {"name": "Digital 15", "type": "Cable", "sports": "Deportes, LIDOM"},
            {"name": "VTV Canal 32", "type": "Cable", "sports": "Deportes y entretenimiento"},
            {"name": "ESPN Caribe", "type": "Cable", "sports": "MLB, NBA, NFL, fútbol europeo"},
            {"name": "Sky / Claro TV", "type": "Cable/Satélite", "sports": "Liga MX, Champions, NBA"},
            {"name": "MLB.TV", "type": "Streaming", "sports": "Todos los juegos de MLB"},
            {"name": "Disney+ / Star+", "type": "Streaming", "sports": "ESPN content, La Liga, Serie A"},
            {"name": "Paramount+", "type": "Streaming", "sports": "Champions League, Europa League"},
        ],
        "tip": "La LIDOM (béisbol dominicano, oct-ene) se transmite por CDN Deportes, Coral 39 y canales locales. Para MLB, la mejor opción es MLB.TV. Para fútbol europeo y NBA, Disney+ tiene la cobertura más amplia.",
    },
    "panama": {
        "name": "Panamá",
        "flag": "🇵🇦",
        "desc": "Dónde ver deportes en vivo en Panamá. TV abierta, cable y streaming disponibles para béisbol, fútbol y más deportes.",
        "channels": [
            {"name": "TVN", "type": "TV Abierta (gratis)", "sports": "Selección de Panamá, eventos deportivos"},
            {"name": "RPC", "type": "TV Abierta (gratis)", "sports": "Deportes selectos, eventos locales"},
            {"name": "TVMax", "type": "Cable", "sports": "Deportes panameños, Probeis"},
            {"name": "Tigo Sports", "type": "Cable", "sports": "Fútbol, béisbol, deportes internacionales"},
            {"name": "ESPN Centroamérica", "type": "Cable", "sports": "MLB, NBA, NFL, fútbol europeo"},
            {"name": "Cable & Wireless", "type": "Cable", "sports": "Liga MX, Champions, NBA"},
            {"name": "MedcomGO", "type": "Streaming", "sports": "TVN y RPC en vivo, deportes locales"},
            {"name": "MLB.TV", "type": "Streaming", "sports": "Todos los juegos de MLB"},
            {"name": "Disney+ / Star+", "type": "Streaming", "sports": "ESPN content, La Liga, Serie A"},
            {"name": "Paramount+", "type": "Streaming", "sports": "Champions League, Europa League"},
        ],
        "tip": "El béisbol profesional panameño (Probeis) se transmite por TVMax y canales locales. Para MLB y deportes internacionales, ESPN Centroamérica y MLB.TV son las mejores opciones. MedcomGO tiene la señal de TVN y RPC en streaming.",
    },
    "estados-unidos": {
        "name": "Estados Unidos",
        "flag": "🇺🇸",
        "desc": "Guía completa de dónde ver deportes en vivo en Estados Unidos en español. Canales hispanos, streaming y opciones para ver Liga MX, MLB y más.",
        "channels": [
            {"name": "Univision / UniMás", "type": "TV Abierta (gratis)", "sports": "Liga MX, Selección Mexicana, MLS"},
            {"name": "Telemundo", "type": "TV Abierta (gratis)", "sports": "Premier League, Copa del Mundo"},
            {"name": "TUDN", "type": "Cable", "sports": "Liga MX, Champions, Liga de Naciones"},
            {"name": "ESPN / ESPN2", "type": "Cable", "sports": "NFL, NBA, MLB, MLS, fútbol europeo"},
            {"name": "FOX / FS1", "type": "Cable/TV", "sports": "MLB, NFL, NASCAR, UFC"},
            {"name": "NBC / Peacock", "type": "Cable/Streaming", "sports": "Premier League, SNF, NHL"},
            {"name": "ESPN+", "type": "Streaming", "sports": "La Liga, Bundesliga, UFC, MLB extra"},
            {"name": "Paramount+", "type": "Streaming", "sports": "Champions, Europa League, NWSL"},
            {"name": "Prime Video", "type": "Streaming", "sports": "Thursday Night Football (NFL)"},
            {"name": "Apple TV+ / MLS Season Pass", "type": "Streaming", "sports": "MLS (todos los partidos)"},
            {"name": "MLB.TV", "type": "Streaming", "sports": "Todos los juegos de MLB"},
            {"name": "NFL+", "type": "Streaming", "sports": "Juegos de NFL en vivo (móvil)"},
        ],
        "tip": "Para ver Liga MX en EE.UU., las opciones principales son TUDN (cable), Univision (TV abierta gratis) y ViX (streaming). Para NFL, la mayoría de juegos están en FOX, CBS, NBC y ESPN, con Thursday Night Football exclusivo en Amazon Prime Video.",
    },
    "colombia": {
        "name": "Colombia",
        "flag": "🇨🇴",
        "desc": "Dónde ver deportes en vivo en Colombia. Canales de TV, cable y streaming para fútbol, béisbol y más deportes.",
        "channels": [
            {"name": "Win Sports", "type": "Streaming/Cable", "sports": "Liga BetPlay (fútbol colombiano)"},
            {"name": "ESPN Latam", "type": "Cable", "sports": "Premier League, La Liga, NBA, NFL"},
            {"name": "DirecTV Sports", "type": "Cable/Satélite", "sports": "Liga MX, Champions, fútbol sudamericano"},
            {"name": "Star+/Disney+", "type": "Streaming", "sports": "ESPN content, La Liga, Serie A"},
            {"name": "Paramount+", "type": "Streaming", "sports": "Champions League, Europa League"},
            {"name": "MLB.TV", "type": "Streaming", "sports": "Todos los juegos de MLB"},
        ],
        "tip": "El fútbol colombiano (Liga BetPlay) se ve exclusivamente en Win Sports. Para fútbol europeo y deportes americanos, Disney+ (ESPN) tiene la cobertura más amplia.",
    },
    "argentina": {
        "name": "Argentina",
        "flag": "🇦🇷",
        "desc": "Guía de dónde ver deportes en vivo en Argentina. Canales, streaming y opciones para fútbol, NBA, NFL y más.",
        "channels": [
            {"name": "ESPN Latam", "type": "Cable", "sports": "Premier League, La Liga, NBA, NFL, fútbol argentino"},
            {"name": "TNT Sports Argentina", "type": "Cable", "sports": "Liga Profesional, Copa Argentina"},
            {"name": "TV Pública", "type": "TV Abierta (gratis)", "sports": "Selección Argentina, eventos selectos"},
            {"name": "Star+/Disney+", "type": "Streaming", "sports": "ESPN content, La Liga, Serie A, fútbol argentino"},
            {"name": "Paramount+", "type": "Streaming", "sports": "Champions League, Europa League"},
            {"name": "MLB.TV", "type": "Streaming", "sports": "Todos los juegos de MLB"},
        ],
        "tip": "El fútbol argentino (Liga Profesional) se transmite por TNT Sports y Disney+ (Star+). Para fútbol europeo, Disney+ tiene la mayoría de ligas. La Selección Argentina se pasa por TV Pública cuando juega de local.",
    },
    # Derechos temporada 2026/27 verificados en sep 2026 (LaLiga.com, RTVE,
    # DAZN España, Movistar, ACB). Revisar cada verano: los lotes cambian.
    "espana": {
        "name": "España",
        "flag": "🇪🇸",
        # La Copa del Rey faltaba en esta lista y es la competición que más
        # tráfico de España nos trajo el 29/10/2026.
        "desc": "Guía de dónde ver deportes en vivo en España: LaLiga, Copa del Rey, Champions, Liga Endesa, NBA, NFL, F1 y MotoGP. Canales de pago y qué se puede ver gratis en abierto.",
        "channels": [
            {"name": "Movistar Plus+", "type": "Cable/Streaming", "sports": "LaLiga (5 partidos por jornada), Champions League, Copa del Rey"},
            {"name": "DAZN España", "type": "Streaming", "sports": "LaLiga (5 partidos por jornada), NFL, NBA, Liga Endesa"},
            {"name": "Orange TV", "type": "Cable/Streaming", "sports": "Champions League, LaLiga"},
            {"name": "La 1 / RTVE Play", "type": "TV Abierta (gratis)", "sports": "Selección española, Copa del Rey, final de Champions"},
            {"name": "Teledeporte (TDP)", "type": "TV Abierta (gratis)", "sports": "Liga Endesa (un partido por jornada), Copa del Rey, atletismo, ciclismo"},
            {"name": "DAZN F1", "type": "Streaming (dial 69)", "sports": "Fórmula 1: libres, clasificación, sprint y carrera"},
            {"name": "DAZN MotoGP", "type": "Streaming (dial 70)", "sports": "MotoGP, Moto2 y Moto3"},
            {"name": "Prime Video", "type": "Streaming", "sports": "NBA"},
            {"name": "TV3, TVG, Aragón TV, EITB", "type": "TV Abierta (gratis)", "sports": "Liga Endesa y deporte autonómico"},
            {"name": "Vodafone TV", "type": "Cable/Streaming", "sports": "LaLiga (revende los canales de Movistar y DAZN)"},
        ],
        "tip": "Para ver LaLiga completa necesitas Movistar Plus+ y DAZN: cada uno tiene 5 partidos por jornada. Gratis y sin suscripción puedes ver un partido de LaLiga por jornada en DAZN (solo con registro, y normalmente sin Real Madrid, Barça ni Atlético), un partido de Liga Endesa por jornada en Teledeporte, los partidos de la selección y la final de Champions en La 1. La Champions es exclusiva de Movistar y Orange: ni DAZN ni Vodafone la tienen.",
    },
}


# Per-country sport priorities + internal SEO links.
# Games from priority leagues are shown FIRST on the country page.
COUNTRY_SPORT_PRIORITY = {
    "mexico": {
        "leagues": ["liga-mx", "liga-expansion", "mls", "mlb", "nfl", "nba", "champions"],
        "links": [
            {"label": "⚽ Dónde ver Liga MX", "url": "/guia/donde-ver-liga-mx"},
            {"label": "⚾ Dónde ver MLB", "url": "/guia/como-ver-mlb-en-mexico"},
            {"label": "🏈 Dónde ver NFL", "url": "/guia/donde-ver-nfl-en-mexico"},
            {"label": "🏀 Dónde ver NBA", "url": "/guia/donde-ver-nba-en-mexico"},
            {"label": "🏆 Dónde ver Champions League", "url": "/guia/donde-ver-champions-en-mexico"},
            {"label": "🏆 Copa América", "url": "/guia/donde-ver-copa-america-en-mexico"},
            {"label": "🏆 Copa Libertadores", "url": "/guia/donde-ver-copa-libertadores-en-mexico"},
            {"label": "🏎️ Dónde ver F1", "url": "/liga/f1"},
            {"label": "🏆 Mundial 2026 gratis", "url": "/guia/donde-ver-mundial-2026-gratis"},
            {"label": "📱 Apps para ver futbol", "url": "/guia/mejores-apps-ver-futbol-en-vivo"},
            {"label": "📺 Canales deportivos", "url": "/guia/guia-canales-deportivos-mexico"},
        ],
    },
    "venezuela": {
        "leagues": ["lvbp", "mlb", "champions", "la-liga", "premier-league", "serie-a", "europa-league"],
        "links": [
            {"label": "⚾ Dónde ver LVBP hoy", "url": "/lvbp-hoy"},
            {"label": "⚾ Dónde ver MLB en Venezuela", "url": "/guia/donde-ver-mlb-en-venezuela"},
            {"label": "🏆 Dónde ver Champions League", "url": "/liga/champions"},
            {"label": "⚽ Dónde ver La Liga", "url": "/liga/la-liga"},
            {"label": "⚽ Dónde ver Premier League", "url": "/liga/premier-league"},
        ],
    },
    "republica-dominicana": {
        "leagues": ["lidom", "mlb", "nba", "champions"],
        "links": [
            {"label": "⚾ Dónde ver LIDOM hoy", "url": "/lidom-hoy"},
            {"label": "⚾ Dónde ver MLB en República Dominicana", "url": "/guia/donde-ver-mlb-en-republica-dominicana"},
            {"label": "🏀 Dónde ver NBA", "url": "/liga/nba"},
            {"label": "🏆 Dónde ver Champions League", "url": "/liga/champions"},
        ],
    },
    "panama": {
        "leagues": ["mlb", "nba", "champions", "premier-league"],
        "links": [
            {"label": "⚾ Dónde ver MLB en Panamá", "url": "/guia/donde-ver-mlb-en-panama"},
            {"label": "🏀 Dónde ver NBA", "url": "/liga/nba"},
            {"label": "🏆 Dónde ver Champions League", "url": "/liga/champions"},
            {"label": "⚽ Dónde ver Premier League", "url": "/liga/premier-league"},
        ],
    },
    "estados-unidos": {
        "leagues": ["liga-mx", "nfl", "mlb", "nba", "mls", "champions"],
        "links": [
            {"label": "⚽ Cómo ver TUDN en USA", "url": "/guia/como-ver-tudn-en-usa"},
            {"label": "📺 Cómo ver Azteca 7 en USA", "url": "/guia/como-ver-azteca-7-en-usa"},
            {"label": "⚽ Dónde ver Liga MX", "url": "/guia/donde-ver-liga-mx"},
            {"label": "🏈 NFL hoy", "url": "/liga/nfl"},
            {"label": "⚾ MLB hoy", "url": "/liga/mlb"},
        ],
    },
    "colombia": {
        "leagues": ["champions", "la-liga", "premier-league", "mlb", "nba"],
        "links": [
            {"label": "🏆 Dónde ver Champions League", "url": "/liga/champions"},
            {"label": "⚽ Dónde ver La Liga", "url": "/liga/la-liga"},
            {"label": "⚽ Dónde ver Premier League", "url": "/liga/premier-league"},
        ],
    },
    "argentina": {
        "leagues": ["champions", "la-liga", "premier-league", "serie-a", "nba"],
        "links": [
            {"label": "🏆 Dónde ver Champions League", "url": "/liga/champions"},
            {"label": "⚽ Dónde ver La Liga", "url": "/liga/la-liga"},
            {"label": "⚽ Dónde ver Serie A", "url": "/liga/serie-a"},
        ],
    },
    "espana": {
        "leagues": ["la-liga", "champions", "europa-league", "copa-del-rey",
                    "liga-endesa", "premier-league", "f1", "motogp", "nba", "nfl"],
        "links": [
            {"label": "⚽ Dónde ver LaLiga", "url": "/liga/la-liga"},
            {"label": "🏆 Dónde ver Champions League", "url": "/liga/champions"},
            {"label": "🏀 Dónde ver Liga Endesa", "url": "/liga/liga-endesa"},
            # El enlace más topical que tenemos para ASOBAL: liga española,
            # en la página de España. Sin esto la página seguía huérfana.
            {"label": "🤾 Dónde ver la Liga ASOBAL", "url": "/liga/asobal"},
            {"label": "🏎️ Dónde ver F1", "url": "/liga/f1"},
            {"label": "🏍️ Dónde ver MotoGP", "url": "/liga/motogp"},
            {"label": "🏀 Dónde ver NBA", "url": "/liga/nba"},
            {"label": "🏈 Dónde ver NFL", "url": "/liga/nfl"},
            {"label": "📺 Deporte gratis hoy", "url": "/gratis-hoy"},
        ],
    },
}

_DAYS_ES_FULL = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
_MONTHS_ES_FULL = ["", "enero", "febrero", "marzo", "abril", "mayo", "junio",
                   "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"]


@app.get("/donde-ver-en-{country_slug}", response_class=HTMLResponse)
async def country_page(request: Request, country_slug: str):
    """Country-specific guide — where to watch sports from each country."""
    country = COUNTRY_PAGES.get(country_slug)
    if not country:
        return templates.TemplateResponse(
            request, "404.html", status_code=404,
            context={"message": "País no encontrado."}
        )

    all_games = await get_todays_games()
    today = datetime.now(TZ_MX)

    # Prioritize games by the country's sport interests
    prio = COUNTRY_SPORT_PRIORITY.get(country_slug, {})
    prio_leagues = prio.get("leagues", [])

    def _game_sort_key(g):
        slug = g.get("league_slug", "")
        try:
            rank = prio_leagues.index(slug)
        except ValueError:
            rank = len(prio_leagues) + 1
        return (rank, g.get("date", ""))

    sorted_games = sorted(all_games, key=_game_sort_key) if prio_leagues else all_games

    # Spanish date (server locale is English — never use %A/%B directly)
    today_display = f"{_DAYS_ES_FULL[today.weekday()]} {today.day} de {_MONTHS_ES_FULL[today.month]}, {today.year}"

    return templates.TemplateResponse(
        request, "country.html",
        context={
            "country": country,
            "country_slug": country_slug,
            "games": sorted_games,
            "total_games": len(all_games),
            "today_display": today_display,
            "sport_links": prio.get("links", []),
        },
    )


# ── Matchup Pages (SEO: "donde ver america vs chivas") ──

def _slugify_team(name: str) -> str:
    """Convert team name to URL slug."""
    import unicodedata, re
    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    s = re.sub(r"[^\w\s-]", "", s.lower().strip())
    return re.sub(r"[-\s]+", "-", s)


# Zonas de los países que nos dan clics, para responder "¿a qué hora?".
_FAQ_TZ = [
    ("MX", "America/Mexico_City"), ("VE", "America/Caracas"),
    ("PA", "America/Panama"), ("CO", "America/Bogota"),
    ("DO", "America/Santo_Domingo"), ("ES", "Europe/Madrid"),
    ("US", "America/New_York"),
]


def _build_match_faq(game: dict) -> list[dict]:
    """FAQ de una ficha de partido, armado SOLO con datos de ese partido.

    Por qué existe: en el SERP real de "donde ver cruz azul hoy" lo que hay
    arriba no son resultados, es un resumen de IA y un bloque "Más preguntas"
    con cosas como "¿Dónde ver el partido Monterrey Cruz Azul?". Esas preguntas
    son de enfrentamiento, que es justo lo que esta página responde — pero la
    página no las tenía marcadas en ningún lado.

    Regla, la de siempre: si el canal no viene del dato de ESTE partido, no se
    nombra. Es preferible decir "por confirmar" que inventar un canal.
    """
    home = (game.get("home") or {}).get("name", "")
    away = (game.get("away") or {}).get("name", "")
    if not home or not away or "TBD" in (home, away):
        return []

    lg = game.get("league_name", "")
    vs = f"{home} vs {away}"
    faq = []

    # ── 1. Dónde ver — la pregunta literal del bloque de Google ──
    confirmado = game.get("channels_confirmed", True)
    canales = []
    if confirmado:
        for b in (game.get("broadcasts") or []):
            ch = _nombre_canal(b)
            if ch and ch not in canales:
                canales.append(ch)
    if canales:
        faq.append({
            "q": f"¿Dónde ver {vs}?",
            "a": f"{vs} se transmite por {', '.join(canales[:4])}."
                 + (f" Es partido de {lg}." if lg else "")
        })
    else:
        faq.append({
            "q": f"¿Dónde ver {vs}?",
            "a": f"El canal de {vs} está por confirmar. En DondeVer.app lo publicamos "
                 f"en cuanto la transmisión se anuncia."
        })

    # ── 1b. La misma pregunta, pero como la escribe la gente ──
    #
    # Search Console, 7 días: 29 consultas de béisbol invernal con impresiones
    # y CERO clics — 817 impresiones perdidas. Y están escritas así:
    #
    #   "en que canal estan pasando el juego de magallanes"        147 imp
    #   "donde estan transmitiendo el juego de leones del caracas"  44 imp
    #   "donde puedo ver el juego de las aguilas del zulia"         42 imp
    #
    # Dos diferencias con lo que teníamos. Primero, dicen "el juego de X" en
    # SINGULAR: nombran a su equipo, no el enfrentamiento, porque el rival les
    # da igual. Segundo, usan verbos hablados —"están pasando", "están
    # transmitiendo", "puedo ver"— donde nosotros poníamos el infinitivo seco
    # "¿Dónde ver…?".
    #
    # Esto no es solo de la LVBP: es como se pregunta en toda Latinoamérica,
    # en cualquier deporte. Por eso va aquí, en el FAQ de TODA ficha de
    # partido, y no en un parche para una liga.
    #
    # Va una entrada por equipo, no una por enfrentamiento, para que coincida
    # con quien solo escribió el nombre del suyo.
    if canales:
        _lista = ", ".join(canales[:4])
        for _eq, _rival in ((home, away), (away, home)):
            faq.append({
                "q": f"¿En qué canal están pasando el juego de {_eq}?",
                "a": f"El juego de {_eq} contra {_rival} se transmite por {_lista}."
                     + (f" Es partido de {lg}." if lg else "")
            })

    # ── 1c. "mirar" y "contra": el español de Estados Unidos ──
    #
    # "Dónde MIRAR X CONTRA Y" es calco de "where to watch X vs Y". Nadie en
    # México o Venezuela dice "mirar" un partido; se dice "ver". Suena raro, y
    # por eso casi lo descarto — pero los números dicen otra cosa. Search
    # Console, 1.000 consultas principales de 3 meses:
    #
    #   consultas con "mirar"   183 · 71.658 impresiones · 922 clics · 1,29 %
    #     en posición <= 5       31 ·  5.851              · 226      · 3,86 %
    #     en posición  > 5      152 · 65.807              · 696      · 1,06 %
    #   consultas con "ver"     487 · 85.862              · 2.990    · 3,48 %
    #
    # Son 71.658 impresiones, el 18 % de todo lo medido: no es cola larga. Y la
    # diferencia con "ver" no está en la palabra sino en la POSICIÓN — a
    # igualdad de puesto las dos convierten parecido. La mejor del sitio por
    # clics en esta familia:
    #
    #   "dónde mirar golden state valkyries contra atlanta dream"
    #     63 clics · 623 impresiones · 10,1 % · posición 5,2
    #
    # Va UNA entrada, no tres variantes del mismo texto: la idea es cubrir una
    # forma de preguntar que de verdad existe, no repetir palabras. Y va
    # VISIBLE, en el FAQ que ya se renderiza. Texto oculto —misma letra que el
    # fondo, display:none, 1px— es la categoría de spam que Google penaliza a
    # nivel de SITIO, y con 1,57 M de impresiones eso no se arriesga por una
    # palabra que se puede poner a la vista.
    if canales:
        faq.append({
            "q": f"¿Dónde puedo mirar {home} contra {away}?",
            "a": f"Puedes mirar {home} contra {away} por {', '.join(canales[:4])}. "
                 f"Abajo está el horario convertido a la hora de cada país."
        })

    # ── 2. A qué hora — en la hora de cada país, no solo México ──
    #
    # Ojo con España: un partido de Liga MX a las 4:50 PM de México cae a las
    # 12:50 AM en Madrid, o sea del DÍA SIGUIENTE. Dar solo "12:50 AM" manda al
    # español a prender la tele el día equivocado. Cuando la fecha local no
    # coincide con la de México, la respuesta lleva el día.
    iso = game.get("date", "")
    if iso:
        from zoneinfo import ZoneInfo as _ZI
        try:
            _utc = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
            _dia_mx = _utc.astimezone(_ZI("America/Mexico_City")).date()
        except Exception:
            _utc, _dia_mx = None, None
        horas = []
        for cc, tz in _FAQ_TZ:
            distinto = False
            if _utc is not None:
                try:
                    distinto = _utc.astimezone(_ZI(tz)).date() != _dia_mx
                except Exception:
                    pass
            t = _fmt_local(iso, tz, distinto)
            if t:
                horas.append(f"{COUNTRY_LABELS[cc][0]}, {t}")
        if horas:
            faq.append({
                "q": f"¿A qué hora juega {home} contra {away}?",
                "a": f"{vs} empieza a las {'; '.join(horas)}."
            })

    # ── 3. Gratis — solo si de verdad hay un canal abierto ──
    gratis = [c for c in canales if _is_free_broadcast(c, "MX")]
    if gratis:
        faq.append({
            "q": f"¿Se puede ver {vs} gratis?",
            "a": f"Sí: en México se transmite por {', '.join(gratis)}, que es televisión "
                 f"abierta y no requiere suscripción."
        })

    # ── 4. Canal por país — la mitad de nuestros clics no son de México ──
    cbc = game.get("channels_by_country") or {}
    for cc in ("VE", "PA", "DO", "CO", "ES"):
        chs = cbc.get(cc) or []
        if chs:
            faq.append({
                "q": f"¿Qué canal transmite {vs} en {COUNTRY_LABELS[cc][0]}?",
                "a": f"En {COUNTRY_LABELS[cc][0]} se ve por {', '.join(chs[:3])}."
            })

    # ── 5. Dónde se juega ──
    sede = game.get("venue", "")
    if sede:
        faq.append({"q": f"¿En qué estadio se juega {vs}?", "a": f"{vs} se juega en {sede}."})

    # 8 y no 6: entraron dos preguntas por equipo (la forma hablada) y con el
    # corte anterior se habrían comido la del estadio y la de canal por país.
    return faq[:8]


def _build_team_faq(*, team_name, team_sport, team_league, stats, games,
                    upcoming_games, recent_results, today_date_str) -> list[dict]:
    """Build unique FAQ items from real team data — no boilerplate."""
    faq = []

    # ── 1. Canales — use ACTUAL broadcast data from today's games ──
    channels_today = []
    if games:
        for g in games[:2]:
            for b in g.get("broadcasts", []):
                ch = _nombre_canal(b)
                if ch and ch not in channels_today:
                    channels_today.append(ch)
    if channels_today:
        ch_str = ", ".join(channels_today[:5])
        faq.append({
            "q": f"¿En qué canal pasan a {team_name} hoy?",
            "a": f"Hoy {team_name} se transmite por {ch_str}. "
                 f"Los canales pueden variar según el partido — en DondeVer.app actualizamos esta información en tiempo real."
        })
        # La misma pregunta en la forma hablada que usa la gente. En Search
        # Console estas variantes traen impresiones y CERO clics porque
        # ninguna página nuestra las decía con esas palabras:
        #   "en que canal estan pasando el juego de magallanes"
        #   "donde estan transmitiendo el juego de leones del caracas hoy"
        #   "donde puedo ver el juego de las aguilas del zulia"
        # Cambia el verbo, no el contenido: misma respuesta, mismos canales.
        faq.append({
            "q": f"¿En qué canal están pasando el juego de {team_name}?",
            "a": f"El juego de {team_name} de hoy se transmite por {ch_str}."
        })
        faq.append({
            "q": f"¿Dónde puedo ver el juego de {team_name} hoy?",
            "a": f"Puedes ver el juego de {team_name} hoy por {ch_str}. "
                 f"Arriba está el horario convertido a la hora de tu país."
        })
        # ── Lo que pregunta EE.UU. (Search Console, 28 días, filtro país) ──
        #
        # Dos familias con impresiones y casi ningún clic, las dos en español
        # desde EE.UU., y ninguna de las dos la decíamos en la ficha de equipo:
        #
        #   "a que hora juegan los dodgers hoy y en que canal"  564 imp ·  8 clics
        #   "dónde mirar 76ers contra knicks"                   328 imp ·  0 clics
        #   "dónde mirar knicks contra 76ers"                   147 imp ·  0 clics
        #
        # La primera pide DOS cosas en una frase —hora Y canal— y nosotros las
        # teníamos separadas. La segunda usa "mirar", calco de "to watch", que
        # ya cubrimos en la ficha de partido (ver _build_match_faq, bloque 1c)
        # pero no aquí. Misma respuesta, mismos datos: solo cambia el verbo.
        # Sólo si el partido NO ha terminado. Con un juego ya cerrado esto
        # decía "juega hoy a las 12:00 PM" a las ocho de la noche: futuro para
        # algo que ya pasó. Y no se queda en la página —el FAQ va al JSON-LD—,
        # así que una IA puede citarlo como horario vigente.
        _g0 = games[0] if games else {}
        _vivo_o_por_jugar = (_g0.get("status") or {}).get("state") in ("pre", "in")
        # Zona de la liga, igual que en la rama de "hoy no juega". El 01/12 arreglé
        # SOLO esa otra rama y esta se quedó igual, así que el 02/12, con partido,
        # la misma página decía 7:00 PM VE en el H1 y 5:00 PM aquí. El mismo fallo
        # que yo había señalado, repetido por mí en el arreglo. format_mx_time
        # acepta `tz` desde el principio; bastaba con pasárselo.
        _tz_liga_hoy, _, _tz_lbl_hoy = _tz_de_liga(team_league)
        _hora = format_mx_time(_g0.get("date", ""), tz=_tz_liga_hoy) if _vivo_o_por_jugar else ""
        if _hora:
            # Los canales de ESTE partido, no los de los dos de hoy: con
            # doblete, ch_str mezcla los del segundo juego con la hora del
            # primero y la frase queda falsa sin que lo parezca.
            _ch0 = []
            for _b in (_g0.get("broadcasts") or []):
                _c = _nombre_canal(_b)
                if _c and _c not in _ch0:
                    _ch0.append(_c)
            _ch0_str = ", ".join(_ch0[:5]) or ch_str
            faq.append({
                "q": f"¿A qué hora juegan {team_name} hoy y en qué canal?",
                "a": f"{team_name} juega hoy a las {_hora} ({_tz_lbl_hoy}) y se "
                     f"transmite por {_ch0_str}. Arriba está el horario convertido "
                     f"a la hora de tu país."
            })
        faq.append({
            "q": f"¿Dónde puedo mirar a {team_name}?",
            "a": f"Puedes mirar a {team_name} por {ch_str}."
                 + (f" Hoy juegan a las {_hora}, {_tz_lbl_hoy}." if _hora else "")
        })
    else:
        faq.append({
            "q": f"¿En qué canal transmiten los partidos de {team_name}?",
            "a": f"Hoy {today_date_str} no hay partidos de {team_name} programados. "
                 f"Los partidos de {team_league} se transmiten en distintos canales según el país — "
                 f"consulta esta página el día del juego para ver el canal exacto."
        })
        # ── La familia "programación de {equipo}" ──
        #
        # Search Console, EE.UU., 28 días. Cuatro consultas, CERO clics las
        # cuatro, posición ~10:
        #
        #   "programación de cleveland guardians"  717 imp · 0 clics · pos 10,0
        #   "programación de san diego padres"     512 imp · 0 clics · pos 10,4
        #   "programación de timberwolves"         273 imp · 0 clics · pos 10,5
        #   "programación de tampa bay rays"       231 imp · 0 clics · pos 10,4
        #
        # Esa gente NO pregunta por hoy: pide el calendario. El <title> ya lo
        # dice desde el 26/10 ("Programación de ... : vuelven el 19 de febrero",
        # commit c3f2f69) pero el FAQ seguía contestando solo "hoy no juegan",
        # que es el final de la respuesta, no la respuesta.
        #
        # Esta rama cubre tanto off-season como un día suelto sin partido, así
        # que el texto no afirma que la temporada terminó: dice lo único que se
        # sabe con certeza aquí —cuándo es el próximo— y solo cuando lo hay.
        # OJO con las claves: upcoming_games NO trae `date_str` ni `fecha`.
        # Lo que devuelve sports_api (línea ~4558) es id/home/away/date/
        # channels. Lo di por supuesto al escribir esto y el bloque se habría
        # caído SIEMPRE al texto genérico sin dar ningún error: un fallo mudo.
        _p = (upcoming_games or [None])[0]
        _fecha_prox = _rival_prox = ""
        # La zona horaria de la liga, no la de México. format_mx_day_time ya
        # acepta `tz` —y su docstring dice que ese parámetro existe POR la LVBP
        # y la FUTVE— pero esta llamada no se lo pasaba. Resultado visto en
        # producción el 01/12/2026 en /equipo/navegantes-del-magallanes: el
        # hero y el calendario decían "Miércoles 2 · 7:00 PM (hora de
        # Venezuela)" y este FAQ, en la MISMA página, decía "Miércoles 2 ·
        # 5:00 PM". Es el mismo bug de la tarea #425, que se arregló en el
        # título y el H1 y se quedó a medias aquí. Y este texto va al JSON-LD,
        # así que la hora equivocada es la que puede acabar en el buscador.
        _tz_liga, _, _tz_lbl = _tz_de_liga(team_league)
        if isinstance(_p, dict):
            _fecha_prox = format_mx_day_time(_p.get("date", ""), tz=_tz_liga) or ""
            # El rival sale de comparar el nombre del equipo con el local. Con
            # el nombre LARGO casa; con el corto no, y entonces devolvía el
            # propio equipo: "El próximo partido de Guardians es el 19 feb
            # ante Cleveland Guardians". Comprobado. La comparación es por
            # contención en los dos sentidos, y si aun así el rival resulta
            # ser el mismo equipo, se omite la cláusula en vez de escribir un
            # disparate: el FAQ va también al JSON-LD.
            _h, _a = (_p.get("home") or ""), (_p.get("away") or "")
            _tn = team_name.lower()

            def _es_el_mismo(n: str) -> bool:
                n = (n or "").lower()
                return bool(n) and (n in _tn or _tn in n)

            _rival_prox = _a if _es_el_mismo(_h) else _h
            if _es_el_mismo(_rival_prox):
                _rival_prox = ""
        if _fecha_prox:
            faq.append({
                "q": f"¿Cuál es la programación de {team_name}?",
                "a": f"El próximo partido de {team_name} es el {_fecha_prox} ({_tz_lbl})"
                     + (f" ante {_rival_prox}" if _rival_prox else "") + ". "
                     f"Arriba está el calendario completo con rival, fecha y el "
                     f"canal de cada partido en cuanto se confirma."
            })
        else:
            faq.append({
                "q": f"¿Cuál es la programación de {team_name}?",
                "a": f"Arriba está el calendario de {team_name} con el rival y la "
                     f"fecha de cada partido. El canal se publica en cuanto la "
                     f"transmisión está confirmada; no lo damos por supuesto."
            })
        # Mismo hueco que arriba, con el verbo de EE.UU.
        faq.append({
            "q": f"¿Dónde puedo mirar a {team_name}?",
            "a": f"Hoy {today_date_str} {team_name} no juega. Cuando vuelva a "
                 f"haber partido, el canal confirmado aparece en esta misma "
                 f"página, junto al horario en la hora de tu país."
        })

    # ── 2. Record/posición — use standings data ──
    if stats:
        record = stats.get("record", "")
        pos = stats.get("position", "")
        wins = stats.get("wins", 0)
        losses = stats.get("losses", 0)
        sport_type = stats.get("sport_type", "")
        if sport_type == "soccer":
            pts = stats.get("points", "")
            gd = stats.get("goal_diff", "")
            # `pos` viene vacío cuando la tabla no trae posición (pasa seguido
            # en ligas que no son de ESPN). Interpolarlo a ciegas producía
            # "está en la posición # de MLB" — un gato suelto en medio de la
            # frase. Y esto no se queda en la página: el FAQ va también al
            # JSON-LD, así que una IA puede citar "posición #" tal cual.
            answer = (f"{team_name} está en la posición #{pos} de {team_league}"
                      if pos else f"{team_name} juega en {team_league}")
            if record:
                answer += f" con récord {record}"
            if pts:
                answer += f" ({pts} puntos"
                if gd:
                    answer += f", diferencia de goles {gd}"
                answer += ")"
            answer += ". Estos datos se actualizan automáticamente después de cada jornada."
            faq.append({"q": f"¿Cómo va {team_name} en la tabla de {team_league}?", "a": answer})
        elif record:
            # Mismo caso que arriba: sin posición quedaba "(posición # en MLB)".
            # Comprobado hoy en producción en la página de Dodgers.
            answer = (f"{team_name} tiene récord de {record} (posición #{pos} en {team_league})"
                      if pos else f"{team_name} tiene récord de {record} en {team_league}")
            if wins or losses:
                answer += f" — {wins} victorias y {losses} derrotas"
            answer += ". Las estadísticas se actualizan después de cada juego."
            faq.append({"q": f"¿Cuál es el récord de {team_name} esta temporada?", "a": answer})

    # ── 3. Próximo partido — use upcoming_games ──
    if upcoming_games:
        nxt = upcoming_games[0]
        opp = nxt["away"] if team_name.lower() in nxt["home"].lower() else nxt["home"]
        venue = "local" if team_name.lower() in nxt["home"].lower() else "visitante"
        faq.append({
            "q": f"¿Cuándo es el próximo partido de {team_name}?",
            "a": f"El próximo juego de {team_name} es contra {opp} como {venue}. "
                 f"Consulta la sección de próximos partidos arriba para ver la fecha, hora y canal exactos."
        })
    elif games:
        faq.append({
            "q": f"¿A qué hora juega {team_name} hoy?",
            "a": f"{team_name} tiene {len(games)} partido{'s' if len(games) > 1 else ''} hoy. "
                 f"Revisa los horarios arriba — se muestran en tu hora local automáticamente."
        })

    # ── 4. Últimos resultados — use recent_results ──
    if recent_results:
        last = recent_results[0]
        score = f"{last['home']} {last.get('home_score', '?')} - {last.get('away_score', '?')} {last['away']}"
        streak_w = sum(1 for r in recent_results if _team_won(r, team_name))
        streak_l = sum(1 for r in recent_results if _team_lost(r, team_name))
        form_str = f"{streak_w}G {len(recent_results) - streak_w - streak_l}E {streak_l}P"
        faq.append({
            "q": f"¿Cómo le fue a {team_name} en su último partido?",
            "a": f"El resultado más reciente fue {score}. "
                 f"{'En su último partido' if len(recent_results) == 1 else f'En sus últimos {len(recent_results)} partidos'}: {form_str}."
        })

    # ── 5. Streaming gratis — sport-specific with real platforms ──
    if team_sport == "futbol":
        if "Liga MX" in team_league:
            answer = (f"Algunos partidos de {team_name} se transmiten en TV abierta por Canal 5 o Azteca 7, "
                      f"dependiendo de los derechos del equipo local. ViX ofrece partidos selectos en su versión gratuita. "
                      f"En USA, Univision transmite algunos juegos sin costo.")
        elif "Premier" in team_league or "Champions" in team_league:
            answer = (f"La {team_league} no suele tener transmisiones gratuitas en México. "
                      f"Puedes verla por ESPN (con suscripción de TV de paga) o Paramount+. "
                      f"Algunos partidos se transmiten en abierto en temporadas especiales.")
        elif any(x in team_league for x in ["Argentina", "Colombia", "Ecuador", "Chile", "Perú"]):
            answer = (f"Los partidos de {team_league} se transmiten localmente por TV de paga. "
                      f"En streaming puedes verlos por ESPN, TNT Sports o las plataformas locales de cada país.")
        else:
            answer = (f"La disponibilidad gratuita de {team_league} varía por país. "
                      f"Consulta esta página el día del partido para ver las opciones de transmisión disponibles.")
    elif team_sport == "beisbol":
        # Esta respuesta le ofrecía MLB.TV, Apple TV+ y el "Free Game of the Day"
        # a los 69 equipos de béisbol del sitio. 39 de ellos no son de MLB: son de
        # la LMB, la LMP, la LVBP y la LIDOM. Visto en producción el 01/12/2026 en
        # /equipo/navegantes-del-magallanes, que es la ficha de la LVBP con más
        # impresiones: le decía a un venezolano que viera a Magallanes por MLB.TV.
        # Va en el FAQ con schema, que es justo lo que Google puede mostrar como
        # respuesta, así que era una afirmación falsa de canal publicada y marcada.
        if team_league == "MLB":
            answer = (f"MLB.TV y Apple TV+ ocasionalmente ofrecen juegos gratuitos de {team_name}. "
                      f"En TV de paga, ESPN transmite juegos selectos. El 'Free Game of the Day' de MLB.TV "
                      f"rota entre diferentes equipos.")
        else:
            # Sin nombrar canal: los confirmados de cada partido ya están arriba en
            # la propia página, y nombrarlos aquí es repetir sin saber si siguen
            # valiendo. Mejor decir lo que sabemos y señalar dónde está el dato.
            answer = (f"Depende del partido y del país: los canales de la {team_league} cambian "
                      f"entre jornadas y entre mercados. En la sección de partidos de arriba "
                      f"aparece el canal confirmado de cada juego de {team_name}, y cuando todavía "
                      f"no hay uno confirmado para tu país lo decimos en vez de suponerlo.")
    elif team_sport == "basketball":
        # El básquet del sitio ya NO es sólo la NBA: están la LNBP mexicana, la
        # Liga Endesa, la Liga Femenina y, desde el 22/11/2026, los 18 equipos
        # de Primera FEB. Esta respuesta hablaba de ABC y de NBA League Pass
        # para todos ellos, así que a un aficionado del CB Tizona en Burgos le
        # ofrecía un pase de la NBA. Visto al probar los equipos nuevos.
        if team_league in ("NBA", "WNBA"):
            answer = (f"Juegos selectos de {team_name} se transmiten por ABC en USA (gratis con antena). "
                      f"NBA League Pass ofrece prueba gratuita al inicio de temporada. "
                      f"En México, ESPN transmite partidos selectos con suscripción de TV de paga.")
        elif team_league == "Liga Endesa":
            answer = (f"Sí hay partidos de {team_league} en abierto: Teledeporte pasa uno por jornada, "
                      f"y las autonómicas (TV3, TVG, Aragón TV, EITB) otro los domingos por la mañana. "
                      f"El resto de la competición va por DAZN y Movistar Plus+, con suscripción.")
        elif team_league in ("Primera FEB", "Liga Femenina"):
            answer = (f"La {team_league} se ve en su plataforma oficial de la FEB, donde crear la cuenta "
                      f"es gratis y parte del contenido va con suscripción. No nos consta emisión en "
                      f"abierto de esta categoría; si la hubiera, lo diremos aquí en cuanto se confirme.")
        else:
            answer = (f"La disponibilidad gratuita de {team_league} varía por país y por jornada. "
                      f"Consulta esta página el día del partido: mostramos el canal confirmado de cada "
                      f"juego y marcamos cuáles van en TV abierta.")
    elif team_sport == "futbol americano":
        answer = (f"En México, Canal 5 y Azteca 7 transmiten juegos de NFL cada semana en abierto. "
                  f"En USA, CBS, Fox y NBC transmiten juegos gratis con antena. "
                  f"Amazon Prime tiene Thursday Night Football (requiere suscripción).")
    else:
        answer = f"Consulta DondeVer.app el día del partido para ver las opciones de transmisión de {team_name}."
    # La pregunta que más convierte del sitio, respondida en genérico.
    #
    # Esta entrada existía desde hace meses y siempre contestaba lo mismo —"en
    # Liga MX algunos partidos van por Canal 5 o Azteca 7"—, aunque ese día
    # supiéramos el canal exacto del partido de hoy. Y es justo la intención
    # que mejor rinde: las consultas con "gratis" van al 10,2 % de CTR contra
    # el 2,0 % del sitio (Search Console, 28 días al 22/11/2026).
    #
    # Si hoy hay partido y su canal pasa _is_free_broadcast, se responde con
    # el dato real ANTES del texto general. Si no, no se toca nada: la
    # respuesta genérica sigue siendo la correcta y no se afirma que algo sea
    # gratis sin tener el canal confirmado.
    _pais_faq = _tz_de_liga(team_league or "")[1]
    _hoy_gratis = []
    for _g in (games or []):
        if (_g.get("status") or {}).get("state") not in ("pre", "in"):
            continue
        if not _g.get("channels_confirmed", True):
            continue
        for _b in (_g.get("broadcasts") or []):
            _c = _nombre_canal(_b)
            if _c and _is_free_broadcast(_c, _pais_faq) and _c not in _hoy_gratis:
                _hoy_gratis.append(_c)
    if _hoy_gratis:
        _lista = " y ".join(_hoy_gratis[:2])
        # SUSTITUYE la respuesta general, no se le antepone. Al anteponerla el
        # 02/12/2026 salía esto en /equipo/navegantes-del-magallanes: "Hoy sí: el
        # partido se transmite GRATIS por Meridiano TV y Televen, en TV abierta y
        # sin suscripción. Depende del partido y del país: los canales de la LVBP
        # cambian entre jornadas y entre mercados." Dos frases seguidas que se
        # contradicen. Cuando hay un canal gratis CONFIRMADO para hoy, el dato
        # concreto es la respuesta; la coletilla general sobra y resta.
        answer = (f"Hoy sí: el partido de {team_name} se transmite GRATIS por {_lista}, "
                  f"en TV abierta y sin suscripción. El canal cambia de un partido a "
                  f"otro, así que la sección de partidos de arriba lleva el confirmado "
                  f"de cada juego.")
    faq.append({"q": f"¿Cómo ver a {team_name} en vivo gratis?", "a": answer})

    # ── 6. Liga-specific bonus question ──
    if team_sport == "futbol" and "Liga MX" in team_league:
        faq.append({
            "q": f"¿Qué necesita {team_name} para calificar a liguilla?",
            "a": f"La calificación a liguilla depende de la posición en la tabla general. "
                 f"Los primeros 4 clasifican directo a cuartos de final, del 5° al 12° van a Play-In. "
                 f"Consulta la posición actual de {team_name} en la tabla arriba."
        })
    elif team_sport == "beisbol":
        # La pregunta misma era falsa fuera de MLB: la LVBP tiene 8 equipos y la
        # LIDOM 6, en tabla única, sin divisiones. Preguntar "¿en qué división?"
        # y responder con el formato de MLB es inventar dos veces. No se sustituye
        # por el formato de cada liga invernal porque no lo tengo verificado;
        # se pregunta lo que la propia página SÍ puede responder: la tabla.
        if team_league == "MLB":
            faq.append({
                "q": f"¿Qué posición tiene {team_name} en su división?",
                "a": f"En MLB, cada división tiene 5 equipos y los ganadores de cada una clasifican a postemporada. "
                     f"También hay 3 Wild Cards por liga. Consulta las estadísticas de {team_name} arriba para ver su posición actual."
            })
        else:
            faq.append({
                "q": f"¿En qué puesto va {team_name} en la {team_league}?",
                "a": f"La tabla de posiciones de la {team_league} está más arriba en esta página, "
                     f"con los partidos jugados, ganados y perdidos de {team_name} y de todos los "
                     f"equipos de la liga. Se actualiza cada hora."
            })
    elif team_sport == "basketball":
        faq.append({
            "q": f"¿{team_name} va a Playoffs?",
            "a": f"En la NBA, los primeros 6 de cada conferencia clasifican directo a Playoffs, "
                 f"y del 7° al 10° van al Play-In Tournament. Consulta el récord actual de {team_name} arriba."
        })

    return faq


def _team_won(result: dict, team_name: str) -> bool:
    """Check if team won a recent result."""
    tn = team_name.lower()
    hs = result.get("home_score", 0)
    as_ = result.get("away_score", 0)
    try:
        hs, as_ = int(hs), int(as_)
    except (ValueError, TypeError):
        return False
    if tn in result.get("home", "").lower():
        return hs > as_
    elif tn in result.get("away", "").lower():
        return as_ > hs
    return False


def _team_lost(result: dict, team_name: str) -> bool:
    """Check if team lost a recent result."""
    tn = team_name.lower()
    hs = result.get("home_score", 0)
    as_ = result.get("away_score", 0)
    try:
        hs, as_ = int(hs), int(as_)
    except (ValueError, TypeError):
        return False
    if tn in result.get("home", "").lower():
        return hs < as_
    elif tn in result.get("away", "").lower():
        return as_ < hs
    return False


def _quick_prediction_from_odds(game: dict) -> dict | None:
    """
    Fast prediction from odds only — no API calls, no standings.
    Used on homepage cards to show '🤖 Houston 63% favorito'.
    """
    odds = game.get("odds")
    if not odds:
        return None
    h_str = odds.get("home_odds", "")
    a_str = odds.get("away_odds", "")
    d_str = odds.get("draw_odds", "")
    if not h_str or not a_str:
        return None
    try:
        h_num = int(str(h_str).replace("+", ""))
        a_num = int(str(a_str).replace("+", ""))
    except (ValueError, TypeError):
        return None
    # Implied probability from American odds (include draw when present)
    h_prob = abs(h_num) / (abs(h_num) + 100) if h_num < 0 else 100 / (h_num + 100)
    a_prob = abs(a_num) / (abs(a_num) + 100) if a_num < 0 else 100 / (a_num + 100)
    d_prob = 0.0
    if d_str:
        try:
            d_num = int(str(d_str).replace("+", ""))
            d_prob = abs(d_num) / (abs(d_num) + 100) if d_num < 0 else 100 / (d_num + 100)
        except (ValueError, TypeError):
            pass
    total = h_prob + a_prob + d_prob
    if total == 0:
        return None
    h_prob /= total
    a_prob /= total
    if h_prob >= a_prob:
        pick, prob, pick_odds = game["home"]["name"], int(h_prob * 100), h_str
        underdog, dog_odds = game["away"]["name"], a_str
    else:
        pick, prob, pick_odds = game["away"]["name"], int(a_prob * 100), a_str
        underdog, dog_odds = game["home"]["name"], h_str
    # Value detection: underdog with positive odds
    value = None
    try:
        dog_num = int(str(dog_odds).replace("+", ""))
        if dog_num > 0 and dog_num >= 140:
            value = {"team": underdog, "odds": dog_odds}
    except (ValueError, TypeError):
        pass
    return {
        "pick": pick,
        "prob": prob,
        "pick_odds": pick_odds,
        "underdog": underdog,
        "dog_odds": dog_odds,
        "value": value,
    }


def generate_match_preview(game: dict) -> dict | None:
    """
    Generate an editorial-style match preview from available data (odds, prediction).
    No extra API calls — uses only what's already attached to the game dict.
    Returns {"snippet": "...", "full": "...", "tone": "neutral|exciting|rivalry"}
    """
    home = game["home"]["name"]
    away = game["away"]["name"]
    league = game.get("league_name", "")
    prediction = game.get("prediction")
    odds = game.get("odds")
    sport = game.get("sport", "soccer")
    broadcasts = game.get("broadcasts", [])

    if not odds and not prediction:
        return None

    snippet_parts = []
    full_parts = []
    tone = "neutral"

    # Determine favorite and underdog
    fav = prediction["pick"] if prediction else None
    prob = prediction["prob"] if prediction else None
    underdog = prediction["underdog"] if prediction else None
    value = prediction.get("value") if prediction else None

    # ── Snippet (portada) ──
    # Quien llega busca canal y hora, no momios. El snippet de la tarjeta ya no
    # muestra probabilidad implícita ni apuesta de valor; ese análisis vive en
    # /partido/ (full_parts), donde el usuario sí pidió el detalle del partido.
    if fav and prob and prob < 55:
        snippet_parts.append("Partido parejo")
        tone = "exciting"

    snippet = " | ".join(snippet_parts)

    # ── Full preview (for /partido/ page) ──
    # Opening line
    sport_verb = {
        "soccer": "se enfrentan",
        "baseball": "chocan en el diamante",
        "basketball": "se miden en la duela",
        "football": "se enfrentan en el emparrillado",
        "college-football": "se enfrentan en el emparrillado",
        "hockey": "chocan en el hielo",
    }.get(sport, "se enfrentan")

    full_parts.append(
        f"{home} y {away} {sport_verb} en jornada de {league}."
    )

    # Odds analysis paragraph
    if fav and prob:
        if prob >= 70:
            full_parts.append(
                f"Las casas de apuestas dan como claro favorito a {fav} con un "
                f"{prob}% de probabilidad implícita."
            )
        elif prob >= 55:
            full_parts.append(
                f"Según las cuotas, {fav} parte con ligera ventaja ({prob}% de "
                f"probabilidad implícita), aunque {underdog} tiene opciones reales."
            )
        else:
            full_parts.append(
                f"Las cuotas reflejan un encuentro muy parejo — {fav} tiene apenas "
                f"un {prob}% de probabilidad implícita. Cualquiera puede ganar."
            )

    # Value bet angle
    if value:
        full_parts.append(
            f"Apuesta de valor: {value['team']} paga {value['odds']} — una cuota "
            f"atractiva si crees en la sorpresa."
        )

    # Channel info
    if broadcasts:
        ch_names = [c for c in (_nombre_canal(b) for b in broadcasts[:3]) if c]
        if ch_names:
            full_parts.append(
                f"El partido se transmite por {', '.join(ch_names)}."
            )

    # Sin análisis real (solo la frase genérica de apertura y/o el canal) no hay
    # nada que justifique un bloque titulado "Análisis": mejor no mostrarlo.
    # full_parts[0] siempre es "X y Y se enfrentan…", así que exigimos algo más.
    if len(full_parts) < 3:
        full_parts = []

    return {
        "snippet": snippet,
        "full": " ".join(full_parts),
        "tone": tone,
    }


def _build_matchup_context(game, home_stats, away_stats, prediction, summary):
    """Build a 1-2 line narrative about why this game matters."""
    home_left = game.get("sport", "") in ("soccer", "boxing", "mma")
    first = game["home"]["name"] if home_left else game["away"]["name"]
    second = game["away"]["name"] if home_left else game["home"]["name"]
    league = game.get("league_name", "")
    parts = []

    # Standings-based context
    for stats, team in [(home_stats, game["home"]["name"]), (away_stats, game["away"]["name"])]:
        record = stats.get("record", "")
        standing = stats.get("standing", "")
        if standing and "1" in str(standing)[:2]:
            parts.append(f"{team} llega como lider")
        elif record:
            parts.append(f"{team} ({record})")

    # Streak context from prediction
    if prediction:
        reason = prediction.get("reason", "")
        if "racha" in reason.lower():
            parts.append(reason.split("|")[0].strip())

    # H2H context
    h2h = summary.get("seasonseries", [])
    if h2h:
        for series in h2h:
            events = series.get("events", [])
            if events:
                parts.append(f"{len(events)} enfrentamientos esta temporada")
                break

    if not parts:
        parts.append(f"Partido de {league}")

    return " — ".join(parts[:2]) + "."


@app.get("/donde-ver/{matchup_slug}", response_class=HTMLResponse)
async def matchup_page(request: Request, matchup_slug: str):
    """
    SEO matchup page: /donde-ver/america-vs-chivas
    Finds today's game matching the team names in the slug and renders it.
    """
    parts = matchup_slug.split("-vs-")
    if len(parts) != 2:
        return templates.TemplateResponse(
            request, "404.html", status_code=404,
            context={"message": "Formato invalido. Usa /donde-ver/equipo1-vs-equipo2"}
        )

    slug_a, slug_b = parts[0].strip(), parts[1].strip()
    all_games = await get_todays_games()

    # Find the matching game
    matched_game = None
    for g in all_games:
        home_slug = _slugify_team(g["home"]["name"])
        away_slug = _slugify_team(g["away"]["name"])
        # Match in either order
        if (slug_a in home_slug and slug_b in away_slug) or \
           (slug_b in home_slug and slug_a in away_slug) or \
           (slug_a in away_slug and slug_b in home_slug) or \
           (slug_b in away_slug and slug_a in home_slug):
            matched_game = g
            break

    if not matched_game:
        # Try fuzzy: check if any word matches
        for g in all_games:
            h = _slugify_team(g["home"]["name"])
            a = _slugify_team(g["away"]["name"])
            a_in = any(w in h or w in a for w in slug_a.split("-") if len(w) > 3)
            b_in = any(w in h or w in a for w in slug_b.split("-") if len(w) > 3)
            if a_in and b_in:
                matched_game = g
                break

    if not matched_game:
        # Redirect to team page instead of 404 — preserves SEO value
        # Try to find a matching team page for slug_a or slug_b
        for s in (slug_a, slug_b):
            if s in POPULAR_TEAMS:
                return RedirectResponse(url=f"/equipo/{s}", status_code=302)
            # Check TEAM_ALIASES for partial match
            for alias, _search in TEAM_ALIASES.items():
                if s in alias or alias in s:
                    team_slug_match = alias.replace(" ", "-")
                    if team_slug_match in POPULAR_TEAMS:
                        return RedirectResponse(url=f"/equipo/{team_slug_match}", status_code=302)
                    break
        # Fallback: redirect to homepage
        return RedirectResponse(url="/", status_code=302)

    # Fetch odds for the game
    odds = None
    league_slug = matched_game.get("league_slug", "")
    if matched_game["status"]["state"] == "pre":
        try:
            odds_list = await fetch_odds(league_slug)
            odds = match_odds_to_game(matched_game, odds_list)
        except Exception:
            pass

    # ── Enriched data: team stats, ESPN summary, AI prediction ──
    home_slug = _team_name_to_slug(matched_game["home"]["name"])
    away_slug = _team_name_to_slug(matched_game["away"]["name"])

    home_stats = {}
    away_stats = {}
    try:
        if home_slug:
            home_stats = await get_team_stats(home_slug)
        if away_slug:
            away_stats = await get_team_stats(away_slug)
    except Exception:
        pass

    # ESPN event summary (H2H, rosters, standings)
    summary = {}
    try:
        sport = matched_game.get("sport", "")
        league_info = ALL_LEAGUES.get(league_slug)
        espn_league = league_info[1] if isinstance(league_info, tuple) else league_slug
        event_id = matched_game.get("id", "")
        if sport and espn_league and event_id:
            summary = await fetch_espn_event_summary(sport, espn_league, event_id)
    except Exception:
        pass

    # AI prediction using stat tip engine
    prediction = None
    try:
        from send_whatsapp_daily import _generate_stat_tip, _find_team_in_standings
        from send_whatsapp_daily import fetch_standings, LEAGUE_ESPN_MAP
        standings = []
        espn_info = LEAGUE_ESPN_MAP.get(league_slug)
        if espn_info:
            s_sport, s_league = espn_info
            standings = await fetch_standings(s_sport, s_league)
        prediction = await _generate_stat_tip(matched_game, odds, standings)
    except Exception as e:
        logger.warning(f"Prediction failed for matchup {matchup_slug}: {e}")

    # Context narrative — 1-2 lines about why this game matters
    context_narrative = _build_matchup_context(
        matched_game, home_stats, away_stats, prediction, summary
    )

    return templates.TemplateResponse(
        request, "matchup.html",
        context={
            "game": matched_game,
            "odds": odds,
            "matchup_slug": matchup_slug,
            "home_slug": home_slug,
            "away_slug": away_slug,
            "home_stats": home_stats,
            "away_stats": away_stats,
            "summary": summary,
            "prediction": prediction,
            "context_narrative": context_narrative,
        },
    )


# ── Streaming Comparator ────────────────────────────────

@app.get("/streaming", response_class=HTMLResponse)
async def streaming_page(request: Request):
    return templates.TemplateResponse(request, "streaming.html")


# ── Team Pages ──────────────────────────────────────────

# Enriquecimiento SEO de equipos: 'sport' (etiqueta en español que usan el FAQ
# y las ramas de NFL) y 'aka' (sinónimos de búsqueda).
#
# OJO: esto NO reemplaza a POPULAR_TEAMS de config.py. Antes se llamaba
# POPULAR_TEAMS y, al declararse aquí, sombreaba el import de la línea 21 con
# una copia vieja de 129 equipos. Resultado: /liga/nhl enlazaba 11 equipos en
# vez de 32 y /liga/lmp ninguno, porque las rutas leían esta copia y no la
# config. Ahora se fusiona sobre la config, que es la lista canónica.
_TEAM_SEO_EXTRA = {
    # Liga MX
    "chivas": {"name": "Guadalajara (Chivas)", "sport": "futbol", "league": "Liga MX", "aka": "Chivas, Guadalajara, Rebaño Sagrado"},
    "america": {"name": "Club América", "sport": "futbol", "league": "Liga MX", "aka": "América, Águilas, Club America"},
    "cruz-azul": {"name": "Cruz Azul", "sport": "futbol", "league": "Liga MX", "aka": "Cruz Azul, La Máquina, Cementeros"},
    "pumas": {"name": "Pumas UNAM", "sport": "futbol", "league": "Liga MX", "aka": "Pumas, UNAM, Auriazules"},
    "tigres": {"name": "Tigres UANL", "sport": "futbol", "league": "Liga MX", "aka": "Tigres, UANL, Tigres de Monterrey"},
    "monterrey": {"name": "Monterrey", "sport": "futbol", "league": "Liga MX", "aka": "Rayados, Monterrey, Rayados de Monterrey"},
    "toluca": {"name": "Toluca", "sport": "futbol", "league": "Liga MX", "aka": "Toluca, Diablos Rojos, Choriceros"},
    "santos": {"name": "Santos Laguna", "sport": "futbol", "league": "Liga MX", "aka": "Santos Laguna, Guerreros"},
    "leon": {"name": "León", "sport": "futbol", "league": "Liga MX", "aka": "León, Club León, La Fiera"},
    "pachuca": {"name": "Pachuca", "sport": "futbol", "league": "Liga MX", "aka": "Pachuca, Tuzos"},
    "atlas": {"name": "Atlas", "sport": "futbol", "league": "Liga MX", "aka": "Atlas, Zorros, Rojinegros"},
    "necaxa": {"name": "Necaxa", "sport": "futbol", "league": "Liga MX", "aka": "Necaxa, Rayos"},
    "puebla": {"name": "Puebla", "sport": "futbol", "league": "Liga MX", "aka": "Puebla, La Franja, Camoteros"},
    "queretaro": {"name": "Querétaro", "sport": "futbol", "league": "Liga MX", "aka": "Querétaro, Gallos Blancos"},
    # 31/10/2026: el Atlante sustituye al Mazatlán FC (compró la franquicia,
    # El Informador 16/07/2026). No se pone "Mazatlán" en el aka para no
    # chocar con los Venados de Mazatlán de la LMP.
    "atlante": {"name": "Atlante", "sport": "futbol", "league": "Liga MX", "aka": "Atlante, Potros de Hierro, Potros"},
    "tijuana": {"name": "Club Tijuana", "sport": "futbol", "league": "Liga MX", "aka": "Tijuana, Xolos, Xoloitzcuintles"},
    "juarez": {"name": "FC Juárez", "sport": "futbol", "league": "Liga MX", "aka": "Juárez, Bravos"},
    # Europa
    "real-madrid": {"name": "Real Madrid", "sport": "futbol", "league": "La Liga", "aka": "Real Madrid, Merengues"},
    "barcelona": {"name": "FC Barcelona", "sport": "futbol", "league": "La Liga", "aka": "Barcelona, Barça, Blaugrana"},
    "liverpool": {"name": "Liverpool FC", "sport": "futbol", "league": "Premier League", "aka": "Liverpool, Reds"},
    "manchester-city": {"name": "Manchester City", "sport": "futbol", "league": "Premier League", "aka": "Man City, Citizens"},
    "manchester-united": {"name": "Manchester United", "sport": "futbol", "league": "Premier League", "aka": "Man United, Red Devils"},
    "arsenal": {"name": "Arsenal", "sport": "futbol", "league": "Premier League", "aka": "Arsenal, Gunners"},
    "chelsea": {"name": "Chelsea", "sport": "futbol", "league": "Premier League", "aka": "Chelsea, Blues"},
    "psg": {"name": "Paris Saint-Germain", "sport": "futbol", "league": "Ligue 1", "aka": "PSG, Paris"},
    "bayern": {"name": "Bayern Munich", "sport": "futbol", "league": "Bundesliga", "aka": "Bayern, Bayern München"},
    "juventus": {"name": "Juventus", "sport": "futbol", "league": "Serie A", "aka": "Juventus, Juve, Vecchia Signora"},
    "inter-milan": {"name": "Inter de Milán", "sport": "futbol", "league": "Serie A", "aka": "Inter, Nerazzurri"},
    # MLS
    "lafc": {"name": "Los Angeles FC", "sport": "futbol", "league": "MLS", "aka": "LAFC, Los Angeles FC"},
    "la-galaxy": {"name": "LA Galaxy", "sport": "futbol", "league": "MLS", "aka": "Galaxy, LA Galaxy"},
    "inter-miami": {"name": "Inter Miami CF", "sport": "futbol", "league": "MLS", "aka": "Inter Miami, Miami CF, Messi Miami"},
    "austin-fc": {"name": "Austin FC", "sport": "futbol", "league": "MLS", "aka": "Austin FC, Austin"},
    "houston-dynamo": {"name": "Houston Dynamo FC", "sport": "futbol", "league": "MLS", "aka": "Dynamo, Houston Dynamo"},
    "fc-dallas": {"name": "FC Dallas", "sport": "futbol", "league": "MLS", "aka": "FC Dallas, Dallas FC"},
    # Europa extra
    "atletico-madrid": {"name": "Atlético de Madrid", "sport": "futbol", "league": "La Liga", "aka": "Atlético, Atleti, Colchoneros"},
    "ac-milan": {"name": "AC Milan", "sport": "futbol", "league": "Serie A", "aka": "Milan, AC Milan, Rossoneri"},
    "napoli": {"name": "SSC Napoli", "sport": "futbol", "league": "Serie A", "aka": "Napoli, Nápoles"},
    "borussia-dortmund": {"name": "Borussia Dortmund", "sport": "futbol", "league": "Bundesliga", "aka": "Dortmund, BVB, Borussia"},
    "tottenham": {"name": "Tottenham Hotspur", "sport": "futbol", "league": "Premier League", "aka": "Tottenham, Spurs, Hotspur"},
    "aston-villa": {"name": "Aston Villa", "sport": "futbol", "league": "Premier League", "aka": "Aston Villa, Villa, Villans"},
    # NBA
    "lakers": {"name": "Los Angeles Lakers", "sport": "basketball", "league": "NBA", "aka": "Lakers, LA Lakers"},
    "celtics": {"name": "Boston Celtics", "sport": "basketball", "league": "NBA", "aka": "Celtics, Boston"},
    "warriors": {"name": "Golden State Warriors", "sport": "basketball", "league": "NBA", "aka": "Warriors, Dubs, Golden State"},
    "bulls": {"name": "Chicago Bulls", "sport": "basketball", "league": "NBA", "aka": "Bulls, Chicago"},
    "heat": {"name": "Miami Heat", "sport": "basketball", "league": "NBA", "aka": "Heat, Miami"},
    "knicks": {"name": "New York Knicks", "sport": "basketball", "league": "NBA", "aka": "Knicks, NY Knicks"},
    "nuggets": {"name": "Denver Nuggets", "sport": "basketball", "league": "NBA", "aka": "Nuggets, Denver"},
    "bucks": {"name": "Milwaukee Bucks", "sport": "basketball", "league": "NBA", "aka": "Bucks, Milwaukee"},
    "mavericks": {"name": "Dallas Mavericks", "sport": "basketball", "league": "NBA", "aka": "Mavericks, Mavs, Dallas Mavs"},
    "clippers": {"name": "LA Clippers", "sport": "basketball", "league": "NBA", "aka": "Clippers, LA Clippers"},
    "suns": {"name": "Phoenix Suns", "sport": "basketball", "league": "NBA", "aka": "Suns, Phoenix"},
    "spurs-nba": {"name": "San Antonio Spurs", "sport": "basketball", "league": "NBA", "aka": "Spurs SA, San Antonio, Wemby"},
    "76ers": {"name": "Philadelphia 76ers", "sport": "basketball", "league": "NBA", "aka": "76ers, Sixers, Philadelphia"},
    "thunder": {"name": "Oklahoma City Thunder", "sport": "basketball", "league": "NBA", "aka": "Thunder, OKC"},
    "timberwolves": {"name": "Minnesota Timberwolves", "sport": "basketball", "league": "NBA", "aka": "Timberwolves, Wolves, Minnesota"},
    "cavaliers": {"name": "Cleveland Cavaliers", "sport": "basketball", "league": "NBA", "aka": "Cavaliers, Cavs, Cleveland"},
    # NFL
    "cowboys": {"name": "Dallas Cowboys", "sport": "futbol americano", "league": "NFL", "aka": "Cowboys, Vaqueros, Dallas"},
    "chiefs": {"name": "Kansas City Chiefs", "sport": "futbol americano", "league": "NFL", "aka": "Chiefs, Kansas City"},
    "49ers": {"name": "San Francisco 49ers", "sport": "futbol americano", "league": "NFL", "aka": "49ers, Niners, San Francisco"},
    "eagles": {"name": "Philadelphia Eagles", "sport": "futbol americano", "league": "NFL", "aka": "Eagles, Philadelphia, Águilas"},
    "packers": {"name": "Green Bay Packers", "sport": "futbol americano", "league": "NFL", "aka": "Packers, Green Bay"},
    "steelers": {"name": "Pittsburgh Steelers", "sport": "futbol americano", "league": "NFL", "aka": "Steelers, Pittsburgh, Acereros"},
    "raiders": {"name": "Las Vegas Raiders", "sport": "futbol americano", "league": "NFL", "aka": "Raiders, Las Vegas, Oakland Raiders"},
    "dolphins": {"name": "Miami Dolphins", "sport": "futbol americano", "league": "NFL", "aka": "Dolphins, Delfines, Miami"},
    "patriots": {"name": "New England Patriots", "sport": "futbol americano", "league": "NFL", "aka": "Patriots, Patriotas, New England"},
    "texans": {"name": "Houston Texans", "sport": "futbol americano", "league": "NFL", "aka": "Texans, Houston, Tejanos"},
    "ravens": {"name": "Baltimore Ravens", "sport": "futbol americano", "league": "NFL", "aka": "Ravens, Cuervos, Baltimore"},
    "bears": {"name": "Chicago Bears", "sport": "futbol americano", "league": "NFL", "aka": "Bears, Osos, Chicago Bears"},
    "rams": {"name": "Los Angeles Rams", "sport": "futbol americano", "league": "NFL", "aka": "Rams, LA Rams, Carneros"},
    "chargers": {"name": "Los Angeles Chargers", "sport": "futbol americano", "league": "NFL", "aka": "Chargers, LA Chargers, Cargadores"},
    "broncos": {"name": "Denver Broncos", "sport": "futbol americano", "league": "NFL", "aka": "Broncos, Denver"},
    "bills": {"name": "Buffalo Bills", "sport": "futbol americano", "league": "NFL", "aka": "Bills, Buffalo"},
    "lions": {"name": "Detroit Lions", "sport": "futbol americano", "league": "NFL", "aka": "Lions, Leones, Detroit"},
    "vikings": {"name": "Minnesota Vikings", "sport": "futbol americano", "league": "NFL", "aka": "Vikings, Vikingos, Minnesota"},
    "bengals": {"name": "Cincinnati Bengals", "sport": "futbol americano", "league": "NFL", "aka": "Bengals, Bengalíes, Cincinnati"},
    "giants-nfl": {"name": "New York Giants", "sport": "futbol americano", "league": "NFL", "aka": "Giants NY, Gigantes, NY Giants"},
    "jets": {"name": "New York Jets", "sport": "futbol americano", "league": "NFL", "aka": "Jets, NY Jets"},
    "saints": {"name": "New Orleans Saints", "sport": "futbol americano", "league": "NFL", "aka": "Saints, Santos, New Orleans"},
    "seahawks": {"name": "Seattle Seahawks", "sport": "futbol americano", "league": "NFL", "aka": "Seahawks, Seattle"},
    "commanders": {"name": "Washington Commanders", "sport": "futbol americano", "league": "NFL", "aka": "Commanders, Washington"},
    "cardinals-nfl": {"name": "Arizona Cardinals", "sport": "futbol americano", "league": "NFL", "aka": "Cardinals AZ, Cardenales, Arizona Cardinals"},
    "buccaneers": {"name": "Tampa Bay Buccaneers", "sport": "futbol americano", "league": "NFL", "aka": "Buccaneers, Bucs, Tampa Bay"},
    "falcons": {"name": "Atlanta Falcons", "sport": "futbol americano", "league": "NFL", "aka": "Falcons, Halcones, Atlanta"},
    "panthers-nfl": {"name": "Carolina Panthers", "sport": "futbol americano", "league": "NFL", "aka": "Panthers, Panteras, Carolina"},
    "colts": {"name": "Indianapolis Colts", "sport": "futbol americano", "league": "NFL", "aka": "Colts, Potros, Indianapolis"},
    "jaguars": {"name": "Jacksonville Jaguars", "sport": "futbol americano", "league": "NFL", "aka": "Jaguars, Jaguares, Jacksonville"},
    "titans": {"name": "Tennessee Titans", "sport": "futbol americano", "league": "NFL", "aka": "Titans, Titanes, Tennessee"},
    # MLB
    "dodgers": {"name": "Los Angeles Dodgers", "sport": "beisbol", "league": "MLB", "aka": "Dodgers, LA Dodgers"},
    "yankees": {"name": "New York Yankees", "sport": "beisbol", "league": "MLB", "aka": "Yankees, Yanquis, NY Yankees"},
    "red-sox": {"name": "Boston Red Sox", "sport": "beisbol", "league": "MLB", "aka": "Red Sox, Medias Rojas, Boston"},
    "astros": {"name": "Houston Astros", "sport": "beisbol", "league": "MLB", "aka": "Astros, Houston"},
    "mets": {"name": "New York Mets", "sport": "beisbol", "league": "MLB", "aka": "Mets, NY Mets"},
    "padres": {"name": "San Diego Padres", "sport": "beisbol", "league": "MLB", "aka": "Padres, San Diego"},
    "angels": {"name": "Los Angeles Angels", "sport": "beisbol", "league": "MLB", "aka": "Angels, Angelinos, LA Angels"},
    "athletics": {"name": "Athletics", "sport": "beisbol", "league": "MLB", "aka": "Athletics, A's, Atléticos"},
    "blue-jays": {"name": "Toronto Blue Jays", "sport": "beisbol", "league": "MLB", "aka": "Blue Jays, Azulejos, Toronto"},
    "braves": {"name": "Atlanta Braves", "sport": "beisbol", "league": "MLB", "aka": "Braves, Atlanta"},
    "brewers": {"name": "Milwaukee Brewers", "sport": "beisbol", "league": "MLB", "aka": "Brewers, Cerveceros, Milwaukee"},
    "cardinals": {"name": "St. Louis Cardinals", "sport": "beisbol", "league": "MLB", "aka": "Cardinals, Cardenales, St. Louis"},
    "cubs": {"name": "Chicago Cubs", "sport": "beisbol", "league": "MLB", "aka": "Cubs, Cachorros, Chicago Cubs"},
    "diamondbacks": {"name": "Arizona Diamondbacks", "sport": "beisbol", "league": "MLB", "aka": "Diamondbacks, D-backs, Arizona"},
    "giants": {"name": "San Francisco Giants", "sport": "beisbol", "league": "MLB", "aka": "Giants, Gigantes, San Francisco"},
    "guardians": {"name": "Cleveland Guardians", "sport": "beisbol", "league": "MLB", "aka": "Guardians, Guardianes, Cleveland"},
    "mariners": {"name": "Seattle Mariners", "sport": "beisbol", "league": "MLB", "aka": "Mariners, Marineros, Seattle"},
    "marlins": {"name": "Miami Marlins", "sport": "beisbol", "league": "MLB", "aka": "Marlins, Miami"},
    "nationals": {"name": "Washington Nationals", "sport": "beisbol", "league": "MLB", "aka": "Nationals, Nacionales, Washington"},
    "orioles": {"name": "Baltimore Orioles", "sport": "beisbol", "league": "MLB", "aka": "Orioles, Baltimore"},
    "phillies": {"name": "Philadelphia Phillies", "sport": "beisbol", "league": "MLB", "aka": "Phillies, Filis, Philadelphia"},
    "pirates": {"name": "Pittsburgh Pirates", "sport": "beisbol", "league": "MLB", "aka": "Pirates, Piratas, Pittsburgh"},
    "rangers": {"name": "Texas Rangers", "sport": "beisbol", "league": "MLB", "aka": "Rangers, Texas"},
    "rays": {"name": "Tampa Bay Rays", "sport": "beisbol", "league": "MLB", "aka": "Rays, Rayas, Tampa Bay"},
    "reds": {"name": "Cincinnati Reds", "sport": "beisbol", "league": "MLB", "aka": "Reds, Rojos, Cincinnati"},
    "rockies": {"name": "Colorado Rockies", "sport": "beisbol", "league": "MLB", "aka": "Rockies, Colorado"},
    "royals": {"name": "Kansas City Royals", "sport": "beisbol", "league": "MLB", "aka": "Royals, Reales, Kansas City"},
    "tigers": {"name": "Detroit Tigers", "sport": "beisbol", "league": "MLB", "aka": "Tigers, Tigres de Detroit, Detroit"},
    "twins": {"name": "Minnesota Twins", "sport": "beisbol", "league": "MLB", "aka": "Twins, Gemelos, Minnesota"},
    "white-sox": {"name": "Chicago White Sox", "sport": "beisbol", "league": "MLB", "aka": "White Sox, Medias Blancas, Chicago White Sox"},
    # NHL
    "bruins": {"name": "Boston Bruins", "sport": "hockey", "league": "NHL", "aka": "Bruins, Boston"},
    "golden-knights": {"name": "Vegas Golden Knights", "sport": "hockey", "league": "NHL", "aka": "Golden Knights, Vegas, VGK"},
    "avalanche": {"name": "Colorado Avalanche", "sport": "hockey", "league": "NHL", "aka": "Avalanche, Avs, Colorado"},
    "panthers-nhl": {"name": "Florida Panthers", "sport": "hockey", "league": "NHL", "aka": "Panthers Florida, Florida"},
    "rangers-nhl": {"name": "New York Rangers", "sport": "hockey", "league": "NHL", "aka": "Rangers NY, NY Rangers"},
    "maple-leafs": {"name": "Toronto Maple Leafs", "sport": "hockey", "league": "NHL", "aka": "Maple Leafs, Toronto, Leafs"},
    "oilers": {"name": "Edmonton Oilers", "sport": "hockey", "league": "NHL", "aka": "Oilers, Edmonton"},
    "stars": {"name": "Dallas Stars", "sport": "hockey", "league": "NHL", "aka": "Stars, Dallas Stars, Estrellas"},
    "blackhawks": {"name": "Chicago Blackhawks", "sport": "hockey", "league": "NHL", "aka": "Blackhawks, Hawks, Chicago"},
    "penguins": {"name": "Pittsburgh Penguins", "sport": "hockey", "league": "NHL", "aka": "Penguins, Pinguinos, Pittsburgh"},
    "capitals": {"name": "Washington Capitals", "sport": "hockey", "league": "NHL", "aka": "Capitals, Caps, Washington"},
    # UFC
    "ufc": {"name": "UFC", "sport": "MMA", "league": "UFC", "aka": "UFC, Ultimate Fighting"},
}

# Etiqueta de deporte por liga. 'sport' lo consumen _build_team_faq, is_nfl y
# las ramas de NFL_TEAM_EXTRA, que comparan contra estas cadenas en español.
_DEPORTE_POR_LIGA = {
    # La Liga Expansión MX se añadió el 18/11, y llevaba fuera desde que la
    # liga existe en el sitio. El guard de abajo llevaba avisándolo en cada
    # arranque. Sin esto, sus equipos no salen en related_teams ni en el FAQ.
    #
    # Las tres españolas se añadieron el 13/11 porque faltaban: la Segunda
    # desde el 04/11 y los dos grupos de Primera Federación desde el 12/11.
    #
    # No lo encontró un test: lo gritó el propio servidor al arrancar. La
    # guarda de abajo ya avisaba —"Ligas sin deporte en _DEPORTE_POR_LIGA
    # (sus equipos no saldrán en related_teams ni en el FAQ)"— y el WARNING
    # salía en cada arranque sin que nadie lo leyera. Alguien la escribió
    # bien en su día; lo que faltó fue mirar la salida.
    #
    # Lo que se perdía mientras tanto: los 22 equipos de la Segunda y los 40
    # de Primera Federación no aparecían en "Otros equipos de la liga" ni en
    # el FAQ de sus fichas. O sea, justo los enlaces internos que hacen que
    # una ficha no nazca huérfana, que es el problema que se arregló en la
    # tarea #402 para /partido/.
    "futbol": ("Liga MX", "Liga MX Femenil", "Liga Expansión MX",
               "Premier League", "La Liga", "Serie A",
               "Bundesliga", "Ligue 1", "Eredivisie", "Liga Portugal", "MLS",
               "Liga Argentina", "Liga BetPlay", "Primera Chile", "LigaPro Ecuador",
               "Liga 1 Perú", "Liga FUTVE",
               "LaLiga Hypermotion", "Primera Federación G1", "Primera Federación G2",
               "Liga F"),
    "beisbol": ("MLB", "LMB", "LMP", "LVBP", "LIDOM"),
    "basketball": ("NBA", "WNBA", "LNBP", "Liga Endesa", "Primera FEB",
                   "Liga Femenina"),
    "futbol americano": ("NFL",),
    "hockey": ("NHL",),
    "MMA": ("UFC",),
    "boxeo": ("Boxeo",),
    "motor": ("Formula 1", "MotoGP", "NASCAR", "IndyCar"),
}
_DEPORTE_DE_LIGA = {
    liga: deporte for deporte, ligas in _DEPORTE_POR_LIGA.items() for liga in ligas
}

# Fusionar sobre POPULAR_TEAMS de config.py, en el mismo objeto (hay listas
# derivadas que ya capturaron esta referencia al importar). config.py manda en
# 'name' y 'league'; de aquí solo salen 'sport' y 'aka'.
for _slug, _extra in _TEAM_SEO_EXTRA.items():
    if _slug in POPULAR_TEAMS:
        for _k in ("sport", "aka"):
            if _k in _extra:
                POPULAR_TEAMS[_slug].setdefault(_k, _extra[_k])
    else:
        POPULAR_TEAMS[_slug] = dict(_extra)

_ligas_sin_deporte = set()
for _slug, _info in POPULAR_TEAMS.items():
    if not _info.get("sport"):
        _liga = _info.get("league", "")
        _dep = _DEPORTE_DE_LIGA.get(_liga)
        if _dep:
            _info["sport"] = _dep
        else:
            _ligas_sin_deporte.add(_liga)
if _ligas_sin_deporte:
    logger.warning(
        "Ligas sin deporte en _DEPORTE_POR_LIGA (sus equipos no saldrán en "
        "related_teams ni en el FAQ): %s", sorted(_ligas_sin_deporte)
    )

_TWO_WORD_NICKS ={"red sox", "white sox", "blue jays", "maple leafs", "trail blazers", "golden knights",
                   "red wings", "blue jackets", "diamondbacks", "rays", "sun", "sky", "fever", "dream",
                   "sparks", "storm", "aces", "liberty", "lynx", "mercury", "mystics", "wings", "valkyries"}
_US_STYLE_LEAGUES = {"MLB", "NBA", "NFL", "NHL", "WNBA", "MLS", "College Football", "NCAA"}


# Nombres cortos de las ligas venezolanas. CURADOS, no deducidos.
#
# El acortador de abajo solo quita ruido de los extremos ("Club", "FC"), y los
# nombres de las ligas de invierno son "{mote} de(l) {lugar}": no tienen ruido
# que quitar, así que pasaban enteros. Medido en producción el 26/10/2026, la
# ficha de Magallanes titulaba con 91 caracteres y Google corta en ~60:
#
#   Dónde ver Navegantes del Magallanes vs Tiburones de La Guaira: martes 27 5:00 PM MX y canal
#   └────────────────── lo que se ve ──────────────────┘
#
# La hora caía en el carácter 74 y la palabra "canal" en el 87. Las dos
# consultas que más nos ven en Venezuela, en 3 meses:
#
#   donde ver el juego de magallanes hoy          41 clics · 1.699 impr · 2,4 %
#   que canal transmite el juego de magallanes hoy 13      · 1.622      · 0,8 %
#
# La segunda pide el canal literalmente y la palabra nunca se mostró. Para
# contrastar: "lvbp en vivo" —título corto, que sí cabe— rinde 12 clics sobre
# 84 impresiones, un 14,3 %.
#
# NO hay regla mecánica que acierte: en "Navegantes del Magallanes" se busca el
# LUGAR ("magallanes", 3.321 impresiones lo prueban) y en "Tiburones de La
# Guaira" se busca el MOTE ("tiburones"). Cada entrada sale de TEAM_ALIASES,
# que es donde ya está registrado cómo busca la gente, y se comprueba que no
# haya dos iguales dentro de la misma liga (ver el test de arranque abajo).
#
# Ojo con los choques entre ligas: "La Guaira" y "Caracas" los comparten un
# equipo de LVBP y uno de FUTVE, así que ninguno de los dos se usa como corto.
_CORTO_VE = {
    # LVBP (béisbol)
    "Águilas del Zulia": "Águilas",
    "Bravos de Margarita": "Bravos",
    "Cardenales de Lara": "Cardenales",
    "Caribes de Anzoátegui": "Caribes",
    "Leones del Caracas": "Leones",            # no "Caracas": choca con Caracas FC
    "Navegantes del Magallanes": "Magallanes",  # el lugar, no el mote: lo dice GSC
    "Tiburones de La Guaira": "Tiburones",      # no "La Guaira": choca con Dvo. La Guaira
    "Tigres de Aragua": "Tigres",
    # Liga FUTVE (fútbol) — solo los que no caben
    "Academia Puerto Cabello": "Puerto Cabello",
    "Estudiantes de Mérida": "Estudiantes",
    "Universidad Central": "UCV",               # así se le llama y así se busca
}


# Ligas cuyo público está SOLO en España. Entran aquí por el mismo criterio
# que ya usa _PAIS_DE_LIGA: competiciones domésticas cuyos clubes no busca
# nadie fuera. No entra La Liga —esa sí se sigue en los once países y ponerle
# hora de Madrid por defecto sería el error simétrico—, ni la Liga Endesa, que
# tiene mercados declarados en México, EE.UU. y Argentina.
#
# ENCONTRADO EL 14/11/2026. La tercera página más vista del sitio ese día fue
#
#   "Dónde ver Juventud Torremolinos vs Huesca: sábado 14 11:45 AM MX y canal"
#
# 43 vistas, 35 usuarios, ciudades: Valencia 31, Zaragoza 24, Madrid 18,
# Barcelona 16, Salamanca 16. El partido se jugó a las 18:45 en España. Ese
# título es lo que indexa Google y lo que lee un aragonés buscando a qué hora
# juega el Huesca, y le daba una hora que no existe en su reloj. El cuerpo sí
# convertía por JavaScript; el <title> se genera en el servidor y se quedaba
# en hora de México.
#
# Ese día España hizo el 53 % de los clics de anuncio del sitio con el 27 %
# de las vistas. Es el mercado donde el título importa más, no menos.
_LIGAS_SOLO_ESPANA = (
    "LaLiga Hypermotion",
    "Primera Federación G1",
    "Primera Federación G2",
    "Liga F",
    # La Liga Femenina Endesa, por lo mismo: Araski, Gernika y Uni Ferrol no
    # se buscan fuera de España.
    "Liga Femenina",
    # Primera FEB: el baloncesto de Burgos, Ourense, Palencia y Menorca se
    # busca desde España y se juega en horario español. La Liga Endesa NO
    # entra aquí, y es a propósito: tiene público declarado en México,
    # EE.UU. y Argentina.
    "Primera FEB",
    # La copa doméstica, por el mismo motivo por el que ya está en
    # _MERCADO_PAGINA_LIGA: en las primeras rondas juegan Portugalete,
    # Amorebieta, CD Minera.
    "Copa del Rey",
)


def _tz_de_liga(liga: str):
    """(zona, sigla, frase) para una liga. México salvo donde el público no está ahí.

    Una sola fuente para esto. Estuvo duplicado media hora entre el generador
    de títulos y la plantilla, y el resultado fue que /equipo/navegantes-del-
    magallanes decía DOS horas distintas del mismo partido en la misma
    pantalla: el <title> y el H1 en hora de Venezuela (7:00 PM) y el cuerpo en
    hora de México (5:00 PM). Antes estaba mal de forma consistente; así
    estaba peor, porque se contradecía sola.
    """
    from zoneinfo import ZoneInfo as _ZI
    if liga in ("LVBP", "Liga FUTVE"):
        return _ZI("America/Caracas"), "VE", "hora de Venezuela"
    if liga in _LIGAS_SOLO_ESPANA:
        return _ZI("Europe/Madrid"), "ES", "hora peninsular española"
    return TZ_MX, "MX", "hora de México"


# name de la API → nombre_seo, para MOSTRAR.
#
# `nombre_seo` existía en config.py desde el caso del Deportivo de La Coruña,
# pero se leía en UN SOLO sitio del código (la ficha de equipo). Resultado,
# visto en producción el 15/11/2026 en /liga/liga-f:
#
#   "Real Sociedad Femenino vs Athletic Club Women"
#
# Media página en español y media en inglés, en el mercado que ayer hizo el
# 53 % de los clics de anuncio del sitio. Son 5 equipos con "Women" en el
# nombre que devuelve la API, y cuatro de ellos YA tenían su nombre_seo
# escrito y sin usar.
#
# Se aplica aquí, en _short_team_name, porque es el embudo por el que pasan
# los títulos, los H1 y las descripciones de /equipo/ y de /equipo/x/en/pais
# —lo que indexa Google— y porque su salida no se compara contra nada: los
# doce sitios que la llaman la usan para construir texto. El `name` original
# no se toca, que es lo que empareja con la API.
#
# Lo que esto NO arregla: las tarjetas de la portada, los listados de /liga/
# y los bloques de schema.org imprimen `game.home.name` directo, así que ahí
# sigue saliendo "Athletic Club Women". Eso necesita separar `name` de
# `name_api` y barrer diez plantillas; va aparte y con su propia revisión.
_NOMBRE_SEO = {
    d["name"]: d["nombre_seo"]
    for d in POPULAR_TEAMS.values()
    if isinstance(d, dict) and d.get("nombre_seo") and d.get("name")
}


def _short_team_name(full_name: str, league: str = "") -> str:
    """'Los Angeles Dodgers' → 'Dodgers'; 'Boston Red Sox' → 'Red Sox'; 'Tigres UANL' → 'Tigres'.
    Soccer clubs keep their name minus 'Club/FC/CF' noise. That's how people search."""
    if not full_name:
        return ""
    name = full_name.strip()
    # El nombre que lee la persona, antes de cualquier recorte. Va primero
    # porque los recortes de abajo están pensados para los nombres de la API
    # ("Club América" → "América") y un nombre_seo ya viene escrito como se
    # debe leer: recortarlo después sería deshacerlo.
    _seo = _NOMBRE_SEO.get(name)
    if _seo:
        return _seo
    _ve = _CORTO_VE.get(name)
    if _ve:
        return _ve
    low = name.lower()
    # US-style "City Nickname" → nickname
    us_style = league in _US_STYLE_LEAGUES or any(
        low.endswith(" " + n) for n in _TWO_WORD_NICKS) or bool(re.search(
        r"\b(dodgers|yankees|phillies|padres|mets|braves|astros|cubs|orioles|brewers|giants|rangers|"
        r"cardinals|mariners|guardians|tigers|twins|royals|angels|athletics|marlins|nationals|pirates|"
        r"reds|rockies|cowboys|chiefs|eagles|packers|49ers|steelers|patriots|ravens|bills|lions|raiders|"
        r"broncos|rams|chargers|dolphins|jets|bears|vikings|saints|texans|bengals|browns|jaguars|titans|"
        r"colts|falcons|panthers|buccaneers|seahawks|commanders|lakers|celtics|warriors|heat|knicks|"
        r"bulls|nets|bucks|suns|mavericks|nuggets|clippers|rockets|spurs|thunder|kings|grizzlies|"
        r"pelicans|timberwolves|hawks|hornets|magic|pistons|pacers|raptors|wizards|cavaliers|jazz)\b", low))
    if us_style:
        for n in _TWO_WORD_NICKS:
            if low.endswith(" " + n):
                return name[-len(n):]
        parts = name.split()
        return parts[-1] if len(parts) > 1 else name
    # Soccer / LatAm: strip club noise
    #
    # OJO con lo que queda DESPUÉS de recortar. La regla sirve para "Deportivo
    # Toluca" → "Toluca" y "Club América" → "América", donde lo que sigue al
    # prefijo es el nombre de verdad. Pero cuando lo que sigue es una
    # preposición, el prefijo NO era ruido: era parte del nombre.
    #
    # Medido en producción el 08/11/2026, en cuanto el Dépor pasó a llamarse
    # "Deportivo de La Coruña" (antes era solo "Deportivo", sin espacio
    # detrás, así que la regla ni se activaba):
    #
    #   title: "Dónde ver de La Coruña vs Orense hoy: 10:30 AM MX"
    #   h1:    "Dónde ver de La Coruña hoy vs Orense"
    #
    # El cuerpo de la página estaba bien; lo roto era el título, que es lo
    # único que ve Google en el resultado. Mismo patrón que el fallo de
    # "Panthers vs Panthers" documentado más abajo.
    # La guarda es SOLO "de" y "del", las preposiciones de verdad. Los
    # artículos (la, los, el) se siguen recortando como siempre.
    #
    # La primera versión de este arreglo incluía los artículos y cambiaba el
    # nombre de DOS equipos, no de uno:
    #
    #     /equipo/deportivo            'de La Coruña'  -> 'Deportivo de La Coruña'   ← el fallo
    #     /equipo/deportivo-la-guaira  'La Guaira'     -> 'Deportivo La Guaira'      ← de propina
    #
    # Lo segundo no es un fallo, es un cambio de criterio sin medir. Esta
    # función existe para devolver el nombre "como la gente busca", y no
    # tengo dato de que en Venezuela se busque "Deportivo La Guaira" antes
    # que "La Guaira". Así que se deja como estaba. Comprobado sobre los 493
    # equipos del catálogo: con esta versión cambia exactamente uno.
    _recortado = re.sub(r"^(club|cf|fc|cd|ca|deportivo)\s+", "", name, flags=re.I)
    if not re.match(r"^(de|del)\b", _recortado, flags=re.I):
        name = _recortado
    name = re.sub(r"\s+(uanl|unam|fc|cf|sc|ac|bc|de la uanl)$", "", name, flags=re.I)
    return name.strip() or full_name


# ══ "gratis" en el título cuando el partido de hoy va por TV abierta ══
#
# MEDIDO EN SEARCH CONSOLE EL 22/11/2026, 28 días, filtrando las consultas que
# contienen la palabra "gratis":
#
#   consultas con "gratis"   3.100 impresiones · 315 clics · CTR 10,2 % · pos 14,1
#   el sitio entero        904.000 impresiones · 17.700   · CTR  2,0 % · pos  8,7
#
# Cinco veces el CTR del sitio desde una posición CINCO PUESTOS PEOR. Eso no
# es posición, es intención: quien escribe "gratis" pulsa lo que sea.
# Casos sueltos: "lvbp streaming gratis" 23,5 % · "ver wnba en vivo gratis"
# 22 % · /canal/azteca-7 22,7 % desde la posición 59,6.
#
# Y esas consultas son el 0,34 % de nuestras impresiones. Casi no existimos
# ahí. Revisado el código ese día: de los 22 títulos del sitio, NINGUNO
# llevaba la palabra, aunque desde hace meses sabemos qué partido va en
# abierto —_is_free_broadcast ya mueve "Gratis hoy" y las etiquetas—.
#
# El contraste que cierra el argumento, el mismo día y periodo:
#
#   cruz azul hoy            9.257 impresiones ·  3 clics · 0,0 % · pos 10,7
#   cuando juega cruz azul   6.001             ·  5       · 0,1 % · pos  8,1
#
# 15.258 impresiones y 8 clics. En Liga MX y NBA, Google pone su propio panel
# con la hora y el canal, responde él y nadie baja. Ahí no hay título que
# valga. Donde sí lo hay es en la intención que Google no atiende: "gratis".
#
# LO QUE ESTO NO HACE: inventar. Sólo entra si el canal de HOY, el de este
# partido, pasa _is_free_broadcast para el país de la liga. Si el canal no
# está confirmado, _opp_and_channel ya devuelve "" y aquí no entra nada.
_MAX_TITULO = 65


def _titulo_gratis(team_name: str, opp: str, ch: str, pais: str,
                   t_txt: str = "", vivo: bool = False) -> str | None:
    """Título con "gratis" si el canal de hoy es TV abierta. None si no aplica.

    Devuelve None en dos casos distintos y los dos son correctos: cuando el
    canal no es gratis, y cuando la palabra no cabe sin pasar de _MAX_TITULO.
    Quien llama se queda entonces con el título de siempre.

    El orden de sacrificio no es arbitrario. Si no cabe todo, lo que se cae es
    el NOMBRE DEL CANAL, no la palabra "gratis": el canal sigue estando en la
    descripción, en el H1 y en la página, y la palabra es la que multiplica
    por cinco el CTR. La hora y "Dónde ver <equipo>" al frente no se tocan —
    son las dos cosas que ya están medidas como las que funcionan.
    """
    if not ch or not _is_free_broadcast(ch, pais):
        return None
    if vivo:
        candidatos = (f"Dónde ver {team_name} vs {opp} EN VIVO gratis por {ch}",
                      f"Dónde ver {team_name} vs {opp} EN VIVO gratis hoy")
    else:
        candidatos = (f"Dónde ver {team_name} vs {opp} hoy:{t_txt} gratis por {ch}",
                      f"Dónde ver {team_name} vs {opp} gratis hoy:{t_txt}")
    for c in candidatos:
        if len(c) <= _MAX_TITULO:
            return c
    return None


def _build_team_seo(team_name: str, team_league: str, search_term: str, games: list,
                    upcoming_games: list, recent_results: list, is_nfl: bool = False,
                    offseason: dict | None = None) -> dict:
    """Title/description/H1 that answer hora + canal for today's game.

    Priority: live now → today (pre) → today finished → next game → default.
    Titles kept ≤ ~65 chars.
    """
    st = search_term.lower()
    lg = team_league or ("NFL" if is_nfl else "")
    lg_sfx = f" {lg}" if lg else ""
    full_name = team_name
    team_name = _short_team_name(team_name, lg)  # "Los Angeles Dodgers" → "Dodgers" (como buscan)

    # Ligas cuyo público NO está en México: el título da la hora del país que
    # genera la consulta. Ver la nota de _CORTO_VE y de format_mx_day_time.
    # La zona sale de _tz_de_liga, que es también la que usa la plantilla: si
    # cada uno elige la suya, la página se contradice (ver esa función).
    _tz_t, _tz_sigla, _tz_frase = _tz_de_liga(lg)
    _es_ve = _tz_sigla == "VE"

    def _es_nuestro(nombre):
        """¿Este lado del partido es el equipo de la página?

        Antes la prueba era `st in nombre`, y st es el slug con los guiones
        vueltos espacios. Eso rompe justo en los slugs desambiguados — los que
        llevan sufijo porque el nombre choca con otra liga:

            /equipo/panthers-nhl  → st = "panthers nhl"
            nombre del equipo     → "Florida Panthers"

        "panthers nhl" no aparece ahí, así que is_home salía False SIEMPRE, y
        cuando el equipo jugaba de local el rival calculado era él mismo. Medido
        en producción el 07/10/2026:

            title: "Dónde ver Panthers vs Panthers: sábado 10 4:00 PM MX y canal"
            h1:    "Dónde ver Panthers: próximo partido vs Panthers"

        El cuerpo de la página estaba bien (Florida Panthers vs Minnesota Wild);
        lo roto era el título, que es lo único que ve Google en el resultado.
        Afecta a panthers-nhl, rangers-nhl y spurs-nba.

        Ahora se compara también contra el nombre completo y el corto, que son
        los que devuelve la API. Dentro de una misma liga el nombre corto es
        único — solo hay unos Panthers en NHL y unos Kings en NBA —, así que no
        se introduce ambigüedad.
        """
        n = (nombre or "").lower()
        if not n:
            return False
        return st in n or full_name.lower() in n or team_name.lower() in n

    def _opp_and_channel(game):
        home = game.get("home", {}) or {}
        away = game.get("away", {}) or {}
        is_home = _es_nuestro(home.get("name", ""))
        opp_full = away.get("name", "") if is_home else home.get("name", "")
        opp = _short_team_name(opp_full, lg)
        # El canal solo se nombra si viene de un dato real de este partido.
        # channels_confirmed es False cuando get_todays_games cayó al default de
        # la liga: en ese caso el título dice la hora y calla el canal, en vez de
        # afirmar uno que nadie verificó.
        if not game.get("channels_confirmed", True):
            return opp, ""
        chans = [_nombre_canal(b)
                 for b in (game.get("broadcasts") or [])]
        chans = [c for c in chans if c]
        return opp, (chans[0] if chans else "")

    today = [g for g in games if (g.get("status") or {}).get("state") in ("pre", "in", "post")]
    live = [g for g in today if g["status"]["state"] == "in"]
    pre = [g for g in today if g["status"]["state"] == "pre"]
    post = [g for g in today if g["status"]["state"] == "post"]

    # Nota SEO: la consulta real es "donde ver <equipo> hoy" (69 clics de
    # "donde ver cruz azul hoy", 45 de "donde ver yankees hoy"...). Con posición
    # media 10 y CTR 1.1%, lo que más pesa es que el título empiece con la frase
    # exacta que buscaron — Google la resalta en negritas. Por eso "Dónde ver"
    # va al frente y no detrás de un pipe, y la descripción responde hora+canal
    # en la primera línea en vez de listar países.
    if live:
        g = live[0]
        opp, ch = _opp_and_channel(g)
        ch_txt = f" por {ch}" if ch else ""
        _gratis = _titulo_gratis(team_name, opp, ch, _tz_sigla, vivo=True)
        _es_gratis = _gratis is not None
        return {
            "title": _gratis or f"Dónde ver {team_name} vs {opp} EN VIVO hoy{ch_txt}",
            "h1": (f"{team_name} vs {opp} en vivo hoy, gratis{ch_txt}" if _es_gratis
                   else f"{team_name} vs {opp} en vivo hoy{ch_txt}"),
            # Cuando es gratis la descripción lo dice ANTES que nada: es la
            # palabra que Google resalta en negritas y la razón del clic.
            "desc": ((f"{team_name} vs {opp} se juega ahora y se ve gratis{ch_txt}, sin suscripción. "
                      f"Marcador en vivo, horario en tu país y cómo verlo{lg_sfx}.") if _es_gratis
                     else f"{team_name} vs {opp} se juega ahora{ch_txt}. Marcador en vivo, canal de TV y cómo verlo en streaming{lg_sfx} desde México y Latinoamérica."),
        }
    if pre:
        g = pre[0]
        opp, ch = _opp_and_channel(g)
        t = format_mx_time(g.get("date", ""), tz=_tz_t)
        ch_txt = f" por {ch}" if ch else ""
        t_txt = f" {t} {_tz_sigla}" if t else ""
        _gratis = _titulo_gratis(team_name, opp, ch, _tz_sigla, t_txt=t_txt)
        _es_gratis = _gratis is not None
        return {
            "title": _gratis or f"Dónde ver {team_name} vs {opp} hoy:{t_txt}{ch_txt}",
            "h1": (f"Dónde ver {team_name} hoy vs {opp} gratis:{t_txt}{ch_txt}" if _es_gratis
                   else f"Dónde ver {team_name} hoy vs {opp}:{t_txt}{ch_txt}"),
            # "canal de transmisión", literal, porque es como se pregunta en
            # México y LATAM. Medido el 19/10/2026, 90 días, filtrando
            # "transmisi": 1.740 impresiones y 35 clics, CTR 2,0 %.
            #
            #   cruz azul transmisión              190 impr · 3,7 % · pos 5,7
            #   transmision dodgers hoy             84      · 4,8 % · pos 7,6
            #   transmisión cruz azul               70      · 1,4 % · pos 7,3
            #   dodgers canal de transmisión        69      · 1,4 % · pos 5,8
            #   canal de transmision dodgers hoy    68      · 1,5 % · pos 6,4
            #
            # Estamos en posiciones 5 a 8 —primera página— y aun así el CTR es
            # de 1,4%. La misma gente, preguntando lo mismo con "donde ver",
            # nos pulsa al 6,4%. La diferencia es que "transmisión" no aparecía
            # en ningún título ni descripción nuestra.
            #
            # 22/11/2026: cuando el canal de hoy es TV abierta, la descripción
            # lo dice en la primera frase y se queda sin la coletilla de "qué
            # hacer si no tienes cable", que ahí sobra: justamente no hace
            # falta cable. Ver la nota larga de _titulo_gratis.
            "desc": ((f"{team_name} vs {opp} hoy{t_txt} ({_tz_frase}) se ve GRATIS{ch_txt}, "
                      f"en TV abierta y sin suscripción. Horario en tu país y canal "
                      f"confirmado{lg_sfx}.") if _es_gratis
                     # "(hora de México)" estaba escrito a mano aquí mientras el
                     # título de la MISMA página usaba _tz_de_liga. Salió a la
                     # luz al probar Primera FEB el 22/11/2026: el título decía
                     # "20:44 ES" y la descripción, debajo, "(hora de México)".
                     # Es el mismo fallo que arreglaron las tareas #416 y #425,
                     # en el único sitio que se quedó sin tocar.
                     else f"{team_name} vs {opp} hoy{t_txt} ({_tz_frase}){ch_txt}. Canal de transmisión, horario en tu país, streaming{lg_sfx} y qué hacer si no tienes cable."),
        }
    if post:
        g = post[0]
        opp, _ = _opp_and_channel(g)
        home = g.get("home", {}) or {}
        away = g.get("away", {}) or {}
        hs, as_ = home.get("score", ""), away.get("score", "")
        score = f" {hs}-{as_}" if hs != "" and as_ != "" else ""
        return {
            "title": f"{team_name} hoy{score} vs {opp} | Dónde ver el próximo juego",
            "h1": f"{team_name} hoy: resultado vs {opp} y próximo partido",
            "desc": f"{team_name} vs {opp}{score}: así quedó hoy. Y dónde ver el próximo juego — horario en tu país, canal de TV y streaming{lg_sfx}.",
        }
    # ── MLB fuera de temporada, con la fecha real de regreso ──────────────
    #
    # Esta rama va ANTES de upcoming_games porque para un equipo eliminado
    # `upcoming_games` suele venir vacío (ESPN sólo mira 10 días) y entonces
    # no entraba en ninguna rama: caía al texto genérico. Con `offseason`
    # —que sale de statsapi— sí sabemos la fecha, así que se dice.
    #
    # Sólo la fecha, nunca la hora: 30 de los 32 partidos de pretemporada
    # traen startTimeTBD en statsapi. Ver fetch_mlb_offseason.
    if offseason and (offseason.get("pre_desde") or offseason.get("opener")):
        _pre = offseason.get("pre_desde") or ""
        _op = offseason.get("opener") or {}
        # Sin día de la semana a propósito. Con él, "Programación de
        # Philadelphia Phillies: vuelve el viernes 19 de febrero" son 70
        # caracteres: Google corta justo en el dato que hace falta. Sin él son
        # 62, y el peor caso de los 30 equipos cabe.
        _d_pre = _fecha_larga(_pre, con_anio=False, con_dia=False)
        _d_op = _fecha_larga(_op.get("fecha") or "", con_anio=False, con_dia=False)
        _rival_op = _short_team_name(_op.get("rival") or "", lg) if _op.get("rival") else ""
        # El título responde la pregunta que trae la gente —"¿cuándo vuelven?"—
        # y mantiene "Programación de <equipo>" al frente, que es la frase
        # literal con la que llegan esas 140.000 impresiones.
        _t = (f"Programación de {full_name}: vuelven el {_d_pre}" if _d_pre
              else f"Programación de {full_name}: calendario y canales")
        if len(_t) > 65:
            _t = f"Programación de {full_name}: calendario y canales"
        # Todos los nombres cortos de MLB son plurales (Yankees, Dodgers, Rays,
        # Athletics…), así que el verbo va en plural. "Yankees no juega hoy"
        # estaba mal escrito y es lo primero que ve quien llega del buscador.
        if _d_pre and _d_op:
            _frase = (f"{team_name} no juegan hoy: vuelven el {_d_pre} en pretemporada "
                      f"y abren la temporada el {_d_op}"
                      + (f" vs {_rival_op}" if _rival_op else ""))
        elif _d_pre:
            _frase = f"{team_name} no juegan hoy: vuelven el {_d_pre} en pretemporada"
        else:
            _frase = f"Programación completa de {team_name}"
        return {
            "title": _t,
            "h1": (f"Programación de {full_name}: vuelven el "
                   f"{_fecha_larga(_pre, con_anio=False)}"
                   if _d_pre else f"Programación de {full_name}: calendario y dónde verlo"),
            # Corta: Google recorta la descripción alrededor de 160 caracteres,
            # y la versión larga llegaba a 250 — se perdía la mitad.
            "desc": f"{_frase}. Calendario, canales y streaming por país.",
        }
    if upcoming_games:
        u = upcoming_games[0]
        # Un partido a meses de distancia no es "el próximo partido": es el fin
        # de temporada. Medido el 09/10/2026 en /equipo/yankees, que tiene 1.540
        # clics y encabezaba así, en octubre:
        #
        #   title: "Dónde ver Yankees vs Blue Jays: jueves 18 feb 11:00 PM MX y canal"
        #
        # Los Yankees quedaron fuera de playoffs y su siguiente juego literal es
        # pretemporada de febrero. El dato no es falso; la promesa sí. Quien
        # busca "yankees hoy" y ve una fecha de febrero en Google no entra.
        _dias = None
        try:
            _d = datetime.fromisoformat((u.get("date_utc") or u.get("date") or "").replace("Z", "+00:00"))
            if _d.tzinfo:
                _dias = (_d - datetime.now(_d.tzinfo)).days
        except (ValueError, TypeError):
            pass
        if _dias is not None and _dias > 21:
            # "Programación de <equipo>", literal, al frente.
            #
            # Es la forma exacta en que se busca esto, y la rama que atiende a
            # los equipos fuera de temporada es justo donde cae. Medido en
            # Search Console el 17/10/2026, 90 días, con el título anterior
            # —que decía "calendario" pero nunca "programación"—:
            #
            #   programación de tampa bay rays       2 clics · 31.603 impr · 0 %
            #   programación de san diego padres     3       · 19.987     · 0 %
            #   programación de atlanta braves       1       · 18.888     · 0 %
            #   programación de boston red sox       3       · 18.176     · 0 %
            #   programación de philadelphia phillies 2      · 16.444     · 0 %
            #   programación de arizona diamondbacks 3       · 15.032     · 0 %
            #   programación de texas rangers        2       · 12.425     · 0 %
            #
            # Unas 140.000 impresiones, 17 clics, todas en posición 8,6-9,9.
            # Estar en la página 1 y no recibir un solo clic no es un problema
            # de posición: es que el título no contiene lo que se buscó, y
            # Google resalta en negritas la frase exacta cuando sí está.
            #
            # La comparación interna lo confirma: "donde ver yankees hoy" va a
            # 6,4 % en posición 6,8, con un título que empieza por "Dónde ver".
            # El patrón que funciona es poner la consulta al principio.
            return {
                # Cola corta a propósito: con "calendario, horarios y canales"
                # los nombres largos (Philadelphia Phillies, Arizona
                # Diamondbacks) pasaban de 68 caracteres y Google los recorta.
                # Lo que no puede recortarse es "Programación de <equipo>".
                "title": f"Programación de {full_name}: calendario y canales",
                "h1": f"Programación de {full_name}: calendario y dónde verlo",
                "desc": (f"Programación completa de {team_name}: fecha y hora del próximo juego, "
                         f"calendario de la temporada{lg_sfx}, canales de TV y streaming por país, "
                         f"y los últimos resultados. Su calendario se reanuda en unas semanas."),
            }
        is_home = _es_nuestro(u.get("home", ""))
        opp = _short_team_name(u.get("away", "") if is_home else u.get("home", ""), lg)
        when = format_mx_day_time(u.get("date_utc", "") or u.get("date", "") or "", tz=_tz_t)
        chs = u.get("channels") or []
        ch = ""
        if chs:
            c0 = chs[0]
            ch = _nombre_canal(c0)
        ch_txt = f" en {ch}" if ch else ""
        when_txt = f" {when}" if when else ""
        when_short = when.replace(" · ", " ")[:3].lower() + when.replace(" · ", " ")[3:] if when else ""
        # En las ligas venezolanas el día va abreviado ("mar 27" y no "martes
        # 27"). Son 3-4 caracteres y son los que decidían si "canal" entraba en
        # los ~60 que muestra Google: "Puerto Cabello vs Caracas" daba 65.
        if _es_ve and when_short:
            _p = when_short.split(" ", 1)
            if len(_p) == 2 and len(_p[0]) > 3:
                when_short = f"{_p[0][:3]} {_p[1]}"
        when_short_txt = f" {when_short}" if when_short else ""
        return {
            # Sin fecha no se escribe " MX" suelto: quedaba "vs Mets: MX y canal".
            "title": (f"Dónde ver {team_name} vs {opp}:{when_short_txt} {_tz_sigla} y canal"
                      if when_short_txt else f"Dónde ver {team_name} vs {opp}: horario y canal"),
            "h1": f"Dónde ver {team_name}: próximo partido vs {opp}{when_txt}",
            "desc": f"{team_name} no juega hoy. El próximo es vs {opp}{when_txt}{f' ({_tz_frase})' if when_txt else ''}{ch_txt}. Calendario completo, canal de TV y streaming{lg_sfx}.",
        }
    return {
        # "canal de transmisión" en vez de "horario, canal y streaming": mismo
        # largo, y añade la palabra con la que 1.740 impresiones nos buscan sin
        # pulsarnos. Ver la nota de la rama `pre` para el detalle.
        #
        # "Dónde ver <equipo> hoy" se queda al frente y sin tocar: esa fórmula
        # rinde 6,4 % en "donde ver yankees hoy" y 4,2 % en dodgers. No se
        # arregla lo que funciona; se le añade lo que faltaba.
        "title": f"Dónde ver {team_name} hoy: canal de transmisión y horario",
        "h1": f"Dónde ver {full_name} hoy en vivo",
        "desc": f"Dónde ver a {team_name} hoy: canal de transmisión, horario en tu país y opciones de streaming{lg_sfx}. Calendario de los próximos partidos actualizado cada día.",
    }


_ATHLETE_LEAGUES = {"Formula 1": "f1", "UFC": "ufc", "Boxeo": "boxing", "MotoGP": "motogp", "IndyCar": "indycar", "NASCAR": "nascar"}


def _athlete_matches(name: str, ev: dict) -> bool:
    """¿Aparece este peleador en la cartelera? Compara por apellido normalizado."""
    from events_api import slugify as _sl
    key = _sl(name).split("-")
    key = [k for k in key if len(k) > 3 and k not in ("checo", "canelo", "pitbull")] or key
    surname = key[-1]
    for f in ev.get("fights", []):
        for x in f.get("fighters", []):
            if surname in _sl(x.get("name", "")).split("-"):
                return True
    return False


async def _athlete_page(request: Request, slug: str, info: dict):
    """Página de piloto/peleador: su próximo evento y los siguientes. 'próxima pelea de canelo'."""
    from events_api import fetch_events
    kind = _ATHLETE_LEAGUES[info["league"]]
    name = info["name"]
    short = info.get("aka") or _short_team_name(name, "")
    evs = await fetch_events(kind, days_back=60, days_ahead=200)
    if kind in _RACE_KINDS:
        mine = [e for e in evs if not e.get("is_minor")]
    else:
        mine = [e for e in evs if _athlete_matches(name, e)]
    upcoming = [e for e in mine if e["status"] != "post"]
    past = [e for e in mine if e["status"] == "post"][-5:]
    nxt = upcoming[0] if upcoming else None
    meta = _EVENT_META[kind]
    if nxt:
        t = _fmt_local(nxt["date"], "America/Mexico_City", True)
        ch = (nxt["channels"].get("MX") or [""])[0].replace(" (por confirmar)", "")
        if kind in _RACE_KINDS:
            title = f"Próxima carrera de {short}: {nxt['short_name']} {t} MX — dónde ver | DondeVer"
            h1 = f"{name}: próxima carrera, horarios en México y dónde ver"
            answer = f"La próxima carrera de <b>{short}</b> es el <b>{nxt['name']}</b>: <b>{t} hora de México</b> por <b>{ch}</b>."
        else:
            main = next((f for f in nxt["fights"] if _athlete_matches(name, {"fights": [f]})), None)
            opp = ""
            if main:
                others = [x["name"] for x in main["fighters"] if _short_team_name(x["name"], "").split()[-1].lower() not in name.lower()]
                opp = others[0] if others else ""
            title = f"Próxima pelea de {short}: {t} MX{(' vs ' + _short_team_name(opp, '')) if opp else ''} en {ch} | Dónde ver"
            h1 = f"{name}: próxima pelea, hora en México y dónde ver"
            answer = (f"La próxima pelea de <b>{short}</b>{(' contra <b>' + opp + '</b>') if opp else ''} es el "
                      f"<b>{t} hora de México</b> ({nxt['name']}) por <b>{ch}</b>.")
        desc = re.sub("<[^>]+>", "", answer) + f" Cartelera, horarios por país y canales en DondeVer."
    else:
        title = f"{name}: próxima pelea, fecha y dónde ver | DondeVer" if kind not in _RACE_KINDS else f"{name}: próxima carrera y dónde ver {meta['org']} | DondeVer"
        h1 = f"{name}: próximo evento y dónde ver"
        answer = f"<b>{short}</b> no tiene {'carrera' if kind in _RACE_KINDS else 'pelea'} programada por ahora. Abajo están los próximos eventos de {meta['org']}."
        desc = re.sub("<[^>]+>", "", answer)
        upcoming = [e for e in evs if e["status"] != "post" and not e.get("is_minor")][:6]
    return templates.TemplateResponse(request, "atleta.html", {
        "name": name, "short": short, "slug": slug, "kind": kind, "is_race": kind in _RACE_KINDS,
        "org_name": meta["org"], "league_slug": meta["league_slug"],
        "seo_title": title, "seo_h1": h1, "seo_desc": desc, "answer": answer,
        "nxt": nxt, "upcoming": upcoming[:8], "past": past,
        "fmt_day_time": lambda iso: _fmt_local(iso, "America/Mexico_City", True),
        "year": datetime.now(TZ_MX).year,
    })


@lru_cache(maxsize=1)
def _alias_slug_equipo() -> dict:
    """Slug del nombre completo → slug canónico del equipo.

    Medido en Search Console el 9 de octubre de 2026: el sitio servía DOS
    páginas distintas para el mismo equipo, cada una con su propio canonical
    apuntándose a sí misma. Google veía dos páginas compitiendo:

        /equipo/dodgers            2.552 clics
        /equipo/los-angeles-dodgers   14 clics
        /equipo/braves                73   ·  /equipo/atlanta-braves    96
        /equipo/cubs                  56   ·  /equipo/chicago-cubs      18
        /equipo/red-sox              147   ·  /equipo/boston-red-sox    18

    Y no eran copias idénticas: la versión larga de Dodgers anunciaba un
    partido distinto y viejo ("vs White Sox") que la corta ("vs Brewers"),
    porque cae en la ruta de respaldo que busca por texto en vez de leer la
    config. O sea que además de partir la señal, daba información falsa.

    El mapa se genera desde POPULAR_TEAMS, no se escribe a mano: para cada
    equipo se calcula el slug de su nombre completo y, si no coincide con la
    clave y esa clave no existe ya como página propia, apunta a la canónica.
    Así no se puede desincronizar con la config. Son 256 pares.
    """
    import unicodedata as _ud

    def _slug(s: str) -> str:
        s = _ud.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
        return re.sub(r"[^a-z0-9]+", "-", s).strip("-")

    mapa = {}
    for clave, info in POPULAR_TEAMS.items():
        s = _slug(info.get("name", ""))
        if s and s != clave and s not in POPULAR_TEAMS:
            mapa[s] = clave

    # Slugs retirados a mano. Lo de arriba sólo cubre los alias que SALEN del
    # nombre actual del equipo; cuando se corrige un slug, el viejo ya no se
    # deriva de nada y se quedaría devolviendo 404 con la URL publicada en el
    # sitemap. Aquí van esos casos, y no deberían ser muchos.
    #
    # cd-sabadell (04/11/2026): se publicó con el prefijo de ESPN, que está
    # mal — el club es el Centre d'Esports, CE. Vivió unas horas, pero salió
    # en el sitemap, así que se redirige en vez de romperlo.
    for viejo, nuevo in (("cd-sabadell", "sabadell"),):
        if viejo not in POPULAR_TEAMS and nuevo in POPULAR_TEAMS:
            mapa[viejo] = nuevo
    return mapa


def _canon_team_slug(team_slug: str) -> str:
    """Slug canónico del equipo. Devuelve el mismo si ya lo es."""
    return _alias_slug_equipo().get((team_slug or "").lower(), team_slug)


# Azul oscuro del sitio. Es el color que tiene hoy la cabecera, así que cuando
# no hay color de equipo la página no cambia en vez de ponerse gris.
_COLOR_NEUTRO = "#0f172a"


def _color_equipo(stats: dict) -> str:
    """Color de marca del equipo para teñir la cabecera, o el neutro del sitio.

    Dos cuidados. Primero, ESPN manda el hex sin "#" y a veces basura ("", "0",
    "ffffff"): se exige que sean 6 hexadecimales. Segundo, el blanco y los
    colores muy claros no sirven de fondo porque encima va texto blanco; para
    esos se usa el color alterno, y si tampoco sirve, el neutro.
    """
    def _usable(c: str):
        c = (c or "").strip().lstrip("#").lower()
        if len(c) != 6 or any(ch not in "0123456789abcdef" for ch in c):
            return None
        r, g, b = int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)
        # Luminancia percibida. Por encima de 0.72 el texto blanco no se lee.
        if (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255 > 0.72:
            return None
        return "#" + c

    if not isinstance(stats, dict):
        return _COLOR_NEUTRO
    return _usable(stats.get("team_color")) or _usable(stats.get("team_color_alt")) or _COLOR_NEUTRO


@app.get("/equipo/{team_slug}", response_class=HTMLResponse)
async def team_page(request: Request, team_slug: str):
    """Dynamic team page with today's games for that team."""
    _canon = _canon_team_slug(team_slug)
    if _canon != team_slug:
        return RedirectResponse(url=f"/equipo/{_canon}", status_code=301)
    # Resolve team info from slug
    team_info = POPULAR_TEAMS.get(team_slug)
    # Pilotos / peleadores viven en config.POPULAR_TEAMS (server.POPULAR_TEAMS es solo equipos)
    from config import POPULAR_TEAMS as _CFG_TEAMS
    _ath = _CFG_TEAMS.get(team_slug)
    if _ath and _ath.get("league") in _ATHLETE_LEAGUES:
        return await _athlete_page(request, team_slug, _ath)
    if team_info:
        # DOS nombres, y la diferencia importa (07/11/2026).
        #
        #   team_name_db  el que escribe ESPN. Es el que va a la BASE, porque
        #                 get_team_history / get_team_upcoming / get_team_channels
        #                 buscan con ILIKE '%nombre%' contra lo que ESPN guardó.
        #   team_name     el que ve el usuario y el que entra en title, H1 y meta.
        #
        # Normalmente son el mismo. Se separan cuando ESPN usa un nombre que
        # nadie busca: el Dépor es "Deportivo" para ESPN, pero la 2ª consulta
        # de TODO el sitio es "deportivo la coruña" (2.314 impresiones en 28
        # días). Cambiar `name` a secas habría dejado sus páginas de país sin
        # próximo partido, porque ILIKE '%Deportivo de La Coruña%' no casa con
        # la fila "Deportivo". Ver el comentario en config.POPULAR_TEAMS.
        team_name_db = team_info["name"]
        team_name = team_info.get("nombre_seo") or team_name_db
        team_sport = team_info.get("sport", "")
        team_league_seo = team_info.get("league", "")
        team_aka = team_info.get("aka", team_name)
    else:
        # Fallback for unknown slugs
        clean_slug = team_slug.replace("-", " ")
        resolved = TEAM_ALIASES.get(clean_slug, clean_slug)
        team_name = resolved.title()
        team_name_db = team_name
        team_sport = ""
        team_league_seo = ""
        team_aka = team_name

    # Search for games
    search_term = TEAM_ALIASES.get(team_slug.replace("-", " "), team_slug.replace("-", " "))
    # solo_equipos: aquí el término tiene que coincidir con un equipo del
    # partido, nunca con el nombre de la liga. Ver search_games en sports_api.
    games = await search_games(search_term, solo_equipos=True)

    # Get team info from first game found
    team_logo = ""
    team_league = ""
    if games:
        # Sin quitar acentos esto nunca acertaba con los equipos acentuados:
        # "america" no está dentro de "Club América", así que la cabecera del
        # América, el León y el Querétaro salía sin escudo.
        _busca = _sin_acentos(search_term)
        # El nombre solo NO basta cuando dos equipos de ligas distintas lo
        # comparten. search_games mira TODAS las ligas, y "caracas" está
        # dentro de "Leones del Caracas" (LVBP) igual que dentro de "Caracas"
        # (Liga FUTVE). Resultado en producción el 24/10/2026:
        # /equipo/caracas-fc salía con la liga, el escudo y el marcador del
        # equipo de béisbol.
        #
        # Se desempata por DEPORTE, no por liga. Dos razones, las dos medidas:
        #
        #  1. Filtrar por liga borraría partidos buenos. Cuatro valores de
        #     `league` en POPULAR_TEAMS no existen literalmente en LEAGUES
        #     —LMB, LMP, IndyCar y NASCAR—, así que a esos equipos se les
        #     habrían ido TODOS los partidos.
        #  2. Un equipo juega otras competiciones. El América en Concacaf o
        #     el Caracas en Libertadores no son "Liga MX" ni "Liga FUTVE",
        #     y son suyos igual.
        #
        # El deporte no tiene ese problema: un equipo de fútbol nunca aparece
        # en un partido de béisbol, y las copas son del mismo deporte.
        # CUIDADO CON LOS DOS VOCABULARIOS. El partido trae el deporte en
        # inglés —game["sport"] sale de LEAGUES[...][0]: "soccer",
        # "baseball"— y _DEPORTE_DE_LIGA lo da en español: "futbol",
        # "beisbol". Comparar en crudo daría siempre falso y habría borrado
        # los partidos de TODOS los equipos del sitio, no sólo los del
        # Caracas. Por eso se normalizan los dos lados.
        #
        # Y ante la duda NO se filtra: si cualquiera de los dos deportes no
        # está en la tabla, el partido se queda. Un partido de más es un
        # defecto; un equipo sin sus partidos es la página rota.
        _CANON_DEPORTE = {
            "soccer": "futbol", "futbol": "futbol",
            "baseball": "beisbol", "beisbol": "beisbol",
            "basketball": "basket", "basquetbol": "basket",
            "football": "americano", "college-football": "americano",
            "futbol americano": "americano",
            "hockey": "hockey",
            "mma": "mma", "boxing": "boxeo", "boxeo": "boxeo",
            "racing": "motor", "motor": "motor",
        }
        _esperado = _CANON_DEPORTE.get(
            (team_sport or _DEPORTE_DE_LIGA.get(
                (POPULAR_TEAMS.get(team_slug) or {}).get("league", ""), "")).lower())

        def _es_su_deporte(g) -> bool:
            if not _esperado:
                return True          # equipo autodescubierto o deporte raro
            d = _CANON_DEPORTE.get((g.get("sport") or "").lower())
            return d is None or d == _esperado

        for game in games:
            if not _es_su_deporte(game):
                continue
            if _busca in _sin_acentos(game["home"]["name"]):
                team_logo = game["home"].get("logo", "")
                team_league = game.get("league_name", "")
                break
            elif _busca in _sin_acentos(game["away"]["name"]):
                team_logo = game["away"].get("logo", "")
                team_league = game.get("league_name", "")
                break
        # `games` alimenta además el bloque "partido de hoy" de la plantilla.
        # Sin filtrarlo, /equipo/caracas-fc seguiría anunciando el juego de
        # Leones del Caracas como si fuera suyo.
        if _esperado:
            games = [g for g in games if _es_su_deporte(g)]

    # Fetch team stats (standings, record, etc.)
    stats = await get_team_stats(team_slug)

    # If we got stats but no logo from games, use logo from stats
    if not team_logo and stats.get("team_logo"):
        team_logo = stats["team_logo"]

    # Today's date in Spanish for dynamic SEO content
    DAYS_ES = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
    MONTHS_ES = ["enero", "febrero", "marzo", "abril", "mayo", "junio",
                 "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"]
    now_mx = datetime.now(TZ_MX)
    today_date_str = f"{DAYS_ES[now_mx.weekday()]} {now_mx.day} de {MONTHS_ES[now_mx.month - 1]} de {now_mx.year}"

    # Related teams: other teams from the same league for internal linking
    final_league = team_league or team_league_seo
    related_teams = []
    for slug, info in POPULAR_TEAMS.items():
        if slug != team_slug and info.get("league") == final_league:
            related_teams.append({"slug": slug, "name": info["name"]})

    # Fetch recent results and upcoming games for the team's league
    recent_results = []
    upcoming_games = []
    league_standings = []
    from sports_api import TEAM_LEAGUE_MAP
    league_info_map = TEAM_LEAGUE_MAP.get(team_slug)
    if league_info_map:
        t_sport, t_league = league_info_map
        # Fetch full league standings for the table
        try:
            league_standings = await get_league_standings(t_sport, t_league, limit=50)
        except Exception:
            pass
        # More days when no games today → richer page
        result_days = 7 if games else 14
        try:
            all_recent = await get_recent_league_results(t_sport, t_league, days=result_days, limit=30)
            # Filter for this team
            for r in all_recent:
                if (search_term.lower() in r["home"].lower() or
                    search_term.lower() in r["away"].lower()):
                    recent_results.append(r)
                if len(recent_results) >= (5 if games else 10):
                    break
        except Exception:
            pass
        try:
            all_upcoming = await get_upcoming_league_games(t_sport, t_league, days=10, limit=30)
            for u in all_upcoming:
                if (search_term.lower() in u["home"].lower() or
                    search_term.lower() in u["away"].lower()):
                    upcoming_games.append(u)
                if len(upcoming_games) >= 5:
                    break
        except Exception:
            pass

    # ── DB fallback: if ESPN returned nothing, use historical DB data ──
    #
    # El deporte NO es opcional aquí. Las tres consultas buscan por nombre con
    # ILIKE '%nombre%', y hay clubes cuyo nombre está dentro del de otro de
    # otro deporte. Medido en producción el 26/10/2026 en /equipo/caracas-fc,
    # un club de FÚTBOL de la Liga FUTVE:
    #
    #   PRÓXIMO PARTIDO   Leones del Caracas vs Tigres de Aragua   ← LVBP
    #   canales           Meridiano TV, Televen, BeisbolPlay       ← béisbol
    #   title             "Dónde ver Caracas vs Tigres de Aragua"
    #
    # "Caracas" casa con "Leones del Caracas". Es el mismo choque de nombres
    # que ya filtramos en `games` más arriba, pero por otro camino: este no
    # pasa por search_games, sale de nuestra propia base.
    #
    # t_sport viene de TEAM_LEAGUE_MAP y es el deporte técnico en inglés
    # ("soccer", "baseball"), que es lo que guarda la columna games.sport.
    _dep_db = (league_info_map[0] if league_info_map else "") or ""
    top_channels = []
    try:
        if not recent_results:
            # team_name_db, NO team_name: la base guarda el nombre de ESPN.
            db_history = await get_team_history(team_name_db, limit=5, sport=_dep_db)
            for h in db_history:
                recent_results.append({
                    "home": h["home_name"], "away": h["away_name"],
                    "home_score": h["home_score"], "away_score": h["away_score"],
                    "date": h["game_date"], "league": h.get("league_name", ""),
                    # league_slug se arrastra para recuperar la liga del
                    # equipo cuando hoy no juega. Ver el bloque de abajo.
                    "league_slug": h.get("league_slug", ""),
                })
        if not upcoming_games:
            db_upcoming = await get_team_upcoming(team_name_db, limit=5, sport=_dep_db)
            for u in db_upcoming:
                import json as _json_mod
                ch_list = _json_mod.loads(u.get("channels_json", "[]")) if u.get("channels_json") else []
                upcoming_games.append({
                    "home": u["home_name"], "away": u["away_name"],
                    "date_utc": str(u.get("date_utc", "")),
                    "league": u.get("league_name", ""),
                    "league_slug": u.get("league_slug", ""),
                    "channels": ch_list,
                })
        # Top channels for this team (always try)
        top_channels = await get_team_channels(team_name_db, sport=_dep_db)
    except Exception:
        pass  # DB unavailable — degrade gracefully

    # ── Enlace a la ficha de cada próximo partido ──
    #
    # Va DESPUÉS del bloque de arriba a propósito: upcoming_games se llena por
    # dos caminos —ESPN y, si ESPN no trae nada, la base— y hay que anotar los
    # dos. Si esto estuviera dentro del try, los equipos servidos desde la base
    # se quedarían sin enlace, que son justo los que menos tráfico tienen.
    #
    # Hasta hoy la ficha del partido de mañana no la enlazaba NADIE. El bloque
    # "Próximo partido" y el calendario pintaban el rival, la hora y el canal
    # en <div> planos. Ver _url_partido_proximo para los números de GSC.
    for _u in upcoming_games:
        _u["url"] = _url_partido_proximo(_u, _dep_db)

    # ── La liga del equipo los días que NO juega ──
    #
    # team_league salía ÚNICAMENTE de los partidos de hoy. Un equipo sin
    # partido se quedaba sin liga, y detrás de ella se caían cuatro cosas,
    # todas medidas el 30/10/2026 en /equipo/poblense y en
    # /equipo/auriense-cented-academy, las dos páginas que más tráfico de
    # España trajeron el día anterior:
    #
    #   · el breadcrumb visible → "Inicio > > Poblense", con el enlace
    #     apuntando a "/liga/" a secas
    #   · el BreadcrumbList del schema → el mismo hueco, para Google
    #   · el enlace al calendario y la tabla de la liga → no se pintaba
    #   · los mercados de la guía "cómo ver" → se caía al texto por defecto
    #
    # Las fuentes van de la más fiable a la menos. La base guarda league_slug
    # y league_name del día que el equipo jugó, así que es la buena: da el
    # slug ya resuelto, sin tener que deducirlo del nombre.
    _liga_slug_db = ""
    if not team_league:
        for _fuente in (upcoming_games, recent_results):
            for _r in _fuente:
                if _r.get("league"):
                    team_league = _r["league"]
                    _liga_slug_db = _r.get("league_slug") or ""
                    break
            if team_league:
                break

    # El slug de la liga para el breadcrumb y los enlaces internos.
    #
    # La plantilla lo sacaba con el filtro `channel_slug`, que es el
    # slugificador de CANALES, no de ligas. De los 66 nombres de liga
    # configurados, 27 NO coinciden con su slug real, y league_page devuelve
    # un 404 duro cuando el slug no está en ALL_LEAGUES. Es decir: 27 ligas
    # tenían el breadcrumb enlazando a un 404, en la página visible y en el
    # schema. Entre ellas, las de nuestros mercados:
    #
    #   "Liga Mexicana del Pacífico" → /liga/liga-mexicana-del-pacifico  (es /liga/lmp)
    #   "Liga Mexicana de Béisbol"   → /liga/liga-mexicana-de-beisbol    (es /liga/lmb)
    #   "Liga FUTVE"                 → /liga/liga-futve                  (es /liga/futve)
    #   "LPF Panamá"                 → /liga/lpf-panama                  (es /liga/liga-panama)
    #   "Liga BetPlay"               → /liga/liga-betplay                (es /liga/liga-colombia)
    #   "Liga 1 Perú"                → /liga/liga-1-peru                 (es /liga/liga-peru)
    #   "Primera Chile", "LigaPro Ecuador", "Copa Libertadores",
    #   "Copa Sudamericana", "Champions League", "Copa Oro"…
    #
    # _SLUG_DE_LIGA es el mapa autoritativo (se construye desde ALL_LEAGUES),
    # y TEAM_LEAGUE_MAP sirve de última red para los equipos fijos.
    _liga_final = team_league or team_league_seo
    liga_slug = ""
    if _liga_slug_db in ALL_LEAGUES:
        liga_slug = _liga_slug_db
    if not liga_slug:
        liga_slug = _SLUG_DE_LIGA.get(_liga_final, "")
    if not liga_slug and league_info_map:
        _id_liga = league_info_map[1]
        liga_slug = next((s for s, t in ALL_LEAGUES.items() if t[1] == _id_liga), "")
    # Si la liga se recuperó por slug pero seguimos sin nombre, el nombre
    # oficial sale de la propia configuración. Nunca se inventa.
    if liga_slug and not _liga_final:
        _liga_final = ALL_LEAGUES[liga_slug][2]
        team_league = _liga_final

    # related_teams se calculó antes de recuperar la liga, así que para un
    # equipo sin partido hoy salía siempre vacío: cero enlaces internos.
    if not related_teams and _liga_final:
        related_teams = [{"slug": s, "name": i["name"]}
                         for s, i in POPULAR_TEAMS.items()
                         if s != team_slug and i.get("league") == _liga_final]

    # Fetch team news from ESPN
    team_news = []
    if league_info_map:
        t_sport, t_league = league_info_map
        try:
            # team_name_db: las noticias se filtran contra titulares de ESPN,
            # que escribe "Deportivo", no "Deportivo de La Coruña".
            team_news = await fetch_team_news(t_sport, t_league, team_name_db, limit=5)
        except Exception:
            pass

    # Fetch MercadoLibre product images for the team (cached 24h each)
    # Fetch all 3 product types in parallel for speed
    meli_jersey, meli_gorra, meli_acc = None, None, None
    try:
        meli_jersey, meli_gorra, meli_acc = await asyncio.gather(
            fetch_meli_product_image(f"jersey {team_name} oficial"),
            fetch_meli_product_image(f"gorra {team_name}"),
            fetch_meli_product_image(f"{team_name} accesorios futbol"),
            return_exceptions=True,
        )
        # If any returned an exception, set to None
        if isinstance(meli_jersey, Exception): meli_jersey = None
        if isinstance(meli_gorra, Exception): meli_gorra = None
        if isinstance(meli_acc, Exception): meli_acc = None
    except Exception:
        pass

    # Fetch TheSportsDB team info for sportsdb-only leagues
    sportsdb_team_info = {}
    if league_info_map and league_info_map[1].startswith("sportsdb:"):
        try:
            # Find team_id from standings (computed from season events)
            league_id = league_info_map[1].split(":")[1]
            sdb_standings = await compute_sportsdb_standings(league_id)
            for entry in sdb_standings:
                if (search_term.lower() in entry["team_name"].lower() or
                        entry["team_name"].lower() in search_term.lower()):
                    sdb_team_id = entry.get("team_id", "")
                    if sdb_team_id:
                        sportsdb_team_info = await fetch_sportsdb_team_info(sdb_team_id)
                        # Use SportsDB badge as logo if we don't have one
                        if not team_logo and sportsdb_team_info.get("badge"):
                            team_logo = sportsdb_team_info["badge"]
                    break
        except Exception:
            pass

    # Build form guide from recent results (W/D/L last 5)
    form_guide = []
    for r in recent_results[:5]:
        h_score = int(r.get("home_score", 0) or 0)
        a_score = int(r.get("away_score", 0) or 0)
        is_home = search_term.lower() in r.get("home", "").lower()
        team_score = h_score if is_home else a_score
        opp_score = a_score if is_home else h_score
        if team_score > opp_score:
            form_guide.append("W")
        elif team_score < opp_score:
            form_guide.append("L")
        else:
            form_guide.append("D")

    # ── MLB fuera de temporada ────────────────────────────────────────────
    #
    # De octubre a febrero, 29 de los 30 equipos de MLB no juegan y su ficha no
    # tiene nada que decir. Siguen recibiendo ~140.000 impresiones en 90 días
    # por "programación de <equipo>" con 17 clics (GSC, 17/10/2026). El título
    # ya se arregló; esto es para que la página responda de verdad: cuándo
    # vuelven, contra quién, y el calendario completo de pretemporada.
    #
    # Sólo se activa si no juega hoy y su siguiente partido está a más de 21
    # días —el mismo umbral que usa _build_team_seo— para que un equipo en
    # playoffs o en temporada nunca vea este bloque.
    offseason = None
    if team_sport == "beisbol" and not games:
        _lejos = not upcoming_games
        if upcoming_games:
            try:
                _u0 = upcoming_games[0]
                _du = datetime.fromisoformat(
                    (_u0.get("date_utc") or _u0.get("date") or "").replace("Z", "+00:00"))
                if _du.tzinfo:
                    _lejos = (_du - datetime.now(_du.tzinfo)).days > 21
            except (ValueError, TypeError):
                _lejos = False
        if _lejos:
            try:
                from sports_api import fetch_mlb_offseason
                offseason = await fetch_mlb_offseason(team_name_db)
            except Exception as e:
                logger.warning("offseason MLB %s falló: %s", team_slug, e)

    # Build dynamic FAQ based on real data (not boilerplate)
    faq_items = _build_team_faq(
        team_name=team_name,
        team_sport=team_sport,
        team_league=team_league or team_league_seo,
        stats=stats,
        games=games,
        upcoming_games=upcoming_games,
        recent_results=recent_results,
        today_date_str=today_date_str,
    )

    # Dynamic SEO title/description answering "¿a qué hora y en qué canal?"
    seo = _build_team_seo(
        team_name=team_name,
        team_league=team_league or team_league_seo,
        search_term=search_term,
        games=games,
        upcoming_games=upcoming_games,
        recent_results=recent_results,
        is_nfl=(team_sport == "futbol americano"),
        offseason=offseason,
    )

    # ── ¿Esto es un equipo de verdad? ──────────────────────────────────────
    #
    # Hasta hoy /equipo/cualquier-cosa devolvía 200 con una página completa:
    # /equipo/asdfghjkl salía titulada "Dónde ver Asdfghjkl hoy: horario, canal
    # y streaming". Una fábrica de soft 404 — cada URL inventada que alguien
    # enlace, o que Google adivine, se vuelve una página indexable y vacía.
    # Search Console reporta 31 soft 404 y 731 "descubiertas: sin indexar";
    # esto alimenta las dos, y de paso se come presupuesto de rastreo que
    # hace falta para las páginas buenas.
    #
    # El filtro NO es una lista blanca: los equipos se autodescubren de los
    # juegos del día y una lista fija rompería a los nuevos. La prueba es por
    # datos — si no está en nuestros catálogos Y además no tiene absolutamente
    # nada (ni juego hoy, ni resultados, ni próximos, ni stats, ni escudo),
    # entonces no es un equipo, es ruido.
    from sports_api import TEAM_LEAGUE_MAP as _TLM  # se importa por función en este archivo
    _conocido = (team_slug in POPULAR_TEAMS
                 or team_slug in _TLM
                 or team_slug in EN_TEAMS)
    _hay_datos = any((games, recent_results, upcoming_games, stats,
                      team_logo, sportsdb_team_info))
    if not _conocido and not _hay_datos:
        logger.info("equipo inexistente: %s", team_slug)
        return templates.TemplateResponse(
            request, "404.html", status_code=404,
            context={"message": "No encontramos este equipo. "
                                "Busca el tuyo desde la portada."},
        )

    _r = templates.TemplateResponse(request, "team.html", {
        # Alterna en inglés (solo equipos de EE.UU. con versión traducida)
        "en_alt": f"{APP_URL}/en/{team_slug}" if team_slug in EN_TEAMS else "",
        "seo_title": seo["title"],
        "seo_desc": seo["desc"],
        "seo_h1": seo["h1"],
        "team_name": team_name,
        "team_slug": team_slug,
        "team_logo": team_logo,
        # Color de marca que publica ESPN. Puede venir vacío (ligas de
        # TheSportsDB, o equipos sin color en la API): la plantilla cae al
        # azul oscuro del sitio, que es el aspecto actual.
        "team_color": _color_equipo(stats),
        # Los países a los que enlaza "Ver en …". La plantilla tenía una lista
        # fija de diez escrita a mano que NO incluía España — justo el mercado
        # que mejor paga y donde está la diáspora. Y además enlazaba a países
        # que el sitemap ya no publica, así que los enlaces internos y el
        # sitemap se contradecían. Ahora salen los dos de _paises_de_equipo.
        "paises_ficha": [(cs, TEAM_COUNTRY_SEO[cs]["name"], TEAM_COUNTRY_SEO[cs]["flag"])
                         for cs in _paises_de_equipo(team_slug) if cs in TEAM_COUNTRY_SEO],
        # Los mismos países, con código ISO, para el aviso de diáspora de
        # arriba. Ver _paises_diaspora: quita México y el país propio de la
        # liga, y el navegador enseña el que toca.
        "paises_diaspora": _paises_diaspora(team_slug),
        # Rivalidades de este equipo. Lista vacía para los ~280 equipos que no
        # están en _CLASICOS; la plantilla no pinta nada en ese caso.
        "clasicos_equipo": _clasicos_de_equipo(team_slug),
        "team_league": team_league or team_league_seo,
        # Slug de la liga y países que nombra su guía. Antes la plantilla
        # deducía la liga del DEPORTE y escribía "(MLB)" para cualquier equipo
        # de béisbol. Ver _SLUG_DE_LIGA y el bloque que resuelve liga_slug.
        "liga_slug": liga_slug,
        # Título recién ganado, si este equipo es el campeón o el subcampeón
        # de una competencia que acaba de cerrar. Sale del MISMO bloque
        # `campeon` que pinta /liga/{slug}: una sola fuente, curada a mano y
        # verificada. Si se duplicara aquí, tarde o temprano una de las dos
        # copias diría otra cosa.
        #
        # El 31/10/2026 /equipo/valkyries recibió 16 clics y 315 impresiones
        # el día del séptimo juego de las Finales de la WNBA, y la ficha no
        # decía ni que hubiera Finales.
        "titulo_reciente": _titulo_reciente(team_slug, liga_slug),
        "mercados": _mercados(liga_slug),
        "team_sport": team_sport,
        "team_aka": team_aka,
        "games": games,
        "stats": stats,
        "format_mx_time": format_mx_time,
        "format_mx_day_time": format_mx_day_time,
        "today_date_str": today_date_str,
        "related_teams": related_teams,
        "recent_results": recent_results,
        "upcoming_games": upcoming_games,
        "team_news": team_news,
        "meli_jersey": meli_jersey,
        "meli_gorra": meli_gorra,
        "meli_acc": meli_acc,
        "league_standings": league_standings,
        "form_guide": form_guide,
        "faq_items": faq_items,
        "top_channels": top_channels,
        "nfl_team_extra": NFL_TEAM_EXTRA.get(team_slug) if team_sport == "futbol americano" else None,
        "nfl_advanced": await get_nfl_team_advanced_stats(team_slug) if team_sport == "futbol americano" else {},
        "sportsdb_team_info": sportsdb_team_info,
        # Sólo llega con dato cuando el equipo es de MLB y está fuera de
        # temporada. Para los otros ~290 equipos es None y la plantilla no
        # pinta nada.
        "offseason": offseason,
        # Misma zona que usó el título. Si la plantilla siguiera con la de
        # México por su cuenta, la página diría dos horas del mismo partido.
        # Ver _tz_de_liga.
        "tz_pagina": _tz_de_liga(final_league)[0],
        "tz_frase": _tz_de_liga(final_league)[2],
        "fecha_larga": _fecha_larga,
    })
    # Sin partido hoy no hay marcador ni hora que puedan quedar viejos: la
    # página es la misma durante horas. Se manda al caché de 30 minutos para
    # dejar de re-renderizarla cada 5. Con partido hoy NO se toca: ahí el TTL
    # corto de siempre es lo correcto.
    if not games:
        _r.headers["x-dv-ttl"] = str(_TTL_LARGO)
    return _r


# ── Programmatic SEO pages ────────────────────────────────

# Country data for team × country pages
# ── Cómo se dice "en vivo" en cada mercado ──────────────────────────────
#
# Medido en Search Console el 19/10/2026, 90 días. España son 985 clics y
# 43.600 impresiones, pero con un vocabulario que no es el nuestro:
#
#   partidos de hoy en directo gratis                81 impr · pos  2,0
#   dónde mirar toronto raptors contra miami heat    17      · CTR 17,6 %
#   dónde mirar colorado rockies contra san diego     6      · CTR 33,3 %
#   wnba en directo                                   3      · CTR 66,7 %
#
# Y lo que cuesta dinero, filtrando "directo" en todos los países:
#
#   premier league en directo      26 impr · 0 clics · pos 37,1
#   ligue 1 en directo             20      · 0      · pos 32,0
#   atlético de madrid en directo  17      · 0      · pos 20,8
#   endesa en directo               7      · 0      · pos 37,7
#
# Cero clics en todas. Para "en vivo" estamos en posición 6-8; para la misma
# consulta dicha a la española estamos en la página 3 o 4.
#
# Esto NO es meter sinónimos a la fuerza en todos los textos —eso se lee mal
# y Google lo castiga—. Es decir cada cosa como se dice en el sitio donde se
# lee, y sólo en las páginas donde el país lo fija la URL (/equipo/x/en/espana),
# nunca adivinándolo, para no servirle a Google algo distinto que al visitante.
VOCABULARIO_PAIS = {
    # España: "en directo" en vez de "en vivo". "Mirar" aparece en las
    # consultas con mejor CTR del país, pero "ver" también se usa allí y es lo
    # que trae clics hoy ("donde ver boca juniors hoy en españa"), así que no
    # se cambia el verbo: se cambia sólo lo que el dato respalda sin ambigüedad.
    "espana": {"en_vivo": "en directo"},
}
_VOCAB_POR_DEFECTO = {"en_vivo": "en vivo"}


def vocab(country_slug: str, palabra: str) -> str:
    """La palabra como se dice en ese país. Cae al español neutro."""
    return (VOCABULARIO_PAIS.get(country_slug) or _VOCAB_POR_DEFECTO).get(
        palabra, _VOCAB_POR_DEFECTO.get(palabra, palabra))


TEAM_COUNTRY_SEO = {
    "mexico": {"name": "México", "flag": "🇲🇽", "code": "MX"},
    "estados-unidos": {"name": "Estados Unidos", "flag": "🇺🇸", "code": "US"},
    "venezuela": {"name": "Venezuela", "flag": "🇻🇪", "code": "VE"},
    "panama": {"name": "Panamá", "flag": "🇵🇦", "code": "PA"},
    "republica-dominicana": {"name": "República Dominicana", "flag": "🇩🇴", "code": "DO"},
    "argentina": {"name": "Argentina", "flag": "🇦🇷", "code": "AR"},
    "colombia": {"name": "Colombia", "flag": "🇨🇴", "code": "CO"},
    "chile": {"name": "Chile", "flag": "🇨🇱", "code": "CL"},
    "peru": {"name": "Perú", "flag": "🇵🇪", "code": "PE"},
    "ecuador": {"name": "Ecuador", "flag": "🇪🇨", "code": "EC"},
    "espana": {"name": "España", "flag": "🇪🇸", "code": "ES"},
}

# _TODOS (línea ~6207) tiene estos once países escritos a mano, porque se usa
# 2.250 líneas antes de que exista este diccionario. Si algún día añadimos un
# país aquí y olvidamos el otro sitio, que se note al arrancar y no meses
# después en forma de páginas que nunca se enlazaron.
assert list(TEAM_COUNTRY_SEO) == _TODOS, (
    "TEAM_COUNTRY_SEO y _TODOS no coinciden: "
    f"sobran {set(TEAM_COUNTRY_SEO) - set(_TODOS)}, "
    f"faltan {set(_TODOS) - set(TEAM_COUNTRY_SEO)}"
)

# Channels available per country for each league
# Updated Aug 2026 — sources: RÉCORD, Infobae, Mediotiempo
LEAGUE_CHANNELS_BY_COUNTRY = {
    "Liga MX": {
        "mexico": [
            {"name": "TUDN", "type": "Cable", "sports": "Liga MX en vivo"},
            {"name": "Canal 5", "type": "TV Abierta", "sports": "América, Pumas, Monterrey selectos"},
            {"name": "Azteca 7", "type": "TV Abierta", "sports": "Tigres, Puebla, Necaxa selectos"},
            {"name": "Fox Sports MX", "type": "Cable", "sports": "León, Pachuca, Tijuana, Querétaro"},
            {"name": "ViX Premium", "type": "Streaming", "sports": "América, Cruz Azul, Pumas, Monterrey, Santos y Atlas"},
            {"name": "Amazon Prime", "type": "Streaming", "sports": "Chivas (exclusivo)"},
            {"name": "ESPN MX / Disney+", "type": "Cable/Streaming", "sports": "Atlético de San Luis"},
        ],
        "estados-unidos": [
            {"name": "TUDN / Univision", "type": "Cable/TV", "sports": "Liga MX en español"},
            {"name": "ViX Premium", "type": "Streaming", "sports": "Equipos de TUDN (no toda la liga)"},
            {"name": "FOX Deportes", "type": "Cable", "sports": "Liga MX selectos"},
        ],
        "argentina": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "Liga MX selectos"},
            {"name": "Disney+", "type": "Streaming", "sports": "Liga MX vía ESPN"},
        ],
        "colombia": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "Liga MX selectos"},
            {"name": "Disney+", "type": "Streaming", "sports": "Liga MX vía ESPN"},
        ],
        "chile": [
            {"name": "ESPN Chile", "type": "Cable", "sports": "Liga MX selectos"},
            {"name": "Disney+", "type": "Streaming", "sports": "Liga MX vía ESPN"},
        ],
        "peru": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "Liga MX selectos"},
            {"name": "Disney+", "type": "Streaming", "sports": "Liga MX vía ESPN"},
        ],
        "ecuador": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "Liga MX selectos"},
            {"name": "Disney+", "type": "Streaming", "sports": "Liga MX vía ESPN"},
        ],
        "venezuela": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "Liga MX selectos"},
            {"name": "Disney+", "type": "Streaming", "sports": "Liga MX vía ESPN"},
        ],
        "panama": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "Liga MX selectos"},
            {"name": "Disney+", "type": "Streaming", "sports": "Liga MX vía ESPN"},
        ],
        "republica-dominicana": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "Liga MX selectos"},
            {"name": "Disney+", "type": "Streaming", "sports": "Liga MX vía ESPN"},
        ],
    },
    "Premier League": {
        "espana": [
            {"name": "DAZN España", "type": "Streaming", "sports": "Premier League íntegra (derechos hasta 2027/28)"},
            {"name": "Movistar Plus+", "type": "Cable/Streaming", "sports": "Un partido por jornada"},
        ],
        "mexico": [
            {"name": "Fox Sports MX", "type": "Cable", "sports": "Premier League en vivo"},
            {"name": "Max", "type": "Streaming", "sports": "Premier League completa"},
            {"name": "TNT Sports", "type": "Cable", "sports": "Premier League selectos"},
        ],
        "estados-unidos": [
            {"name": "NBC / USA Network", "type": "Cable/TV", "sports": "Premier League selectos"},
            {"name": "Peacock", "type": "Streaming", "sports": "Premier League completa"},
            {"name": "Telemundo", "type": "TV Abierta", "sports": "Premier League en español"},
        ],
        "argentina": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "Premier League en vivo"},
            {"name": "Disney+", "type": "Streaming", "sports": "Premier League completa"},
        ],
        "colombia": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "Premier League en vivo"},
            {"name": "Disney+", "type": "Streaming", "sports": "Premier League completa"},
        ],
        "chile": [
            {"name": "ESPN Chile", "type": "Cable", "sports": "Premier League en vivo"},
            {"name": "Disney+", "type": "Streaming", "sports": "Premier League completa"},
        ],
        "peru": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "Premier League en vivo"},
            {"name": "Disney+", "type": "Streaming", "sports": "Premier League completa"},
        ],
        "ecuador": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "Premier League en vivo"},
            {"name": "Disney+", "type": "Streaming", "sports": "Premier League completa"},
        ],
        "venezuela": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "Premier League en vivo"},
            {"name": "Disney+", "type": "Streaming", "sports": "Premier League completa"},
        ],
        "panama": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "Premier League en vivo"},
            {"name": "Disney+", "type": "Streaming", "sports": "Premier League completa"},
        ],
        "republica-dominicana": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "Premier League en vivo"},
            {"name": "Disney+", "type": "Streaming", "sports": "Premier League completa"},
        ],
    },
    "La Liga": {
        "espana": [
            {"name": "Movistar Plus+", "type": "Cable/Streaming", "sports": "LaLiga: 5 partidos por jornada (lote D1)"},
            {"name": "DAZN España", "type": "Streaming", "sports": "LaLiga: 5 partidos por jornada (lote D2) + 1 gratis por jornada"},
            {"name": "Orange TV", "type": "Cable/Streaming", "sports": "Un partido por jornada"},
            {"name": "Vodafone TV", "type": "Cable/Streaming", "sports": "Revende los canales de Movistar y DAZN"},
        ],
        "mexico": [
            {"name": "SKY", "type": "Cable", "sports": "La Liga en vivo"},
            {"name": "Blue To Go", "type": "Streaming", "sports": "La Liga completa"},
        ],
        "estados-unidos": [
            {"name": "ESPN+", "type": "Streaming", "sports": "La Liga completa"},
            {"name": "ESPN Deportes", "type": "Cable", "sports": "La Liga en español"},
        ],
        "argentina": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "La Liga en vivo"},
            {"name": "Disney+", "type": "Streaming", "sports": "La Liga completa"},
        ],
        "colombia": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "La Liga en vivo"},
            {"name": "Disney+", "type": "Streaming", "sports": "La Liga completa"},
        ],
        "chile": [
            {"name": "ESPN Chile", "type": "Cable", "sports": "La Liga en vivo"},
            {"name": "Disney+", "type": "Streaming", "sports": "La Liga completa"},
        ],
        "peru": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "La Liga en vivo"},
            {"name": "Disney+", "type": "Streaming", "sports": "La Liga completa"},
        ],
        "ecuador": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "La Liga en vivo"},
            {"name": "Disney+", "type": "Streaming", "sports": "La Liga completa"},
        ],
        "venezuela": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "La Liga en vivo"},
            {"name": "Disney+", "type": "Streaming", "sports": "La Liga completa"},
        ],
        "panama": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "La Liga en vivo"},
            {"name": "Disney+", "type": "Streaming", "sports": "La Liga completa"},
        ],
        "republica-dominicana": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "La Liga en vivo"},
            {"name": "Disney+", "type": "Streaming", "sports": "La Liga completa"},
        ],
    },
    # ── Copa del Rey ────────────────────────────────────────────────────
    #
    # No estaba en esta tabla, y es la competición que más tráfico de España
    # nos trajo: el 29/10/2026 España fue el primer país del sitio con 280 de
    # los 727 clics del día, casi todos en fichas de clubes modestos de la
    # primera ronda (Poblense, Auriense, Cieza, Ribadesella, Numancia…).
    # Sin entrada aquí, /equipo/{slug}/en/espana caía al canal por defecto
    # del país, que dice "Por confirmar".
    #
    # Reparto verificado el 30/10/2026 para la temporada 2026/27 en la guía
    # de Sport Aragón del 27/10/2026 (formato, calendario y televisión):
    # https://www.sportaragon.com/futbol-aragon/copa-rey-2026-27-formato-calendario-fechas-todas-rondas-donde-verla/20261027101124161838.html
    #
    # Lo que NO se pone aquí porque no está confirmado: DAZN (esta temporada
    # no tiene ningún partido de Copa) y Vodafone (tampoco tiene la Copa).
    # Las autonómicas sí emiten, pero cada una solo a sus equipos y solo en
    # las rondas iniciales, así que van descritas, no como canal del torneo.
    "Copa del Rey": {
        "espana": [
            {"name": "Movistar Plus+", "type": "Cable/Streaming",
             "sports": "Tiene los derechos: el partido destacado de cada ronda"},
            {"name": "Orange TV", "type": "Cable/Streaming",
             "sports": "Mismos partidos que Movistar, por su acuerdo con Telefónica"},
            {"name": "La 1 / RTVE Play", "type": "TV Abierta (gratis)",
             "sports": "TVE se suma en las rondas finales, en abierto"},
            {"name": "Teledeporte", "type": "TV Abierta (gratis)",
             "sports": "Partidos de Copa en abierto junto a La 1"},
            {"name": "Televisiones autonómicas", "type": "TV Abierta (gratis)",
             "sports": "En las primeras rondas, cada una a los clubes de su comunidad"},
        ],
    },
    "Champions League": {
        "espana": [
            {"name": "Movistar Plus+", "type": "Cable/Streaming", "sports": "Champions League: exclusiva junto a Orange"},
            {"name": "Orange TV", "type": "Cable/Streaming", "sports": "Champions League: exclusiva junto a Movistar"},
            {"name": "La 1 / RTVE Play", "type": "TV Abierta (gratis)", "sports": "Solo la final"},
        ],
        "mexico": [
            {"name": "Fox Sports MX", "type": "Cable", "sports": "Champions League en vivo"},
            {"name": "Max", "type": "Streaming", "sports": "Champions League completa"},
            {"name": "TNT Sports", "type": "Cable", "sports": "Champions League selectos"},
        ],
        "estados-unidos": [
            {"name": "CBS / CBSSN", "type": "Cable/TV", "sports": "Champions League selectos"},
            {"name": "Paramount+", "type": "Streaming", "sports": "Champions League completa"},
            {"name": "TUDN / Univision", "type": "Cable/TV", "sports": "Champions en español"},
        ],
        "argentina": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "Champions League en vivo"},
            {"name": "Disney+", "type": "Streaming", "sports": "Champions League completa"},
        ],
        "colombia": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "Champions League en vivo"},
            {"name": "Disney+", "type": "Streaming", "sports": "Champions League completa"},
        ],
        "chile": [
            {"name": "ESPN Chile", "type": "Cable", "sports": "Champions League en vivo"},
            {"name": "Disney+", "type": "Streaming", "sports": "Champions League completa"},
        ],
        "peru": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "Champions League en vivo"},
            {"name": "Disney+", "type": "Streaming", "sports": "Champions League completa"},
        ],
        "ecuador": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "Champions League en vivo"},
            {"name": "Disney+", "type": "Streaming", "sports": "Champions League completa"},
        ],
        "venezuela": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "Champions League en vivo"},
            {"name": "Disney+", "type": "Streaming", "sports": "Champions League completa"},
        ],
        "panama": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "Champions League en vivo"},
            {"name": "Disney+", "type": "Streaming", "sports": "Champions League completa"},
        ],
        "republica-dominicana": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "Champions League en vivo"},
            {"name": "Disney+", "type": "Streaming", "sports": "Champions League completa"},
        ],
    },
    "NFL": {
        "espana": [
            {"name": "DAZN España", "type": "Streaming", "sports": "NFL en exclusiva: temporada regular, playoffs y Super Bowl"},
            {"name": "NFL Game Pass", "type": "Streaming", "sports": "Todos los partidos"},
        ],
        "mexico": [
            {"name": "ESPN MX / Disney+", "type": "Cable/Streaming", "sports": "MNF, SNF, Playoffs AFC"},
            {"name": "Fox Sports MX", "type": "Cable", "sports": "TNF, domingos, Playoffs NFC"},
            {"name": "TUDN / ViX", "type": "Cable/Streaming", "sports": "Juegos en español"},
            {"name": "Netflix", "type": "Streaming", "sports": "Navidad, Thanksgiving selectos"},
            {"name": "Canal 5", "type": "TV Abierta", "sports": "Juegos selectos"},
        ],
        "estados-unidos": [
            {"name": "FOX / CBS / NBC / ABC", "type": "TV Abierta", "sports": "Juegos del domingo y especiales"},
            {"name": "ESPN / ESPN2", "type": "Cable", "sports": "Monday Night Football"},
            {"name": "Amazon Prime", "type": "Streaming", "sports": "Thursday Night Football"},
            {"name": "Netflix", "type": "Streaming", "sports": "Navidad, Thanksgiving selectos"},
            {"name": "NFL+", "type": "Streaming", "sports": "Juegos locales y out-of-market"},
            {"name": "Peacock", "type": "Streaming", "sports": "Sunday Night Football, exclusivos"},
        ],
        "argentina": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "NFL en vivo"},
            {"name": "Disney+", "type": "Streaming", "sports": "NFL completa"},
        ],
        "colombia": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "NFL en vivo"},
            {"name": "Disney+", "type": "Streaming", "sports": "NFL completa"},
        ],
        "chile": [
            {"name": "ESPN Chile", "type": "Cable", "sports": "NFL en vivo"},
            {"name": "Disney+", "type": "Streaming", "sports": "NFL completa"},
        ],
        "peru": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "NFL en vivo"},
            {"name": "Disney+", "type": "Streaming", "sports": "NFL completa"},
        ],
        "ecuador": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "NFL en vivo"},
            {"name": "Disney+", "type": "Streaming", "sports": "NFL completa"},
        ],
        "venezuela": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "NFL en vivo"},
            {"name": "Disney+", "type": "Streaming", "sports": "NFL completa"},
        ],
        "panama": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "NFL en vivo"},
            {"name": "Disney+", "type": "Streaming", "sports": "NFL completa"},
        ],
        "republica-dominicana": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "NFL en vivo"},
            {"name": "Disney+", "type": "Streaming", "sports": "NFL completa"},
        ],
    },
    "NBA": {
        "espana": [
            {"name": "Prime Video", "type": "Streaming", "sports": "NBA en vivo"},
            {"name": "DAZN España", "type": "Streaming", "sports": "NBA en vivo"},
            {"name": "NBA League Pass", "type": "Streaming", "sports": "Todos los partidos"},
        ],
        "mexico": [
            {"name": "ESPN MX / Disney+", "type": "Cable/Streaming", "sports": "NBA en vivo"},
            {"name": "Amazon Prime", "type": "Streaming", "sports": "NBA selectos"},
            {"name": "NBA League Pass", "type": "Streaming", "sports": "Todos los juegos NBA"},
        ],
        "estados-unidos": [
            {"name": "ESPN / TNT / ABC", "type": "Cable/TV", "sports": "NBA en vivo"},
            {"name": "NBA League Pass", "type": "Streaming", "sports": "Todos los juegos fuera de mercado"},
            {"name": "Max", "type": "Streaming", "sports": "NBA en TNT/TBS"},
            {"name": "Amazon Prime", "type": "Streaming", "sports": "NBA selectos"},
        ],
        "argentina": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "NBA en vivo"},
            {"name": "Disney+", "type": "Streaming", "sports": "NBA completa"},
        ],
        "colombia": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "NBA en vivo"},
            {"name": "Disney+", "type": "Streaming", "sports": "NBA completa"},
        ],
        "chile": [
            {"name": "ESPN Chile", "type": "Cable", "sports": "NBA en vivo"},
            {"name": "Disney+", "type": "Streaming", "sports": "NBA completa"},
        ],
        "peru": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "NBA en vivo"},
            {"name": "Disney+", "type": "Streaming", "sports": "NBA completa"},
        ],
        "ecuador": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "NBA en vivo"},
            {"name": "Disney+", "type": "Streaming", "sports": "NBA completa"},
        ],
        "venezuela": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "NBA en vivo"},
            {"name": "Disney+", "type": "Streaming", "sports": "NBA completa"},
        ],
        "panama": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "NBA en vivo"},
            {"name": "Disney+", "type": "Streaming", "sports": "NBA completa"},
        ],
        "republica-dominicana": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "NBA en vivo"},
            {"name": "Disney+", "type": "Streaming", "sports": "NBA completa"},
        ],
    },
    "MLB": {
        "espana": [
            {"name": "MLB.TV", "type": "Streaming", "sports": "Todos los juegos de MLB"},
        ],
        "mexico": [
            {"name": "ESPN MX / Disney+", "type": "Cable/Streaming", "sports": "MLB en vivo"},
            {"name": "Fox Sports MX", "type": "Cable", "sports": "MLB selectos"},
            {"name": "Canal 9 / ViX", "type": "TV Abierta/Streaming", "sports": "Juegos con mexicanos"},
            {"name": "MLB.TV", "type": "Streaming", "sports": "Todos los juegos MLB"},
        ],
        "estados-unidos": [
            {"name": "FOX / FS1 / TBS", "type": "Cable/TV", "sports": "MLB selectos"},
            {"name": "ESPN", "type": "Cable", "sports": "Sunday Night Baseball"},
            {"name": "Apple TV+", "type": "Streaming", "sports": "Friday Night Baseball"},
            {"name": "MLB.TV", "type": "Streaming", "sports": "Todos los juegos fuera de mercado"},
        ],
        "argentina": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "MLB selectos"},
            {"name": "Disney+", "type": "Streaming", "sports": "MLB en vivo"},
        ],
        "colombia": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "MLB selectos"},
            {"name": "Disney+", "type": "Streaming", "sports": "MLB en vivo"},
        ],
        "chile": [
            {"name": "ESPN Chile", "type": "Cable", "sports": "MLB selectos"},
            {"name": "Disney+", "type": "Streaming", "sports": "MLB en vivo"},
        ],
        "peru": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "MLB selectos"},
            {"name": "Disney+", "type": "Streaming", "sports": "MLB en vivo"},
        ],
        "ecuador": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "MLB selectos"},
            {"name": "Disney+", "type": "Streaming", "sports": "MLB en vivo"},
        ],
        "venezuela": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "MLB selectos"},
            {"name": "Disney+", "type": "Streaming", "sports": "MLB en vivo"},
            {"name": "IVC / Meridiano TV", "type": "Cable", "sports": "Cobertura de peloteros venezolanos"},
            {"name": "MLB.TV", "type": "Streaming", "sports": "Todos los juegos MLB"},
        ],
        "panama": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "MLB selectos"},
            {"name": "Disney+", "type": "Streaming", "sports": "MLB en vivo"},
            {"name": "TVMax", "type": "Cable", "sports": "Cobertura local de béisbol"},
            {"name": "MLB.TV", "type": "Streaming", "sports": "Todos los juegos MLB"},
        ],
        "republica-dominicana": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "MLB selectos"},
            {"name": "Disney+", "type": "Streaming", "sports": "MLB en vivo"},
            {"name": "CDN Deportes", "type": "Cable", "sports": "Cobertura local de béisbol"},
            {"name": "MLB.TV", "type": "Streaming", "sports": "Todos los juegos MLB"},
        ],
    },
    "MLS": {
        "espana": [
            {"name": "Apple TV MLS Season Pass", "type": "Streaming", "sports": "Todos los partidos de la MLS"},
        ],
        "mexico": [
            {"name": "ViX Premium", "type": "Streaming", "sports": "MLS completa"},
            {"name": "Apple TV+ MLS Season Pass", "type": "Streaming", "sports": "Todos los juegos MLS"},
        ],
        "estados-unidos": [
            {"name": "Apple TV+ MLS Season Pass", "type": "Streaming", "sports": "Todos los juegos MLS"},
            {"name": "FOX / FS1", "type": "Cable/TV", "sports": "MLS selectos"},
        ],
        "argentina": [{"name": "Apple TV+ MLS Season Pass", "type": "Streaming", "sports": "MLS completa"}],
        "colombia": [{"name": "Apple TV+ MLS Season Pass", "type": "Streaming", "sports": "MLS completa"}],
        "chile": [{"name": "Apple TV+ MLS Season Pass", "type": "Streaming", "sports": "MLS completa"}],
        "peru": [{"name": "Apple TV+ MLS Season Pass", "type": "Streaming", "sports": "MLS completa"}],
        "ecuador": [{"name": "Apple TV+ MLS Season Pass", "type": "Streaming", "sports": "MLS completa"}],
        "venezuela": [{"name": "Apple TV+ MLS Season Pass", "type": "Streaming", "sports": "MLS completa"}],
        "panama": [{"name": "Apple TV+ MLS Season Pass", "type": "Streaming", "sports": "MLS completa"}],
        "republica-dominicana": [{"name": "Apple TV+ MLS Season Pass", "type": "Streaming", "sports": "MLS completa"}],
    },
    # ── Ligas domésticas LATAM ──
    # ── EL "BIG-5" EUROPEO EN ESPAÑA (02/11/2026) ──────────────────────────
    #
    # Serie A, Bundesliga, Ligue 1 y Liga Portugal no tenían entrada, y entre
    # las cuatro son 69 páginas /equipo/{slug}/en/espana contestando "Por
    # confirmar". La Premier y la Champions sí la tenían; éstas se quedaron
    # fuera sin motivo.
    #
    # DOS FUENTES INDEPENDIENTES, y coinciden:
    #
    #   · futbolporlatele.com, tabla de derechos 2026-27, actualizada el
    #     29/09/2026: quién emite cada competición y con qué alcance.
    #   · 2Playbook, 07/05/2026, con cita del CEO de DAZN Iberia: "Además de
    #     los cinco partidos por jornada de LaLiga EA Sports, DAZN emite todos
    #     los encuentros de la Premier League, Serie A, Bundesliga y, ahora
    #     también, de la Ligue 1". Acuerdo multianual con la LFP.
    #
    # O sea que DAZN es el "Big-5" entero en España. Pero NO se escribe sólo
    # DAZN: en Serie A hay un partido por jornada en Movistar Plus+ y Orange
    # revende DAZN, y quien ya paga uno de esos dos no necesita otra cuota.
    # Esa es justo la pregunta que trae a la gente a estas páginas.
    "Serie A": {
        "espana": [
            {"name": "DAZN", "type": "Streaming",
             "sports": "Competición completa, todos los partidos"},
            {"name": "Orange TV", "type": "Cable",
             "sports": "Competición completa, vía DAZN incluido en el paquete"},
            {"name": "Movistar Plus+", "type": "Cable/Streaming",
             "sports": "Un partido por jornada, según su programación"},
        ],
    },
    "Bundesliga": {
        "espana": [
            {"name": "DAZN", "type": "Streaming",
             "sports": "Competición completa, en exclusiva hasta 2028-29"},
            {"name": "Orange TV", "type": "Cable",
             "sports": "Partidos seleccionados, vía DAZN en el paquete"},
        ],
    },
    "Ligue 1": {
        # La única de las cuatro que hasta mayo de 2026 no se veía en España:
        # la liga francesa estuvo a oscuras tras romper con beIN Sports. DAZN
        # la recuperó con un acuerdo multianual con la LFP.
        "espana": [
            {"name": "DAZN", "type": "Streaming",
             "sports": "Todos los encuentros (acuerdo multianual con la LFP)"},
        ],
    },
    "Liga Portugal": {
        # Ojo al alcance: son 3 por jornada, no la liga entera. Lo dice la
        # tabla de derechos y conviene que la ficha no prometa de más.
        "espana": [
            {"name": "DAZN", "type": "Streaming",
             "sports": "3 partidos por jornada"},
        ],
    },
    "LaLiga Hypermotion": {
        # Segunda española, verificado el 04/11/2026. Coinciden la propia
        # DAZN (dazn.com/es-ES), comparaiso, xatakamovil, kelisto, Yoigo,
        # Rastreator y futbolporlatele: DAZN es la única que emite los DIEZ
        # partidos de cada jornada.
        #
        # Movistar Plus+ se queda FUERA a propósito. Su página oficial sí la
        # anuncia completa, pero el propio buscador avisa de que esa página
        # tiene ~957 días: es de dos temporadas atrás. Entre poner un canal
        # con una fuente caducada y no ponerlo, no se pone.
        #
        # Las autonómicas son la parte que más le importa al lector local
        # —Canal Sur al Córdoba, la Canaria al Tenerife y Las Palmas, TV3 al
        # Sabadell, TVG al Deportivo— y van marcadas como gratis.
        "espana": [
            {"name": "DAZN", "type": "Streaming",
             "sports": "Los 10 partidos de cada jornada"},
            {"name": "Orange TV", "type": "Cable/Streaming",
             "sports": "3 partidos por jornada"},
            {"name": "Canal Sur, TV Canaria, TV3, TVG", "type": "TV Abierta (gratis)",
             "sports": "Cada autonómica, los partidos del equipo de su comunidad"},
        ],
    },
    # Primera Federación, los dos grupos. Verificado el 11/11/2026.
    #
    # DAZN sale de fuente primaria: su sala de prensa, 3 de julio de 2026.
    # Dice "diez partidos en directo por jornada", y así está escrito. Son
    # veinte partidos por jornada entre los dos grupos, o sea que la mitad
    # NO se emite en DAZN: por eso el alcance va escrito y no un "DAZN" a
    # secas, que prometería un partido que puede no existir. Misma lección
    # que la Eredivisie de aquí abajo.
    #
    # Las autonómicas son lo que más le importa al lector local y son
    # GRATIS, que es justo lo que busca la gente. Pero cada una emite sólo
    # al equipo de su comunidad, y eso va dicho. Las cuatro que NO la
    # emiten esta temporada (Telemadrid, Canal Sur, Canal Extremadura y
    # EITB) no se nombran: decir que una cadena no la da no ayuda a nadie a
    # ver el partido, y si cambian a mitad de temporada se queda mintiendo.
    #
    # Fuente de las autonómicas y de Movistar: prensa especializada (roams,
    # adslzone), no primaria. Concuerdan entre sí. Si algún día alguien
    # revisa esto, el sitio a mirar es rfef.es.
    "Primera Federación G1": {
        "espana": [
            {"name": "DAZN", "type": "Streaming",
             "sports": "10 partidos por jornada entre los dos grupos, "
                       "más todo el playoff de ascenso"},
            {"name": "Movistar Plus+", "type": "Cable/Streaming",
             "sports": "Los 10 partidos de cada jornada y canal propio de la competición"},
            {"name": "TVG, Esport3, La 7, Aragón TV, Betevé", "type": "TV Abierta (gratis)",
             "sports": "Cada autonómica, sólo el partido del equipo de su comunidad"},
            {"name": "FC Play", "type": "Streaming",
             "sports": "La temporada completa, 69,99 € con playoffs"},
        ],
    },
    "Primera Federación G2": {
        "espana": [
            {"name": "DAZN", "type": "Streaming",
             "sports": "10 partidos por jornada entre los dos grupos, "
                       "más todo el playoff de ascenso"},
            {"name": "Movistar Plus+", "type": "Cable/Streaming",
             "sports": "Los 10 partidos de cada jornada y canal propio de la competición"},
            {"name": "TVG, Esport3, La 7, Aragón TV, Betevé", "type": "TV Abierta (gratis)",
             "sports": "Cada autonómica, sólo el partido del equipo de su comunidad"},
            {"name": "FC Play", "type": "Streaming",
             "sports": "La temporada completa, 69,99 € con playoffs"},
        ],
    },
    # Liga F, 13/11/2026. Fuente: prensa de agosto de 2026 (Sportcal,
    # Advanced Television, iusport, lasfutbolistas), coincidentes entre sí.
    # No se llegó a la fuente primaria; si alguien revisa esto, ligaf.es.
    #
    # El alcance va escrito en cada línea, como siempre, pero aquí el reparto
    # es más limpio que en otras ligas: DAZN lleva los OCHO partidos de cada
    # jornada —no una selección—, así que para DAZN sí se puede decir "todos"
    # sin matizar. RTVE y TV3 se reparten cuatro, elegidos de toda la liga.
    #
    # Lo de en abierto va primero en la frase de cada una porque es lo que
    # busca la gente. Seis de cada diez consultas de LVBP llevan "gratis"; no
    # hay motivo para pensar que aquí sea distinto.
    "Liga F": {
        "espana": [
            {"name": "DAZN", "type": "Streaming",
             "sports": "Los 8 partidos de cada jornada"},
            {"name": "RTVE (La 1 / Teledeporte)", "type": "TV Abierta (gratis)",
             "sports": "Parte de los 4 partidos en abierto de cada jornada, "
                       "que reparte con TV3"},
            {"name": "TV3 / 3Cat", "type": "TV Abierta (gratis)",
             "sports": "Parte de los 4 partidos en abierto de cada jornada, "
                       "que reparte con RTVE"},
        ],
    },
    "Eredivisie": {
        # Añadida el 02/11/2026. DAZN cerró los derechos en agosto de 2026
        # (Roams, 05/08/2026, "con datos oficiales de DAZN"; Sportcal cita el
        # acuerdo internacional vía IMG hasta 2029-30; la guía de
        # futbolenlatv.es lista cada jornada de la temporada en DAZN).
        #
        # CUIDADO CON EL ALCANCE: son CUATRO partidos por jornada, no los
        # nueve. Ajax, PSV y Feyenoord van garantizados; los otros once
        # equipos sólo entran cuando les toca uno de esos cuatro huecos. Si
        # la ficha de, digamos, el Heracles dijera "DAZN" a secas, estaríamos
        # prometiendo un partido que puede no emitirse.
        "espana": [
            {"name": "DAZN", "type": "Streaming",
             "sports": "4 partidos por jornada; Ajax, PSV y Feyenoord "
                       "siempre. También la KNVB Cup y la Supercopa"},
        ],
    },

    # ── LAS DOS QUE SÍ TIENEN RESPUESTA FUERA DE SU PAÍS (02/11/2026) ──────
    #
    # Barrí las 14 ligas que aún decían "Por confirmar" en España. Para casi
    # todas NO existe emisor español: ni la Liga MX, ni la Liga BetPlay, ni la
    # LigaPro, ni la Liga 1 peruana se emiten aquí, y buscarlo sólo devuelve
    # sitios de apuestas y guías que recomiendan VPN. Eso no se escribe.
    #
    # Estas dos son la excepción, y la respuesta no es un canal español sino
    # la plataforma oficial de la propia liga, que sí llega a España:
    "LVBP": {
        # De nuestra propia investigación de derechos de octubre, ya en
        # LEAGUE_SEO_EXTRA["lvbp"]: Meridiano, Televen, IVC o ByM Sport sólo
        # se ven dentro de Venezuela; BeisbolPlay transmite a nivel nacional
        # E INTERNACIONAL y es la única vía desde fuera del país. Para un
        # venezolano en España es exactamente la respuesta que busca.
        "espana": [
            {"name": "BeisbolPlay", "type": "Streaming",
             "sports": "Todos los juegos; única opción fuera de Venezuela"},
        ],
    },
    "WNBA": {
        # Mismo caso: no hay cadena española. El pase oficial de la liga sí
        # funciona desde España —los bloqueos por TV local sólo aplican en
        # EE.UU. y Canadá, como ya documentamos en LEAGUE_SEO_EXTRA["wnba"]—.
        # A propósito NO se pone precio: lo vi en dólares en una guía de
        # terceros, no en la web de la liga, y un precio mal puesto es peor
        # que ninguno.
        "espana": [
            {"name": "WNBA League Pass", "type": "Streaming",
             "sports": "Pase oficial de la liga; sin bloqueos fuera de EE.UU. y Canadá"},
        ],
    },

    # ── LIGA ENDESA / ACB (02/11/2026) ─────────────────────────────────────
    #
    # Esta entrada no existía, y era la más vergonzosa de todas: la liga de
    # baloncesto ESPAÑOLA, en un sitio que sirve a España, con 18 equipos y
    # página /equipo/{slug}/en/espana para cada uno, contestando "Por
    # confirmar · Esta competición no tiene emisor confirmado en España".
    #
    # FUENTE PRIMARIA: acb.com, "La Liga Endesa, en más sitios que nunca",
    # publicado el 22/09/2026 para la temporada 2026-27. No es prensa ni una
    # guía de terceros: es la propia liga enumerando sus emisores.
    #
    # Hay una contradicción en la prensa sobre si Movistar perdió los derechos
    # frente a DAZN. Se resuelve con la fuente primaria: DAZN es el único con
    # TODOS los partidos, y Movistar Plus+ lleva 2 por jornada. Las dos cosas
    # son ciertas a la vez, y por eso cada fila dice su alcance.
    #
    # Lo que NO se escribe: varias guías mencionan un partido gratis por
    # jornada en la app de DAZN. acb.com no lo dice, así que no va.
    #
    # Pendiente: acb.com tiene "Consulta dónde ver la Liga Endesa en cada
    # país", pero la tabla es una imagen y no se puede leer. México, EE.UU. y
    # Argentina —que también tienen páginas de esta liga— siguen sin canales.
    # Liga Femenina Endesa. Los canales NO los he verificado yo: estaban ya en
    # DEFAULT_LEAGUE_CHANNELS desde septiembre con su propia nota de origen
    # (feb.es 11 y 23/09/2026, recogido por TM Broadcast). Aquí sólo se
    # exponen por país para que la ficha de equipo los enseñe; si alguno
    # cambia, se corrige allí, que es donde está la fuente.
    "Liga Femenina": {
        "espana": [
            {"name": "Movistar Plus+", "type": "Cable/Streaming",
             "sports": "La competición completa, con un partido exclusivo por jornada"},
            {"name": "Teledeporte", "type": "TV Abierta (gratis)",
             "sports": "El partido en abierto de cada jornada"},
            {"name": "Siroko TV", "type": "Streaming",
             "sports": "Siete partidos por jornada"},
            {"name": "TV3 / 3Cat", "type": "TV Abierta (gratis)",
             "sports": "Los partidos de los equipos catalanes"},
            {"name": "TVG / AGalega", "type": "TV Abierta (gratis)",
             "sports": "Los partidos de los equipos gallegos"},
            {"name": "EITB (ETB1 / ETB2)", "type": "TV Abierta (gratis)",
             "sports": "Los partidos de los equipos vascos"},
        ],
    },
    # Primera FEB. VERIFICADO EL 22/11/2026 EN FUENTE PRIMARIA, no de memoria:
    #
    #   · canalfeb.tv redirige a baloncestotv.com.
    #   · Sus Términos y Condiciones (baloncestotv.com/es/terms-and-conditions)
    #     dicen literalmente que el servicio lo presta "Sportway Iberia SL,
    #     proveedor exclusivo de la Federación Española de Baloncesto", y que
    #     da acceso "de forma gratuita o mediante el pago de compras
    #     individuales y paquetes de suscripción". Crear la cuenta es gratis;
    #     la suscripción se cobra por mes.
    #   · Abrí un partido real de Primera FEB (jornada 9, 22/11/2026) y pide
    #     iniciar sesión.
    #
    # Por eso el type es "Streaming (requiere cuenta)" y no "TV Abierta": NO
    # es gratis en el sentido que busca la gente, y marcarlo como tal lo
    # metería en "Gratis hoy".
    #
    # LO QUE NO SE ESCRIBE: el precio. Hay notas de prensa que hablan de pase
    # mensual y de temporada, pero la lista de precios está detrás del
    # registro y no la he visto yo. Mejor no decir una cifra que decir una
    # equivocada.
    #
    # PENDIENTE: comprobar si alguna autonómica o Teledeporte emite algún
    # partido de Primera FEB en abierto. No encontré fuente que lo confirme,
    # así que no va.
    "Primera FEB": {
        "espana": [
            {"name": "BalONcesto TV", "type": "Streaming (requiere cuenta)",
             "sports": "La competición completa, en directo y a la carta"},
        ],
    },
    "Liga Endesa": {
        "espana": [
            {"name": "DAZN", "type": "Streaming",
             "sports": "TODOS los partidos, más Copa del Rey y Supercopa (plan Baloncesto)"},
            {"name": "Movistar Plus+", "type": "Cable/Streaming",
             "sports": "2 partidos por jornada; la jornada entera con los canales DAZN Baloncesto"},
            {"name": "Orange TV", "type": "Cable",
             "sports": "Todos los partidos vía canales DAZN Baloncesto (pack Todo Deporte)"},
            {"name": "Vodafone TV", "type": "Cable",
             "sports": "Todas las competiciones acb en el Pack Premium de DAZN"},
            {"name": "TV3 / 3Cat", "type": "TV Abierta (gratis)",
             "sports": "Un partido por jornada en catalán, domingos por la mañana"},
            {"name": "TVG / AGalega", "type": "TV Abierta (gratis)",
             "sports": "Un partido por jornada en gallego, domingos por la mañana"},
            {"name": "Aragón TV", "type": "TV Abierta (gratis)",
             "sports": "10 partidos del Casademont Zaragoza por temporada"},
            {"name": "EITB (ETB1 / ETB2)", "type": "TV Abierta (gratis)",
             "sports": "10 partidos en euskera, domingos por la mañana"},
        ],
    },

    "Liga Argentina": {
        # ── ESPAÑA (02/11/2026) ────────────────────────────────────────────
        #
        # El 1 de noviembre, España fue el país con MÁS clics del sitio (318) y
        # tres de sus cuatro páginas top eran de fútbol argentino:
        #
        #   /equipo/boca-juniors/en/espana   78 clics · 3.094 impresiones
        #   /equipo/estudiantes/en/espana    49 ·   613
        #   /equipo/river-plate/en/espana    25 ·   455
        #
        # Y esta liga NO tenía a España entre sus nueve países, así que las
        # tres contestaban "Por confirmar · Esta competición no tiene emisor
        # confirmado en España". 152 clics a una página que dice "no lo sé",
        # en el mercado que paga RPM 55 —el segundo mejor después de EE.UU.—.
        #
        # VERIFICADO contra Roams (01/08/2026), que da canal, dial y precio:
        # Movistar Plus+ recuperó la Liga Argentina junto al Brasileirão y las
        # emite por Vamos por M+ (dial 8) y Liga de Campeones por M+ (dial 60),
        # con el Plan Libre: Cine, Series y Deportes desde 4,99 €/mes los tres
        # primeros meses y disponible para clientes de cualquier operador. La
        # nota de prensa del propio Movistar lo anunció en 2025; no se usa como
        # fuente principal porque no pude abrirla (dos tiempos de espera).
        #
        # OJO CON NO PROMETER DE MÁS: la fuente nombra los partidos de los
        # equipos grandes (Racing, River, Boca, Newell's, Rosario Central,
        # Estudiantes) y lista fechas sueltas, o sea una SELECCIÓN por jornada,
        # no la liga completa. Si escribimos "todos los partidos" repetimos el
        # error de Win Sports básico vs Win+ que ya documentamos en Colombia.
        "espana": [
            {"name": "Movistar Plus+", "type": "Cable/Streaming",
             "sports": "Partidos seleccionados por fecha (Vamos por M+, dial 8)"},
            {"name": "Liga de Campeones por M+", "type": "Cable/Streaming",
             "sports": "Algunas fechas van por el dial 60"},
        ],
        "argentina": [
            {"name": "TNT Sports", "type": "Cable", "sports": "Liga Profesional en vivo"},
            {"name": "ESPN Argentina", "type": "Cable", "sports": "Liga Profesional selectos"},
            {"name": "Disney+", "type": "Streaming", "sports": "Liga Profesional completa"},
            {"name": "AFA Play", "type": "Streaming", "sports": "Todos los partidos (oficial AFA)"},
        ],
        "mexico": [
            {"name": "ESPN MX", "type": "Cable", "sports": "Liga Argentina selectos"},
            {"name": "Disney+", "type": "Streaming", "sports": "Liga Argentina completa"},
        ],
        "colombia": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "Liga Argentina selectos"},
            {"name": "Disney+", "type": "Streaming", "sports": "Liga Argentina completa"},
        ],
        "chile": [
            {"name": "ESPN Chile", "type": "Cable", "sports": "Liga Argentina selectos"},
            {"name": "Disney+", "type": "Streaming", "sports": "Liga Argentina completa"},
        ],
        "peru": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "Liga Argentina selectos"},
            {"name": "Disney+", "type": "Streaming", "sports": "Liga Argentina completa"},
        ],
        "ecuador": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "Liga Argentina selectos"},
            {"name": "Disney+", "type": "Streaming", "sports": "Liga Argentina completa"},
        ],
        "venezuela": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "Liga Argentina selectos"},
            {"name": "Disney+", "type": "Streaming", "sports": "Liga Argentina completa"},
        ],
        "panama": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "Liga Argentina selectos"},
            {"name": "Disney+", "type": "Streaming", "sports": "Liga Argentina completa"},
        ],
        "republica-dominicana": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "Liga Argentina selectos"},
            {"name": "Disney+", "type": "Streaming", "sports": "Liga Argentina completa"},
        ],
    },
    "Liga BetPlay": {
        "colombia": [
            {"name": "Win Sports+", "type": "Cable/Streaming", "sports": "Liga BetPlay completa"},
            {"name": "RCN", "type": "TV Abierta", "sports": "Partidos selectos"},
        ],
        "mexico": [
            {"name": "ESPN MX", "type": "Cable", "sports": "Liga BetPlay selectos"},
            {"name": "Disney+", "type": "Streaming", "sports": "Liga BetPlay selectos"},
        ],
        "argentina": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "Liga BetPlay selectos"},
            {"name": "Disney+", "type": "Streaming", "sports": "Liga BetPlay selectos"},
        ],
        "venezuela": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "Liga BetPlay selectos"},
            {"name": "Disney+", "type": "Streaming", "sports": "Liga BetPlay selectos"},
        ],
        "panama": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "Liga BetPlay selectos"},
            {"name": "Disney+", "type": "Streaming", "sports": "Liga BetPlay selectos"},
        ],
        "republica-dominicana": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "Liga BetPlay selectos"},
            {"name": "Disney+", "type": "Streaming", "sports": "Liga BetPlay selectos"},
        ],
    },
    "Primera Chile": {
        "chile": [
            {"name": "TNT Sports", "type": "Cable", "sports": "Primera División completa"},
            {"name": "Estadio TNT", "type": "Streaming", "sports": "Primera División completa"},
        ],
        "mexico": [
            {"name": "ESPN MX", "type": "Cable", "sports": "Primera Chile selectos"},
            {"name": "Disney+", "type": "Streaming", "sports": "Primera Chile selectos"},
        ],
        "argentina": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "Primera Chile selectos"},
            {"name": "Disney+", "type": "Streaming", "sports": "Primera Chile selectos"},
        ],
        "venezuela": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "Primera Chile selectos"},
            {"name": "Disney+", "type": "Streaming", "sports": "Primera Chile selectos"},
        ],
        "panama": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "Primera Chile selectos"},
            {"name": "Disney+", "type": "Streaming", "sports": "Primera Chile selectos"},
        ],
        "republica-dominicana": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "Primera Chile selectos"},
            {"name": "Disney+", "type": "Streaming", "sports": "Primera Chile selectos"},
        ],
    },
    "Liga 1 Perú": {
        "peru": [
            {"name": "GOLPERU", "type": "Cable", "sports": "Liga 1 en vivo (Movistar)"},
            {"name": "Liga1 Max", "type": "Streaming", "sports": "Liga 1 completa"},
        ],
        "mexico": [
            {"name": "ESPN MX", "type": "Cable", "sports": "Liga 1 Perú selectos"},
            {"name": "Disney+", "type": "Streaming", "sports": "Liga 1 Perú selectos"},
        ],
        "venezuela": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "Liga 1 Perú selectos"},
            {"name": "Disney+", "type": "Streaming", "sports": "Liga 1 Perú selectos"},
        ],
        "panama": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "Liga 1 Perú selectos"},
            {"name": "Disney+", "type": "Streaming", "sports": "Liga 1 Perú selectos"},
        ],
        "republica-dominicana": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "Liga 1 Perú selectos"},
            {"name": "Disney+", "type": "Streaming", "sports": "Liga 1 Perú selectos"},
        ],
    },
    "LigaPro Ecuador": {
        "ecuador": [
            {"name": "GOLTV Ecuador", "type": "Cable", "sports": "LigaPro completa"},
            {"name": "ESPN Ecuador", "type": "Cable", "sports": "LigaPro selectos"},
            {"name": "Star+", "type": "Streaming", "sports": "LigaPro selectos"},
        ],
        "mexico": [
            {"name": "ESPN MX", "type": "Cable", "sports": "LigaPro selectos"},
            {"name": "Disney+", "type": "Streaming", "sports": "LigaPro selectos"},
        ],
        "venezuela": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "LigaPro selectos"},
            {"name": "Disney+", "type": "Streaming", "sports": "LigaPro selectos"},
        ],
        "panama": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "LigaPro selectos"},
            {"name": "Disney+", "type": "Streaming", "sports": "LigaPro selectos"},
        ],
        "republica-dominicana": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "LigaPro selectos"},
            {"name": "Disney+", "type": "Streaming", "sports": "LigaPro selectos"},
        ],
    },
    "Copa Libertadores": {
        # España tampoco estaba aquí, y en este caso es más claro todavía:
        # Movistar Plus+ la emite EN EXCLUSIVA tras un acuerdo directo con la
        # CONMEBOL que sustituyó a la sublicencia con LaLiga+. Misma fuente y
        # mismos canales que la Liga Argentina (Roams, 01/08/2026).
        "espana": [
            {"name": "Movistar Plus+", "type": "Cable/Streaming",
             "sports": "Libertadores en exclusiva (acuerdo directo con CONMEBOL)"},
        ],
        "mexico": [
            {"name": "ESPN MX", "type": "Cable", "sports": "Libertadores en vivo"},
            {"name": "Disney+", "type": "Streaming", "sports": "Libertadores completa"},
            {"name": "Fox Sports MX", "type": "Cable", "sports": "Libertadores selectos"},
        ],
        "argentina": [
            {"name": "ESPN Argentina", "type": "Cable", "sports": "Libertadores en vivo"},
            {"name": "Disney+", "type": "Streaming", "sports": "Libertadores completa"},
        ],
        "colombia": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "Libertadores en vivo"},
            {"name": "Disney+", "type": "Streaming", "sports": "Libertadores completa"},
        ],
        "chile": [
            {"name": "ESPN Chile", "type": "Cable", "sports": "Libertadores en vivo"},
            {"name": "Disney+", "type": "Streaming", "sports": "Libertadores completa"},
        ],
        "peru": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "Libertadores en vivo"},
            {"name": "Disney+", "type": "Streaming", "sports": "Libertadores completa"},
        ],
        "ecuador": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "Libertadores en vivo"},
            {"name": "Disney+", "type": "Streaming", "sports": "Libertadores completa"},
        ],
        "venezuela": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "Libertadores en vivo"},
            {"name": "Disney+", "type": "Streaming", "sports": "Libertadores completa"},
        ],
        "panama": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "Libertadores en vivo"},
            {"name": "Disney+", "type": "Streaming", "sports": "Libertadores completa"},
        ],
        "republica-dominicana": [
            {"name": "ESPN Latinoamérica", "type": "Cable", "sports": "Libertadores en vivo"},
            {"name": "Disney+", "type": "Streaming", "sports": "Libertadores completa"},
        ],
    },
}

# Timezones per country page (for local kickoff times in geo pages)
_COUNTRY_TZ = {
    "mexico": "America/Mexico_City",
    "estados-unidos": "America/New_York",
    "venezuela": "America/Caracas",
    "panama": "America/Panama",
    "republica-dominicana": "America/Santo_Domingo",
    "argentina": "America/Argentina/Buenos_Aires",
    "colombia": "America/Bogota",
    "chile": "America/Santiago",
    "peru": "America/Lima",
    "ecuador": "America/Guayaquil",
    "espana": "Europe/Madrid",
}
_COUNTRY_TZ_LABEL = {
    "mexico": "hora de México",
    "estados-unidos": "hora del Este (ET)",
    "venezuela": "hora de Venezuela",
    "panama": "hora de Panamá",
    "republica-dominicana": "hora de RD",
    "argentina": "hora de Argentina",
    "colombia": "hora de Colombia",
    "chile": "hora de Chile",
    "peru": "hora de Perú",
    "ecuador": "hora de Ecuador",
    "espana": "hora peninsular española",
}

# Default for leagues not mapped above
_DEFAULT_LATAM_CHANNELS = [
    {"name": "ESPN Latinoamérica / Disney+", "type": "Cable/Streaming", "sports": "Deportes internacionales"},
]

# ESPN no opera en España: el fallback de LATAM sería falso allí. Y como no
# todas las ligas se emiten en España, preferimos "por confirmar" a inventar
# un canal — mismo criterio que usamos con la NFL en México.
#
# 02/11/2026 — REESCRITO EL MENSAJE. Decía "Revisa la parrilla de Movistar
# Plus+ y DAZN", y eso era un consejo ACTIVAMENTE FALSO para las ligas que
# caen aquí: ninguna de las dos emite la Liga MX, la Liga BetPlay, la LigaPro
# ecuatoriana ni la Liga 1 peruana. Mandábamos al lector a buscar donde no
# está. Lo comprobé buscando liga por liga: para la mayoría no existe emisor
# español, y lo único que devuelve la búsqueda son casas de apuestas y guías
# que recomiendan VPN.
#
# El texto nuevo dice la verdad en las dos direcciones: que no lo tenemos
# confirmado, y que muchas ligas locales de América sencillamente no se
# emiten aquí. Sin mandar a nadie a una parrilla equivocada.
_DEFAULT_CHANNELS_BY_COUNTRY = {
    "espana": [
        # placeholder=True: esto NO es un canal, es un hueco honesto. Lo lee
        # el guardia que evita meterlo en el <title> (ver _ch_ok). Antes ese
        # guardia buscaba la palabra "confirmar" dentro del nombre, y al
        # renombrar esta entrada a "Sin emisor confirmado" dejó de casar
        # —"confirmado" no contiene "confirmar"— y el título habría salido
        # "…9:00 PM: canal Sin emisor confirmado | Dónde ver". Una bandera
        # explícita no se rompe al cambiar el texto.
        {"name": "Sin emisor confirmado", "type": "—", "placeholder": True,
         "sports": "No tenemos un emisor confirmado en España para esta competición. "
                   "Muchas ligas locales de América no se emiten aquí; en cuanto haya uno, "
                   "aparecerá en esta ficha."},
    ],
}


# Consejo por país Y liga, para las fichas /equipo/{slug}/en/{pais}.
#
# Solo hay entradas donde podemos decir algo CIERTO y útil; donde no, se cae al
# consejo general del país, que es lo que había. Nada de rellenar por rellenar:
# una frase vaga sobre una liga que no es la de la página es peor que ninguna.
_TIP_POR_PAIS_Y_LIGA = {
    # ── Primera FEB en España ──────────────────────────────────────────────
    #
    # Mismo fallo que el de Magallanes, visto el 22/11/2026 en
    # /equipo/cb-tizona/en/espana: debajo del canal correcto, la ficha de un
    # club de BALONCESTO terminaba con el consejo general de España, que
    # habla de LaLiga, de la Champions y de Movistar. El consejo general sólo
    # se calla cuando NO hay emisor confirmado, y aquí sí lo hay.
    #
    # Todo lo que dice este texto está verificado en los propios Términos de
    # baloncestotv.com (22/11/2026). No se menciona precio: la lista está
    # detrás del registro y no la he visto.
    ("espana", "Primera FEB"): (
        "La Primera FEB se ve en BalONcesto TV, la plataforma oficial de la "
        "Federación Española de Baloncesto, que emite la competición completa "
        "en directo y a la carta. Hace falta crear una cuenta —eso es "
        "gratis— y parte del contenido va con suscripción de pago. No nos "
        "consta emisión en abierto de esta categoría; si la hubiera en alguna "
        "autonómica, lo diremos aquí en cuanto esté confirmado."
    ),
    ("estados-unidos", "MLB"): (
        "En Estados Unidos los juegos de temporada regular se reparten entre la cadena "
        "regional de cada equipo y las nacionales (FOX, FS1, TBS, ESPN). MLB.TV transmite "
        "todos los juegos salvo los de tu propio mercado, que quedan bloqueados por "
        "blackout: si vives en la zona del equipo, necesitas la cadena regional o un "
        "servicio de cable que la incluya."
    ),
    ("estados-unidos", "NFL"): (
        "La mayoría de los juegos están en FOX y CBS según la conferencia, el domingo por "
        "la noche en NBC y el lunes en ESPN/ABC. Thursday Night Football es exclusivo de "
        "Amazon Prime Video. En español, Telemundo y ESPN Deportes pasan juegos selectos."
    ),
    ("estados-unidos", "Liga MX"): (
        "Desde Estados Unidos la Liga MX se ve principalmente en TUDN y Univision —que es "
        "TV abierta y por tanto gratis con antena— y en ViX con suscripción. Algunos "
        "partidos están en Fox Deportes. No todos los equipos tienen los mismos derechos "
        "en EE. UU. que en México, así que conviene revisar partido por partido."
    ),
    ("estados-unidos", "NBA"): (
        "Los juegos nacionales van por ESPN/ABC, TNT y NBA TV; el resto, por la cadena "
        "regional del equipo. League Pass tiene los juegos fuera de tu mercado, con las "
        "mismas reglas de blackout local que MLB."
    ),
    # ── LVBP fuera de Venezuela ────────────────────────────────────────────
    #
    # Mismo fallo que el de los Dodgers, encontrado el 09/11/2026 en
    # /equipo/navegantes-del-magallanes/en/estados-unidos: la página de un
    # equipo de BÉISBOL VENEZOLANO le explicaba al visitante dónde ver la
    # Liga MX y la NFL, y le ofrecía "ESPN Latinoamérica", que en EE. UU. no
    # existe.
    #
    # Por qué importa más de lo que parece. Medido en Search Console, 28 días:
    #
    #   consultas con "lvbp"        1.750 impresiones, 184 clics, CTR 10,5%
    #   consultas con "magallanes"  33.200 impresiones, 622 clics
    #   (el sitio entero va al 1,9% de CTR, o sea que esto convierte 5 veces mejor)
    #
    # Y Venezuela paga 14,67 MXN de RPM mientras EE. UU. paga 191,16. El mismo
    # contenido, trece veces el valor, según dónde esté la persona.
    #
    # VERIFICADO el 09/11/2026 en la portada de beisbolplay.com, que dice de sí
    # misma: "Somos la única plataforma digital autorizada para transmitir vía
    # streaming los partidos de la LVBP. No importa en qué parte del mundo te
    # encuentres." Precio en su propia web: 7,99 USD al mes. Es una marca de
    # Ole Interactive LLC.
    #
    # LO QUE NO SE DICE, a propósito: varios medios (El Emergente, TuJonrón,
    # Mediotiempo) afirman que los LUNES la liga se transmite gratis por el
    # canal de YouTube de la LVBP, como "Lunes de Béisbol Mastercard". No pude
    # confirmarlo en fuente oficial —lvbp.com no respondió— así que se queda
    # fuera hasta comprobarlo. Si se confirma, es el mejor gancho que tenemos
    # para estas páginas y hay que añadirlo aquí.
    # El dato de los LUNES se añadió el 10/11/2026, un día después que el
    # resto. Es lo que de verdad responde a la consulta: seis de las diez
    # búsquedas principales de LVBP llevan la palabra "gratis".
    ("estados-unidos", "LVBP"): (
        "Los canales que transmiten la LVBP —Meridiano, Televen, Venevisión y TVES— son "
        "venezolanos y no se reciben en Estados Unidos. Los lunes el juego se ve gratis en "
        "el canal oficial de la liga en YouTube (Mastercard LVBP), completo y sin bloqueo "
        "por país. El resto de los días la vía es BeisbolPlay, que se declara la única "
        "plataforma digital autorizada para transmitir la liga vía streaming en cualquier "
        "parte del mundo, con suscripción mensual (7,99 USD según su web)."
    ),
    ("espana", "LVBP"): (
        "Ningún canal español emite la LVBP, y los venezolanos —Meridiano, Televen, "
        "Venevisión y TVES— no llegan a España. Los lunes el juego se ve gratis en el canal "
        "oficial de la liga en YouTube (Mastercard LVBP), completo y sin bloqueo por país. "
        "El resto de los días, BeisbolPlay, que se declara la única plataforma digital "
        "autorizada para transmitir la liga vía streaming en cualquier parte del mundo, con "
        "suscripción mensual (7,99 USD según su web). Ojo con la hora: los juegos empiezan "
        "de madrugada en España."
    ),

    # España no tenía NI UNA entrada aquí, así que todas sus fichas caían en
    # el consejo genérico del país. Y España fue el primer mercado del sitio
    # el 29/10/2026: 280 de 727 clics.
    #
    # Verificado el 30/10/2026 en la guía de Sport Aragón del 27/10/2026:
    # https://www.sportaragon.com/futbol-aragon/copa-rey-2026-27-formato-calendario-fechas-todas-rondas-donde-verla/20261027101124161838.html
    ("espana", "Copa del Rey"): (
        "Movistar Plus+ tiene los derechos de la Copa del Rey y emite el partido destacado "
        "de cada ronda; Orange da los mismos encuentros por su acuerdo con Telefónica. "
        "TVE se suma en las rondas finales con partidos gratis en La 1 y Teledeporte, y en "
        "las primeras eliminatorias varias autonómicas retransmiten a los clubes de su "
        "comunidad. El canal de cada partido se confirma después del sorteo de la ronda."
    ),
    ("espana", "La Liga"): (
        "Los derechos de LaLiga 2026/27 están repartidos entre Movistar Plus+ y DAZN, con "
        "cinco partidos por jornada cada uno; Movistar tiene además tres jornadas completas "
        "en exclusiva. Orange da acceso a las dos plataformas y Vodafone solo a los partidos "
        "de DAZN. Cada jornada hay un partido gratis: lo emite DAZN en abierto, y solo hace "
        "falta crear una cuenta sin pagar."
    ),
}


def _default_channels(country_slug: str) -> list:
    return _DEFAULT_CHANNELS_BY_COUNTRY.get(country_slug, _DEFAULT_LATAM_CHANNELS)


@app.get("/equipo/{team_slug}/en/{country_slug}", response_class=HTMLResponse)
async def team_country_page(request: Request, team_slug: str, country_slug: str):
    """Programmatic SEO: 'Dónde ver [equipo] en [país]'."""
    # Mismo duplicado que en /equipo/{slug}: en Search Console aparecían
    # /equipo/philadelphia-phillies/en/venezuela y /equipo/atlanta-braves/en/venezuela
    # conviviendo con las versiones cortas.
    _canon = _canon_team_slug(team_slug)
    if _canon != team_slug:
        return RedirectResponse(url=f"/equipo/{_canon}/en/{country_slug}", status_code=301)
    country = TEAM_COUNTRY_SEO.get(country_slug)
    if not country:
        return templates.TemplateResponse(request, "404.html", status_code=404,
                                          context={"message": "País no encontrado."})

    team_info = POPULAR_TEAMS.get(team_slug)
    if team_info:
        team_name = team_info["name"]
        team_league = team_info.get("league", "")
        team_sport = team_info.get("sport", "")
    else:
        team_name = team_slug.replace("-", " ").title()
        team_league = ""
        team_sport = ""

    # Get team logo and games
    search_term = TEAM_ALIASES.get(team_slug.replace("-", " "), team_slug.replace("-", " "))
    team_logo = ""
    games = await search_games(search_term, solo_equipos=True)
    for game in games:
        if search_term.lower() in game["home"]["name"].lower():
            team_logo = game["home"].get("logo", "")
            if not team_league:
                team_league = game.get("league_name", "")
            break
        elif search_term.lower() in game["away"]["name"].lower():
            team_logo = game["away"].get("logo", "")
            if not team_league:
                team_league = game.get("league_name", "")
            break

    if not team_logo:
        try:
            stats = await get_team_stats(team_slug)
            team_logo = stats.get("team_logo", "")
        except Exception:
            pass

    # La liga, los días que el equipo no juega. Mismo agujero que en
    # /equipo/{slug} y aquí duele más, porque de team_league cuelga la tabla de
    # canales del país: sin liga, LEAGUE_CHANNELS_BY_COUNTRY no encuentra nada
    # y la página cae al canal por defecto. Es decir, la ficha de España de un
    # equipo español terminaba diciendo "por confirmar" un día después de que
    # su partido se emitiera en Movistar Plus+, con el dato en nuestra base.
    # Tiene que ir ANTES de la consulta de canales.
    #
    # OJO con el deporte: games.sport guarda el técnico en INGLÉS ("soccer",
    # "baseball") y POPULAR_TEAMS["sport"] está en español ("futbol"). Pasar
    # team_sport en español filtraría por un valor que no existe en la columna
    # y la consulta devolvería cero filas sin avisar. El valor bueno está en
    # TEAM_LEAGUE_MAP; si el equipo no está ahí, se consulta sin acotar.
    if not team_league:
        try:
            from sports_api import TEAM_LEAGUE_MAP as _TLM_GEO
            _lm_geo = _TLM_GEO.get(team_slug)
            _h = await get_team_history(
                team_name, limit=1, sport=(_lm_geo[0] if _lm_geo else ""))
            if _h and _h[0].get("league_name"):
                team_league = _h[0]["league_name"]
        except Exception:
            pass

    # Get channels for this league in this country
    league_channels = LEAGUE_CHANNELS_BY_COUNTRY.get(team_league, {})
    country_channels = league_channels.get(country_slug) or _default_channels(country_slug)

    # Country tip from COUNTRY_PAGES if available
    cp = COUNTRY_PAGES.get(country_slug, {})
    country_tip = cp.get("tip", "")
    # El consejo del país es uno solo y se pintaba en TODAS las fichas de ese
    # país, sin mirar el deporte. Resultado real: /equipo/dodgers/en/estados-unidos
    # —una página de MLB— explicaba dónde ver la Liga MX y la NFL, y no decía
    # una palabra de béisbol. Justamente la consulta que más nos ve en EE. UU.
    # es "a que hora juegan los dodgers hoy y en que canal" (494 impresiones en
    # 28 días, posición 12). Hablarle de futbol en esa página es decirle a
    # Google que la página no va de lo que el usuario preguntó.
    _tip_liga = _TIP_POR_PAIS_Y_LIGA.get((country_slug, team_league))
    if _tip_liga:
        country_tip = _tip_liga

    # MISMA fuente que el sitemap y que el aviso de diáspora. Antes salía de
    # TEAM_COUNTRY_SEO entero —los once países— y eso contradecía la poda del
    # 24/10/2026: el sitemap publica 3 países por equipo de FUTVE y la página
    # enlazaba a los 11. Medido en producción el 30/11/2026, los enlaces
    # internos sostenían 14 equipos × 8 = 112 páginas que decidimos NO publicar
    # por delgadas, y que además afirman un canal sin confirmar: en
    # /equipo/deportivo-tachira/en/argentina el bloque "Canales en Argentina
    # para Liga FUTVE" decía "ESPN Latinoamérica / Disney+" con un texto de
    # relleno que habla de la Liga Profesional argentina, no de la FUTVE.
    #
    # El mismo fallo ya se había corregido en _paises_diaspora (su docstring lo
    # cuenta: la plantilla tenía diez países a mano) pero este bloque se quedó
    # fuera, y lo usa team_country.html en DOS sitios: la fila de chips de
    # arriba y "{equipo} en otros países" del pie.
    #
    # Las ligas no podadas no pierden nada: _paises_de_equipo devuelve _TODOS
    # para los equipos autodescubiertos y la lista de _MERCADOS_FICHA para las
    # grandes, que es donde ya estaban los once.
    _cs_validos = _paises_de_equipo(team_slug)
    # Cortar los enlaces NO basta, y el aviso vino de fuera: estas páginas ya
    # existen, responden 200 y Google ya las descubrió. Quitarlas del listado
    # sin más las deja huérfanas y vivas, que es justo lo que se queda meses
    # en "Descubierta: actualmente sin indexar" sin bajar nunca. Con noindex,
    # follow, Google las SACA del índice y el informe baja de verdad.
    #
    # No se devuelve 404: la página no está rota, solo es una combinación que
    # decidimos no publicar. Y 'follow' deja que el robot siga los enlaces de
    # dentro hacia la ficha del equipo, que sí queremos.
    noindex = country_slug not in _cs_validos
    if noindex:
        # La página actual existe y responde: no se esconde a sí misma del
        # listado, o el usuario que llegó aquí desde Google se queda sin ver
        # dónde está parado.
        _cs_validos = [country_slug, *_cs_validos]
    all_countries = [(cs, TEAM_COUNTRY_SEO[cs]["name"], TEAM_COUNTRY_SEO[cs]["flag"])
                     for cs in _cs_validos if cs in TEAM_COUNTRY_SEO]

    # ── Local time for the visitor's country (GSC: geo pages are our best CTR) ──
    from zoneinfo import ZoneInfo as _ZI
    tz_name = _COUNTRY_TZ.get(country_slug, "America/Mexico_City")
    tz_local = _ZI(tz_name)
    tz_label = _COUNTRY_TZ_LABEL.get(country_slug, "hora local")

    def format_local_time(iso_date: str) -> str:
        try:
            dt = datetime.fromisoformat(iso_date.replace("Z", "+00:00")).astimezone(tz_local)
            # 24 h en España, igual que en format_mx_day_time y en timezone.js:
            # /equipo/real-madrid/en/espana decía "6:45 PM" para un partido de
            # las 18:45. La hora era correcta y estaba escrita como no la
            # escribe nadie allí. Son las páginas con mejor CTR del sitio.
            if tz_name == "Europe/Madrid":
                return dt.strftime("%H:%M")
            return dt.strftime("%I:%M %p").lstrip("0")
        except Exception:
            return ""

    # ── Los emisores del partido, FILTRADOS AL PAÍS DE LA PÁGINA ──────────
    #
    # ENCONTRADO EL 04/11/2026 en producción, en /equipo/real-madrid/en/espana,
    # que es de las páginas más valiosas del mercado español. Decía tres cosas
    # a la vez y ninguna cuadraba:
    #
    #   <title>        "…hoy: 6:45 PM en Movistar Plus+ vs AEK Athens"
    #   encabezado     "Canales en España para La Liga"
    #   tarjeta        "AEK Athens vs Real Madrid · 6:45 PM · Paramount+"
    #
    # El partido era de Champions, no de LaLiga. Y Paramount+ es el emisor de
    # la Champions en ESTADOS UNIDOS: en España es exclusiva de Movistar y
    # Orange. La plantilla imprimía `game.broadcasts` entera, tal cual viene
    # de la API, sin mirar el país de la página.
    #
    # OJO CON EL CAMPO. Escribí esto leyendo `b["cc"]`, que es lo que trae la
    # respuesta cruda de TheSportsDB (sports_api línea ~1092). Pero los
    # emisores que llegan al juego YA están normalizados y sólo tienen
    # channel/market/info/source: `cc` no existe ahí. El filtro habría dejado
    # pasar todo sin dar error — el mismo fallo mudo que el `date_str` de
    # ayer. El país vive en `info.country`, que sale de CHANNEL_ALIASES:
    # Paramount+ -> "US", Movistar Plus+ -> "ES", DAZN -> "LATAM".
    #
    # Si no queda ninguno NO se rellena con el de otro mercado: se devuelve
    # vacío y la ficha dice que está por confirmar. Enseñarle Paramount+ a un
    # español es peor que no decirle nada, porque parece una respuesta.
    _cc_pais = (country.get("code") or "").upper()
    # "LATAM" en CHANNEL_ALIASES significa toda Hispanoamérica, no España ni
    # EE. UU. DAZN está marcado así y sí llega a España, pero como DAZN
    # España, que es una entrada distinta: aquí no se cuela.
    _es_latam = _cc_pais in ("MX", "VE", "DO", "PA", "AR", "CO", "CL", "PE", "EC")

    def _emisores_del_pais(g: dict) -> list:
        salida = []
        for b in (g.get("broadcasts") or []):
            if not isinstance(b, dict):
                continue
            # Las regionales de EE. UU. sólo tienen sentido dentro de EE. UU.
            if b.get("is_us_regional") and _cc_pais != "US":
                continue
            pais = ((b.get("info") or {}).get("country") or "").upper()
            # Sin país no se puede saber de dónde es. Se deja pasar: no
            # sabemos que esté mal, y callarlo sería perder un dato bueno.
            # Lo que se corta es lo que CONTRADICE al país de la página.
            if not pais or pais == _cc_pais or (pais == "LATAM" and _es_latam):
                salida.append(b)
        return salida

    for _g in (games or []):
        if isinstance(_g, dict):
            _g["broadcasts_pais"] = _emisores_del_pais(_g)

    # Dynamic SEO: "Dodgers en Venezuela hoy: 8:10 PM en ESPN vs Giants"
    st = search_term.lower()
    # El canal del título sale PRIMERO del partido de hoy, y sólo si ese no
    # existe se cae a la parrilla habitual de la liga en el país.
    #
    # Antes salía siempre de `country_channels[0]`, o sea del primer canal de
    # la liga HABITUAL del equipo. Por eso el 04/11/2026 el título de
    # /equipo/real-madrid/en/espana decía "6:45 PM en Movistar Plus+" para un
    # partido de CHAMPIONS: Movistar venía de la lista de LaLiga, no del
    # partido. Que acertara era casualidad —la Champions en España también es
    # de Movistar—, pero la próxima vez no tiene por qué.
    _ch_de_hoy = ""
    # ¿Ese canal está CONFIRMADO para este partido, o es el habitual de la
    # liga? El cuerpo de la página ya distingue las dos cosas y pinta
    # "· probable" cuando no lo está. El título y la descripción no lo
    # miraban, y el resultado era una página diciéndose lo contrario a sí
    # misma. Medido el 26/11/2026 en /equipo/chivas/en/estados-unidos:
    #
    #   <title>  … 8:00 PM en FOX vs Pachuca
    #   <meta>   GRATIS por FOX, en TV abierta y sin suscripción
    #   cuerpo   FOX · probable
    #
    # (Al revisarlo creí además que el "gratis, TV abierta" era falso porque
    # la tabla de la página lista FOX Deportes como CABLE. NO lo era: el
    # emisor del partido es "FOX", la cadena abierta, que sí está en
    # FREE_CHANNELS_US y no casa con "FOX Deportes" porque la comparación es
    # exacta. Son dos canales distintos y las dos frases eran correctas por
    # separado. El fallo real es sólo el de arriba: afirmar lo que el propio
    # cuerpo marca como probable.)
    #
    # Lo ve justo el público de EE. UU., que ese día pagó un RPM de 328 — el
    # más alto del sitio.
    #
    # Poner "probable" en el título no sirve: ya se descartó esa vía arriba
    # (ver la nota de "Por confirmar"), porque en Google se lee como un
    # error. Lo correcto es callar el canal, que es lo que hace _ch_ok.
    _ch_confirmado = True
    for _g in (games or []):
        for _b in (_g.get("broadcasts_pais") or []):
            _n = _nombre_canal(_b)
            if _n:
                _ch_de_hoy = _n
                _ch_confirmado = bool(_g.get("channels_confirmed", True))
                break
        if _ch_de_hoy:
            break
    # Y si HAY partido hoy pero ninguno de sus emisores aplica a este país,
    # el título NO se rellena con la parrilla habitual. Lo vi al probarlo:
    # Real Madrid–AEK en México daba tarjeta "Canal por confirmar en México"
    # y título "12:45 PM en SKY". La misma página diciendo las dos cosas.
    # La parrilla de la liga sigue valiendo cuando no hay partido: ahí "canal
    # habitual" es justo lo que el lector busca.
    if games:
        first_ch = _ch_de_hoy
    else:
        first_ch = (country_channels[0].get("name") if country_channels else "") or ""
    first_ch = first_ch.split(" / ")[0]
    # "Por confirmar" es un marcador honesto DENTRO de la página, pero metido
    # en el <title> se lee como un error. El 17/10/2026 la consulta número uno
    # de España ("donde ver boca juniors hoy en españa") caía en una página
    # titulada "Boca Juniors vs Independiente en España: Domingo 25 de octubre
    # 9:00 PM en Por confirmar | Dónde ver". Eso es lo que veía el lector en
    # Google, y parece roto aunque la página esté bien.
    #
    # Cuando no hay emisor confirmado, el título omite la cláusula del canal
    # en vez de rellenarla. La página sigue diciendo "por confirmar" donde
    # toca: en el cuerpo, que es donde se puede explicar.
    # 02/11/2026: la condición ya no depende de cómo esté redactado el nombre.
    # Manda la bandera `placeholder` de la propia entrada; la búsqueda de
    # "confirmar" se conserva para los huecos que vienen de los datos de
    # partido, que no llevan bandera.
    # La bandera `placeholder` es de la parrilla del país, así que sólo manda
    # cuando el canal del título sale de ahí. Si viene del partido de hoy es
    # un canal real y no hay que callarlo porque la liga no tenga emisor
    # habitual confirmado: son dos cosas distintas.
    _ch_placeholder = (not _ch_de_hoy
                       and bool(country_channels)
                       and bool(country_channels[0].get("placeholder")))
    _ch_ok = (bool(first_ch) and not _ch_placeholder
              and "confirmar" not in first_ch.lower()
              # Un canal sólo "probable" no entra en el título ni en la
              # descripción. Ver la nota de _ch_confirmado.
              and _ch_confirmado)

    # 02/11/2026: el mismo error de antes, un paso más abajo. Si no hay emisor
    # confirmado, la ficha decía "No tenemos un emisor confirmado en España
    # para esta competición" y A CONTINUACIÓN pintaba el consejo general del
    # país: "Para ver LaLiga completa necesitas Movistar Plus+ y DAZN...".
    # En /equipo/america-femenil/en/espana eso se lee como si Movistar y DAZN
    # fueran la respuesta para la Liga MX Femenil, que es exactamente la
    # confusión que acabábamos de quitar del mensaje por defecto.
    #
    # El consejo general sólo se mantiene cuando hay algo confirmado que
    # contextualizar, o cuando existe un consejo escrito para esa liga y ese
    # país (_TIP_POR_PAIS_Y_LIGA), que sí habla de lo que va la página.
    if _ch_placeholder and not _tip_liga:
        country_tip = ""

    cname = country["name"]
    _tshort = _short_team_name(team_name, team_league)
    # En España esto dice "en directo"; en el resto, "en vivo". El país lo fija
    # la URL, así que no hay riesgo de enseñarle a Google algo distinto que al
    # visitante. Ver VOCABULARIO_PAIS.
    _vivo = vocab(country_slug, "en_vivo")
    # Cola corta: añadir "en directo" alargaba el título a 69 caracteres y
    # Google corta cerca de 60. "Canales y horario" se dice en la descripción;
    # lo que no puede recortarse es "Dónde ver <equipo> en directo en España".
    # ── Estados Unidos escribe otra consulta ──────────────────────────────
    #
    # Medido en Search Console el 19/12/2026, USA, 28 días. Las diez consultas
    # con más impresiones desde Estados Unidos incluyen seis con la palabra
    # "usa" y NINGUNA con "estados unidos":
    #
    #   donde ver chivas hoy en usa          624 impresiones · 2 clics · pos 12,0
    #   leon vs cruz azul donde ver en usa    601 ·  4
    #   donde ver pachuca hoy en usa          226 ·  3
    #   donde ver toluca hoy en usa           277 ·  2
    #   en que canal juega toluca hoy en usa  126 ·  2
    #
    # Y todas dicen "hoy", no "en vivo". El título decía
    # "Dónde ver Chivas en vivo en Estados Unidos": en posición 12 con 624
    # impresiones sacaba 2 clics, 0,2 % de CTR, cuando en esa posición lo normal
    # es ~1,5 %. Google resalta en negritas lo que coincide con la consulta, y
    # ahí no coincidía ni "hoy" ni "usa".
    #
    # El cambio es SOLO para estados-unidos a propósito. El resto de países
    # conserva "en vivo"/"en directo", que es como se pregunta en México, en
    # España y en Venezuela —ahí "en vivo" sí domina las consultas, ver las de
    # canal: "ivc en vivo", "meridiano tv en vivo"—. Así, si el CTR de USA sube
    # y el de los demás no se mueve, sabemos que fue esto.
    #
    # El H1 sigue diciendo "Estados Unidos" completo: "USA" sirve para casar la
    # consulta en el título, pero en la página se lee peor.
    _es_usa = country_slug == "estados-unidos"
    # Nombre corto del país PARA EL TÍTULO. "Estados Unidos" son 14 caracteres
    # de los 60 que enseña Google, y además no es la palabra que la gente
    # escribe: en las consultas de USA aparece "usa" seis veces entre las diez
    # con más impresiones, y "estados unidos" ninguna. En el H1 y en la
    # descripción se sigue diciendo el país completo, que se lee mejor.
    _cname_t = "USA" if _es_usa else cname
    if _es_usa:
        # Google corta cerca de 60 caracteres. Con un nombre corto —"Chivas",
        # "Cruz Azul", "Toluca", que son los que traen el tráfico de USA— el
        # título completo mide 57. Con uno largo —"Navegantes del Magallanes"—
        # se pasa, así que se recorta por el final, dejando SIEMPRE intacto
        # "Dónde ver <equipo> en USA", que es la parte que casa la consulta.
        #
        # Sin "hoy": este bloque es el que sobrevive cuando el equipo NO tiene
        # partido hoy ni próximo —si lo tuviera, las ramas de abajo pisan este
        # título—, así que aquí "hoy" sería siempre falso. La palabra la añade
        # el guardia del final, que sí sabe si hay partido hoy.
        _base = f"Dónde ver {_tshort} en USA"
        for _cola in (": canales y horario | DondeVer", ": canales | DondeVer",
                      ": canales", ""):
            seo_title = _base + _cola
            if len(seo_title) <= 60:
                break
    else:
        # Cola corta: añadir "en directo" alargaba el título a 69 caracteres y
        # Google corta cerca de 60. "Canales y horario" se dice en la
        # descripción; lo que no puede recortarse es
        # "Dónde ver <equipo> en directo en España".
        seo_title = f"Dónde ver {_tshort} {_vivo} en {cname}: canales | DondeVer"
    seo_h1 = f"Dónde ver {team_name} {_vivo} en {cname} {country['flag']}"
    if _es_usa:
        seo_desc = (f"¿Dónde ver a {team_name} en USA? Canales de TV, cable y streaming "
                    + (f"({first_ch}) " if _ch_ok else "")
                    + f"con horario del Este. {team_league} {_vivo} en Estados Unidos.")
    else:
        seo_desc = (f"¿Dónde ver a {team_name} {_vivo} en {cname} hoy? Canales de TV, cable y streaming "
                    + (f"({first_ch}) " if _ch_ok else "")
                    + f"con horario de {cname}. {team_league} {_vivo}.")
    today_g = next((g for g in games if (g.get("status") or {}).get("state") in ("pre", "in")), None)

    # ── Próximo partido (cuando hoy no juega): mismo dato que /equipo/{slug} ──
    next_game = None
    if not today_g:
        try:
            from sports_api import TEAM_LEAGUE_MAP as _TLM
            _lm = _TLM.get(team_slug)
            if _lm:
                _all_up = await get_upcoming_league_games(_lm[0], _lm[1], days=14, limit=40)
                for u in _all_up:
                    if st in (u.get("home") or "").lower() or st in (u.get("away") or "").lower():
                        next_game = dict(u)
                        break
            if not next_game:
                # sport acotado: sin él, /equipo/caracas-fc/en/venezuela —un
                # club de fútbol— sacaba el partido de los Leones del Caracas
                # de la LVBP. Ver el comentario en get_team_upcoming.
                _db_up = await get_team_upcoming(
                    team_name, limit=1, sport=(_lm[0] if _lm else ""))
                if _db_up:
                    u = _db_up[0]
                    import json as _json_mod
                    next_game = {"home": u["home_name"], "away": u["away_name"], "date": str(u.get("date_utc", "")),
                                 "channels": _json_mod.loads(u.get("channels_json") or "[]"), "league": u.get("league_name", "")}
        except Exception:
            next_game = None
        if next_game:
            ccode = country.get("code", "")
            chs = next_game.get("channels") or []
            if chs and isinstance(chs[0], dict):
                local_chs = [c["name"] for c in chs if c.get("country") == ccode]
                other_chs = [c["name"] for c in chs if c.get("country") != ccode]
            else:
                local_chs, other_chs = [], [str(c) for c in chs]
            next_game["local_channels"] = local_chs
            next_game["other_channels"] = other_chs[:4]
            next_game["time_local"] = format_local_time(next_game.get("date", ""))
            # ¿El partido está tan lejos que ni la hora ni el canal son fiables?
            # El 26/10/2026, en off-season, esta página decía:
            #   "Dodgers vs White Sox en Estados Unidos: Viernes 19 de febrero
            #    3:33 AM en FOX"
            # Las dos cifras eran inventadas. La hora, porque los partidos de
            # pretemporada vienen con startTimeTBD en statsapi y el 08:33 UTC es
            # relleno —sólo officialDate es fiable—. Y "FOX" no era el canal de
            # ESE partido: salía de _default_channels(país), el canal genérico
            # del país, afirmado sobre una exhibición de febrero.
            _dias_fuera = None
            try:
                _dt = datetime.fromisoformat(str(next_game.get("date", "")).replace("Z", "+00:00")).astimezone(tz_local)
                next_game["day_local"] = f"{_DIAS_ES[_dt.weekday()].capitalize()} {_dt.day} de {_MESES_ES[_dt.month - 1]}"
                next_game["dia_corto"] = f"{_dt.day} de {_MESES_ES[_dt.month - 1]}"
                _dias_fuera = (_dt - datetime.now(tz_local)).days
            except Exception:
                next_game["day_local"] = ""
                next_game["dia_corto"] = ""
            # Mismo umbral de 21 días que usa _build_team_seo en la ficha principal.
            _lejano = _dias_fuera is not None and _dias_fuera > 21
            next_game["hora_fiable"] = not _lejano
            _nh, _na = next_game.get("home", ""), next_game.get("away", "")
            _opp = _short_team_name(_na if st in _nh.lower() else _nh, team_league)
            # Sólo los canales de ESE partido. first_ch es el canal por defecto
            # del país y no dice nada de este encuentro: usarlo como relleno es
            # lo que producía el "en FOX".
            _ch_txt = local_chs[0] if local_chs else ""
            _ch_txt_ok = bool(_ch_txt) and "confirmar" not in _ch_txt.lower()

            if _lejano:
                # Lejos: el día es lo único que sabemos. Sin hora y sin canal.
                seo_title = f"{_tshort} en {_cname_t}: vuelven el {next_game['dia_corto']} | Dónde ver"
                if len(seo_title) > 65:
                    seo_title = f"Dónde ver {_tshort} en {_cname_t}: calendario y canales"
                seo_desc = (f"{_tshort} vuelven el {next_game['dia_corto']} contra {_opp}. "
                            f"Canales de TV y streaming para ver {team_league} desde {cname}, "
                            f"con horario de {cname} cuando se confirme.")
            else:
                _en_canal = f" en {_ch_txt}" if _ch_txt_ok else ""
                seo_title = (f"{_tshort} vs {_opp} en {_cname_t}: {next_game['day_local']} "
                             f"{next_game['time_local']}{_en_canal} | Dónde ver")
                seo_desc = (f"Próximo partido de {team_name} en {cname}: {_tshort} vs {_opp} el {next_game['day_local']} a las "
                            f"{next_game['time_local']} {tz_label}. "
                            + (f"Canal: {_ch_txt}. " if _ch_txt_ok else "Emisor aún sin confirmar. ")
                            + f"Todos los canales para ver {team_league} desde {cname}.")
    if today_g:
        home = today_g.get("home", {}) or {}
        away = today_g.get("away", {}) or {}
        is_home = st in (home.get("name", "") or "").lower()
        opp = _short_team_name(away.get("name", "") if is_home else home.get("name", ""), team_league)
        team_short = _short_team_name(team_name, team_league)
        # ── ¿El canal de hoy es TV abierta EN ESTE PAÍS? ──────────────────
        #
        # Aquí el país no se deduce: lo dice la URL. Es el mejor sitio del
        # sitio para esto, mejor incluso que /equipo/ a secas, donde hay que
        # suponer el mercado desde la liga. Ver la nota larga de
        # _titulo_gratis para el dato de Search Console que lo motiva.
        #
        # CUIDADO CON EL PAÍS POR DEFECTO: _is_free_broadcast cae a la lista
        # MEXICANA cuando no conoce el país, y eso aquí sería mentir —
        # /equipo/x/en/chile diría que Canal 5 es TV abierta en Chile—. Así
        # que sólo se aplica a los seis países para los que SÍ tenemos lista
        # verificada. Para Argentina, Colombia, Chile, Perú y Ecuador no
        # decimos nada, que es la verdad: no sabemos qué es abierto allá.
        _code = country.get("code", "")
        _gratis_pais = (_ch_ok and _code in ("MX", "US", "VE", "DO", "PA", "ES")
                        and _is_free_broadcast(first_ch, _code))
        if today_g["status"]["state"] == "in":
            _cand = f"{team_short} vs {opp} EN VIVO GRATIS en {_cname_t} por {first_ch}"
            seo_title = (_cand if _gratis_pais and len(_cand) <= _MAX_TITULO
                         else (f"{team_short} vs {opp} EN VIVO en {_cname_t}"
                               + (f": canal {first_ch}" if _ch_ok else "") + " | Dónde ver"))
            seo_h1 = (f"{team_short} vs {opp} en vivo y gratis en {cname} {country['flag']}"
                      if _gratis_pais
                      else f"{team_short} vs {opp} en vivo en {cname} {country['flag']}")
        else:
            t_local = format_local_time(today_g.get("date", ""))
            _cand = f"{team_short} vs {opp} GRATIS en {_cname_t} hoy: {t_local} en {first_ch}"
            if _gratis_pais and len(_cand) > _MAX_TITULO:
                # Igual que en _titulo_gratis: antes de rendirse se sacrifica
                # el nombre del canal, nunca la palabra.
                _cand = f"{team_short} vs {opp} GRATIS en {_cname_t} hoy: {t_local}"
            seo_title = (_cand if _gratis_pais and len(_cand) <= _MAX_TITULO
                         else (f"{team_short} en {_cname_t} hoy: {t_local}"
                               + (f" en {first_ch}" if _ch_ok else "")
                               + f" vs {opp} | Dónde ver"))
            seo_h1 = (f"Dónde ver {team_short} vs {opp} gratis en {cname}: {t_local} ({tz_label})"
                      if _gratis_pais
                      else f"Dónde ver {team_short} vs {opp} en {cname}: {t_local} ({tz_label})")
            seo_desc = (f"{team_short} vs {opp} hoy a las {t_local} {tz_label} en {cname}. "
                        + (f"GRATIS por {first_ch}, en TV abierta y sin suscripción. " if _gratis_pais
                           else f"Canal: {first_ch}. " if _ch_ok else "Emisor aún sin confirmar. ")
                        + f"Todos los canales de TV y streaming para ver {team_league} desde {cname}.")

    # ── Último guardia del título, sólo para USA ──────────────────────────
    #
    # POR QUÉ HACE FALTA. El 19/12/2026 escribí el título de USA arriba, en el
    # bloque de `_es_usa`, y me quedé tranquilo porque la prueba pasó. No valía:
    # las ramas de "partido de hoy" y "próximo partido" vuelven a ASIGNAR
    # seo_title más abajo, así que mi título sólo sobrevivía cuando el equipo no
    # tenía ni partido hoy ni próximo. Ese día la Liga MX estaba en receso y
    # ningún equipo tenía próximo partido: por eso la prueba pasó y el cambio
    # estuvo muerto nueve días. Medido en producción el 28/12/2026, ya con el
    # calendario de enero publicado:
    #
    #   "Chivas Guadalajara vs Tijuana en Estados Unidos: Sábado 9 de enero
    #    10:00 PM en FOX | Dónde ver"            94 caracteres
    #
    # Google enseña unos 60, así que el lector veía "…Sábado 9 de ene…" y nunca
    # las palabras que había escrito.
    #
    # Esto va al final, DESPUÉS de todas las ramas, que es el único sitio donde
    # no se le puede escapar ninguna. El título rico —día, hora y canal— se
    # conserva si cabe en 60 con "USA"; sólo cuando no cabe se cambia por la
    # forma corta, que al menos casa la consulta.
    #
    # "hoy" SÓLO si de verdad juega hoy. La consulta dice "donde ver chivas hoy
    # en usa", y la tentación es meter "hoy" siempre porque es la palabra que
    # casa. Sería mentir: cuando el próximo partido es el 9 de enero, un título
    # que dice "hoy" promete algo que la página no cumple. Se conserva "USA",
    # que es la otra mitad de la consulta y esa sí es verdad siempre.
    if _es_usa and len(seo_title) > 60:
        _hoy_txt = " hoy" if today_g else ""
        _base_usa = f"Dónde ver {_tshort}{_hoy_txt} en USA"
        for _cola in (": canales y horario | DondeVer", ": canales | DondeVer",
                      ": canales", ""):
            seo_title = _base_usa + _cola
            if len(seo_title) <= 60:
                break

    return templates.TemplateResponse(request, "team_country.html", {
        "seo_title": seo_title,
        "seo_h1": seo_h1,
        "seo_desc": seo_desc,
        "tz_label": tz_label,
        "team_name": team_name,
        "team_slug": team_slug,
        "team_logo": team_logo,
        "team_league": team_league,
        "country_name": country["name"],
        "country_slug": country_slug,
        "country_flag": country["flag"],
        "country_channels": country_channels,
        "country_tip": country_tip,
        # ¿Existe /donde-ver-en-<país>? TEAM_COUNTRY_SEO tiene once países y
        # COUNTRY_PAGES solo ocho: Chile, Ecuador y Perú no tienen guía. Sin
        # esta comprobación, el enlace de salida que se añadió el 09/12/2026
        # al bloque de temporada parada mandaría a un 404 en esos tres.
        "pais_tiene_guia": country_slug in COUNTRY_PAGES,
        "games": games,
        "next_game": next_game,
        "all_countries": all_countries,
        "noindex": noindex,
        "format_mx_time": format_mx_time,
        "format_local_time": format_local_time,
    })


# ── Versión en inglés para equipos de EE.UU. ────────────────────────────────
# GSC (28 d, país = Estados Unidos): 47,800 impresiones, 249 clics, CTR 0.5%,
# posición media 11.3. Google ya nos posiciona para consultas en inglés
# ("what channel is the eagles game on", posición 5.9, 0 clics) pero el usuario
# llega a una página en español y se va. URLs separadas + hreflang recíproco:
# NO servimos inglés en la URL española, para no tocar el 91% de tráfico en español.
EN_TEAMS = [
    # Con demanda medida desde EE.UU.
    "dodgers", "yankees", "mets", "red-sox", "braves", "rangers",
    # Mayores generadores de búsquedas "what channel" en EE.UU.
    "astros", "phillies", "cubs", "padres", "giants", "angels",
    "eagles", "chiefs", "cowboys", "49ers", "packers", "bills", "ravens", "lions",
    "lakers", "warriors", "celtics",
]

_EN_LEAGUE_LABEL = {"MLB": "MLB", "NFL": "NFL", "NBA": "NBA", "NHL": "NHL", "WNBA": "WNBA"}


def _en_team_list() -> list:
    """Sólo los slugs que existen en POPULAR_TEAMS y son de liga estadounidense."""
    out = []
    for slug in EN_TEAMS:
        info = POPULAR_TEAMS.get(slug)
        if info and info.get("league") in _EN_LEAGUE_LABEL:
            out.append(slug)
    return out


# ── Béisbol invernal en inglés ────────────────────────────────────────────
#
# Por qué estas tres páginas y no "what channel is the Cowboys game on".
#
# El inglés del sitio llevaba 28 días con 0 clics y 0 impresiones porque
# apuntaba a las keywords más peleadas del nicho: ahí están CBS Sports, FOX,
# ESPN y The Streamable, que tiene detrás a VerticalScope. Un dominio sin
# autoridad en inglés no entra.
#
# Aquí sí tenemos ventaja, y es la misma que nos funcionó en español: datos
# que nadie más publica. ESPN no publica la tabla de la LVBP. Nosotros sí,
# con líderes de bateo y pitcheo. Y el público existe: diáspora venezolana y
# dominicana en Estados Unidos, más fans de MLB siguiendo a sus prospectos en
# la pelota de invierno. Ahí no está CBS Sports.
#
# Van bajo /en/baseball/ y no /en/ a secas porque /en/{team_slug} es un
# comodín: cualquier cosa en /en/X la atrapa esa ruta y devuelve 404.
_EN_WINTER_LEAGUES = {
    "venezuelan-winter-league": {
        "liga": "lvbp",
        "nombre": "Venezuelan Winter League (LVBP)",
        "corto": "LVBP",
        "pais": "Venezuela",
        "es_url": "/liga/lvbp",
        "temporada": "October to January, with a round robin and a final series that decide "
                     "the club that represents Venezuela at the Caribbean Series.",
        "intro": "The Liga Venezolana de Béisbol Profesional (LVBP) is Venezuela's top "
                 "winter baseball league. Many of its players are MLB prospects and former "
                 "big leaguers, which is why the league is followed closely from the United "
                 "States.",
        # Verificado sobre el terreno en este proyecto: ESPN no publica la tabla
        # de la LVBP, y Beisbol Play es la vía oficial fuera de Venezuela.
        "nota_datos": "ESPN does not publish LVBP standings. The table below is built from "
                      "the league's own results.",
    },
    "dominican-winter-league": {
        "liga": "lidom",
        "nombre": "Dominican Winter League (LIDOM)",
        "corto": "LIDOM",
        "pais": "the Dominican Republic",
        "es_url": "/liga/lidom",
        "temporada": "October to late January, ending with a final series whose winner goes "
                     "to the Caribbean Series.",
        "intro": "LIDOM is the Dominican Republic's professional winter league. Licey, "
                 "Águilas Cibaeñas, Escogido and Estrellas are among the most "
                 "followed clubs, and rosters regularly include MLB players and prospects.",
        "nota_datos": "",
    },
    "mexican-pacific-league": {
        "liga": "lmp",
        "nombre": "Mexican Pacific League (LMP)",
        "corto": "LMP",
        "pais": "Mexico",
        "es_url": "/liga/lmp",
        "temporada": "October to January, finishing with a final series and the Caribbean "
                     "Series berth for Mexico.",
        "intro": "The Liga Mexicana del Pacífico (LMP) is Mexico's winter baseball "
                 "league, played in the northwest of the country. Tomateros, Naranjeros, "
                 "Yaquis and Venados are among its best-known clubs.",
        "nota_datos": "",
    },
}


# ── Clásicos ──────────────────────────────────────────────────────────────
#
# De dónde sale esto. En Search Console, 7 días: "magallanes vs tiburones
# donde ver" trae 229 impresiones y "donde ver magallanes vs tiburones hoy"
# otras 179 — la misma pregunta partida en decenas de variantes. Y cada vez
# que juegan se crea una URL /partido/ nueva que arranca de cero en autoridad
# y muere a los tres días.
#
# Una página fija por rivalidad acumula durante toda la temporada en vez de
# repartirse entre partidos sueltos.
#
# `equipos` son los nombres como aparecen en nuestros datos, porque con eso se
# busca en la tabla `games`. `tagline` y `contexto` son lo único escrito a
# mano, y son hechos comprobables, no relleno: nada de "el duelo más apasionante
# de todos los tiempos".
# El catálogo vive en clasicos.py: son datos, no lógica, y aquí solo
# engordaban un módulo que ya pasa de 9.000 líneas.
from clasicos import CLASICOS as _CLASICOS


def _sin_acentos(t: str) -> str:
    """Minúsculas sin acentos, para comparar nombres de equipo.

    Los nombres de aquí llevan acento ("América") y los de la API no siempre
    ("Club America"). Comparar en crudo hacía que el Clásico Nacional no se
    detectara nunca y, peor, que en _resumen_h2h el local nunca se reconociera
    como el equipo A: el marcador de la serie salía al revés.
    """
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFD", (t or "").lower())
                   if unicodedata.category(c) != "Mn")


def _clasicos_de_equipo(team_slug: str) -> list:
    """Clásicos en los que participa un equipo. Lista de (slug, cfg)."""
    s = _canon_team_slug(team_slug or "")
    return [(k, c) for k, c in _CLASICOS.items() if s in c["slugs"]]


# Qué ligas salen en la fila de la portada y en qué orden. Es una decisión de
# audiencia, no alfabética: manda México, luego lo que más se ve en México y
# Estados Unidos, luego el béisbol de invierno —que está en temporada justo
# cuando Liga MX y la NFL también— y al final Europa y Sudamérica.
# Recorrer el catálogo sin más dejaba una fila entera de ligas europeas.
_LIGAS_PORTADA = ("liga-mx", "mlb", "nfl", "lvbp", "lidom", "lmp",
                  "la-liga", "premier-league", "liga-argentina", "nba")


def _clasicos_portada(maximo: int = 10) -> list:
    """Un clásico por liga para la fila de la portada, en orden de audiencia.

    Dentro de cada liga se toma el primero del catálogo, que está ordenado por
    relevancia: en Liga MX el Clásico Nacional, en La Liga El Clásico, en
    Argentina el Superclásico.
    """
    salida = []
    for liga in _LIGAS_PORTADA:
        for k, c in _CLASICOS.items():
            if c["liga_slug"] == liga:
                salida.append((k, c))
                break
        if len(salida) >= maximo:
            break
    return salida


def _clasicos_de_liga(liga_slug: str) -> list:
    """Clásicos de una liga. Lista de (slug, cfg)."""
    return [(k, c) for k, c in _CLASICOS.items() if c["liga_slug"] == liga_slug]


def _clasico_de_partido(nombre_local: str, nombre_visita: str, liga_slug: str = "") -> tuple:
    """(slug, cfg) si este cruce es un clásico registrado; si no, None.

    Compara por subcadena contra `equipos` porque los nombres de la API varían
    ("Guadalajara" / "CD Guadalajara", "Tigres" / "Tigres UANL"). El filtro de
    liga no es decorativo: "Tigres" existe en Liga MX y en LIDOM, y "Giants" en
    MLB y en la NFL. Sin él, un Licey-Monterrey imposible pasaría igual, pero un
    cruce real mal etiquetado sí podría colarse.

    Los acentos se quitan de los dos lados. Sin eso el Clásico Nacional —el
    partido más buscado del sitio— no se detectaba nunca: aquí el equipo se
    llama "América" y ESPN lo manda como "Club America", y "américa" no es
    subcadena de "club america".
    """
    a = _sin_acentos(nombre_local)
    b = _sin_acentos(nombre_visita)
    if not a or not b:
        return None
    for k, c in _CLASICOS.items():
        if liga_slug and c["liga_slug"] != liga_slug:
            continue
        x, y = _sin_acentos(c["equipos"][0]), _sin_acentos(c["equipos"][1])
        if (x in a and y in b) or (x in b and y in a):
            return (k, c)
    return None


def _resumen_h2h(juegos: list, nombre_a: str, nombre_b: str) -> dict:
    """Serie entre dos equipos a partir de los partidos guardados."""
    ga = gb = empates = 0
    carreras_a = carreras_b = 0
    racha = []
    for j in juegos:
        local_es_a = _sin_acentos(nombre_a) in _sin_acentos(j.get("home_name"))
        try:
            pl, pv = int(j["home_score"]), int(j["away_score"])
        except (TypeError, ValueError, KeyError):
            continue
        pa, pb = (pl, pv) if local_es_a else (pv, pl)
        carreras_a += pa
        carreras_b += pb
        if pa > pb:
            ga += 1; racha.append("A")
        elif pb > pa:
            gb += 1; racha.append("B")
        else:
            empates += 1; racha.append("E")
    total = ga + gb + empates
    return {
        "total": total, "gana_a": ga, "gana_b": gb, "empates": empates,
        "puntos_a": carreras_a, "puntos_b": carreras_b,
        # Porcentajes para la barra. Sin partidos no hay barra: 0 y 0, no 50/50,
        # que sugeriría un empate histórico inexistente.
        "pct_a": round(ga / total * 100) if total else 0,
        "pct_b": round(gb / total * 100) if total else 0,
        "pct_e": round(empates / total * 100) if total else 0,
        "racha": racha[:5],
        "lider": nombre_a if ga > gb else (nombre_b if gb > ga else None),
    }


# Ligas cuya temporada cabe dentro de un año natural. Todas las demás cruzan el
# cambio de año y se etiquetan "2025-26": el béisbol de invierno empieza en
# octubre y acaba en febrero, la Liga MX juega Apertura y Clausura, la NFL y la
# NBA terminan el año siguiente al que empiezan.
_TEMPORADA_EN_UN_ANO = {"mlb", "lmb", "mls"}


def _stats_clasico(juegos: list, nombre_a: str, nombre_b: str, liga_slug: str) -> dict:
    """Datos derivados del propio historial. Ni una petición más.

    Todo sale de las filas que ya tenemos, así que no cuesta nada y no puede
    desincronizarse con la serie que se muestra arriba.
    """
    a = _sin_acentos(nombre_a)
    una = liga_slug in _TEMPORADA_EN_UN_ANO

    temporadas: dict = {}
    loc_a = [0, 0]   # [ganados, jugados] como local
    loc_b = [0, 0]
    ajustados = 0    # decididos por la mínima
    mayor = None     # la paliza más grande

    for j in juegos:
        try:
            pl, pv = int(j["home_score"]), int(j["away_score"])
        except (TypeError, ValueError, KeyError):
            continue
        f = str(j.get("game_date") or "")
        if len(f) != 8 or not f.isdigit():
            continue
        anio, mes = int(f[0:4]), int(f[4:6])
        if una:
            etiqueta = str(anio)
        else:
            inicio = anio if mes >= 7 else anio - 1
            etiqueta = f"{inicio}-{str(inicio + 1)[2:]}"

        a_local = a in _sin_acentos(j.get("home_name"))
        pa, pb = (pl, pv) if a_local else (pv, pl)

        t = temporadas.setdefault(etiqueta, {"temporada": etiqueta, "a": 0, "b": 0, "e": 0})
        if pa > pb:
            t["a"] += 1
        elif pb > pa:
            t["b"] += 1
        else:
            t["e"] += 1

        if a_local:
            loc_a[1] += 1
            loc_a[0] += 1 if pa > pb else 0
        else:
            loc_b[1] += 1
            loc_b[0] += 1 if pb > pa else 0

        dif = abs(pl - pv)
        if dif == 1:
            ajustados += 1
        if dif and (mayor is None or dif > mayor["dif"]):
            mayor = {
                "dif": dif, "fecha": f,
                "ganador": j.get("home_name") if pl > pv else j.get("away_name"),
                "marcador": f"{max(pl, pv)}-{min(pl, pv)}",
            }

    lista = sorted(temporadas.values(), key=lambda t: t["temporada"], reverse=True)
    total = sum(t["a"] + t["b"] + t["e"] for t in lista)
    return {
        "por_temporada": lista,
        "temporadas": len(lista),
        "local_a": {"ganados": loc_a[0], "jugados": loc_a[1],
                    "pct": round(loc_a[0] / loc_a[1] * 100) if loc_a[1] else 0},
        "local_b": {"ganados": loc_b[0], "jugados": loc_b[1],
                    "pct": round(loc_b[0] / loc_b[1] * 100) if loc_b[1] else 0},
        "ajustados": ajustados,
        "pct_ajustados": round(ajustados / total * 100) if total else 0,
        "mayor": mayor,
    }


@app.get("/clasico/{slug}", response_class=HTMLResponse)
async def clasico_page(request: Request, slug: str):
    """Página permanente de una rivalidad: serie, historial y próximo duelo."""
    cfg = _CLASICOS.get(slug)
    if not cfg:
        return templates.TemplateResponse(
            request, "404.html", status_code=404,
            context={"message": "Ese clásico no está en DondeVer."})

    a, b = cfg["equipos"]
    from db import get_h2h
    sport, league_id, *_ = ALL_LEAGUES[cfg["liga_slug"]]

    # Béisbol de invierno: el historial sale de statsapi.mlb.com, no de nuestra
    # base. Es justo donde el clásico es lo más buscado de la temporada y donde
    # nuestra tabla `games` apenas tiene nada, porque esas ligas se añadieron
    # hace semanas. statsapi publica el calendario completo con marcadores
    # desde 2014. Ver fetch_mlbstats_h2h.
    from sports_api import _MLB_STATS_LEAGUES, fetch_mlbstats_h2h
    _liga_invierno = _MLB_STATS_LEAGUES.get(league_id)
    # El límite tiene que ser más alto que lo que se PINTA, porque la serie se
    # calcula sobre todo lo que llegue. Con limit=40 la página decía "Caracas
    # domina 22-18" contando sólo los últimos 40 partidos, cuando el histórico
    # es 49-47 para Magallanes. El recorte para el listado va más abajo.
    _trae_h2h = (fetch_mlbstats_h2h(_liga_invierno, a, b)
                 if _liga_invierno else get_h2h(a, b, limit=500))

    h2h, standings, proximos, hoy = await asyncio.gather(
        _trae_h2h,
        get_league_standings(sport, league_id, limit=50),
        # 30 días, no 120. Eran 120 porque un clásico puede caer dentro de
        # cuatro meses, y el 20/11/2026 se decidió que anunciar algo a cuatro
        # meses no vale lo que cuesta.
        #
        # Lo que costaba, medido contra producción: boca-vs-river 6.512 ms,
        # cowboys-vs-eagles 6.034, real-madrid-vs-barcelona 5.685, frente a
        # 120-260 ms del resto del sitio. Y la segunda visita no mejoraba.
        #
        # 30 y no 14 (lo que piden los otros diez sitios que llaman a esta
        # función) por una razón concreta: el _cache de scoreboards de
        # sports_api es un TTLCache(maxsize=64). Con 120 fechas, UNA visita
        # desbordaba esa caché y se expulsaba a sí misma, que es exactamente
        # por qué repetir la petición no era más rápido. Con 30 cabe entera y
        # deja sitio para el resto del tráfico, así que la caché por fin sirve
        # para lo que está.
        #
        # Qué cambia en la página: cuando el duelo cae fuera del mes, en vez
        # de la fecha aparece el texto que ya existía —"el próximo duelo en
        # cuanto se programe"— junto al historial y la serie, que es el grueso
        # de lo que la gente viene a ver. La plantilla ya tenía ese caso
        # resuelto con {% if proximo %}; no se inventa nada ni se deja un
        # hueco.
        get_upcoming_league_games(sport, league_id, days=30, limit=60),
        get_todays_games(league_filter=cfg["liga_slug"]),
        return_exceptions=True,
    )
    h2h, standings, proximos, hoy = [
        [] if isinstance(x, Exception) else x for x in (h2h, standings, proximos, hoy)]

    serie = _resumen_h2h(h2h, a, b)

    # Escudos. POPULAR_TEAMS no los guarda, pero cada partido que persistimos sí
    # trae home_logo/away_logo de ESPN, así que se sacan del propio historial.
    # Si todavía no hay partidos guardados, no hay escudo y la página se ve bien
    # igual: la inicial dentro de un círculo con el color del equipo.
    def _escudo(nombre):
        n = nombre.lower()
        for j in h2h:
            if n in (j.get("home_name") or "").lower() and j.get("home_logo"):
                return j["home_logo"]
            if n in (j.get("away_name") or "").lower() and j.get("away_logo"):
                return j["away_logo"]
        return ""

    escudo_a, escudo_b = _escudo(a), _escudo(b)

    def _es_el_duelo(local, visita):
        l, v = (local or "").lower(), (visita or "").lower()
        return ((a.lower() in l and b.lower() in v) or (b.lower() in l and a.lower() in v))

    # El próximo duelo: primero entre los de hoy, luego en el calendario.
    duelo_hoy = next((g for g in hoy
                      if _es_el_duelo((g.get("home") or {}).get("name"),
                                      (g.get("away") or {}).get("name"))), None)
    proximo = duelo_hoy or next(
        (u for u in proximos if _es_el_duelo(u.get("home"), u.get("away"))), None)

    # Posición de cada uno en la tabla, para el comparativo.
    def _fila(nombre):
        n = nombre.lower()
        return next((r for r in standings
                     if n in (r.get("team_name") or "").lower()
                     or (r.get("team_name") or "").lower() in n), None)

    return templates.TemplateResponse(request, "clasico.html", {
        "cfg": cfg, "slug": slug, "equipo_a": a, "equipo_b": b,
        "escudo_a": escudo_a, "escudo_b": escudo_b,
        # Los slugs van al template para enlazar a /equipo/. Se canonizan por si
        # alguno cambió de nombre: _canon_team_slug ya resuelve los 256 alias.
        "slug_a": _canon_team_slug(cfg["slugs"][0]),
        "slug_b": _canon_team_slug(cfg["slugs"][1]),
        "h2h": h2h, "serie": serie, "proximo": proximo, "duelo_hoy": bool(duelo_hoy),
        "extra": _stats_clasico(h2h, a, b, cfg["liga_slug"]),
        # La nota de procedencia cambia según de dónde salió el historial.
        "fuente_mlb": bool(_liga_invierno),
        "fila_a": _fila(a), "fila_b": _fila(b),
        # Primero los de la misma liga, que es lo que de verdad le interesa a
        # quien está leyendo esta rivalidad; después el resto, para rellenar.
        # Antes se cortaban los seis primeros del diccionario, lo que con el
        # catálogo ampliado dejaba a un lector de la NBA mirando clásicos de
        # Liga MX.
        "otros": (
            [(s, c) for s, c in _CLASICOS.items()
             if s != slug and c["liga_slug"] == cfg["liga_slug"]]
            + [(s, c) for s, c in _CLASICOS.items()
               if s != slug and c["liga_slug"] != cfg["liga_slug"]]
        )[:6],
    })


@app.get("/clasicos", response_class=HTMLResponse)
async def clasicos_index(request: Request):
    """Índice de clásicos, agrupado por liga.

    La agrupación se arma aquí y no en la plantilla: antes la plantilla
    recorría una lista fija de cuatro ligas y cualquier clásico de una quinta
    quedaba invisible aunque su página existiera y estuviera en el sitemap.

    El orden de los grupos es el de aparición en el catálogo, que ya está
    ordenado por cercanía al lector: México primero, luego Europa, luego
    Sudamérica, luego Estados Unidos y al final el béisbol de invierno.
    """
    grupos: list = []
    indice: dict = {}
    for s, c in _CLASICOS.items():
        liga = c["liga"]
        if liga not in indice:
            indice[liga] = {"liga": liga, "liga_slug": c["liga_slug"], "items": []}
            grupos.append(indice[liga])
        indice[liga]["items"].append((s, c))
    return templates.TemplateResponse(request, "clasicos_index.html",
                                      {"clasicos": _CLASICOS, "grupos": grupos,
                                       "total": len(_CLASICOS)})


@app.get("/en/baseball/{slug}", response_class=HTMLResponse)
async def winter_league_en(request: Request, slug: str):
    """English page for a Caribbean/Mexican winter baseball league."""
    cfg = _EN_WINTER_LEAGUES.get(slug)
    if not cfg:
        return templates.TemplateResponse(
            request, "404.html", status_code=404, context={"message": "Page not found."})

    league_slug = cfg["liga"]
    sport, league_id, display_name, _emoji = ALL_LEAGUES[league_slug]

    games, standings, recent_results, upcoming_games = await asyncio.gather(
        get_todays_games(league_filter=league_slug),
        get_league_standings(sport, league_id, limit=50),
        get_recent_league_results(sport, league_id, days=10, limit=10),
        get_upcoming_league_games(sport, league_id, days=14, limit=10),
        return_exceptions=True,
    )
    games, standings, recent_results, upcoming_games = [
        [] if isinstance(x, Exception) else x
        for x in (games, standings, recent_results, upcoming_games)
    ]

    def fmt_et(iso_date: str) -> str:
        try:
            dt = datetime.fromisoformat(str(iso_date).replace("Z", "+00:00")).astimezone(TZ_ET)
            return dt.strftime("%a, %b %-d · %-I:%M %p ET")
        except Exception:
            return ""

    # Los canales salen de nuestros propios datos del día, no de una lista
    # escrita a mano: si hoy no lo transmite nadie que conozcamos, la página
    # lo dice en vez de inventar una cadena.
    canales = []
    for g in games:
        for b in g.get("broadcasts", []):
            ch = _nombre_canal(b)
            if ch and ch not in canales:
                canales.append(ch)

    # ¿La tabla es de la temporada en curso o la final de la anterior?
    # statsapi etiqueta la temporada de invierno con su año de INICIO, y
    # get_league_standings cae a la anterior mientras la nueva no tiene juegos.
    # Sin decirlo, la página afirma como actual una tabla cerrada hace meses.
    from sports_api import _temporada_invierno
    _temp_actual = _temporada_invierno()
    _temp_tabla = standings[0].get("season") if standings else None
    tabla_cerrada = bool(_temp_tabla and _temp_tabla < _temp_actual)

    hoy = len(games)
    titulo = (f"{cfg['corto']} today: {hoy} game{'' if hoy == 1 else 's'}, TV channels and standings"
              if hoy else f"{cfg['nombre']}: schedule, TV channels and standings")
    desc = (f"{cfg['nombre']} — today's games with start times in Eastern Time, "
            f"full standings and where to watch from the United States.")

    return templates.TemplateResponse(request, "winter_league_en.html", {
        "cfg": cfg, "slug": slug, "league_name": display_name,
        "games": games, "standings": standings,
        "recent_results": recent_results, "upcoming_games": upcoming_games,
        "channels": canales, "fmt_et": fmt_et,
        "tabla_cerrada": tabla_cerrada, "temp_tabla": _temp_tabla,
        "temp_actual": _temp_actual,
        "seo_title": titulo, "seo_desc": desc,
        "others": [(s, c["nombre"]) for s, c in _EN_WINTER_LEAGUES.items() if s != slug],
        # Mismo dato que en la página en español, con los textos en inglés.
        # Esta es la página que de verdad lo necesita: su público ES el que
        # está fuera del país de la liga. Ver ACCESO_INVIERNO en config.py.
        "acceso": ACCESO_INVIERNO.get(league_slug),
    })


@app.get("/en/{team_slug}", response_class=HTMLResponse)
async def team_page_en(request: Request, team_slug: str):
    """English TV-schedule page: 'What channel is the {team} game on?'"""
    if team_slug not in _en_team_list():
        return templates.TemplateResponse(
            request, "404.html", status_code=404,
            context={"message": "Page not found."})

    info = POPULAR_TEAMS[team_slug]
    team_name = info["name"]
    league = info.get("league", "")

    search_term = TEAM_ALIASES.get(team_slug.replace("-", " "), team_slug.replace("-", " "))
    st = search_term.lower()
    games = await search_games(search_term, solo_equipos=True)

    team_logo = ""
    for g in games:
        for side in ("home", "away"):
            if st in (g.get(side, {}).get("name", "") or "").lower():
                team_logo = g[side].get("logo", "") or team_logo
    if not team_logo:
        try:
            team_logo = (await get_team_stats(team_slug)).get("team_logo", "")
        except Exception:
            pass

    def _us_channels(g):
        out = []
        for b in g.get("broadcasts", []):
            inf = b.get("info") or {}
            if inf.get("country") in ("US", "") or not inf:
                ch = _nombre_canal(b)
                if ch and ch not in out:
                    out.append(ch)
        return out[:4]

    today_game = next((g for g in games if (g.get("status") or {}).get("state") in ("pre", "in")), None)

    # Próximos partidos del equipo (mismo dato que la versión en español)
    upcoming = []
    try:
        from sports_api import TEAM_LEAGUE_MAP as _TLM
        lm = _TLM.get(team_slug)
        if lm:
            for u in await get_upcoming_league_games(lm[0], lm[1], days=14, limit=40):
                if st in (u.get("home") or "").lower() or st in (u.get("away") or "").lower():
                    upcoming.append(u)
                if len(upcoming) >= 6:
                    break
    except Exception:
        pass

    def fmt_et(iso_date: str) -> str:
        try:
            dt = datetime.fromisoformat(str(iso_date).replace("Z", "+00:00")).astimezone(TZ_ET)
            return dt.strftime("%a, %b %-d · %-I:%M %p ET")
        except Exception:
            return ""

    # ── Mismos datos que la ficha en español ────────────────────────────
    # La página en inglés nació el 16/09 con 141 líneas y se quedó ahí: ni
    # posiciones, ni resultados, ni enlaces a canales. 0 clics y 0 impresiones
    # en 28 días. Cero IMPRESIONES —no cero clics— significa que Google ni la
    # enseñaba, y contenido delgado es exactamente el criterio por el que no
    # indexa. No hay nada que construir: estos helpers ya existen, ya están
    # cacheados y la ficha en español los usa desde hace semanas. Solo no se
    # los estábamos pidiendo.
    league_standings = []
    recent_results = []
    top_channels = []
    try:
        from sports_api import TEAM_LEAGUE_MAP as _TLM2
        _lm = _TLM2.get(team_slug)
        if _lm:
            t_sport, t_league = _lm
            try:
                league_standings = await get_league_standings(t_sport, t_league, limit=50)
            except Exception:
                pass
            try:
                # Más días cuando no hay partido hoy: la página no debe quedarse vacía.
                for r in await get_recent_league_results(t_sport, t_league,
                                                         days=7 if today_game else 14, limit=30):
                    if st in r["home"].lower() or st in r["away"].lower():
                        recent_results.append(r)
                    if len(recent_results) >= (5 if today_game else 10):
                        break
            except Exception:
                pass
    except Exception:
        pass
    try:
        # Acotado por deporte: ver el comentario en get_team_channels. Sin
        # esto, un club cuyo nombre esté dentro del de otro de otro deporte
        # hereda sus canales.
        _dep_en = ""
        try:
            from sports_api import TEAM_LEAGUE_MAP as _TLM3
            _dep_en = (_TLM3.get(team_slug) or ("", ""))[0] or ""
        except Exception:
            pass
        top_channels = await get_team_channels(team_name, sport=_dep_en)
    except Exception:
        pass  # la BD puede no estar: la página sigue sirviendo

    ch_now = _us_channels(today_game) if today_game else []
    if today_game:
        opp_raw = (today_game["away"]["name"] if st in (today_game["home"]["name"] or "").lower()
                   else today_game["home"]["name"])
        when = fmt_et(today_game.get("date", ""))
        title = f"What channel is the {team_name} game on today? {(ch_now[0] + ' · ') if ch_now else ''}{when}"
        desc = (f"{team_name} vs {opp_raw} today: {when}"
                f"{' on ' + ', '.join(ch_now) if ch_now else ''}. TV channel, start time and streaming options.")
        h1 = f"What channel is the {team_name} game on today?"
    else:
        title = f"{team_name} TV schedule: what channel is the next game on? | DondeVer"
        desc = (f"{team_name} TV schedule — next game date, start time (ET) and the channel "
                f"carrying it, plus the rest of the upcoming {league} schedule.")
        h1 = f"{team_name} TV schedule: next games and channels"

    return templates.TemplateResponse(request, "team_en.html", {
        "team_name": team_name, "team_slug": team_slug, "team_logo": team_logo,
        "league": league, "today_game": today_game, "ch_now": ch_now,
        "upcoming": upcoming, "fmt_et": fmt_et, "us_channels": _us_channels,
        "seo_title": title, "seo_desc": desc, "seo_h1": h1,
        "league_standings": league_standings, "recent_results": recent_results,
        "top_channels": top_channels,
    })


@app.get("/equipo/{team_slug}/calendario", response_class=HTMLResponse)
async def team_calendar_page(request: Request, team_slug: str):
    """Weekly calendar for a team — 7-day view with games."""
    _canon = _canon_team_slug(team_slug)
    if _canon != team_slug:
        return RedirectResponse(url=f"/equipo/{_canon}/calendario", status_code=301)
    team_info = POPULAR_TEAMS.get(team_slug)
    if team_info:
        team_name = team_info["name"]
        team_league = team_info.get("league", "")
        team_sport = team_info.get("sport", "")
    else:
        team_name = team_slug.replace("-", " ").title()
        team_league = ""
        team_sport = ""

    search_term = TEAM_ALIASES.get(team_slug.replace("-", " "), team_slug.replace("-", " "))
    team_logo = ""

    # Build 7-day calendar
    now_mx = datetime.now(TZ_MX)
    calendar_days = []

    for delta in range(7):
        day = now_mx + timedelta(days=delta)
        day_str = day.strftime("%Y%m%d")
        day_label = f"{_DAYS_ES_FULL[day.weekday()].title()} {day.day} de {_MONTHS_ES_FULL[day.month]}"

        try:
            day_games = await get_todays_games(date_str=day_str)
        except Exception:
            day_games = []

        # Filter games for this team
        team_games = []
        for g in day_games:
            if (search_term.lower() in g["home"]["name"].lower() or
                search_term.lower() in g["away"]["name"].lower()):
                team_games.append(g)
                if not team_logo:
                    if search_term.lower() in g["home"]["name"].lower():
                        team_logo = g["home"].get("logo", "")
                    else:
                        team_logo = g["away"].get("logo", "")
                    if not team_league:
                        team_league = g.get("league_name", "")

        calendar_days.append({
            "date": day,
            "label": day_label,
            "is_today": delta == 0,
            "games": team_games,
        })

    if not team_logo:
        try:
            stats = await get_team_stats(team_slug)
            team_logo = stats.get("team_logo", "")
        except Exception:
            pass

    # Get recent results
    recent_results = []
    t_sport = team_sport or "soccer"
    t_league = ""
    if team_info:
        for lslug, ldata in ALL_LEAGUES.items():
            lname = ldata[0] if isinstance(ldata, tuple) else lslug
            if lname == team_league:
                t_league = lslug
                t_sport = ldata[2] if isinstance(ldata, tuple) and len(ldata) > 2 else "soccer"
                break

    if t_league:
        try:
            all_recent = await get_recent_league_results(t_sport, t_league, days=14, limit=30)
            for r in all_recent:
                if (search_term.lower() in r["home"].lower() or
                    search_term.lower() in r["away"].lower()):
                    # Determine result class
                    h_score = int(r.get("home_score", 0) or 0)
                    a_score = int(r.get("away_score", 0) or 0)
                    is_home = search_term.lower() in r["home"].lower()
                    team_score = h_score if is_home else a_score
                    opp_score = a_score if is_home else h_score
                    if team_score > opp_score:
                        r["result_class"] = "result-w"
                    elif team_score < opp_score:
                        r["result_class"] = "result-l"
                    else:
                        r["result_class"] = "result-d"
                    # Format date
                    try:
                        rd = datetime.strptime(r.get("game_date", ""), "%Y%m%d")
                        r["date_display"] = f"{rd.day}/{rd.month}"
                    except Exception:
                        r["date_display"] = r.get("game_date", "")[:6]
                    recent_results.append(r)
                if len(recent_results) >= 5:
                    break
        except Exception:
            pass

    # Week range for display
    end_day = now_mx + timedelta(days=6)
    week_range = f"{now_mx.day} {_MONTHS_ES_FULL[now_mx.month][:3]} – {end_day.day} {_MONTHS_ES_FULL[end_day.month][:3]} {end_day.year}"

    return templates.TemplateResponse(request, "team_calendar.html", {
        # Duplicado delgado de /equipo/{slug}: fuera del índice, pero sigue servible y enlazado
        # para quien la use desde el sitio.
        "noindex": True,
        "team_name": team_name,
        "team_slug": team_slug,
        "team_logo": team_logo,
        "team_league": team_league,
        "calendar_days": calendar_days,
        "week_range": week_range,
        "recent_results": recent_results,
        "format_mx_time": format_mx_time,
    })


@app.get("/resultado/{slug}", response_class=HTMLResponse)
async def recap_page(request: Request, slug: str):
    """Post-match recap page for finished games."""
    # Reuse the same slug parsing as /partido/
    match = re.match(r"^(.+)-vs-(.+)-(\d{4}-\d{2}-\d{2})$", slug)
    if not match:
        return templates.TemplateResponse(request, "404.html", status_code=404,
                                          context={"message": "URL de resultado no válida."})

    slug_part_1 = match.group(1)
    slug_part_2 = match.group(2)
    date_str = match.group(3).replace("-", "")

    # Find the game
    game = None
    for delta in [0, 1, -1]:
        try:
            dt = datetime.strptime(date_str, "%Y%m%d") + timedelta(days=delta)
            try_date = dt.strftime("%Y%m%d")
        except ValueError:
            continue
        all_games = await get_todays_games(date_str=try_date)
        for g in all_games:
            g_home = _slugify(g.get("home", {}).get("name", ""))
            g_away = _slugify(g.get("away", {}).get("name", ""))
            if (g_home == slug_part_1 and g_away == slug_part_2) or \
               (g_away == slug_part_1 and g_home == slug_part_2):
                game = g
                break
        if game:
            break

    if not game:
        return templates.TemplateResponse(request, "404.html", status_code=410,
                                          context={"message": "Resultado no encontrado."})

    # Only show recap for finished games
    if game["status"]["state"] != "post":
        return RedirectResponse(url=f"/partido/{_make_game_slug(game)}", status_code=302)

    # Fetch ESPN summary
    summary = {}
    try:
        sport = game.get("sport", "")
        league_slug = game.get("league_slug", "")
        league_info = ALL_LEAGUES.get(league_slug)
        espn_league = league_info[1] if isinstance(league_info, tuple) else league_slug
        if sport and espn_league:
            summary = await fetch_espn_event_summary(sport, espn_league, game["id"])
    except Exception as e:
        logger.warning(f"Recap summary fetch failed: {e}")

    # Format date
    try:
        dt = datetime.fromisoformat(game.get("date", "").replace("Z", "+00:00"))
        dt_mx = dt.astimezone(TZ_MX)
        date_display = f"{_DAYS_ES_FULL[dt_mx.weekday()].title()} {dt_mx.day} de {_MONTHS_ES_FULL[dt_mx.month]} {dt_mx.year}"
    except Exception:
        date_display = match.group(3)

    home_slug = _team_name_to_slug(game["home"]["name"])
    away_slug = _team_name_to_slug(game["away"]["name"])

    return templates.TemplateResponse(request, "recap.html", {
        "game": game,
        "slug": slug,
        "summary": summary,
        "date_display": date_display,
        "home_slug": home_slug,
        "away_slug": away_slug,
    })


@app.get("/mis-equipos", response_class=HTMLResponse)
async def mis_equipos_page(request: Request):
    """Client-side page: 7-day agenda for user's followed teams (read from localStorage)."""
    return templates.TemplateResponse("mis_equipos.html", {"request": request})


@app.get("/equipos", response_class=HTMLResponse)
async def teams_list(request: Request):
    """List ALL teams for SEO indexing — auto-generated from POPULAR_TEAMS + today's games."""
    # Build teams_by_league from all POPULAR_TEAMS
    teams_by_league: dict[str, list[dict]] = {}
    for slug, info in POPULAR_TEAMS.items():
        league = info.get("league", "Otros")
        if league not in teams_by_league:
            teams_by_league[league] = []
        teams_by_league[league].append({"slug": slug, "name": info["name"]})

    # Also discover teams from today's games that aren't in POPULAR_TEAMS
    try:
        today_games = await get_todays_games()
        for g in today_games:
            for side in ("home", "away"):
                tname = g[side]["name"]
                tslug = _slugify_team(tname)
                league_name = g.get("league_name", "Otros")
                if tslug not in POPULAR_TEAMS:
                    if league_name not in teams_by_league:
                        teams_by_league[league_name] = []
                    # Avoid duplicates within the league
                    if not any(t["slug"] == tslug for t in teams_by_league[league_name]):
                        teams_by_league[league_name].append({"slug": tslug, "name": tname})
    except Exception:
        pass

    # Sort teams within each league alphabetically
    for league in teams_by_league:
        teams_by_league[league].sort(key=lambda t: t["name"])

    # Order leagues: popular first, then alphabetical
    league_order = ["Liga MX", "Premier League", "La Liga", "Serie A", "Bundesliga",
                    "Ligue 1", "MLS", "NFL", "NBA", "MLB", "NHL", "WNBA",
                    "Liga Argentina", "Liga BetPlay", "LigaPro Ecuador",
                    "Primera Chile", "Liga 1 Perú", "Liga Portugal", "Eredivisie"]
    sorted_leagues = {}
    for lo in league_order:
        if lo in teams_by_league:
            sorted_leagues[lo] = teams_by_league.pop(lo)
    # Add remaining leagues alphabetically
    for lo in sorted(teams_by_league.keys()):
        sorted_leagues[lo] = teams_by_league[lo]

    total_teams = sum(len(t) for t in sorted_leagues.values())

    return templates.TemplateResponse(request, "teams_list.html", {
        "teams_by_league": sorted_leagues,
        "total_teams": total_teams,
        "POPULAR_TEAMS": POPULAR_TEAMS,
    })


# ── TikTok OAuth + Content Posting ─────────────────────

@app.get("/tiktok/login")
async def tiktok_login():
    """Redirect to TikTok OAuth authorization."""
    from fastapi.responses import RedirectResponse
    auth_url = get_tiktok_auth_url()
    return RedirectResponse(url=auth_url)


@app.get("/auth/tiktok/callback", response_class=HTMLResponse)
async def tiktok_callback(request: Request, code: str = "", state: str = "", error: str = ""):
    """Handle TikTok OAuth callback after user authorizes."""
    if error:
        return HTMLResponse(f"<h1>Error de autorización TikTok</h1><p>{error}</p>")

    if not code:
        return HTMLResponse("<h1>No se recibió código de autorización</h1>")

    # Exchange code for token
    result = await exchange_code_for_token(code)

    if "access_token" in result:
        user_info = await get_user_info()
        display_name = user_info.get("data", {}).get("user", {}).get("display_name", "Usuario")
        return HTMLResponse(f"""
        <!DOCTYPE html>
        <html lang="es">
        <head><meta charset="UTF-8"><title>TikTok Conectado | DondeVer</title>
        <style>
            body {{ font-family: system-ui; background: #0a0a0a; color: #fff; display: flex;
                   justify-content: center; align-items: center; min-height: 100vh; margin: 0; }}
            .card {{ background: #1a1a1a; border-radius: 16px; padding: 40px; text-align: center; max-width: 500px; }}
            .success {{ color: #25D366; font-size: 48px; }}
            h1 {{ margin: 16px 0 8px; }}
            .btn {{ display: inline-block; background: #fe2c55; color: #fff; padding: 14px 32px;
                    border-radius: 8px; text-decoration: none; margin-top: 20px; font-weight: 600; }}
            .btn:hover {{ opacity: 0.9; }}
        </style></head>
        <body><div class="card">
            <div class="success">✓</div>
            <h1>TikTok Conectado</h1>
            <p>Cuenta: <strong>{display_name}</strong></p>
            <p>Ahora puedes publicar videos automaticamente.</p>
            <a href="/tiktok/panel" class="btn">Ir al Panel TikTok</a>
        </div></body></html>
        """)
    else:
        error_msg = result.get("error_description", result.get("error", "Error desconocido"))
        return HTMLResponse(f"""
        <h1>Error al conectar TikTok</h1>
        <p>{error_msg}</p>
        <a href="/tiktok/login">Intentar de nuevo</a>
        """)


@app.get("/tiktok/panel", response_class=HTMLResponse)
async def tiktok_panel(request: Request):
    """TikTok management panel — shows status, generate & publish videos."""
    token_info = get_token_info()
    date_tag = datetime.now(TZ_MX).strftime("%Y%m%d")

    # Check if today's video exists
    from pathlib import Path
    video_path = Path(f"static/tiktok/dondever_picks_{date_tag}.mp4")
    video_exists = video_path.exists()
    video_url = f"/static/tiktok/dondever_picks_{date_tag}.mp4" if video_exists else None

    # Check images
    images_dir = Path(f"static/tiktok/images/{date_tag}")
    images = sorted([f"/static/tiktok/images/{date_tag}/{f.name}" for f in images_dir.glob("*.png")]) if images_dir.exists() else []

    return templates.TemplateResponse(request, "tiktok_panel.html", {
        "authenticated": token_info["authenticated"],
        "open_id": token_info.get("open_id"),
        "video_exists": video_exists,
        "video_url": video_url,
        "images": images,
        "date_tag": date_tag,
    })


@app.post("/tiktok/publicar")
async def tiktok_publish():
    """Publish today's video to TikTok."""
    if not is_authenticated():
        return JSONResponse({"error": "No conectado a TikTok. Ve a /tiktok/login"}, status_code=401)

    date_tag = datetime.now(TZ_MX).strftime("%Y%m%d")
    video_path = f"static/tiktok/dondever_picks_{date_tag}.mp4"

    from pathlib import Path
    if not Path(video_path).exists():
        # Try generating first
        from tiktok_generator import generate_daily_video
        video_path_gen = await generate_daily_video()
        if not video_path_gen:
            return JSONResponse({"error": "No hay juegos hoy para generar video"}, status_code=404)
        video_path = video_path_gen

    today = datetime.now(TZ_MX)
    title = f"Partidos de hoy {today.strftime('%d/%m')} | Donde verlos en vivo #deportes #futbol #nba #nfl #dondever"

    result = await upload_video_to_tiktok(video_path, title)
    return JSONResponse(result)


@app.get("/tiktok/status/{publish_id}")
async def tiktok_status(publish_id: str):
    """Check publishing status of a video."""
    result = await check_publish_status(publish_id)
    return JSONResponse(result)


# ── Push Notifications Admin ─────────────────────────────

@app.get("/admin/push-test")
async def push_test(token: str = ""):
    """Send a test push notification."""
    if token != os.getenv("ADMIN_TOKEN", "dondever2026"):
        return JSONResponse({"error": "unauthorized"}, 401)
    from push_notifications import send_push
    result = await send_push(
        heading="🏟️ DondeVer — Test",
        message="Las notificaciones push funcionan correctamente",
        url=APP_URL,
    )
    return JSONResponse(result)


# ── Push por equipo / partido (OneSignal subscription ids en push_store) ──
def _push_targets_for(game: dict) -> list[str]:
    """Suscripciones que siguen al local, al visitante o pusieron 🔔 al partido."""
    import push_store
    slugs = [x for x in (_team_name_to_slug(game.get("home", {}).get("name", "")),
                         _team_name_to_slug(game.get("away", {}).get("name", ""))) if x]
    return push_store.subs_for(slugs, str(game.get("id", "")))


def _push_url_for(game: dict) -> str:
    try:
        return f"{APP_URL}/partido/{_make_game_slug(game)}"
    except Exception:
        return APP_URL


async def _push_live_check():
    """Watcher (cada 60 s): inicio, gol/anotación, final → push a seguidores."""
    from push_notifications import check_live_pushes
    try:
        games = await get_todays_games()
        return await check_live_pushes(games, _push_targets_for, _push_url_for)
    except Exception as e:
        logger.error(f"Push live check failed: {e}")
        return []


@app.post("/api/push/subscribe")
async def api_push_subscribe(request: Request):
    """El navegador manda su OneSignal subscription id + equipos seguidos (dv_my_teams) + partidos con 🔔."""
    import push_store
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"error": "json"}, status_code=400)
    sub_id = str(body.get("sub_id") or "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{8,80}", sub_id):
        return JSONResponse({"error": "sub_id"}, status_code=400)
    teams = body.get("teams") if isinstance(body.get("teams"), list) else None
    games = body.get("games") if isinstance(body.get("games"), list) else None
    add_games = body.get("add_games") if isinstance(body.get("add_games"), list) else None
    try:
        cur = push_store.upsert(sub_id, teams=teams, games=games, add_games=add_games,
                                ua=request.headers.get("user-agent", ""))
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    return {"ok": True, "teams": cur.get("teams", []), "games": cur.get("games", [])}


@app.post("/api/push/unsubscribe")
async def api_push_unsubscribe(request: Request):
    import push_store
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"error": "json"}, status_code=400)
    return {"ok": push_store.remove(str(body.get("sub_id") or ""))}


@app.get("/api/internal/push-tick")
async def api_push_tick(token: str = ""):
    """Corre el watcher en vivo una vez (para cron externo). Protegido por ADMIN_TOKEN."""
    if not token or token != os.getenv("ADMIN_TOKEN", ""):
        return JSONResponse(status_code=403, content={"error": "forbidden"})
    import push_store
    sent = await _push_live_check()
    return {"ok": True, "sent": sent, "store": push_store.stats()}


@app.get("/api/internal/push-stats")
async def api_push_stats(token: str = ""):
    if not token or token != os.getenv("ADMIN_TOKEN", ""):
        return JSONResponse(status_code=403, content={"error": "forbidden"})
    import push_store
    from push_notifications import _live_state, _live_sent
    return {"store": push_store.stats(), "watching": len(_live_state), "sent_keys": len(_live_sent)}


@app.get("/admin/push-summary")
async def push_summary_now(token: str = ""):
    """Trigger daily push summary now."""
    if token != os.getenv("ADMIN_TOKEN", "dondever2026"):
        return JSONResponse({"error": "unauthorized"}, 401)
    from push_notifications import send_daily_push_summary
    games = await get_todays_games()
    result = await send_daily_push_summary(games)
    return JSONResponse(result)


# ── Health ───────────────────────────────────────────────

@app.get("/health")
async def health():
    import resource
    mem_mb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024  # KB → MB on Linux
    # On macOS ru_maxrss is in bytes, on Linux in KB
    import sys
    if sys.platform == "darwin":
        mem_mb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (1024 * 1024)
    from sports_api import _cache, _tv_cache, _odds_cache, _summary_cache, _standings_cache, _meli_cache
    from og_image import _og_cache
    return {
        "status": "ok",
        "memory_mb": round(mem_mb, 1),
        "caches": {
            "espn": len(_cache), "tv": len(_tv_cache), "odds": len(_odds_cache),
            "summary": len(_summary_cache), "standings": len(_standings_cache),
            "meli": len(_meli_cache), "og_images": len(_og_cache),
        },
    }


# ── Run ──────────────────────────────────────────────────

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("server:app", host="0.0.0.0", port=8000, reload=True)
