# -*- coding: utf-8 -*-
"""Prueba del emparejamiento de equipos entre nuestro sitio y laliga.com.

Lo que se prueba NO es la red: es lo unico que de verdad puede fallar en
silencio, que es cruzar "Eldense" con "Club Deportivo Eldense SAD" sin
confundirlo con otro equipo.

La parrilla de abajo es REAL, copiada del __NEXT_DATA__ de
laliga.com/laliga-hypermotion/resultados el 14/12/2026. Los nombres de
nuestro lado son los que sirve ESPN y que se ven en /liga/segunda.
"""
import datetime as dt

import canales_laliga as cl

# La fecha de esa jornada. Desde el 16/12/2026 busca_canales EXIGE fecha: la
# parrilla descargada es la de la jornada en curso y el sitio sirve partidos
# de cualquier dia, asi que sin comparar fechas la parrilla de esta semana se
# aplicaba tambien a los partidos ya jugados. Ver busca_canales.
JORNADA = dt.date(2026, 12, 13)

# Jornada real de la liga, tal cual la publica
PARRILLA_CRUDA = [
    ("Unión Deportiva Almería SAD", "Albacete Balompié SAD", "LALIGA TV HYPERMOTION"),
    ("Club Deportivo Leganés SAD", "AD Ceuta FC", "LALIGA TV HYPERMOTION"),
    ("Cádiz Club de Fútbol SAD", "Centre d’ Esports Sabadell Fútbol Club SAD", "Orange Fútbol 2"),
    ("Real Oviedo SAD", "R. Sociedad B", "LALIGA TV HYPERMOTION"),
    ("Unión Deportiva Las Palmas SAD", "RC Celta Fortuna", "CRTVG"),
    ("Sociedad Deportiva Eibar SAD", "Real Sporting de Gijón SAD", "Orange Fútbol 2"),
    ("Granada Club de Fútbol SAD", "Girona Fútbol Club SAD", "Orange Fútbol 2"),
    ("Córdoba Club de Fútbol", "CD Castellón", "LALIGA TV HYPERMOTION"),
    ("Real Club Deportivo Mallorca SAD", "Burgos CF", "LALIGA TV HYPERMOTION"),
    ("Real Valladolid Club de Fútbol SAD", "Club Deportivo Tenerife SAD", "LALIGA TV HYPERMOTION"),
    ("Club Deportivo Eldense", "FC Andorra", "LALIGA TV HYPERMOTION"),
]
PARRILLA = [
    {"local": a, "visitante": b, "fecha": JORNADA,
     "canales": [{"channel": c, "url": None}]}
    for a, b, c in PARRILLA_CRUDA
]

# Nuestro lado: nombres cortos de ESPN. (local, visitante, canal esperado)
NUESTROS = [
    ("Almería", "Albacete", "LALIGA TV HYPERMOTION"),
    ("Leganés", "Ceuta", "LALIGA TV HYPERMOTION"),
    ("Cádiz", "Sabadell", "Orange Fútbol 2"),
    # Filial: "sociedad" es ruido (lo llevan Eibar y otros), asi que lo unico
    # que queda de "Real Sociedad B" es la "B". Empareja igual porque se exige
    # que casen LOS DOS equipos: una letra sola nunca decide.
    ("Real Oviedo", "Real Sociedad B", "LALIGA TV HYPERMOTION"),
    ("Las Palmas", "Celta Fortuna", "CRTVG"),
    ("Eibar", "Sporting Gijón", "Orange Fútbol 2"),
    ("Granada", "Girona", "Orange Fútbol 2"),
    ("Córdoba", "Castellón", "LALIGA TV HYPERMOTION"),
    ("Mallorca", "Burgos", "LALIGA TV HYPERMOTION"),
    ("Valladolid", "Tenerife", "LALIGA TV HYPERMOTION"),
    ("Eldense", "FC Andorra", "LALIGA TV HYPERMOTION"),
]

# Casos que NO deben emparejar nunca. Un falso positivo aqui significa
# atribuirle a un partido el canal de otro, que es peor que no decir nada.
# Desde el 16/12/2026 el orden de local y visitante NO tiene que coincidir.
#
# ESPN y LaLiga discrepan a veces sobre quien juega en casa: el caso real fue
# "Granada vs Castellon" contra "CD Castellon vs Granada CF", el mismo
# partido. Como la parrilla es UNA jornada y el partido de vuelta cae meses
# despues, A-B y B-A solo pueden ser el mismo encuentro.
#
# Estos dos casos estaban en la lista de falsos positivos bajo la regla
# anterior. Ya no lo son: son el mismo partido visto al reves.
MISMO_PARTIDO_INVERTIDO = [
    ("Albacete", "Almería", "LALIGA TV HYPERMOTION"),
    ("Celta Fortuna", "Las Palmas", "CRTVG"),
]

FALSOS = [
    ("Real Madrid", "Barcelona", None, "equipos que no juegan esta jornada"),
    ("Granada", "Sabadell", None, "dos equipos reales que no se enfrentan"),
    ("Granada", "Real Sociedad B", None, "la B sola no puede emparejar"),
]


def main():
    fallos = []

    for local, visita, esperado in NUESTROS:
        canales = cl.busca_canales(PARRILLA, local, visita, fecha=JORNADA)
        if not canales:
            fallos.append("NO empareja: %s vs %s" % (local, visita))
        elif canales[0]["channel"] != esperado:
            fallos.append("%s vs %s -> %s, esperaba %s"
                          % (local, visita, canales[0]["channel"], esperado))

    for local, visita, _, porque in FALSOS:
        canales = cl.busca_canales(PARRILLA, local, visita, fecha=JORNADA)
        if canales:
            fallos.append("FALSO POSITIVO (%s): %s vs %s -> %s"
                          % (porque, local, visita, canales[0]["channel"]))

    # Los nombres se presentan como los lee una persona
    if cl._bonito("LALIGA TV HYPERMOTION") != "LaLiga TV Hypermotion":
        fallos.append("no se normaliza LALIGA TV HYPERMOTION")
    if cl._bonito("tdp") != "Teledeporte":
        fallos.append("no se normaliza tdp -> Teledeporte")

    # Liga no soportada: lista vacia, nunca una excepcion
    import asyncio
    if asyncio.run(cl.canales_de_liga("liga-mx")) != []:
        fallos.append("una liga que no es suya deberia devolver lista vacia")

    fallos += prueba_mezcla()
    fallos += prueba_no_bloquea()
    fallos += prueba_emparejamiento_estricto()
    fallos += prueba_cache_negativa()
    fallos += prueba_calienta_de_verdad()
    fallos += prueba_confirmado_no_se_regala()
    fallos += prueba_liga_f_enganchada()
    fallos += prueba_liga_f_empareja()
    fallos += prueba_orden_invertido()
    fallos += prueba_fecha()

    print("\n".join("MAL " + x for x in fallos) if fallos else "TODO BIEN")
    return 1 if fallos else 0




# ───────────────────────── la mezcla con lo que ya había ─────────────────

ALIAS = {
    "LALIGA TV HYPERMOTION": {"name": "LaLiga TV Hypermotion", "country": "ES", "type": "cable"},
    "Orange Fútbol 2": {"name": "Orange Fútbol 2", "country": "ES", "type": "cable"},
    "DAZN España": {"name": "DAZN España", "country": "ES", "type": "streaming"},
    "Disney+": {"name": "Disney+", "country": "MX", "type": "streaming"},
}


def _b(canal, pais, fuente):
    return {"channel": canal, "info": {"country": pais}, "source": fuente}


def prueba_mezcla():
    fallos = []
    ofi = [{"channel": "Orange Fútbol 2", "url": None}]

    # 1. El default ESPAÑOL inventado se retira; el mexicano real se queda.
    bs, conf = cl.aplica(
        [_b("DAZN España", "ES", "league_default"),
         _b("Disney+", "MX", "espn")],
        ofi, False, ALIAS)
    canales = [b["channel"] for b in bs]
    if "DAZN España" in canales:
        fallos.append("no se retiro el default espanol inventado")
    if "Disney+" not in canales:
        fallos.append("se perdio un canal mexicano que era dato real")
    if "Orange Fútbol 2" not in canales:
        fallos.append("no se anadio el canal oficial")
    if conf is not True:
        fallos.append("sin inventados dentro, deberia quedar confirmado")

    # 2. Si queda un default MEXICANO, NO se puede dar por confirmado:
    #    es el error de LF Endesa.
    bs, conf = cl.aplica(
        [_b("TUDN", "MX", "league_default")], ofi, False, ALIAS)
    if conf is not False:
        fallos.append("con un default mexicano dentro NO puede ir confirmado")
    if len(bs) != 2:
        fallos.append("el default mexicano no debe retirarse, solo el espanol")

    # 3. Sin datos oficiales no se toca absolutamente nada.
    antes = [_b("DAZN España", "ES", "league_default")]
    bs, conf = cl.aplica(list(antes), [], False, ALIAS)
    if bs != antes or conf is not False:
        fallos.append("sin oficiales no se debe tocar nada")

    # 4. No se duplica un canal que ya estaba por otra via.
    bs, _ = cl.aplica([_b("Orange Fútbol 2", "ES", "espn")], ofi, True, ALIAS)
    if len(bs) != 1:
        fallos.append("se duplico un canal que ya estaba")

    # 5. El canal oficial llega marcado como tal, con su pais.
    bs, _ = cl.aplica([], ofi, False, ALIAS)
    if bs[0].get("source") != "liga_oficial":
        fallos.append("el canal oficial no queda marcado como liga_oficial")
    if (bs[0].get("info") or {}).get("country") != "ES":
        fallos.append("el canal oficial no queda marcado como espanol")

    return fallos




def prueba_no_bloquea():
    """Lo que de verdad importa: que una fuente lenta NUNCA tumbe el sitio."""
    import asyncio
    import time as _t
    fallos = []

    cl._cache.clear()
    cl._ultimo_bueno.clear()
    cl._calentando.clear()

    # Se simula una laliga.com que tarda 20 segundos en contestar.
    original = cl._pide

    async def _lenta(url):
        await asyncio.sleep(20)
        return "<html></html>"

    cl._pide = _lenta
    try:
        async def correr():
            t0 = _t.monotonic()
            r = await cl.canales_de_liga("segunda")
            return r, _t.monotonic() - t0

        res, tardo = asyncio.run(correr())
        if tardo > 1.0:
            fallos.append("la peticion del usuario espero %.1f s a laliga.com"
                          % tardo)
        if res != []:
            fallos.append("con cache fria deberia contestar lista vacia")
    finally:
        cl._pide = original
        cl._cache.clear()
        cl._ultimo_bueno.clear()
        cl._calentando.clear()

    # Con algo en el respaldo, se sirve eso en vez de nada
    cl._ultimo_bueno["segunda"] = [
        {"local": "Club Deportivo Eldense", "visitante": "FC Andorra",
         "fecha": JORNADA,
         "canales": [{"channel": "LaLiga TV Hypermotion", "url": None}]}
    ]
    cl._pide = _lenta
    try:
        res = asyncio.run(cl.canales_de_liga("segunda"))
        if not res:
            fallos.append("con respaldo guardado deberia servirlo, no vaciar")
    finally:
        cl._pide = original
        cl._cache.clear()
        cl._ultimo_bueno.clear()
        cl._calentando.clear()

    return fallos




# ══════════════════════════════════════════════════════════════════════
# Casos que encontro la revision del 15/12/2026. Todos reproducidos con
# nombres oficiales reales. La version anterior de _casa() emparejaba los
# cinco primeros, y como el default espanol se retira, el partido quedaba
# CONFIRMADO con el canal de otro.
# ══════════════════════════════════════════════════════════════════════

# LIMITACION CONOCIDA Y DELIBERADA.
#
# A estos equipos NO se les pone el canal oficial, y es lo correcto:
#
#   "Deportivo"   — asi se llama el Depor en nuestro lado. "deportivo" lo
#                   lleva medio futbol espanol en el nombre oficial, asi que
#                   emparejarlo por esa palabra casaria con cualquiera.
#   "Real Union"  — se queda en {real}, compartido por Madrid, Sociedad,
#                   Oviedo, Valladolid, Betis, Zaragoza...
#
# Se quedan con el canal por defecto y marcados como probables. Es peor que
# tener el dato, y muchisimo mejor que ponerles el canal de otro partido.
SIN_CANAL_OFICIAL = [
    ("Deportivo", "Real Club Deportivo de La Coruña SAD"),
    ("Real Unión", "Real Oviedo SAD"),
]

NO_SON_EL_MISMO = [
    ("Atlético de Madrid", "Real Madrid CF", "derbi: solo comparten 'madrid'"),
    ("Real Madrid", "Atlético de Madrid", "lo mismo, al reves"),
    ("Racing de Santander", "Racing Club de Ferrol SAD", "los dos Racing"),
    ("Real Sociedad B", "Athletic Club B", "dos filiales, solo comparten la B"),
    ("Athletic Club", "Athletic Club B", "el primer equipo no es el filial"),
    ("Real Madrid", "Real Sociedad", "solo comparten 'real'"),
    ("Barcelona", "Espanyol", "nada que ver"),
    ("Athletic Club Women", "Eibar Women", "Liga F: solo comparten 'women'"),
    ("Real Madrid Femenino", "Atlético Madrid Femenino", "Liga F: 'madrid'"),
]

SI_SON_EL_MISMO = [
    ("Eldense", "Club Deportivo Eldense", "corto contra oficial largo"),
    ("Las Palmas", "Unión Deportiva Las Palmas SAD", "con forma juridica"),
    ("Sporting Gijón", "Real Sporting de Gijón SAD", "subconjunto"),
    ("Mallorca", "Real Club Deportivo Mallorca SAD", "subconjunto"),
    ("Real Sociedad B", "R. Sociedad B", "filial contra filial"),
    ("Celta Fortuna", "RC Celta Fortuna", "filial con nombre propio"),
    ("Sabadell", "Centre d’ Esports Sabadell Fútbol Club SAD", "catalan"),
    # Equipos cuyo nombre es TODO ruido: antes se quedaban sin tokens y no
    # emparejaban nunca, ni como local ni como visitante.
    ("Real Sociedad", "Real Sociedad de Fútbol SAD", "nombre todo ruido"),
    ("Athletic Club", "Athletic Club", "nombre todo ruido, identico"),
]


def prueba_emparejamiento_estricto():
    fallos = []
    for a, b, porque in NO_SON_EL_MISMO:
        if cl._casa(a, b):
            fallos.append("FALSO POSITIVO (%s): '%s' == '%s'" % (porque, a, b))
    for a, b, porque in SI_SON_EL_MISMO:
        if not cl._casa(a, b):
            fallos.append("NO empareja y deberia (%s): '%s' vs '%s'"
                          % (porque, a, b))

    for local, visita, esperado in MISMO_PARTIDO_INVERTIDO:
        canales = cl.busca_canales(PARRILLA, local, visita, fecha=JORNADA)
        if not canales:
            fallos.append("%s vs %s es el mismo partido invertido y no empareja"
                          % (local, visita))
        elif canales[0]["channel"] != esperado:
            fallos.append("%s vs %s invertido -> %s, esperaba %s"
                          % (local, visita, canales[0]["channel"], esperado))

    for a, b in SIN_CANAL_OFICIAL:
        if cl._casa(a, b):
            fallos.append("'%s' no deberia emparejar con '%s': esta "
                          "documentado como limitacion" % (a, b))

    # Ambiguedad: si la parrilla ofrece dos candidatas, no se elige ninguna
    doble = [
        {"local": "Real Madrid CF", "visitante": "Girona Fútbol Club SAD",
         "fecha": JORNADA,
         "canales": [{"channel": "A", "url": None}]},
        {"local": "Real Madrid CF", "visitante": "Girona FC",
         "fecha": JORNADA,
         "canales": [{"channel": "B", "url": None}]},
    ]
    if cl.busca_canales(doble, "Real Madrid", "Girona", fecha=JORNADA):
        fallos.append("con dos candidatas deberia no asignar ninguna")
    return fallos


def prueba_cache_negativa():
    """Una jornada sin canales no puede provocar una peticion por visita."""
    import asyncio
    fallos = []
    cl._cache.clear(); cl._ultimo_bueno.clear(); cl._calentando.clear()
    cuenta = {"n": 0}
    original = cl._pide

    async def vacia(url):
        cuenta["n"] += 1
        return '<script id="__NEXT_DATA__">{"props":{"pageProps":{"matches":[]}}}</script>'

    cl._pide = vacia
    try:
        async def cinco_visitas():
            # Por el camino real: canales_de_liga consulta la cache; la
            # primera visita lanza el calentado y las otras cuatro no deben
            # lanzar nada.
            for _ in range(5):
                await cl.canales_de_liga("segunda")
                await asyncio.sleep(0.15)
        asyncio.run(cinco_visitas())
        if cuenta["n"] != 1:
            fallos.append("jornada vacia: %d peticiones a laliga.com, esperaba 1"
                          % cuenta["n"])
    finally:
        cl._pide = original
        cl._cache.clear(); cl._ultimo_bueno.clear(); cl._calentando.clear()
    return fallos


def prueba_calienta_de_verdad():
    """La tarea de fondo tiene que llegar a llenar la cache.

    La version anterior de esta prueba usaba asyncio.run, que cierra el bucle
    y cancela la tarea antes de que de un paso: demostraba que la funcion
    retorna rapido, que era lo facil, y no que el calentado funcione.
    """
    import asyncio
    fallos = []
    cl._cache.clear(); cl._ultimo_bueno.clear(); cl._calentando.clear()
    original = cl._pide
    html = ('<script id="__NEXT_DATA__">{"props":{"pageProps":{"matches":['
            '{"home_team":{"name":"Club Deportivo Eldense"},'
            '"away_team":{"name":"FC Andorra"},'
            # El campo "date", en UTC, tal cual lo da laliga.com. Estaba sin
            # poner, asi que la unica prueba que pasaba por _rellena ejercitaba
            # el codigo nuevo de la fecha produciendo None y daba eso por
            # bueno: si laliga.com renombrara el campo, la suite seguiria en
            # verde y la parrilla entera caeria al modo de ventana de dias.
            '"date":"2026-12-12T20:00:00+00:00",'
            '"channels":[{"id":68,"name":"LALIGA TV HYPERMOTION"}]}]}}}</script>')

    async def ok(url):
        await asyncio.sleep(0.05)
        return html

    cl._pide = ok
    try:
        async def correr():
            primera = await cl.canales_de_liga("segunda")
            await asyncio.sleep(0.4)          # se deja correr la tarea
            segunda = await cl.canales_de_liga("segunda")
            return primera, segunda
        primera, segunda = asyncio.run(correr())
        if primera != []:
            fallos.append("la primera visita no deberia esperar a la fuente")
        if not segunda:
            fallos.append("la cache no se calento en segundo plano")
        elif segunda[0]["canales"][0]["channel"] != "LaLiga TV Hypermotion":
            fallos.append("el nombre no se normalizo al guardar: %s"
                          % segunda[0]["canales"][0]["channel"])
        if segunda and segunda[0].get("fecha") != dt.date(2026, 12, 12):
            fallos.append("la fecha de laliga.com no se guardo: %r"
                          % (segunda[0].get("fecha") if segunda else None))
        if cl._calentando:
            fallos.append("quedo un slug pegado en _calentando: %s"
                          % cl._calentando)
    finally:
        cl._pide = original
        cl._cache.clear(); cl._ultimo_bueno.clear(); cl._calentando.clear()
    return fallos


def prueba_confirmado_no_se_regala():
    """La regla 3 solo puede fallar en una direccion: poniendo True de mas."""
    fallos = []
    ofi = [{"channel": "Orange Fútbol 2", "url": None}]
    # Se parte de False, que es lo unico que permite detectar el fallo
    _, conf = cl.aplica([_b("SKY", "MX", "league_default")], ofi, False, ALIAS)
    if conf is not False:
        fallos.append("con un default mexicano dentro no puede confirmarse")
    _, conf = cl.aplica([_b("TUDN", "MX", "rights_estimate")], ofi, False, ALIAS)
    if conf is not False:
        fallos.append("rights_estimate tambien impide confirmar")
    # Canal oficial desconocido: debe llegar marcado como espanol igualmente
    bs, _ = cl.aplica([], [{"channel": "Canal Raro TV", "url": None}], False, {})
    if (bs[0].get("info") or {}).get("country") != "ES":
        fallos.append("un canal oficial sin alias debe quedar como espanol")
    return fallos


def prueba_liga_f_enganchada():
    """Liga F va por OTRO camino del codigo: hay que comprobar los dos.

    la-liga y segunda las procesa parse_espn_events_enriched; liga-f la
    procesa parse_sportsdb_standalone_events, porque se resuelve con
    TheSportsDB. Si el enganche solo esta en una de las dos funciones, la
    competicion que falte calienta una cache que nadie consulta y el canal
    oficial no llega nunca. Eso paso entre el 15 y el 16/12/2026.
    """
    fallos = []
    if "liga-f" not in cl.COMPETICIONES:
        fallos.append("liga-f no esta en COMPETICIONES")

    try:
        s = open("sports_api.py", encoding="utf-8").read()
    except OSError:
        return fallos + ["no puedo leer sports_api.py"]

    i_espn = s.index("async def parse_espn_events_enriched")
    i_sdb = s.index("async def parse_sportsdb_standalone_events")
    for nombre, tramo in (("parse_espn_events_enriched", s[i_espn:i_sdb]),
                          ("parse_sportsdb_standalone_events", s[i_sdb:])):
        if "parrilla_laliga" not in tramo:
            fallos.append("%s no pide la parrilla" % nombre)
        if "_aplica_laliga" not in tramo:
            fallos.append("%s no aplica los canales oficiales" % nombre)
        if tramo.count("canales_de_liga(league_slug)") != 1:
            fallos.append("%s pide la parrilla %d veces, deberia ser 1"
                          % (nombre, tramo.count("canales_de_liga(league_slug)")))
    return fallos


# Parrilla REAL de Liga F, del __NEXT_DATA__ de laliga.com el 16/12/2026.
# Fijate en que la liga NO usa marca femenina y nosotros si: ese desajuste
# dejaba la competicion entera sin emparejar.
PARRILLA_LIGA_F = [
    {"local": "Granada Club de Fútbol SAD", "visitante": "RCD Espanyol de Barcelona SAD",
     "fecha": JORNADA,
     "canales": [{"channel": "DAZN", "url": None}]},
    {"local": "Athletic Club", "visitante": "Real Madrid Club de Fútbol",
     "fecha": JORNADA,
     "canales": [{"channel": "DAZN", "url": None}]},
    {"local": "Sociedad Deportiva Eibar SAD", "visitante": "Real Sociedad de Fútbol S.A.D.",
     "fecha": JORNADA,
     "canales": [{"channel": "RTVE Play", "url": None}]},
    {"local": "Logroño United", "visitante": "Sevilla Fútbol Club SAD",
     "fecha": JORNADA,
     "canales": [{"channel": "TELEDEPORTE", "url": None}]},
    {"local": "Fútbol Club Barcelona", "visitante": "Madrid Club de Fútbol Femenino",
     "fecha": JORNADA,
     "canales": [{"channel": "3cat", "url": None}]},
    {"local": "Atlético de Madrid Femenino", "visitante": "FC Levante Badalona",
     "fecha": JORNADA,
     "canales": [{"channel": "DAZN", "url": None}]},
]


def prueba_liga_f_empareja():
    """Nuestros nombres (ESPN) contra los oficiales de Liga F."""
    fallos = []
    casos = [
        ("Athletic Club Women", "Real Madrid Femenino", "DAZN"),
        ("Eibar Women", "Real Sociedad Femenino", "RTVE Play"),
        ("Sevilla Women", "Logroño United", "TELEDEPORTE"),   # invertido
        ("Granada Women", "Espanyol Femení", "DAZN"),
        ("Atlético Madrid Femenino", "Badalona Women", "DAZN"),
    ]
    for local, visita, esperado in casos:
        r = cl.busca_canales(PARRILLA_LIGA_F, local, visita, fecha=JORNADA)
        if not r:
            fallos.append("Liga F: %s vs %s no empareja" % (local, visita))
        elif r[0]["channel"] != esperado:
            fallos.append("Liga F: %s vs %s -> %s, esperaba %s"
                          % (local, visita, r[0]["channel"], esperado))

    # El Espanyol lleva "Barcelona" en su nombre oficial: el Barsa no puede
    # casar con el por esa palabra.
    if cl._casa("Barcelona Femení", "RCD Espanyol de Barcelona SAD"):
        fallos.append("Barcelona casa con el Espanyol por la palabra barcelona")
    if not cl._casa("Barcelona Femení", "Fútbol Club Barcelona"):
        fallos.append("el Barsa femenino no casa consigo mismo")

    # Y el Real Madrid no puede casar con el Madrid CFF
    if cl._casa("Real Madrid Femenino", "Madrid Club de Fútbol Femenino"):
        fallos.append("Real Madrid casa con Madrid CFF")
    return fallos


def prueba_orden_invertido():
    """ESPN y LaLiga no siempre coinciden en quien es local.

    Caso real del 16/12/2026: nuestra fuente decia "Granada vs Castellon" y
    la liga "CD Castellon vs Granada CF", el mismo partido de la jornada 19.
    """
    fallos = []
    parrilla = [
        {"local": "CD Castellón", "visitante": "Granada Club de Fútbol SAD",
         "fecha": JORNADA,
         "canales": [{"channel": "Orange Fútbol 2", "url": None}]},
        {"local": "Club Deportivo Eldense", "visitante": "FC Andorra",
         "fecha": JORNADA,
         "canales": [{"channel": "LALIGA TV HYPERMOTION", "url": None}]},
    ]

    # Al derecho sigue funcionando
    r = cl.busca_canales(parrilla, "Castellón", "Granada", fecha=JORNADA)
    if not r or r[0]["channel"] != "Orange Fútbol 2":
        fallos.append("el orden normal dejo de funcionar")

    # Y al reves tambien, que es lo que faltaba
    r = cl.busca_canales(parrilla, "Granada", "Castellón", fecha=JORNADA)
    if not r or r[0]["channel"] != "Orange Fútbol 2":
        fallos.append("invertido no empareja: es el caso de Granada-Castellon")

    # Pero NO puede emparejar con un partido que no es
    if cl.busca_canales(parrilla, "Granada", "FC Andorra", fecha=JORNADA):
        fallos.append("empareja equipos de dos partidos distintos")
    if cl.busca_canales(parrilla, "Real Madrid", "Barcelona", fecha=JORNADA):
        fallos.append("empareja un partido que no esta en la parrilla")

    # Si el invertido tuviera dos candidatas, tampoco se asigna
    ambigua = [
        {"local": "Girona Fútbol Club SAD", "visitante": "Burgos CF",
         "fecha": JORNADA,
         "canales": [{"channel": "A", "url": None}]},
        {"local": "Girona FC", "visitante": "Burgos Club de Fútbol",
         "fecha": JORNADA,
         "canales": [{"channel": "B", "url": None}]},
    ]
    if cl.busca_canales(ambigua, "Burgos", "Girona", fecha=JORNADA):
        fallos.append("con dos candidatas invertidas deberia no asignar")
    return fallos


def prueba_fecha():
    """La parrilla de la jornada en curso NO puede pintar partidos ya jugados.

    Es el fallo mas grave que ha tenido este modulo, y estuvo en produccion.
    En una liga de ida y vuelta cada partido de esta jornada es la INVERSA
    exacta de uno ya jugado, y la regla del orden invertido emparejaba justo
    ese. Cada semana se reescribia una docena de paginas de partidos antiguos
    —indexadas— con los canales de la jornada en curso, y CONFIRMADAS.
    """
    fallos = []

    # Al derecho y en su fecha, sigue funcionando.
    r = cl.busca_canales(PARRILLA, "Cádiz", "Sabadell", fecha=JORNADA)
    if not r or r[0]["channel"] != "Orange Fútbol 2":
        fallos.append("con la fecha correcta dejo de emparejar")

    # La VUELTA, jugada en otra jornada: no puede heredar nada.
    if cl.busca_canales(PARRILLA, "Sabadell", "Cádiz",
                        fecha=dt.date(2026, 8, 30)):
        fallos.append("la vuelta ya jugada hereda los canales de esta jornada")

    # El mismo partido pero con una fecha que no es la suya.
    if cl.busca_canales(PARRILLA, "Cádiz", "Sabadell",
                        fecha=dt.date(2026, 11, 8)):
        fallos.append("empareja con una fecha que no es la del partido")

    # Sin fecha no se asigna nada. Si alguien quita el `fecha=` de un
    # enganche de sports_api.py, lo correcto es perder el canal, no
    # inventarlo.
    if cl.busca_canales(PARRILLA, "Cádiz", "Sabadell"):
        fallos.append("sin fecha sigue asignando")

    # Una entrada sin fecha legible (si laliga.com cambia el campo `date`)
    # solo vale cerca de hoy, porque la parrilla descargada es la de ahora.
    sin_fecha = [{"local": "Cádiz Club de Fútbol SAD",
                  "visitante": "Centre d’ Esports Sabadell Fútbol Club SAD",
                  "canales": [{"channel": "Orange Fútbol 2", "url": None}]}]
    hoy = dt.date(2026, 12, 16)
    if not cl.busca_canales(sin_fecha, "Cádiz", "Sabadell",
                            fecha=dt.date(2026, 12, 19), hoy=hoy):
        fallos.append("sin fecha en la parrilla deberia valer cerca de hoy")
    if cl.busca_canales(sin_fecha, "Cádiz", "Sabadell",
                        fecha=dt.date(2026, 8, 30), hoy=hoy):
        fallos.append("sin fecha en la parrilla no deberia valer meses atras")

    # Y los dos enganches de sports_api.py tienen que pasar la fecha. Si un
    # refactor se lleva el `fecha=`, el modulo deja de servir canales en
    # silencio, que es mejor que mentir pero hay que enterarse.
    try:
        fuente = open("sports_api.py", encoding="utf-8").read()
    except OSError:
        fuente = ""
    if fuente:
        import re as _re
        enganches = _re.findall(
            r"_busca_laliga\((?:[^()]|\([^()]*\))*?\)", fuente, _re.S)
        if len(enganches) != 2:
            fallos.append(
                f"esperaba 2 enganches de _busca_laliga, encontre "
                f"{len(enganches)}")
        for e in enganches:
            if "fecha=" not in e:
                fallos.append("un enganche de _busca_laliga no pasa la fecha")
    return fallos


if __name__ == "__main__":
    raise SystemExit(main())
