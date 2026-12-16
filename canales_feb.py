"""Canales de Primera FEB, Segunda FEB y Liga Femenina Endesa, desde la FEB.

QUÉ PROBLEMA RESUELVE
---------------------
En Search Console, lo que España busca y nosotros no contestábamos bien era,
junto a Primera Federación, el baloncesto FEB:

    "dónde mirar uni girona contra gernika kesb"       16 clics, CTR 40 %
    "cb avenida donde ver"                             CTR por debajo del 9 %

Donde publicamos el canal del partido, el CTR es del 30-40 %. Donde no, 5-9 %.
Y aquí no teníamos nada: estas tres ligas salen de TheSportsDB, que no trae
canal, así que todo lo que servíamos venía de DEFAULT_LEAGUE_CHANNELS, es
decir, de una estimación por liga. En LF Endesa esa estimación ya nos costó un
error grave —marcar como confirmado un canal que no era— y por eso este módulo
existe.

LA FUENTE, Y LO QUE COSTÓ ENCONTRARLA (16/12/2026)
--------------------------------------------------
Se descartaron, comprobándolas una por una:

  · baloncestoenvivo.feb.es/calendario/...  El calendario clásico. Tres
    columnas: local, resultado, visitante. CERO datos de TV. Lo único que
    parecía un canal era "MOVISTAR ESTUDIANTES", que es el patrocinador en el
    nombre del equipo. Un raspado ingenuo habría publicado "Movistar" como
    canal de todos los partidos del Estudiantes. Es justo el tipo de falso
    positivo que hunde la credibilidad del sitio.

  · beta.feb.es/{liga}/partidos y la ficha del partido. Se llamó al endpoint
    interno directamente: cada partido trae idPartido, idGrupo, fecha, hora,
    competition, group, matchday, teamA, teamB, state, venue. NO HAY CAMPO DE
    CANAL. En la tarjeta, el hueco donde a veces sale el canal lo ocupa si no
    el nombre de la fase ("Liga Regular").

  · intrafeb.feb.es/LiveStats.API  Pide Bearer y tampoco tiene campo de canal.

Lo que sí lo tiene es el ARTÍCULO DE PREVIA SEMANAL. La propia FEB parsea su
prosa: el componente de su web recibe un `parsed.matchList` sacado del cuerpo
en markdown del artículo, con esta forma exacta (capturado el 16/12/2026):

    **Sábado 12 de diciembre de 2026**:
    - Innova-TSN Leganés vs Movistar Estudiantes (20:00h) | Movistar+ y Siroko TV
    - Meins Avenida vs AzulMarino Palma (12:00h) | Movistar+, IB3, Siroko TV
    - Baxi Ferrol vs Durán M. Ensino (20:00h) | Movistar +, Teledeporte y Siroko TV

El cuerpo en markdown NO está en el HTML que sirve el servidor: beta.feb.es es
una aplicación de cliente y esas líneas llegan por una función de servidor,
/_serverFn/<hash>, con un `payload` serializado. Se comprobó que responde 200
sin cookies (credentials: 'omit'), así que Render puede pedirla igual.

El <hash> cambia cuando la FEB redespliega su web. Por eso:

  1. Si el hash deja de valer, este módulo NO inventa: se queda sin datos y lo
     dice en el log. Un partido sin canal es correcto; un canal falso, no.
  2. Hay un respaldo: el HTML del artículo sí trae ALGUNAS de esas líneas (las
     que su propio widget no consumió). Es cobertura parcial, pero parcial y
     cierta, que es exactamente lo que se quiere cuando algo se rompe.
  3. El hash se puede cambiar sin tocar código, con la variable de entorno
     FEB_SERVERFN_ARTICULO.

LA SUCIEDAD, MEDIDA Y NO ESTIMADA
---------------------------------
Todo esto está visto en artículos reales, no supuesto:

    "Movistar+"  "Movistar +"  "Movistar Plus"     el mismo canal, tres formas
    "BalONcesto TV"  "BalONCestoTV"                con y sin espacio
    "(19:00h)"  "(19:00)"  "(19:00h)*"             con h, sin h, con asterisco
    "Movistar +, y Siroko TV"                      coma y "y" a la vez
    "Movistar +, Aragón TV y Siroko TV"            tres canales, dos separadores

Y los nombres de equipo son los PATROCINADOS, que es el problema de verdad:
la FEB escribe "Meins Avenida" y nosotros tenemos "CB Avenida Women";
"Hozono Global Jairis" contra "CB Jairis Women". El patrocinador cambia cada
temporada, así que no se puede fijar una tabla de equivalencias y olvidarse.

CÓMO SE EMPAREJA, Y POR QUÉ ASÍ
-------------------------------
Dos reglas, de más estricta a menos:

  1. Casan los DOS equipos, en el mismo orden. Igual que en canales_laliga.py.

  2. Casa UN equipo, en su lado, y además la fecha coincide, y no hay más de
     una candidata. Esta segunda regla existe porque con los nombres
     patrocinados la primera falla más de la mitad de las veces: en la J.12 de
     LF Endesa solo 7 de 16 equipos casaban por los dos lados.

     Es segura porque una parrilla es UNA jornada y en una jornada cada equipo
     juega una vez: si exactamente una entrada de la jornada contiene a nuestro
     equipo como local, esa entrada ES nuestro partido. Se exige además la
     fecha para que un desfase de jornada (pedir la previa de la 12 y tener
     partidos de la 11) no pueda emparejar nada.

Si hay duda, no se empareja. El partido se queda como estaba, marcado como
probable, y eso siempre es mejor que atribuirle el canal de otro.

LA REGLA, Y NO ES NEGOCIABLE
----------------------------
Igual que en canales_lmp.py y canales_laliga.py: esto SOLO sube la certeza,
nunca la baja. Si la web no responde, tarda, cambia de formato o no trae ese
partido, no se toca nada. Todas las salidas de error devuelven vacío en vez de
lanzar: un fallo de red no debe convertirse en una afirmación.
"""

import asyncio
import datetime as _dt
import json
import logging
import os
import re
import time
import unicodedata

import httpx
from cachetools import TTLCache

logger = logging.getLogger("dondever.feb")


# Nuestro slug de liga -> el slug que usa beta.feb.es en sus rutas.
#
# Las tres salen de TheSportsDB (config.py: sportsdb:5134, 5509 y 5486), o sea
# que las procesa parse_sportsdb_standalone_events. A diferencia de
# canales_laliga.py, aquí el enganche va en UNA sola función, no en dos.
COMPETICIONES = {
    "primera-feb": "primera-feb",
    "segunda-feb": "segunda-feb",
    "liga-femenina": "lf-endesa",
}

_BASE = "https://beta.feb.es"

# La función de servidor que devuelve un artículo por slug. Capturada el
# 16/12/2026. Cambia con cada redespliegue de la FEB; ver la cabecera.
_SERVERFN_ARTICULO = os.environ.get(
    "FEB_SERVERFN_ARTICULO",
    "ce5348756754170c90992b21f282f1609a07a970f4060fc2a74f311f7d119346",
)

# Una hora. La previa se publica una vez por jornada y no cambia después.
_cache: TTLCache = TTLCache(maxsize=8, ttl=3600)

# Si la web falla, se sirve la última respuesta buena en vez de vaciar la
# parrilla. Un corte de red no debe borrar el canal que ya sabíamos.
_ultimo_bueno: dict[str, list] = {}

# beta.feb.es no publica robots.txt (404 comprobado el 16/12/2026), así que no
# impone Crawl-delay. Se pone uno igualmente: son tres ligas y una previa por
# semana; no hay ninguna razón para ir rápido contra la federación.
_CRAWL_DELAY = 5.0
_candado = asyncio.Lock()
_ultima_peticion = 0.0

_calentando: set = set()

# asyncio solo guarda una referencia débil a las tareas: sin esto, el
# recolector puede llevarse una a medias, su `finally` no corre, y el slug se
# queda en _calentando para siempre.
_tareas: set = set()


# ───────────────────────────── canales ──────────────────────────────

# Nombre tal y como lo escribe la FEB -> el que entiende CHANNEL_ALIASES y el
# que lee una persona. La clave va normalizada (minúsculas, sin acentos, sin
# puntuación) porque la FEB escribe "Movistar+", "Movistar +" y "Movistar Plus"
# para la misma cosa.
_NOMBRES = {
    # "Movistar+" y "Movistar +" normalizan los dos a "movistar".
    "movistar": "Movistar Plus+",
    "movistar plus": "Movistar Plus+",
    "baloncestotv": "BalONcesto TV",
    "baloncesto tv": "BalONcesto TV",
    "sirokotv": "Siroko TV",
    "siroko tv": "Siroko TV",
    "tdp": "Teledeporte",
    "teledeporte": "Teledeporte",
    "3cat": "3Cat",
    "crtvg": "TVG",
    "tv canaria": "Televisión Canaria",
    "television canaria": "Televisión Canaria",
    "rtve play": "RTVE Play",
}

# Palabras que aparecen en la lista de canales y NO son un canal. Sin esto,
# "Movistar + y Siroko TV" podría dejar una entrada "y".
_NO_ES_CANAL = {"", "y", "e", "o", "en", "directo", "en directo"}


def _norm(s: str) -> str:
    """Minúsculas, sin acentos y sin puntuación, para comparar."""
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c))
    return " ".join(re.sub(r"[^a-z0-9 ]+", " ", s.lower()).split())


def _bonito(nombre: str) -> str:
    """Nombre del canal tal y como lo va a leer una persona.

    Se busca por el nombre normalizado, no por el literal, porque la FEB
    escribe el mismo canal de varias maneras en el mismo artículo.
    """
    n = (nombre or "").strip(" .;:*")
    if not n:
        return ""
    return _NOMBRES.get(_norm(n), n)


def canales_de_texto(texto: str) -> list:
    """Separa la lista de canales de una línea de previa.

    La FEB mezcla separadores dentro de la misma jornada: "Movistar + y Siroko
    TV", "Movistar+, IB3, Siroko TV", "Movistar +, Aragón TV y Siroko TV" y
    hasta "Movistar +, y Siroko TV". Se parte por comas, por " y " y por " e "
    a la vez, y se tira lo que no sea un canal.

    Se devuelve en el orden en que lo escribe la FEB, sin repetidos.
    """
    if not texto:
        return []
    trozos = re.split(r",|\s+y\s+|\s+e\s+|/|\+(?=\s*[A-ZÁÉÍÓÚ])", texto)
    salida: list = []
    for t in trozos:
        n = _bonito(t)
        if not n or _norm(n) in _NO_ES_CANAL:
            continue
        if n not in salida:
            salida.append(n)
    return salida


# ──────────────────────────── equipos ───────────────────────────────

# Igual que en canales_laliga.py: SOLO entran palabras por las que ningún
# equipo se distingue. "Avenida" distingue; "CB" no.
#
# Las marcas de femenino son ruido a propósito: nuestra fuente escribe
# "CB Avenida Women" y la FEB "Meins Avenida". Y no hay riesgo de confundir el
# equipo femenino con el masculino porque cada parrilla es de UNA competición.
_RUIDO = {
    "club", "clubs", "cb", "cd", "ca", "ce", "cbf", "bc", "sad", "sd",
    "ud", "ad", "sa", "sl",
    # "Fundación CB Granada" y "Grupo Ureta Tizona": ningún club se distingue
    # por estas dos, y sin ellas media Primera FEB no emparejaba. Comprobado
    # contra los 18 equipos de la liga el 16/12/2026.
    "fundacion", "fundacio", "grupo", "grup",
    "de", "del", "la", "el", "los", "las",
    "baloncesto", "basket", "basquet", "basquetbol", "bàsquet",
    "femenino", "femenina", "femeni", "femenines", "fem", "femeninas",
    "women", "womens", "feminas", "femenin",
    "d", "r", "s", "y", "e",
}

# Palabras que comparten demasiados clubes como para identificar a uno por sí
# solas. No son ruido, pero tampoco bastan para emparejar por subconjunto.
#
# "Palma" está aquí porque en LF Endesa y en Primera FEB conviven varios
# equipos de Palma de Mallorca ("Palmer Basket Mallorca Palma", "Fibwi
# Mallorca Basquet Palma", "AzulMarino Palma"): emparejar por "palma" sería
# emparejar por ciudad.
#
# NO está "estudiantes" a propósito, aunque sea genérico: dentro de una misma
# parrilla hay un solo Estudiantes, y lo que protege de un emparejamiento
# ambiguo es la comprobación de candidata única de busca_canales, no esta
# lista. Meterlo aquí solo habría costado emparejamientos correctos.
_DEBILES = {
    "real", "union", "sporting", "atletico", "athletic",
    "madrid", "barcelona", "palma", "mallorca", "canarias", "san",
}


def _tokens(nombre: str) -> set:
    """Palabras con valor identificativo de un nombre de equipo."""
    return {p for p in _norm(nombre).split() if p and p not in _RUIDO}


def _casa(nuestro: str, suyo: str) -> bool:
    """¿Son el mismo equipo?

    Dos condiciones, y las dos hacen falta:

      1. Los tokens identificativos de uno están TODOS dentro de los del otro.
         Subconjunto, no intersección. Así "Hozono Global Jairis"
         ({hozono, global, jairis}) casa con "CB Jairis Women" ({jairis}),
         pero "Spar Girona" ({spar, girona}) no casa con "Uni Girona CB
         Women" ({uni, girona}), porque ninguno contiene al otro.

      2. El conjunto menor no puede ser solo palabras débiles. Si lo fuera, se
         estaría emparejando por ciudad o por nombre genérico.

    Ante la duda, no emparejar.
    """
    a, b = _tokens(nuestro), _tokens(suyo)
    if not a:
        a = set(_norm(nuestro).split())
    if not b:
        b = set(_norm(suyo).split())
    if not a or not b:
        return False
    if not (a <= b or b <= a):
        return False
    menor = a if len(a) <= len(b) else b
    if a != b and menor <= _DEBILES:
        return False
    return True


def busca_canales(parrilla: list, local: str, visitante: str,
                  fecha=None) -> list:
    """Canales de ESTE partido dentro de la parrilla de la jornada.

    `fecha` es un datetime.date (o None). Si se pasa, habilita la regla de un
    solo lado, que es la que da la mayor parte de la cobertura; ver la
    cabecera del módulo.

    Devuelve [] si no hay UNA coincidencia y solo una.
    """
    partidos = parrilla or []

    # Regla 1: casan los dos equipos, en el mismo orden.
    candidatas = [
        p for p in partidos
        if _casa(local, p["local"]) and _casa(visitante, p["visitante"])
    ]

    # Y al revés. Es seguro porque la parrilla es una jornada: si A-B no casa
    # pero B-A sí, es el mismo encuentro visto al revés, no otro. Pasó en
    # producción con LaLiga el 16/12/2026 y no hay motivo para que la FEB y
    # TheSportsDB se pongan más de acuerdo que ESPN y LaLiga.
    if not candidatas:
        candidatas = [
            p for p in partidos
            if _casa(visitante, p["local"]) and _casa(local, p["visitante"])
        ]

    # Regla 2: un solo lado, con fecha, y única.
    if not candidatas and fecha is not None:
        por_lado = [
            p for p in partidos
            if p.get("fecha") == fecha
            and (_casa(local, p["local"]) or _casa(visitante, p["visitante"]))
        ]
        if len(por_lado) == 1:
            candidatas = por_lado
            logger.info(
                "canales_feb: %s vs %s casa por un lado con %s vs %s (%s)",
                local, visitante,
                por_lado[0]["local"], por_lado[0]["visitante"], fecha,
            )
        elif len(por_lado) > 1:
            logger.warning(
                "canales_feb: %s vs %s casa por un lado con %d partidos del "
                "%s; no se asigna", local, visitante, len(por_lado), fecha,
            )

    if len(candidatas) != 1:
        if len(candidatas) > 1:
            logger.warning(
                "canales_feb: %s vs %s casa con %d partidos; no se asigna",
                local, visitante, len(candidatas),
            )
        return []
    return candidatas[0]["canales"]


def aplica(broadcasts: list, oficiales: list, confirmado: bool,
           alias: dict) -> tuple:
    """Mezcla los canales oficiales con los que ya teníamos.

    Devuelve (broadcasts, channels_confirmed). Es idéntica en reglas a la de
    canales_laliga.py, y vive aquí por el mismo motivo: es la parte con reglas,
    o sea la que puede fallar en silencio, y así se puede probar sin levantar
    la aplicación entera.

      1. Los oficiales se AÑADEN, no sustituyen a todo. Un partido de LF
         Endesa se ve por Movistar Plus+ en España y puede verse por otra cosa
         en México: las dos cosas son ciertas.

      2. Se retiran los canales ESPAÑOLES que venían de un default de liga o
         de una estimación de derechos, porque los sustituye un dato del
         titular. Los de otros países no se tocan.

      3. `channels_confirmed` solo pasa a True si NO queda ningún canal
         inventado. Es un único booleano para todo el partido: ponerlo a True
         con un default todavía dentro haría pasar por confirmado algo que no
         lo está. Ese error ya se cometió con LF Endesa y no se repite.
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
        info = alias.get(c["channel"])
        if info is None:
            minus = {k.lower(): v for k, v in alias.items()}
            info = minus.get(c["channel"].lower())
        if info is None:
            # País ES con certeza: la fuente es la federación española
            # hablando de su propia competición. Sin esto el canal llega con
            # info={} y ningún consumidor lo reconoce como español.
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


# ───────────────────────────── parseo ───────────────────────────────

_MESES = {
    "enero": 1, "febrero": 2, "marzo": 3, "abril": 4, "mayo": 5, "junio": 6,
    "julio": 7, "agosto": 8, "septiembre": 9, "setiembre": 9, "octubre": 10,
    "noviembre": 11, "diciembre": 12,
}

# "**Sábado 12 de diciembre de 2026**:" y variantes sin negrita ni dos puntos.
_RE_DIA = re.compile(
    r"(?:lunes|martes|mi[eé]rcoles|jueves|viernes|s[aá]bado|domingo)"
    r"[,\s]+(\d{1,2})\s+de\s+([a-zá-ú]+)(?:\s+de\s+(\d{4}))?",
    re.I,
)

# "- Baxi Ferrol vs Durán M. Ensino (20:00h) | Movistar +, Teledeporte y Siroko TV"
# "CB Getafe vs IREN BCBadajoz (S-19:00h) | BalONcesto TV"
#
# El asterisco tras la hora lo pone la FEB cuando el horario es provisional.
#
# La "S-" y la "D-" son la Segunda FEB: ahí NO ponen encabezado de día y meten
# la inicial del día dentro del paréntesis. Se acepta y se descarta. No se
# convierte en fecha a propósito: deducir el sábado de la jornada a partir de
# una letra sería inventar, y esos partidos se quedan con fecha None, o sea
# que solo emparejan por los dos lados. Menos cobertura, cero riesgo.
#
# De la hora no se afirma nada aquí: solo sirve para reconocer la línea.
_RE_PARTIDO = re.compile(
    r"^\s*[-*•]?\s*(.+?)\s+vs\.?\s+(.+?)\s*"
    r"\(\s*(?:[LMXJVSD]{1,2}\s*[-–]\s*)?"
    r"(\d{1,2})[:.h]\s*(\d{2})\s*h?\.?\s*\)\s*\*?\s*"
    r"[|–—-]\s*(.+?)\s*$",
    re.I,
)


def _limpia_markdown(s: str) -> str:
    """Quita negritas, enlaces y etiquetas de una línea de markdown o HTML."""
    s = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", s or "")
    s = re.sub(r"<[^>]+>", " ", s)
    s = s.replace("**", "").replace("__", "")
    s = s.replace("&amp;", "&").replace("&nbsp;", " ")
    return " ".join(s.split())


def parsea(cuerpo: str, hoy=None) -> list:
    """Saca la parrilla del cuerpo del artículo de previa.

    Devuelve [{"local", "visitante", "fecha", "canales"}], donde canales es
    [{"channel": "...", "url": None}, ...] y fecha es un datetime.date o None.

    Las líneas de partido van siempre DESPUÉS de un encabezado de día, así que
    se lleva el día en curso mientras se recorre. Si una línea de partido
    aparece sin día previo —pasa cuando el widget de la FEB se come la
    cabecera— se deja fecha None: sigue sirviendo para la regla de los dos
    lados, que no necesita fecha.

    `hoy` solo se usa para el año cuando la FEB no lo escribe, que es raro
    pero ocurre. Se inyecta para poder probarlo.
    """
    if not cuerpo:
        return []
    hoy = hoy or _dt.date.today()

    salida: list = []
    fecha = None
    for bruta in re.split(r"\r?\n|\\n", cuerpo):
        linea = _limpia_markdown(bruta)
        if not linea:
            continue

        m = _RE_PARTIDO.match(linea)
        if m:
            local, visita, hh, mm, canales = m.groups()
            lista = canales_de_texto(canales)
            if not lista:
                continue
            salida.append({
                "local": local.strip(" .;:"),
                "visitante": visita.strip(" .;:"),
                "fecha": fecha,
                "canales": [{"channel": c, "url": None} for c in lista],
            })
            continue

        # Un encabezado de día es una línea CORTA que es casi solo la fecha.
        # El filtro de longitud importa: la prosa del artículo dice cosas como
        # "será el domingo a las 12:00 horas" y eso no es un encabezado.
        d = _RE_DIA.search(linea)
        if d and len(linea) <= 60:
            dia, mes, anio = d.groups()
            num = _MESES.get(_norm(mes))
            if num:
                try:
                    fecha = _dt.date(
                        int(anio) if anio else hoy.year, num, int(dia)
                    )
                except ValueError:
                    fecha = None
    return salida


# ───────────────────────────── red ──────────────────────────────────

async def _pide(url: str) -> str:
    """Una petición, con un hueco de cortesía entre llamadas."""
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


def _edicion(html: str, feb_slug: str) -> str:
    """Slug de la edición en curso, sacado del propio HTML.

    La función de servidor pide `editionSlug` y ese slug lleva la temporada
    dentro ("lf-endesa-26-27"). No se fija en el código a propósito: en julio
    cambia, y un literal con la temporada es una bomba de relojería.
    """
    m = re.search(rf'/({re.escape(feb_slug)}-\d\d-\d\d)\b', html or "")
    return m.group(1) if m else ""


def _ultima_previa(html: str, feb_slug: str) -> str:
    """Slug del artículo de previa de la jornada más alta que haya.

    La más alta y no la primera de la lista: el orden de la portada de
    noticias mezcla crónicas y previas, y la crónica de la jornada 12 se
    publica antes que la previa de la 13.
    """
    vistos: dict[int, str] = {}
    patron = rf'/{re.escape(feb_slug)}/noticias/(previa-j-(\d+)-[a-z0-9\-]+)'
    for slug, jornada in re.findall(patron, html or "", re.I):
        try:
            n = int(jornada)
        except ValueError:
            continue
        if n not in vistos:
            vistos[n] = slug
    if not vistos:
        return ""
    return vistos[max(vistos)]


async def _cuerpo(edicion: str, slug: str) -> str:
    """Cuerpo en markdown del artículo, por la función de servidor.

    Devuelve "" si falla. El `payload` es el formato serializado de TanStack
    que usa su web; se capturó de su propio tráfico el 16/12/2026 y se
    comprobó que responde 200 sin cookies.
    """
    payload = json.dumps({
        "t": {
            "t": 10, "i": 0,
            "p": {"k": ["data"], "v": [{
                "t": 10, "i": 1,
                "p": {"k": ["editionSlug", "slug"],
                      "v": [{"t": 1, "s": edicion}, {"t": 1, "s": slug}]},
                "o": 0,
            }]},
            "o": 0,
        },
        "f": 127, "m": [],
    }, separators=(",", ":"), ensure_ascii=False)

    from urllib.parse import quote
    url = (f"{_BASE}/_serverFn/{_SERVERFN_ARTICULO}"
           f"?payload={quote(payload, safe='')}")
    try:
        return await _pide(url)
    except Exception as e:
        logger.warning(
            "canales_feb: la funcion de servidor fallo para %s (%s); "
            "¿cambio el hash? Se puede fijar con FEB_SERVERFN_ARTICULO",
            slug, e,
        )
        return ""


# ───────────────────────── entrada pública ──────────────────────────

async def canales_de_liga(liga_slug: str) -> list:
    """Parrilla de la jornada en curso de `liga_slug`. NUNCA bloquea.

    Devuelve [{"local", "visitante", "fecha", "canales"}]. Lista vacía si la
    liga no es una de las tres, si todavía no hay nada en caché, si la web
    falla, o si el formato cambió. Nunca lanza.

    POR QUÉ NO BLOQUEA
    ------------------
    La primera versión de canales_laliga.py pedía la página dentro de la
    petición del usuario y eso tumbó una página de partido con un 502: una
    fuente externa lenta se convertía en una caída del sitio. Aquí son DOS
    peticiones encadenadas (portada de noticias y artículo), así que el riesgo
    es el doble. Se calienta siempre en segundo plano.
    """
    feb = COMPETICIONES.get(liga_slug)
    if not feb:
        return []

    if liga_slug in _cache:
        return _cache[liga_slug]

    if liga_slug not in _calentando:
        _calentando.add(liga_slug)
        try:
            _t = asyncio.create_task(_calienta(liga_slug, feb))
            _tareas.add(_t)
            _t.add_done_callback(_tareas.discard)
        except RuntimeError:
            # Sin bucle de eventos (un script, una prueba): no se calienta y
            # tampoco se rompe nada.
            _calentando.discard(liga_slug)
    return _ultimo_bueno.get(liga_slug, [])


async def _calienta(liga_slug: str, feb: str) -> None:
    """Pide la parrilla y la deja en caché. Corre fuera de la petición."""
    try:
        await _rellena(liga_slug, feb)
    except Exception as e:
        logger.warning("canales_feb: fallo calentando %s: %s", liga_slug, e)
    finally:
        _calentando.discard(liga_slug)


def _guarda(liga_slug: str, salida: list) -> list:
    """Deja el resultado en caché, incluido el vacío.

    Se cachea SIEMPRE, también el vacío. Si no, una semana sin previa
    publicada —lo normal entre jornadas— deja la caché fría y cada visita
    lanza dos peticiones más contra la FEB.

    _ultimo_bueno, en cambio, solo se pisa cuando hay datos: es el respaldo
    para cuando la web falla, y un vacío no debe borrar lo que ya sabíamos.
    """
    _cache[liga_slug] = salida
    if salida:
        _ultimo_bueno[liga_slug] = salida
    return salida


async def _rellena(liga_slug: str, feb: str) -> list:
    """La carga de verdad. Separada para poder probarla."""
    try:
        portada = await _pide(f"{_BASE}/{feb}/noticias")
    except Exception as e:
        logger.warning("canales_feb: beta.feb.es no responde (%s): %s",
                       liga_slug, e)
        return _guarda(liga_slug, _ultimo_bueno.get(liga_slug, []))

    slug = _ultima_previa(portada, feb)
    if not slug:
        logger.warning(
            "canales_feb: no encuentro ninguna previa en %s/noticias; "
            "¿cambió el formato?", feb,
        )
        return _guarda(liga_slug, _ultimo_bueno.get(liga_slug, []))

    edicion = _edicion(portada, feb)
    cuerpo = await _cuerpo(edicion, slug) if edicion else ""

    # Respaldo: el HTML del artículo trae algunas de las líneas, las que su
    # widget no consumió. Cobertura parcial, pero cierta. Es lo que queda si
    # la función de servidor deja de valer tras un redespliegue de la FEB.
    if not cuerpo:
        try:
            cuerpo = await _pide(f"{_BASE}/{feb}/noticias/{slug}")
            logger.info("canales_feb: %s va por el respaldo de HTML",
                        liga_slug)
        except Exception as e:
            logger.warning("canales_feb: tampoco el HTML de %s: %s", slug, e)
            return _guarda(liga_slug, _ultimo_bueno.get(liga_slug, []))

    salida = parsea(cuerpo)
    if not salida:
        logger.warning(
            "canales_feb: la previa %s no trae ninguna linea de partido "
            "reconocible; no se toca nada", slug,
        )
    return _guarda(liga_slug, salida)
