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

def _norm(s: str) -> str:
    """Minúsculas, sin acentos y sin puntuación, para comparar."""
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c))
    return " ".join(re.sub(r"[^a-z0-9 ]+", " ", s.lower()).split())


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

# LISTA BLANCA. Un trozo de texto solo se acepta como canal si está aquí o en
# _NOMBRES. Nada más.
#
# Por qué una lista blanca y no un filtro de palabras prohibidas: la primera
# versión aceptaba cualquier cosa que viniera detrás del separador y solo
# descartaba "y", "e", "o". Con eso, el día que la FEB escriba
#
#     - Innova-TSN Leganés vs Movistar Estudiantes (20:00h) | Por determinar
#
# el sitio publica "Por determinar" COMO CANAL, retira el "Movistar Plus+" que
# venía del default —que era el bueno— y marca el partido como CONFIRMADO.
# Comprobado, no supuesto. Es el peor fallo posible de este sitio y llega por
# el camino contrario al que vigilábamos.
#
# Con lista blanca, un canal nuevo que no esté aquí se pierde y se avisa en el
# log. Perder un canal cuesta un clic; inventarlo cuesta la credibilidad.
#
# Todas estas son emisoras reales; estar en la lista NO afirma que tengan los
# derechos de nada, solo que la cadena de texto es el nombre de un canal.
#
# Las claves se normalizan con _norm al construir el conjunto. Escribirlas a
# mano ya normalizadas era una fuente de erratas: "etb2" y "tvg2" estaban sin
# espacio y por eso "ETB 2" y "TVG 2" nunca casaban, aunque pareciera que sí.
_CANALES = {_norm(c) for c in (
    "Teledeporte", "TDP", "RTVE Play", "RTVE", "La 1", "La 2", "Teledeporte 2",
    "BalONcesto TV", "BalONcestoTV", "Canal FEB", "CanalFEB", "FEB TV",
    "Siroko TV", "SirokoTV",
    "DAZN", "DAZN Baloncesto", "Gol", "Gol Play", "Eurosport",
    "Movistar Deportes", "Movistar Deportes 2", "Vamos", "#Vamos",
    # Autonómicas. Son las que más valen en España: son las que salen en
    # abierto y las que nadie más da masticadas. Van con sus segundos canales,
    # que es donde suele caer el baloncesto.
    "IB3", "IB3 2",
    "Aragón TV", "Aragón Deporte",
    "TVG", "TVG 2", "CRTVG",
    "Televisión Canaria", "TV Canaria", "Televisión Canaria 2",
    "3Cat", "TV3", "Esport3", "Canal 33",
    "EITB", "ETB", "ETB 1", "ETB 2",
    "À Punt", "A Punt", "Apunt",
    "Canal Sur", "Canal Sur 2",
    "Telemadrid", "La Otra",
    "CMM", "Castilla-La Mancha Media",
    "Canal Extremadura", "Extremadura TV",
    "TPA", "TPA 2",
    "La 7", "7TV", "La 7 TV", "7 Región de Murcia",
    "La 8", "CyLTV",
    "Navarra TV",
    "FIBA TV", "FibaTV",
    "YouTube", "Twitch",
)}

# Palabras que aparecen entre los canales y NO son un canal: restos de
# separador. Se descartan en silencio; lo que NO se reconoce se avisa.
_RESTOS = {"", "y", "e", "o", "en", "directo", "en directo", "tv"}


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
    a la vez.

    TODO trozo tiene que estar en la lista blanca. Si UNO solo no se reconoce,
    se descarta LA LÍNEA ENTERA y se devuelve []. No se publica la mitad: si el
    texto no es el que esperamos, no sabemos qué estamos leyendo, y en ese caso
    lo correcto es que el partido se quede con lo que tenía y marcado como
    probable.

    Se devuelve en el orden en que lo escribe la FEB, sin repetidos.
    """
    if not texto:
        return []
    trozos = re.split(r",|;|\s+y\s+|\s+e\s+|/|\+(?=\s*[A-ZÁÉÍÓÚ])", texto)
    salida: list = []
    for t in trozos:
        bruto = (t or "").strip(" .;:*")
        if not bruto:
            continue
        clave = _norm(bruto)
        if clave in _RESTOS:
            continue
        if clave not in _NOMBRES and clave not in _CANALES:
            logger.warning(
                "canales_feb: %r no está en la lista blanca de canales; "
                "se descarta la línea entera (%r)", bruto, texto,
            )
            return []
        n = _bonito(bruto)
        if n and n not in salida:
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
    # "basquet" sin tilde a secas: _norm ya quita los acentos, así que poner
    # "bàsquet" aquí era una clave inalcanzable.
    "baloncesto", "basket", "basquet", "basquetbol",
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


# Marcas de FILIAL. No identifican al club, pero sí distinguen a dos equipos
# del mismo club que juegan en la misma competición: "Movistar Estudiantes" no
# es "Movistar Estudiantes B". Tienen que coincidir en los dos lados o en
# ninguno.
#
# Faltaban en la primera versión, copiadas a medias de canales_laliga.py.
# Comprobado: sin esto, _casa("Estudiantes", "Movistar Estudiantes B") daba
# True, y en Segunda FEB los filiales son habituales.
#
# "B" y "II" significan lo mismo y se tratan igual: TheSportsDB escribe una
# cosa y la FEB otra para el mismo filial.
_FILIAL = {"b", "ii", "c", "iii", "junior", "juvenil", "promesas"}

_FILIAL_IGUALES = {"ii": "b", "iii": "c"}


def _marcas(nombre: str) -> set:
    """Marcas de filial de un nombre, con los sinónimos unificados.

    Solo cuenta como marca de filial la que va AL FINAL del nombre, que es
    donde se escribe: "Real Sociedad B", "Estudiantes II". Si no se exigiera
    la posición, "C.B. Granada" se leería como filial "B" y "C" y dejaría de
    casar con "CB Granada", porque _norm convierte los puntos en espacios.
    """
    palabras = _norm(nombre).split()
    if not palabras:
        return set()
    ultima = palabras[-1]
    if ultima not in _FILIAL:
        return set()
    return {_FILIAL_IGUALES.get(ultima, ultima)}


def _tokens(nombre: str) -> set:
    """Palabras con valor identificativo de un nombre de equipo."""
    return {p for p in _norm(nombre).split() if p and p not in _RUIDO}


def _casa(nuestro: str, suyo: str) -> bool:
    """¿Son el mismo equipo?

    Tres condiciones, y las tres hacen falta:

      0. Las marcas de filial coinciden exactamente. "Movistar Estudiantes" no
         es "Movistar Estudiantes B", aunque compartan "estudiantes".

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
    if _marcas(nuestro) != _marcas(suyo):
        return False
    fuertes_a, fuertes_b = a - _FILIAL, b - _FILIAL
    if not fuertes_a or not fuertes_b:
        return False
    if not (fuertes_a <= fuertes_b or fuertes_b <= fuertes_a):
        return False
    menor = fuertes_a if len(fuertes_a) <= len(fuertes_b) else fuertes_b
    if fuertes_a != fuertes_b and menor <= _DEBILES:
        return False
    return True


# Cuántos días alrededor de hoy puede cubrir la previa que hemos descargado.
# Se usa para los partidos cuya entrada de parrilla no trae fecha, que son
# todos los de Segunda FEB (la FEB no pone encabezado de día ahí).
_VENTANA_DIAS = 8

# Cuántos minutos de diferencia se toleran entre la hora que publica la FEB y
# la que tenemos nosotros. No puede ser igualdad exacta: son dos fuentes
# independientes, y la propia FEB marca con asterisco los horarios
# provisionales, que luego cambian. Con igualdad exacta, quince minutos de
# desfase tiraban la regla que da la mayor parte de la cobertura.
_MARGEN_MINUTOS = 45


def _minutos(hhmm) -> int | None:
    """"HH:MM" -> minutos desde medianoche. None si no se puede leer."""
    try:
        h, m = str(hhmm).split(":")
        return int(h) * 60 + int(m)
    except Exception:
        return None


def _cerca(a, b) -> bool:
    """¿Son la misma hora, con el margen de _MARGEN_MINUTOS?

    Si falta cualquiera de las dos, no se puede comparar y no se descarta por
    eso: la hora estrecha la regla, no es la que empareja.
    """
    ma, mb = _minutos(a), _minutos(b)
    if ma is None or mb is None:
        return True
    return abs(ma - mb) <= _MARGEN_MINUTOS


def _misma_fecha(entrada: dict, fecha, hoy) -> bool:
    """¿La entrada de la parrilla puede ser de un partido de `fecha`?

    ESTA ES LA COMPROBACIÓN QUE FALTABA Y QUE MÁS DAÑO HACÍA.

    La parrilla que descargamos es SIEMPRE la de la jornada en curso. Pero el
    sitio sirve partidos de cualquier fecha: /partido/{slug}-YYYY-MM-DD pide
    los partidos de ese día, y esas páginas están indexadas. Sin comparar
    fechas, la parrilla de esta semana se aplicaba también a partidos de hace
    meses.

    Y no era un riesgo teórico: en una liga de ida y vuelta, cada partido de la
    jornada en curso es la INVERSA exacta de uno ya jugado. La regla del orden
    invertido, que existe porque la FEB y TheSportsDB no se ponen de acuerdo en
    quién es local, emparejaba precisamente ese. Comprobado:

        Leganés-Estudiantes del 12/12 (de la previa)
        contra Estudiantes-Leganés del 04/10 (ya jugado)
        -> antes devolvía los canales del 12/12, y CONFIRMADO.

    Es decir: cada semana se reescribían una docena de páginas de partidos ya
    jugados con los canales de la jornada en curso, afirmándolos.

    Cuando la entrada no trae fecha (Segunda FEB), no hay nada que comparar
    directamente y se exigen DOS cosas: que el partido caiga cerca de hoy
    —la previa descargada es la última publicada, así que un partido de hace
    meses no puede estar en ella— y que coincida el DÍA DE LA SEMANA, que la
    FEB sí escribe ahí dentro del paréntesis ("S-19:00h").

    Lo del día de la semana es un arreglo posterior: la primera versión
    capturaba esa "S" en el regex y la tiraba, así que una ventana de ±8 días
    era el único filtro de Segunda FEB. Comprobado: un partido de hace siete
    días contra OTRO rival heredaba el canal. El día de la semana convierte la
    ventana en una fecha casi única, porque en ±8 días hay como mucho dos
    sábados, y la comprobación de candidata única se encarga del resto.
    """
    if fecha is None:
        return False
    suya = entrada.get("fecha")
    if suya is not None:
        return fecha == suya
    if abs((fecha - hoy).days) > _VENTANA_DIAS:
        return False
    dia = entrada.get("dia")
    if dia is not None and fecha.weekday() != dia:
        return False
    return True


def busca_canales(parrilla: list, local: str, visitante: str,
                  fecha=None, hora=None, hoy=None) -> list:
    """Canales de ESTE partido dentro de la parrilla de la jornada.

    `fecha` es un datetime.date en hora de España y `hora` una cadena "HH:MM",
    también española. Las dos pueden ser None, pero sin `fecha` no se asigna
    nada: ver _misma_fecha.

    `hoy` se inyecta solo para poder probar la ventana.

    Devuelve [] si no hay UNA coincidencia y solo una.
    """
    partidos = parrilla or []
    hoy = hoy or _dt.date.today()

    if fecha is None:
        # Sin fecha no se puede comprobar que la parrilla hable de ESTE
        # partido y no de su vuelta. Antes se asignaba igual.
        return []

    posibles = [p for p in partidos if _misma_fecha(p, fecha, hoy)]

    # Regla 1: casan los dos equipos, en el mismo orden.
    candidatas = [
        p for p in posibles
        if _casa(local, p["local"]) and _casa(visitante, p["visitante"])
    ]

    # Y al revés. Es seguro DENTRO de la misma fecha: si A-B no casa pero B-A
    # sí, es el mismo encuentro visto al revés, no la vuelta. Pasó en
    # producción con LaLiga el 16/12/2026 y no hay motivo para que la FEB y
    # TheSportsDB se pongan más de acuerdo que ESPN y LaLiga.
    if not candidatas:
        candidatas = [
            p for p in posibles
            if _casa(visitante, p["local"]) and _casa(local, p["visitante"])
        ]
        if len(candidatas) == 1:
            logger.info(
                "canales_feb: %s vs %s casa INVERTIDO con %s vs %s (%s)",
                local, visitante,
                candidatas[0]["local"], candidatas[0]["visitante"], fecha,
            )

    # Regla 2: un solo lado.
    #
    # Esta es la única regla que NO se valida a sí misma: las de dos lados
    # exigen que casen los dos nombres, y si casan es que es ese partido. Aquí
    # basta con que case uno, así que todo el peso recae en la fecha.
    #
    # Por eso aquí se exige la fecha EXACTA de la entrada y no vale la ventana
    # de días. En Segunda FEB, donde la parrilla no trae fecha, eso significa
    # que esta regla no se aplica: comprobado que con la ventana un partido de
    # hace una semana contra otro rival heredaba el canal, y eso es publicar un
    # dato falso. Cuesta dos canales de siete en esa categoría; los otros cinco
    # casan por los dos lados.
    #
    # La hora se compara con margen (ver _cerca), no por igualdad: la FEB marca
    # con asterisco los horarios provisionales y luego cambian.
    if not candidatas:
        por_lado = [
            p for p in posibles
            if p.get("fecha") == fecha
            and _cerca(p.get("hora"), hora)
            and (_casa(local, p["local"]) or _casa(visitante, p["visitante"]))
        ]
        if len(por_lado) == 1:
            candidatas = por_lado
            logger.info(
                "canales_feb: %s vs %s casa por un lado con %s vs %s (%s %s)",
                local, visitante,
                por_lado[0]["local"], por_lado[0]["visitante"], fecha, hora,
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

# La inicial del día que usa Segunda FEB, a número de weekday() de Python
# (lunes = 0). "X" es miércoles, como en todos los calendarios españoles.
_DIAS_LETRA = {
    "L": 0, "M": 1, "X": 2, "MI": 2, "J": 3, "V": 4, "S": 5, "D": 6,
}

_MESES = {
    "enero": 1, "febrero": 2, "marzo": 3, "abril": 4, "mayo": 5, "junio": 6,
    "julio": 7, "agosto": 8, "septiembre": 9, "setiembre": 9, "octubre": 10,
    "noviembre": 11, "diciembre": 12,
}

# "**Sábado 12 de diciembre de 2026**:" y variantes sin negrita ni dos puntos.
_RE_DIA = re.compile(
    r"(?:lunes|martes|mi[eé]rcoles|jueves|viernes|s[aá]bado|domingo)"
    # El "de" es opcional: la FEB escribe tanto "12 de diciembre de 2026" como
    # "12 diciembre 2026".
    r"[,\s]+(\d{1,2})\s+(?:de\s+)?([a-zá-ú]+)(?:\s+(?:de\s+)?(\d{4}))?",
    re.I,
)

# "- Baxi Ferrol vs Durán M. Ensino (20:00h) | Movistar +, Teledeporte y Siroko TV"
# "CB Getafe vs IREN BCBadajoz (S-19:00h) | BalONcesto TV"
#
# El asterisco tras la hora lo pone la FEB cuando el horario es provisional.
#
# La "S-" y la "D-" son la Segunda FEB: ahí NO ponen encabezado de día y meten
# la inicial del día dentro del paréntesis. Se GUARDA (ver _misma_fecha): es lo
# que convierte una ventana de ±8 días en una fecha casi única. La primera
# versión la capturaba y la tiraba, y por eso Segunda FEB podía heredar el
# canal de un partido de otra jornada.
_RE_PARTIDO = re.compile(
    r"^\s*[-*•]?\s*(.+?)\s+vs\.?\s+(.+?)\s*"
    r"\(\s*(?:([LMXJVSD]{1,2})\s*[-–]\s*)?"
    r"(\d{1,2})[:.h]\s*(\d{2})\s*h?\.?\s*\)\s*\*?\s*"
    r"[|–—·]\s*(.+?)\s*$",
    re.I,
)
# El separador NO puede ser un guion simple. Con "-" aceptado, esta línea de
# prosa pasaba por partido:
#
#   - El Palencia vs Gipuzkoa (21:00h) - un duelo de rivales directos
#
# y publicaba "un duelo de rivales directos" como canal confirmado.
# Comprobado el 16/12/2026. Las tres ligas usan "|".


def _limpia_markdown(s: str) -> str:
    """Quita negritas, enlaces y etiquetas de una línea de markdown o HTML."""
    s = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", s or "")
    s = re.sub(r"<[^>]+>", " ", s)
    s = s.replace("**", "").replace("__", "")
    s = s.replace("&amp;", "&").replace("&nbsp;", " ")
    s = " ".join(s.split())
    # Prefijos de markdown que no son contenido: encabezado, cita y viñeta.
    # Sin quitarlos, "## Sábado 12 de diciembre" o "* **Sábado 12...**" no se
    # reconocían como encabezado de día, y eso ahora no es solo perder la
    # fecha: sin fecha, la entrada cae al modo de ventana de días, que es más
    # flojo. Se deja el "-" porque es el que abre las líneas de partido.
    return re.sub(r"^[#>*•]+\s*", "", s)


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
            local, visita, letra, hh, mm, canales = m.groups()
            lista = canales_de_texto(canales)
            if not lista:
                continue
            try:
                reloj = f"{int(hh):02d}:{int(mm):02d}"
            except ValueError:
                reloj = None
            salida.append({
                "local": local.strip(" .;:"),
                "visitante": visita.strip(" .;:"),
                "fecha": fecha,
                # Día de la semana cuando la FEB lo mete en el paréntesis
                # ("S-19:00h"), que es como escribe Segunda FEB.
                "dia": _DIAS_LETRA.get((letra or "").upper()),
                # La hora la usa busca_canales para estrechar la regla de un
                # solo lado. En la primera versión se parseaba y se tiraba.
                "hora": reloj,
                "canales": [{"channel": c, "url": None} for c in lista],
            })
            continue

        # Un encabezado de día lleva el nombre del día AL PRINCIPIO, o casi:
        # la FEB escribe también "Jornada 12 - Sábado 12 de diciembre" y
        # "Partidos del sábado 12 de diciembre". Lo que nunca hace la prosa es
        # nombrar el día en los primeros treinta caracteres de la frase; dice
        # "El choque entre X e Y será el domingo a las 12:00 horas".
        #
        # Se exige además que no haya un "vs" en la línea (sería un partido) y
        # que la línea sea corta o acabe en dos puntos.
        #
        # El criterio anterior era la longitud (≤60), y un encabezado real de
        # 62 caracteres se descartaba, con lo que los partidos de debajo se
        # quedaban sin fecha. El de antes era "empieza exactamente por el día",
        # que se cargaba los cuatro formatos de arriba.
        d = _RE_DIA.search(linea)
        if (d and d.start() <= 30 and " vs " not in f" {linea.lower()} "
                and (len(linea) <= 60 or linea.rstrip().endswith(":"))):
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
    """Slug de la previa más reciente de la portada de noticias.

    La PRIMERA que aparece, no la del número de jornada más alto.

    La primera versión cogía la jornada más alta, razonando que la crónica de
    la 12 se publica antes que la previa de la 13. El razonamiento no hacía
    falta —entre PREVIAS, la primera del listado ya es la más reciente, porque
    la portada va por fecha descendente— y abría un agujero: cualquier enlace
    de archivo de una temporada anterior ("previa-j-30-...") ganaba por ser un
    número mayor.

    Pero "la primera que aparece" tampoco basta por sí sola: si la FEB pinta
    un bloque de destacados o de relacionadas ANTES del listado, gana el
    enlace de ese bloque. Comprobado: con el enlace de archivo colocado al
    principio del HTML, devolvía el del año pasado.

    Así que se acota con las CRÓNICAS, que la portada también enlaza
    ("j-12-el-azulmarino-..."). La jornada en curso es la de la última crónica
    o la siguiente; una previa de la jornada 30 con crónicas de la 12 es de
    otra temporada y se descarta.
    """
    base = rf'/{re.escape(feb_slug)}/noticias/'
    previas = re.findall(rf'{base}(previa-j-(\d+)-[a-z0-9\-]+)',
                         html or "", re.I)
    if not previas:
        return ""

    cronicas = [int(n) for n in
                re.findall(rf'{base}j-(\d+)-[a-z0-9\-]+', html or "", re.I)]
    tope = max(cronicas) + 1 if cronicas else None

    for slug, jornada in previas:
        n = int(jornada)
        if tope is not None and n > tope:
            logger.info(
                "canales_feb: descarto la previa de la jornada %d de %s; las "
                "crónicas van por la %d", n, feb_slug, tope - 1,
            )
            continue
        logger.info("canales_feb: previa de %s -> jornada %d", feb_slug, n)
        return slug

    # Todas descartadas: puede ser el principio de temporada, con previas y sin
    # crónicas todavía, o un formato que no entendemos. No se inventa nada.
    logger.warning(
        "canales_feb: ninguna previa de %s encaja con las crónicas", feb_slug)
    return ""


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

    # .get y no `in` + []: es un TTLCache y la entrada puede caducar entre las
    # dos líneas, lo que lanzaría KeyError.
    guardado = _cache.get(liga_slug)
    if guardado is not None:
        return guardado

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
            html = await _pide(f"{_BASE}/{feb}/noticias/{slug}")
            # Hay que partir por bloques ANTES de limpiar las etiquetas. El
            # HTML viene minificado, con varios <li> en la misma línea física,
            # y parsea() trabaja línea a línea: sin esto, el `.+?` final del
            # regex se tragaba el partido siguiente y lo publicaba como canal
            # del anterior. Comprobado el 16/12/2026.
            cuerpo = "\n".join(
                re.split(r"</(?:li|p|div|br|h[1-6])\s*>|<br\s*/?>", html,
                         flags=re.I)
            )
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
