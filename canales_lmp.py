"""Canales de la Liga Mexicana del Pacífico, desde la API de la propia liga.

QUÉ PROBLEMA RESUELVE
---------------------
Hasta el 10/12/2026 el sitio publicaba, en los cinco partidos de la LMP de
cada día, exactamente los mismos tres canales: "TUDN · ESPN MX · GRATIS
Canal 5". Salían de DEFAULT_LEAGUE_CHANNELS, que es una lista por liga: no
sabe de qué partido se trata.

No era un dato incompleto. Era un dato FALSO. La propia liga publica el canal
de cada encuentro y no coincide en nada:

    9 dic  Naranjeros@Tomateros: Mega Sports 2, MLB.TV, Youtube
           Yaquis@Mayos:         1Baseball, Mega Sports 3, MLB.TV, Youtube
           Jaguares@Cañeros:     Mega Sports, MLB.TV, Youtube
           Charros@Algodoneros:  MLB.TV, TVC Deportes, Youtube
           Águilas@Venados:      MLB.TV, TVC Deportes 2, Youtube

Cinco partidos, cinco combinaciones distintas, y ni TUDN ni ESPN MX ni Canal 5
transmiten esta liga. Alguien encendía Canal 5 a las 20:30 porque se lo
dijimos nosotros.

LA FUENTE
---------
    https://api.lmp.mx/3.0.0/scoreboard/AAAA/MM/DD

Es la API que usa lmp.mx para pintar su propio marcador. JSON, pública, sin
clave. Devuelve {"response": [ ...partidos... ]} y cada partido trae
`tvChannels`, un array de {id, title, url}. Comprobado el 10/12/2026: trae el
canal también para fechas FUTURAS (se miraron el 10 y el 12), que es lo que
necesita una guía de "dónde ver"; de poco sirve saber el canal de ayer.

LA REGLA, Y NO ES NEGOCIABLE
----------------------------
Esto SOLO sube la certeza, nunca la baja ni rellena huecos:

  - Si la API da canales para un partido, sustituyen a los de la lista de liga
    y el partido pasa a estar CONFIRMADO, porque la fuente es el titular de la
    competición hablando de ese encuentro concreto.
  - Si la API no responde, tarda, o no trae ese partido, no se toca nada: el
    partido se queda con lo que tuviera y marcado como probable.

Un fallo de red nunca debe convertirse en una afirmación, y tampoco debe
borrar lo que ya teníamos. Por eso todas las salidas de error devuelven un
diccionario vacío en vez de lanzar.
"""

import logging
import unicodedata
from datetime import datetime

import httpx
from cachetools import TTLCache

logger = logging.getLogger("dondever.lmp")

_API = "https://api.lmp.mx/3.0.0/scoreboard/{a}/{m}/{d}"

# Media hora. La parrilla de un día no cambia cada minuto, y así un día con
# tráfico no se traduce en cientos de llamadas a la liga.
_cache: TTLCache = TTLCache(maxsize=16, ttl=1800)

# Lo último BUENO de cada fecha, sin caducidad. Si la API falla, esto permite
# seguir sirviendo el canal de hace un rato en vez de caer al dato falso de la
# lista de liga. Es el mismo criterio que _tv_stale en sports_api.
_ultimo_bueno: dict[str, dict] = {}


def _norm(s: str) -> str:
    """Minúsculas y sin acentos, para comparar nombres de equipo."""
    s = "".join(c for c in unicodedata.normalize("NFD", s or "")
                if unicodedata.category(c) != "Mn")
    return " ".join(s.lower().split())


def clave_partido(local: str, visitante: str) -> str:
    """Clave estable para casar un partido nuestro con uno de la liga.

    La API manda nombres cortos ("Naranjeros", "Tomateros") y nosotros
    guardamos los largos de TheSportsDB ("Naranjeros de Hermosillo"). Casar
    por igualdad no funcionaría nunca. Se usa la PRIMERA palabra de cada
    nombre, que es la que identifica al equipo en esta liga: los ocho se
    llaman "Naranjeros", "Tomateros", "Venados", "Charros", "Yaquis",
    "Mayos", "Cañeros", "Algodoneros", "Águilas", "Jaguares"... y ninguno
    repite esa primera palabra.
    """
    def primera(n):
        partes = _norm(n).split()
        return partes[0] if partes else ""
    return f"{primera(local)}|{primera(visitante)}"


async def canales_del_dia(fecha_iso: str) -> dict[str, list[dict]]:
    """{clave_partido: [{"name","url"}]} para esa fecha. {} si no se pudo.

    `fecha_iso` en formato AAAA-MM-DD.
    """
    if not fecha_iso:
        return {}
    if fecha_iso in _cache:
        return _cache[fecha_iso]

    try:
        f = datetime.strptime(fecha_iso[:10], "%Y-%m-%d")
    except ValueError:
        return {}

    url = _API.format(a=f.year, m=f"{f.month:02d}", d=f"{f.day:02d}")
    try:
        async with httpx.AsyncClient(timeout=8) as cli:
            r = await cli.get(url)
            r.raise_for_status()
            datos = r.json()
    except Exception as e:
        # Ni se cachea el fallo ni se propaga: quien llama sigue con lo suyo.
        logger.warning("api.lmp.mx falló para %s: %s", fecha_iso, e)
        return _ultimo_bueno.get(fecha_iso, {})

    partidos = datos.get("response")
    if not isinstance(partidos, list):
        return _ultimo_bueno.get(fecha_iso, {})

    salida: dict[str, list[dict]] = {}
    for p in partidos:
        if not isinstance(p, dict):
            continue
        local = p.get("homeTeamShort") or p.get("homeTeam") or ""
        visit = p.get("awayTeamShort") or p.get("awayTeam") or ""
        if not local or not visit:
            continue
        canales = []
        for c in (p.get("tvChannels") or []):
            if not isinstance(c, dict):
                continue
            nombre = (c.get("title") or "").strip()
            if nombre:
                canales.append({"name": nombre, "url": (c.get("url") or "").strip()})
        if canales:
            salida[clave_partido(local, visit)] = canales

    # Solo se cachea y se guarda si trajo algo. Una respuesta vacía de un día
    # sin jornada es legítima, pero cachearla media hora taparía la buena si
    # la liga publica la parrilla un rato después.
    if salida:
        _cache[fecha_iso] = salida
        _ultimo_bueno[fecha_iso] = salida
    return salida
