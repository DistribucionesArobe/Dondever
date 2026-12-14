# -*- coding: utf-8 -*-
"""Prueba del emparejamiento de equipos entre nuestro sitio y laliga.com.

Lo que se prueba NO es la red: es lo unico que de verdad puede fallar en
silencio, que es cruzar "Eldense" con "Club Deportivo Eldense SAD" sin
confundirlo con otro equipo.

La parrilla de abajo es REAL, copiada del __NEXT_DATA__ de
laliga.com/laliga-hypermotion/resultados el 14/12/2026. Los nombres de
nuestro lado son los que sirve ESPN y que se ven en /liga/segunda.
"""
import canales_laliga as cl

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
    {"local": a, "visitante": b, "canales": [{"channel": c, "url": None}]}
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
FALSOS = [
    ("Albacete", "Almería", None, "local y visitante cambiados"),
    ("Real Madrid", "Barcelona", None, "equipos que no juegan esta jornada"),
    ("Granada", "Sabadell", None, "dos equipos reales que no se enfrentan"),
    ("Celta Fortuna", "Las Palmas", None, "el filial como local, al reves"),
    ("Granada", "Real Sociedad B", None, "la B sola no puede emparejar"),
]


def main():
    fallos = []

    for local, visita, esperado in NUESTROS:
        canales = cl.busca_canales(PARRILLA, local, visita)
        if not canales:
            fallos.append("NO empareja: %s vs %s" % (local, visita))
        elif canales[0]["channel"] != esperado:
            fallos.append("%s vs %s -> %s, esperaba %s"
                          % (local, visita, canales[0]["channel"], esperado))

    for local, visita, _, porque in FALSOS:
        canales = cl.busca_canales(PARRILLA, local, visita)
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


if __name__ == "__main__":
    raise SystemExit(main())
