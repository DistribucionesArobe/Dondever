"""Pruebas de canales_feb.py. Datos reales, capturados el 16/12/2026.

Se ejecuta con:  .venv/bin/python _prueba_feb.py

Lo que se prueba, y por qué cada cosa:

  · El parseo de las previas REALES de Primera FEB (J.11) y LF Endesa (J.12),
    tal cual las escribe la FEB, con todas sus inconsistencias.
  · Los falsos positivos de emparejamiento, que son el único fallo grave
    posible: publicar el canal de otro partido como si fuera de este.
  · Que channels_confirmed no se regala si queda un canal inventado dentro.
  · Que el lector no bloquea el render.
  · Que el enganche sigue existiendo en sports_api.py. Esta prueba parece
    tonta hasta que un refactor se lo lleva por delante en silencio, que es
    justo lo que pasó con Liga F.
"""

import asyncio
import datetime as dt
import re
import sys

import canales_feb as feb


FALLOS = []


def comprueba(nombre, ok, detalle=""):
    if ok:
        print(f"  ok   {nombre}")
    else:
        print(f"  FALLA {nombre}  {detalle}")
        FALLOS.append(nombre)


# ─────────────────────────────────────────────────────────────────────
# Cuerpos reales. Copiados literalmente de la respuesta de la FEB, con los
# espacios sobrantes y los errores de tecleo que trae de origen.
# ─────────────────────────────────────────────────────────────────────

PREVIA_PRIMERA_J11 = """**ÁREA DE COMUNICACIÓN FEB**

Regresa la Primera FEB a las pistas en la noche de este viernes y lo hace
desde el Pabellón Municipal de Palencia. El choque será el domingo a las
12:00 horas, con el Insolac Caja87 recibiendo al HLA Alicante.

**PRIMERA FEB - JORNADA 11:**

**Viernes 11 de diciembre de 2026:**

- Iberolea Palencia vs Inveready Askatuak Gipuzkoa (21:00h) | BalONcesto TV

**Sábado 12 de diciembre de 2026**:

- Cajasol Coto Córdoba vs Grupo Ureta Tizona (18:30h) | BalONcesto TV
- Partizán de Fuenlabrada vs Alimerka Oviedo (18:30h) | BalONcesto TV
- Cajasiete Gran Canaria vs Fibwi Mallorca Palma (19:00h)* | BalONcesto TV
- Grupo Alega Cantabria vs Caja Rural Zamora (19:00h) | BalONcesto TV
- Bueno Arenas Albacete vs Covirán Granada (19:00) | BalONcesto TV
- Talis Menorca vs Club Ourense Baloncesto (19:30h) | BalONcesto TV

**Domingo 13 de diciembre de 2026**:

- Insolac Caja87 vs HLA Alicante (12:30h) | BalONcesto TV
- Palmer Basket Mallorca vs Movistar Estudiantes (17:30h) | BalONCestoTV
"""

PREVIA_LF_J12 = """**ÁREA DE COMUNICACIÓN FEB**

El debutante Azulmarino Mallorca Palma ya tiene su plaza para la Copa de la
Reina. El nuevo reto será visitar la histórica cancha del Würzburg para
medirse a otro histórico, el Meins Avenida (domingo 12:00 h).

**TV**: [Sigue la jornada en Teledeporte, Movistar+ y Siroko TV](https://www.feb.es/x.aspx)

**Sábado 12 de diciembre de 2026**:

- Innova-TSN Leganés vs Movistar Estudiantes (20:00h) | Movistar+ y Siroko TV

**Domingo 13 de diciembre de 2026**:

- Meins Avenida vs AzulMarino Palma (12:00h) | Movistar+, IB3, Siroko TV
- Inversus Gernika Bizkaia vs Impulso 360 CAB Estepona (12:00h) | Movistar +, y Siroko TV
- Mirai Euskotren vs Hozono Global Jairis (12:00h) | Movistar +
- Cadí La Seu vs Casademont Zaragoza (12:30h) | Movistar +, Aragón TV y Siroko TV
- Celta Femxa Zorka vs Spar Girona (12:30h) | Movistar + y Siroko TV
- Kutxabank Araski vs Valencia Basket (18:00h) | Movistar + y Siroko TV
- Baxi Ferrol vs Durán M. Ensino (20:00h) | Movistar +, Teledeporte y Siroko TV
"""


# ─────────────────────────────────────────────────────────────────────
print("\nPARSEO DE LA PREVIA")
# ─────────────────────────────────────────────────────────────────────

p1 = feb.parsea(PREVIA_PRIMERA_J11)
comprueba("Primera FEB J.11: salen los 9 partidos",
          len(p1) == 9, f"salieron {len(p1)}")

comprueba(
    "no se cuela la prosa como partido",
    all("recibiendo" not in x["local"] for x in p1),
    str([x["local"] for x in p1]),
)

uno = [x for x in p1 if "Iberolea" in x["local"]]
comprueba("viernes 11: fecha correcta",
          bool(uno) and uno[0]["fecha"] == dt.date(2026, 12, 11),
          str(uno[:1]))

dom = [x for x in p1 if "Palmer" in x["local"]]
comprueba("domingo 13: fecha correcta",
          bool(dom) and dom[0]["fecha"] == dt.date(2026, 12, 13),
          str(dom[:1]))

# "BalONCestoTV", sin espacio, es el mismo canal. Si no se normaliza, el
# partido del Palmer sirve un canal que no existe en CHANNEL_ALIASES y llega
# sin país.
comprueba("BalONCestoTV sin espacio se normaliza",
          bool(dom) and dom[0]["canales"][0]["channel"] == "BalONcesto TV",
          str(dom[:1]))

# "(19:00)" sin la h: si el paréntesis no se parsea, esa línea se pierde
# entera y el Albacete se queda sin canal.
alb = [x for x in p1 if "Albacete" in x["local"]]
comprueba("hora sin la h (19:00) se parsea igual", len(alb) == 1, str(alb))

# "(19:00h)*" con asterisco de horario provisional.
gc = [x for x in p1 if "Gran Canaria" in x["local"]]
comprueba("hora con asterisco se parsea igual", len(gc) == 1, str(gc))

# Segunda FEB escribe el día DENTRO del paréntesis y no pone encabezados.
# Formato real de la J.11, capturado el 16/12/2026. La primera versión del
# parser perdía estas catorce líneas enteras.
PREVIA_SEGUNDA_J11 = """**SEGUNDA FEB - JORNADA 11:**

- CB Starlabs Morón vs Jaén Paraíso Interior (S-18:00h) | BalONcesto TV
- Movistar Estudiantes vs UEMC Valladolid (S-19:00h) | BalONcesto TV
- CB Getafe vs IREN BCBadajoz (S-19:00h) | BalONcesto TV
- Melilla Ciudad del Deporte vs Cáceres P. Humanidad (D-12:30h) | BalONcesto TV
- TQ-CB Prat vs Lobe Tu Provincia Huesca La Magia (S-18:00h) | BalONcesto TV
- Sol Gironès Bisbal vs Vidal Golosinas Molina (S-18:10h) | BalONcesto TV
- CB Zaragoza vs La Salud Cartagena (D-12:00h) | BalONcesto TV
"""

ps = feb.parsea(PREVIA_SEGUNDA_J11)
comprueba("Segunda FEB: el día dentro del paréntesis (S-18:00h) se parsea",
          len(ps) == 7, f"salieron {len(ps)}")
comprueba("Segunda FEB: sin encabezado de día, la fecha se queda en None",
          all(x["fecha"] is None for x in ps), str(ps[:1]))
# "TQ-CB Prat": el guion del nombre no puede confundirse con el separador de
# canal, que va después del paréntesis.
tq = [x for x in ps if x["local"].startswith("TQ-CB")]
comprueba("Segunda FEB: un guion en el nombre del equipo no rompe la línea",
          len(tq) == 1 and tq[0]["visitante"].startswith("Lobe"), str(tq))

p2 = feb.parsea(PREVIA_LF_J12)
comprueba("LF Endesa J.12: salen los 8 partidos",
          len(p2) == 8, f"salieron {len(p2)}")

# La línea "**TV**: [Sigue la jornada en Teledeporte, Movistar+ y Siroko TV]"
# NO es un partido. Si colara, habría una entrada sin equipos.
comprueba("la línea de TV general no se cuela como partido",
          all("Sigue la jornada" not in x["local"] for x in p2),
          str([x["local"] for x in p2]))


# ─────────────────────────────────────────────────────────────────────
print("\nSEPARACIÓN DE CANALES")
# ─────────────────────────────────────────────────────────────────────

CASOS = [
    ("Movistar+ y Siroko TV", ["Movistar Plus+", "Siroko TV"]),
    ("Movistar+, IB3, Siroko TV", ["Movistar Plus+", "IB3", "Siroko TV"]),
    # Coma y "y" a la vez. Es un error de tecleo de la FEB, no una variante.
    ("Movistar +, y Siroko TV", ["Movistar Plus+", "Siroko TV"]),
    ("Movistar +", ["Movistar Plus+"]),
    ("Movistar +, Aragón TV y Siroko TV",
     ["Movistar Plus+", "Aragón TV", "Siroko TV"]),
    ("Movistar +, Teledeporte y Siroko TV",
     ["Movistar Plus+", "Teledeporte", "Siroko TV"]),
    ("BalONcesto TV", ["BalONcesto TV"]),
    ("BalONCestoTV", ["BalONcesto TV"]),
]
for texto, esperado in CASOS:
    comprueba(f"canales de {texto!r}",
              feb.canales_de_texto(texto) == esperado,
              str(feb.canales_de_texto(texto)))


# ─────────────────────────────────────────────────────────────────────
print("\nFALSOS POSITIVOS DE EMPAREJAMIENTO (lo grave)")
# ─────────────────────────────────────────────────────────────────────

# Cada par: (nuestro nombre, el de la FEB). NO son el mismo equipo. Si _casa
# dijera que sí, el sitio publicaría el canal de otro partido como confirmado.
NO_SON_EL_MISMO = [
    # Los dos equipos de Palma de Mallorca de Primera FEB. Emparejar por
    # "palma" o por "mallorca" sería emparejar por ciudad.
    ("Palmer Basket", "Fibwi Mallorca Basquet Palma"),
    ("Baloncesto Mallorca Women", "Palmer Basket Mallorca Palma"),
    # Girona: dos clubes distintos con la misma ciudad.
    ("Uni Girona CB Women", "Spar Girona"),
    # Nuestro "CB Zamora" contra el Cantabria: no comparten nada, pero esta
    # entrada vigila que no se empareje por el patrocinador "Caja".
    ("CB Zamora", "Grupo Alega Cantabria"),
    # "CB Gran Canaria" contra el otro canario de la categoría.
    ("CB Gran Canaria", "Talis Menorca"),
    # Dos equipos cuyos tokens fuertes se solapan parcialmente: ninguno
    # contiene al otro, así que no casan.
    ("Gernika KESB Women", "Inversus Gernika Bizkaia"),
    ("Araski AES Women", "Kutxabank Araski"),
    ("Ensino Lugo CB Women", "Durán M. Ensino"),
    ("Uni Ferrol Women", "Baxi Ferrol"),
]
for nuestro, suyo in NO_SON_EL_MISMO:
    comprueba(f"NO casa: {nuestro} / {suyo}",
              not feb._casa(nuestro, suyo))

# Y estos SÍ lo son. Si fallan, perdemos canal, que es malo pero no mentira.
SI_SON_EL_MISMO = [
    ("Albacete Basket", "Bueno Arenas Albacete"),
    ("Baloncesto Fuenlabrada", "Partizán de Fuenlabrada"),
    ("CB Menorca", "Talis Menorca"),
    ("CB Tizona", "Grupo Ureta Tizona"),
    ("CB Zamora", "Caja Rural Zamora"),
    ("Club Ourense Baloncesto", "Club Ourense Baloncesto"),
    ("Fundación CB Granada", "Covirán Granada"),
    ("Gipuzkoa Basket", "Inveready Askatuak Gipuzkoa"),
    ("Oviedo CB", "Alimerka Oviedo"),
    ("Palencia Baloncesto", "Iberolea Palencia"),
    ("Palmer Basket", "Palmer Basket Mallorca"),
    ("CB Gran Canaria", "Cajasiete Gran Canaria"),
    ("CB Avenida Women", "Meins Avenida"),
    ("CB Jairis Women", "Hozono Global Jairis"),
    ("CAB Estepona Women", "Impulso 360 CAB Estepona"),
    ("Celta Baloncesto Femenino", "Celta Femxa Zorka"),
    ("Baloncesto Leganés Women", "Innova-TSN Leganés"),
    # Estos cuatro son los nombres QUE LLEGAN DE VERDAD, de strHomeTeam de
    # TheSportsDB, no los de config.py. Comprobados el 16/12/2026 contra
    # eventsnextleague.php?id=5486: la liga femenina nos llega como "...
    # Women", no como "... Femenino", que es como lo escribimos nosotros en
    # las páginas de equipo. El emparejamiento usa el de TheSportsDB.
    ("Valencia Basket Women", "Valencia Basket"),
    ("Estudiantes Women", "Movistar Estudiantes"),
    ("Basket Zaragoza Women", "Casademont Zaragoza"),
    ("Baloncesto Leganés Women", "Innova-TSN Leganés"),
    # Casademont Zaragoza ES el equipo femenino del Basket Zaragoza en LF
    # Endesa. Lo puse primero como falso positivo y me equivoqué yo, no el
    # código: comprobado en la clasificación de LF Endesa 2026/27. El
    # masculino lleva el mismo patrocinador, pero juega en Liga Endesa y
    # nunca aparece en esta parrilla.
    ("Basket Zaragoza Femenino", "Casademont Zaragoza"),
]
for nuestro, suyo in SI_SON_EL_MISMO:
    comprueba(f"sí casa: {nuestro} / {suyo}",
              feb._casa(nuestro, suyo))


# ─────────────────────────────────────────────────────────────────────
print("\nBÚSQUEDA DEL PARTIDO")
# ─────────────────────────────────────────────────────────────────────

c = feb.busca_canales(p1, "Albacete Basket", "Fundación CB Granada")
comprueba("los dos lados casan: sale el canal",
          [x["channel"] for x in c] == ["BalONcesto TV"], str(c))

# Orden invertido: TheSportsDB y la FEB no siempre coinciden en quién es
# local. Pasó con LaLiga en producción.
c = feb.busca_canales(p1, "Fundación CB Granada", "Albacete Basket")
comprueba("orden invertido: sale el canal igual",
          [x["channel"] for x in c] == ["BalONcesto TV"], str(c))

# Regla de un solo lado: "Spar Girona" no casa con nuestro "Uni Girona CB
# Women", pero el Celta sí, y es el único partido del Celta ese día.
c = feb.busca_canales(p2, "Celta Baloncesto Femenino", "Uni Girona CB Women",
                      fecha=dt.date(2026, 12, 13))
comprueba("un solo lado + fecha: sale el canal",
          [x["channel"] for x in c] == ["Movistar Plus+", "Siroko TV"], str(c))

# Sin fecha, la regla de un solo lado NO se aplica: no hay forma de descartar
# que la parrilla sea de otra jornada.
c = feb.busca_canales(p2, "Celta Baloncesto Femenino", "Uni Girona CB Women")
comprueba("un solo lado SIN fecha: no se asigna nada", c == [], str(c))

# Fecha equivocada: aunque el equipo case, no es ese partido.
c = feb.busca_canales(p2, "Celta Baloncesto Femenino", "Uni Girona CB Women",
                      fecha=dt.date(2026, 12, 20))
comprueba("un solo lado con fecha que no cuadra: no se asigna",
          c == [], str(c))

# Un equipo que no está en la parrilla no inventa nada.
c = feb.busca_canales(p1, "Real Madrid Baloncesto", "Baskonia")
comprueba("equipo ausente: no se asigna nada", c == [], str(c))

# Parrilla vacía (la previa no se ha publicado todavía).
c = feb.busca_canales([], "Albacete Basket", "Fundación CB Granada")
comprueba("parrilla vacía: no se asigna nada", c == [], str(c))

# Cobertura: cuántos de los 8 partidos de LF Endesa conseguiríamos resolver
# con los nombres que tenemos en config.py. No es un umbral arbitrario: es la
# medida que decide si el módulo vale la pena. Con solo la regla de dos lados
# eran 2; con la de un lado, la mayoría.
# Los nombres son los de TheSportsDB, que es lo que llega de verdad al
# emparejador (strHomeTeam / strAwayTeam), no los de config.py.
NUESTROS_LF = [
    ("Baloncesto Leganés Women", "Estudiantes Women", dt.date(2026, 12, 12)),
    ("CB Avenida Women", "Baloncesto Mallorca Women", dt.date(2026, 12, 13)),
    ("Gernika KESB Women", "CAB Estepona Women", dt.date(2026, 12, 13)),
    ("CD Ibaeta Women", "CB Jairis Women", dt.date(2026, 12, 13)),
    ("Sedis Bàsquet Women", "Basket Zaragoza Women", dt.date(2026, 12, 13)),
    ("Celta Baloncesto Femenino", "Uni Girona CB Women", dt.date(2026, 12, 13)),
    ("Araski AES Women", "Valencia Basket Women", dt.date(2026, 12, 13)),
    ("Uni Ferrol Women", "Ensino Lugo CB Women", dt.date(2026, 12, 13)),
]
resueltos = [
    (a, b) for a, b, f in NUESTROS_LF
    if feb.busca_canales(p2, a, b, fecha=f)
]
print(f"  cobertura LF Endesa J.12: {len(resueltos)}/8 partidos")
comprueba("cobertura LF Endesa por encima de la mitad",
          len(resueltos) >= 5, str(resueltos))

NUESTROS_P1 = [
    ("Palencia Baloncesto", "Gipuzkoa Basket", dt.date(2026, 12, 11)),
    ("CB Tizona", "CB Tizona", dt.date(2026, 12, 12)),
    ("Baloncesto Fuenlabrada", "Oviedo CB", dt.date(2026, 12, 12)),
    ("CB Gran Canaria", "Palmer Basket", dt.date(2026, 12, 12)),
    ("CB Zamora", "CB Zamora", dt.date(2026, 12, 12)),
    ("Albacete Basket", "Fundación CB Granada", dt.date(2026, 12, 12)),
    ("CB Menorca", "Club Ourense Baloncesto", dt.date(2026, 12, 12)),
    ("Caja 87 Baloncesto", "Fundación Lucentum Baloncesto",
     dt.date(2026, 12, 13)),
    ("Palmer Basket", "Estudiantes", dt.date(2026, 12, 13)),
]
res1 = [(a, b) for a, b, f in NUESTROS_P1 if feb.busca_canales(p1, a, b, fecha=f)]
print(f"  cobertura Primera FEB J.11: {len(res1)}/9 partidos")
comprueba("cobertura Primera FEB por encima de la mitad",
          len(res1) >= 5, str(res1))


# ─────────────────────────────────────────────────────────────────────
print("\nMEZCLA CON LO QUE YA TENÍAMOS")
# ─────────────────────────────────────────────────────────────────────

ALIAS = {
    "Movistar Plus+": {"name": "Movistar Plus+", "country": "ES",
                       "type": "cable"},
    "BalONcesto TV": {"name": "BalONcesto TV", "country": "ES",
                      "type": "streaming"},
    "Teledeporte": {"name": "Teledeporte", "country": "ES", "type": "free"},
}

antes = [
    {"channel": "DAZN Baloncesto", "source": "league_default",
     "info": {"name": "DAZN Baloncesto", "country": "ES", "type": "cable"}},
    {"channel": "ESPN Deportes", "source": "espn",
     "info": {"name": "ESPN Deportes", "country": "MX", "type": "cable"}},
]
nuevos, conf = feb.aplica(
    antes, [{"channel": "BalONcesto TV", "url": None}], False, ALIAS)
nombres = [b["channel"] for b in nuevos]
comprueba("se retira el default español", "DAZN Baloncesto" not in nombres,
          str(nombres))
comprueba("NO se toca el canal mexicano", "ESPN Deportes" in nombres,
          str(nombres))
comprueba("se añade el oficial", "BalONcesto TV" in nombres, str(nombres))
comprueba("queda confirmado", conf is True)

# El error de LF Endesa: con un default mexicano todavía dentro, el partido NO
# puede pasar por confirmado. channels_confirmed es uno solo para todo el
# partido, así que ponerlo a True estaría afirmando también el canal inventado.
antes2 = [
    {"channel": "DAZN Baloncesto", "source": "league_default",
     "info": {"name": "DAZN Baloncesto", "country": "ES", "type": "cable"}},
    {"channel": "Canal Inventado MX", "source": "rights_estimate",
     "info": {"name": "Canal Inventado MX", "country": "MX",
              "type": "cable"}},
]
_, conf2 = feb.aplica(
    antes2, [{"channel": "BalONcesto TV", "url": None}], False, ALIAS)
comprueba("NO se regala confirmado si queda un inventado",
          conf2 is False)

# Sin canales oficiales no se toca absolutamente nada.
antes3 = list(antes)
nuevos3, conf3 = feb.aplica(antes3, [], False, ALIAS)
comprueba("sin oficiales no se toca nada",
          nuevos3 == antes3 and conf3 is False)

# Un canal que no está en CHANNEL_ALIASES llega con país ES igualmente. Sin
# esto se ordena como si fuera global y no sale en las vistas por país.
nuevos4, _ = feb.aplica([], [{"channel": "Siroko TV", "url": None}],
                        False, ALIAS)
comprueba("canal desconocido llega con país ES",
          nuevos4[0]["info"]["country"] == "ES", str(nuevos4))


# ─────────────────────────────────────────────────────────────────────
print("\nEL LECTOR NO BLOQUEA")
# ─────────────────────────────────────────────────────────────────────


async def _no_bloquea():
    async def lenta(url):
        await asyncio.sleep(5)
        return ""

    original = feb._pide
    feb._pide = lenta
    feb._cache.clear()
    feb._calentando.clear()
    try:
        t0 = asyncio.get_event_loop().time()
        await feb.canales_de_liga("primera-feb")
        return asyncio.get_event_loop().time() - t0
    finally:
        feb._pide = original
        feb._cache.clear()
        feb._calentando.clear()


tardanza = asyncio.run(_no_bloquea())
comprueba(f"canales_de_liga vuelve al instante ({tardanza:.2f} s)",
          tardanza < 0.5, f"tardó {tardanza:.2f} s")

comprueba("una liga que no es nuestra devuelve vacío",
          asyncio.run(feb.canales_de_liga("nfl")) == [])


# ─────────────────────────────────────────────────────────────────────
print("\nCACHÉ NEGATIVA")
# ─────────────────────────────────────────────────────────────────────


async def _cache_negativa():
    """Una previa sin líneas de partido NO puede provocar otra petición.

    Sin esto, una semana entre jornadas son miles de peticiones a la FEB.
    """
    llamadas = []

    async def finge(url):
        llamadas.append(url)
        if url.endswith("/noticias"):
            return ('<a href="/primera-feb/noticias/previa-j-11-x">x</a>'
                    '<a href="/primera-feb-26-27">y</a>')
        return "sin ninguna linea de partido"

    original = feb._pide
    feb._pide = finge
    feb._cache.clear()
    feb._ultimo_bueno.clear()
    try:
        await feb._rellena("primera-feb", "primera-feb")
        n1 = len(llamadas)
        for _ in range(4):
            await feb.canales_de_liga("primera-feb")
        return n1, len(llamadas)
    finally:
        feb._pide = original
        feb._cache.clear()
        feb._ultimo_bueno.clear()
        feb._calentando.clear()


n1, n2 = asyncio.run(_cache_negativa())
comprueba("un resultado vacío se cachea y no se reintenta",
          n1 == n2, f"{n1} peticiones la primera vez, {n2} después")


# ─────────────────────────────────────────────────────────────────────
print("\nDESCUBRIMIENTO DE EDICIÓN Y PREVIA")
# ─────────────────────────────────────────────────────────────────────

PORTADA = """
<a href="/lf-endesa/noticias/j-12-el-azulmarino-palma-se-contagia">cronica</a>
<a href="/lf-endesa/noticias/previa-j-12-el-irreverente-debutante">previa 12</a>
<a href="/lf-endesa/noticias/previa-j-11-el-derbi-vasco">previa 11</a>
<a href="/lf-endesa-26-27" title="Liga Femenina Endesa">edicion</a>
"""
comprueba("se coge la previa de la jornada MÁS ALTA, no la primera",
          feb._ultima_previa(PORTADA, "lf-endesa")
          == "previa-j-12-el-irreverente-debutante",
          feb._ultima_previa(PORTADA, "lf-endesa"))
comprueba("la edición sale del HTML, no de un literal con la temporada",
          feb._edicion(PORTADA, "lf-endesa") == "lf-endesa-26-27",
          feb._edicion(PORTADA, "lf-endesa"))
comprueba("sin previas no se inventa un slug",
          feb._ultima_previa("<a href='/x'>y</a>", "lf-endesa") == "")


# ─────────────────────────────────────────────────────────────────────
print("\nEL ENGANCHE EN sports_api.py")
# ─────────────────────────────────────────────────────────────────────

try:
    with open("sports_api.py", encoding="utf-8") as f:
        fuente = f.read()
except OSError as e:
    fuente = ""
    print(f"  (no pude leer sports_api.py: {e})")

if fuente:
    comprueba("sports_api importa canales_feb",
              "canales_feb" in fuente)
    # Las tres ligas salen de TheSportsDB, así que el enganche va en la
    # función de standalone. Si un refactor lo mueve, esto avisa.
    bloque = fuente.split("def parse_sportsdb_standalone_events")
    comprueba("el enganche está en parse_sportsdb_standalone_events",
              len(bloque) > 1 and "canales_feb" in bloque[1])
    comprueba("se usa aplica() de canales_feb, no una copia suelta",
              re.search(r"canales_feb import .*aplica", fuente) is not None)


# ─────────────────────────────────────────────────────────────────────
print()
if FALLOS:
    print(f"{len(FALLOS)} FALLOS: " + ", ".join(FALLOS))
    sys.exit(1)
print("todo en orden")
