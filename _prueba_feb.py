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

# Un encabezado de día LARGO. Con el filtro de longitud de la primera versión
# (60 caracteres) este se descartaba y los partidos de debajo heredaban la
# fecha del bloque anterior, que es peor que no tener fecha: alimenta la regla
# de un solo lado con un dato falso.
PREVIA_LARGA = """**Sábado 12 de diciembre de 2026**:

- Innova-TSN Leganés vs Movistar Estudiantes (20:00h) | Movistar+

**Domingo 13 de diciembre de 2026 (horarios sujetos a posibles cambios)**:

- Baxi Ferrol vs Durán M. Ensino (20:00h) | Teledeporte
"""
pl = feb.parsea(PREVIA_LARGA)
ferrol = [x for x in pl if "Ferrol" in x["local"]]
comprueba("un encabezado largo se reconoce igual y NO arrastra la fecha",
          bool(ferrol) and ferrol[0]["fecha"] == dt.date(2026, 12, 13),
          str([(x["local"], x["fecha"]) for x in pl]))

# Y la prosa, que menciona el día en medio de la frase, NO es un encabezado.
pp = feb.parsea("""**Viernes 11 de diciembre de 2026**:

El choque entre el Meins Avenida y el Azulmarino será el domingo a las 12:00 horas.

- Iberolea Palencia vs Inveready Askatuak Gipuzkoa (21:00h) | BalONcesto TV
""")
comprueba("la prosa que nombra un día no cambia la fecha del bloque",
          len(pp) == 1 and pp[0]["fecha"] == dt.date(2026, 12, 11),
          str([(x["local"], x["fecha"]) for x in pp]))

# Respaldo de HTML: si la función de servidor deja de valer, se parsea el HTML
# del artículo. Viene minificado, con varios <li> en la misma línea física, y
# parsea() trabaja línea a línea: sin partir por bloques, el regex se tragaba
# el partido siguiente y lo publicaba como canal del anterior.
HTML_MINIFICADO = (
    "<ul><li>- Innova-TSN Leganés vs Movistar Estudiantes (20:00h) | "
    "Movistar+ y Siroko TV</li><li>- Baxi Ferrol vs Durán M. Ensino (20:00h) "
    "| Movistar +, Teledeporte y Siroko TV</li></ul>"
)
import re as _re
ph = feb.parsea("\n".join(
    _re.split(r"</(?:li|p|div|br|h[1-6])\s*>|<br\s*/?>", HTML_MINIFICADO,
              flags=_re.I)
))
comprueba("respaldo de HTML: salen los dos partidos, no uno",
          len(ph) == 2, str(ph))
comprueba("respaldo de HTML: el canal del primero no se come al segundo",
          bool(ph) and [c["channel"] for c in ph[0]["canales"]]
          == ["Movistar Plus+", "Siroko TV"],
          str(ph[:1]))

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

# LISTA BLANCA. Esto es lo que la primera versión publicaba como canal, con el
# partido marcado como confirmado y tirando el default que era correcto.
BASURA = [
    "Por determinar",
    "Por confirmar",
    "Sin retransmisión",
    "No televisado",
    "aplazado",
    "un duelo de rivales directos por el ascenso",
    "Movistar + (solo abonados)",
]
for texto in BASURA:
    comprueba(f"basura descartada: {texto!r}",
              feb.canales_de_texto(texto) == [],
              str(feb.canales_de_texto(texto)))

# Y si UN solo trozo no se reconoce, se cae la línea entera. Publicar la mitad
# sería peor: significaría que no sabemos qué estamos leyendo pero afirmamos
# parte igual.
comprueba("un trozo desconocido tumba la línea entera",
          feb.canales_de_texto("Teledeporte (1ª parte) y Movistar +") == [],
          str(feb.canales_de_texto("Teledeporte (1ª parte) y Movistar +")))

# Una línea de prosa con "vs", una hora y un guion NO es un partido.
comprueba(
    "prosa con guion no se toma por partido",
    feb.parsea("- El Palencia vs Gipuzkoa (21:00h) - un duelo de rivales") == [],
    str(feb.parsea("- El Palencia vs Gipuzkoa (21:00h) - un duelo de rivales")),
)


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

# FILIALES. En Segunda FEB conviven primeros equipos y filiales. Sin la lista
# _FILIAL, "Estudiantes" casaba con "Movistar Estudiantes B".
FILIALES = [
    ("Estudiantes", "Movistar Estudiantes B"),
    ("Estudiantes", "Movistar Estudiantes II"),
    ("CB Gran Canaria", "Gran Canaria B"),
    ("Valencia Basket Women", "Valencia Basket B"),
]
for nuestro, suyo in FILIALES:
    comprueba(f"NO casa el filial: {nuestro} / {suyo}",
              not feb._casa(nuestro, suyo))
# Pero el filial sí casa con el filial, aunque lo escriban "B" y "II".
comprueba("el filial sí casa con el filial (B = II)",
          feb._casa("Estudiantes B", "Movistar Estudiantes II"))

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

SAB = dt.date(2026, 12, 12)
DOM = dt.date(2026, 12, 13)

c = feb.busca_canales(p1, "Albacete Basket", "Fundación CB Granada",
                      fecha=SAB)
comprueba("los dos lados casan: sale el canal",
          [x["channel"] for x in c] == ["BalONcesto TV"], str(c))

# Orden invertido DENTRO DE LA MISMA FECHA: TheSportsDB y la FEB no siempre
# coinciden en quién es local. Pasó con LaLiga en producción.
c = feb.busca_canales(p1, "Fundación CB Granada", "Albacete Basket",
                      fecha=SAB)
comprueba("orden invertido en la misma fecha: sale el canal igual",
          [x["channel"] for x in c] == ["BalONcesto TV"], str(c))

# ── LO MÁS GRAVE QUE ENCONTRÓ LA REVISIÓN ──
#
# En una liga de ida y vuelta, cada partido de la jornada en curso es la
# INVERSA exacta de uno ya jugado. Con la regla invertida y sin comprobar la
# fecha, la parrilla de esta semana se aplicaba a páginas de partidos de hace
# meses, que están indexadas, y las marcaba como confirmadas.
c = feb.busca_canales(p1, "Fundación CB Granada", "Albacete Basket",
                      fecha=dt.date(2026, 10, 4))
comprueba("la VUELTA ya jugada NO hereda los canales de esta jornada",
          c == [], str(c))

c = feb.busca_canales(p1, "Albacete Basket", "Fundación CB Granada",
                      fecha=dt.date(2026, 11, 29))
comprueba("el mismo partido con fecha de otra jornada: no se asigna",
          c == [], str(c))

c = feb.busca_canales(p1, "Albacete Basket", "Fundación CB Granada")
comprueba("sin fecha NO se asigna nada, ni con los dos lados",
          c == [], str(c))

# Segunda FEB no trae fecha en la parrilla (la FEB mete el día dentro del
# paréntesis). Ahí lo único que se puede exigir es que el partido caiga cerca
# de hoy: la previa descargada es la última publicada, así que un partido de
# hace meses no puede estar en ella.
HOY = dt.date(2026, 12, 16)
c = feb.busca_canales(ps, "CB Getafe", "IREN BCBadajoz",
                      fecha=dt.date(2026, 12, 19), hoy=HOY)
comprueba("Segunda FEB sin fecha en la parrilla: vale dentro de la ventana",
          [x["channel"] for x in c] == ["BalONcesto TV"], str(c))
c = feb.busca_canales(ps, "CB Getafe", "IREN BCBadajoz",
                      fecha=dt.date(2026, 9, 27), hoy=HOY)
comprueba("Segunda FEB: un partido de hace meses queda fuera de la ventana",
          c == [], str(c))

# EL AGUJERO QUE QUEDABA. En Segunda FEB la parrilla no trae fecha, así que
# la ventana de ±8 días era el único filtro, y la regla de un solo lado —la
# que NO se valida a sí misma— entraba por ahí. Comprobado: un partido de la
# jornada ANTERIOR, contra otro rival, heredaba el canal y quedaba confirmado.
c = feb.busca_canales(ps, "CB Getafe", "CB Toledo",
                      fecha=dt.date(2026, 12, 9), hora="19:00", hoy=HOY)
comprueba("Segunda FEB: un solo lado NO vale sin fecha en la parrilla",
          c == [], str(c))

# Y la "S" del paréntesis, que antes se capturaba y se tiraba, ahora sujeta la
# ventana: un sábado es un sábado.
comprueba("Segunda FEB: se guarda el día de la semana (S = sábado)",
          ps[0]["dia"] == 5, str(ps[0]))
c = feb.busca_canales(ps, "CB Getafe", "IREN BCBadajoz",
                      fecha=dt.date(2026, 12, 16), hora="19:00", hoy=HOY)
comprueba("Segunda FEB: un miércoles no casa con un (S-19:00h)",
          c == [], str(c))

# Regla de un solo lado: "Spar Girona" no casa con nuestro "Uni Girona CB
# Women", pero el Celta sí, y es el único partido del Celta a esa hora.
c = feb.busca_canales(p2, "Celta Baloncesto Femenino", "Uni Girona CB Women",
                      fecha=DOM, hora="12:30")
comprueba("un solo lado + fecha + hora: sale el canal",
          [x["channel"] for x in c] == ["Movistar Plus+", "Siroko TV"], str(c))

# La hora estrecha la regla: con la hora equivocada no se asigna, aunque el
# equipo case y la fecha también. La hora se parseaba y se tiraba.
c = feb.busca_canales(p2, "Celta Baloncesto Femenino", "Uni Girona CB Women",
                      fecha=DOM, hora="18:00")
comprueba("un solo lado con la hora que no cuadra: no se asigna",
          c == [], str(c))

# Sin fecha, la regla de un solo lado NO se aplica.
c = feb.busca_canales(p2, "Celta Baloncesto Femenino", "Uni Girona CB Women")
comprueba("un solo lado SIN fecha: no se asigna nada", c == [], str(c))

# Fecha equivocada: aunque el equipo case, no es ese partido.
c = feb.busca_canales(p2, "Celta Baloncesto Femenino", "Uni Girona CB Women",
                      fecha=dt.date(2026, 12, 20))
comprueba("un solo lado con fecha que no cuadra: no se asigna",
          c == [], str(c))

# Un equipo que no está en la parrilla no inventa nada.
c = feb.busca_canales(p1, "Real Madrid Baloncesto", "Baskonia", fecha=SAB)
comprueba("equipo ausente: no se asigna nada", c == [], str(c))

# Parrilla vacía (la previa no se ha publicado todavía).
c = feb.busca_canales([], "Albacete Basket", "Fundación CB Granada",
                      fecha=SAB)
comprueba("parrilla vacía: no se asigna nada", c == [], str(c))

# Cobertura: cuántos de los 8 partidos de LF Endesa conseguiríamos resolver
# con los nombres que tenemos en config.py. No es un umbral arbitrario: es la
# medida que decide si el módulo vale la pena. Con solo la regla de dos lados
# eran 2; con la de un lado, la mayoría.
# Los nombres son los de TheSportsDB, que es lo que llega de verdad al
# emparejador (strHomeTeam / strAwayTeam), no los de config.py.
#
# Son los NUEVE y los OCHO partidos reales de la jornada, cada uno con su
# fecha y su hora en España. La primera versión de esta lista metía dos
# comodines falsos —equipos jugando contra sí mismos— donde el rival era un
# equipo que no tenemos: contaban como resueltos e inflaban la métrica que
# justifica el módulo entero.
NUESTROS_LF = [
    ("Baloncesto Leganés Women", "Estudiantes Women", SAB, "20:00"),
    ("CB Avenida Women", "Baloncesto Mallorca Women", DOM, "12:00"),
    ("Gernika KESB Women", "CAB Estepona Women", DOM, "12:00"),
    ("CD Ibaeta Women", "CB Jairis Women", DOM, "12:00"),
    ("Sedis Bàsquet Women", "Basket Zaragoza Women", DOM, "12:30"),
    ("Celta Baloncesto Femenino", "Uni Girona CB Women", DOM, "12:30"),
    ("Araski AES Women", "Valencia Basket Women", DOM, "18:00"),
    ("Uni Ferrol Women", "Ensino Lugo CB Women", DOM, "20:00"),
]
resueltos = [
    (a, b) for a, b, f, h in NUESTROS_LF
    if feb.busca_canales(p2, a, b, fecha=f, hora=h)
]
print(f"  cobertura LF Endesa J.12: {len(resueltos)}/8 partidos")
comprueba("cobertura LF Endesa por encima de la mitad",
          len(resueltos) >= 5, str(resueltos))

NUESTROS_P1 = [
    ("Palencia Baloncesto", "Gipuzkoa Basket", dt.date(2026, 12, 11), "21:00"),
    ("Cordoba CB", "CB Tizona", SAB, "18:30"),
    ("Baloncesto Fuenlabrada", "Oviedo CB", SAB, "18:30"),
    ("CB Gran Canaria", "CB Bahía San Agustín", SAB, "19:00"),
    ("CD Estela", "CB Zamora", SAB, "19:00"),
    ("Albacete Basket", "Fundación CB Granada", SAB, "19:00"),
    ("CB Menorca", "Club Ourense Baloncesto", SAB, "19:30"),
    ("Caja 87 Baloncesto", "Fundación Lucentum Baloncesto", DOM, "12:30"),
    ("Palmer Basket", "Estudiantes", DOM, "17:30"),
]
res1 = [
    (a, b) for a, b, f, h in NUESTROS_P1
    if feb.busca_canales(p1, a, b, fecha=f, hora=h)
]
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

# Sin canales oficiales no se toca absolutamente nada. Se compara contra una
# copia hecha ANTES, porque aplica() devuelve el mismo objeto y `nuevos ==
# antes` sería cierto aunque hubiera mutado la lista por dentro.
antes3 = [dict(b) for b in antes]
copia3 = [dict(b) for b in antes]
nuevos3, conf3 = feb.aplica(antes3, [], False, ALIAS)
comprueba("sin oficiales no se toca nada",
          nuevos3 == copia3 and antes3 == copia3 and conf3 is False,
          str(nuevos3))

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
        # La versión anterior de esta prueba contaba peticiones tras llamar a
        # canales_de_liga con la caché fría. Eso no probaba nada: con caché
        # fría solo se lanza una tarea en segundo plano que nadie espera, así
        # que el contador no subía aunque NO hubiera caché negativa.
        # Comprobado: la aserción pasaba igual quitando la caché.
        #
        # Lo que de verdad hay que comprobar son dos cosas: que el resultado
        # vacío QUEDA en la caché, y que a partir de ahí canales_de_liga no
        # vuelve a pedir nada ni relanza el calentado.
        await feb._rellena("primera-feb", "primera-feb")
        n1 = len(llamadas)
        cacheado = "primera-feb" in feb._cache
        for _ in range(4):
            await feb.canales_de_liga("primera-feb")
        relanzado = bool(feb._calentando)
        return n1, len(llamadas), cacheado, relanzado
    finally:
        feb._pide = original
        feb._cache.clear()
        feb._ultimo_bueno.clear()
        feb._calentando.clear()


n1, n2, cacheado, relanzado = asyncio.run(_cache_negativa())
comprueba("el resultado vacío QUEDA en la caché", cacheado)
comprueba("con el vacío cacheado no se vuelve a pedir nada",
          n1 == n2, f"{n1} peticiones la primera vez, {n2} después")
comprueba("ni se relanza el calentado", not relanzado)


# ─────────────────────────────────────────────────────────────────────
print("\nDESCUBRIMIENTO DE EDICIÓN Y PREVIA")
# ─────────────────────────────────────────────────────────────────────

PORTADA = """
<a href="/lf-endesa/noticias/j-12-el-azulmarino-palma-se-contagia">cronica</a>
<a href="/lf-endesa/noticias/previa-j-12-el-irreverente-debutante">previa 12</a>
<a href="/lf-endesa/noticias/previa-j-11-el-derbi-vasco">previa 11</a>
<a href="/lf-endesa-26-27" title="Liga Femenina Endesa">edicion</a>
"""

# El enlace de archivo AL PRINCIPIO, que es el caso que de verdad importa: un
# bloque de destacados o de relacionadas que la FEB pinte antes del listado.
# Ponerlo al final, como hacía la prueba anterior, no probaba nada: con lógica
# de "la primera que aparece", un enlace al final no puede ganar nunca.
ARCHIVO_DELANTE = """
<a href="/lf-endesa/noticias/previa-j-30-playoff-del-ano-pasado">z</a>
""" + PORTADA
comprueba("un archivo de otra temporada NO gana ni puesto delante",
          feb._ultima_previa(ARCHIVO_DELANTE, "lf-endesa")
          == "previa-j-12-el-irreverente-debutante",
          feb._ultima_previa(ARCHIVO_DELANTE, "lf-endesa"))

# Y si no hay crónicas todavía (principio de temporada), no hay con qué acotar
# y se coge la primera: es lo único que se puede hacer sin inventar.
SIN_CRONICAS = (
    '<a href="/lf-endesa/noticias/previa-j-1-arranca-la-liga">a</a>'
)
comprueba("sin crónicas se coge la primera previa",
          feb._ultima_previa(SIN_CRONICAS, "lf-endesa")
          == "previa-j-1-arranca-la-liga",
          feb._ultima_previa(SIN_CRONICAS, "lf-endesa"))
comprueba("se coge la PRIMERA previa del listado (la más reciente)",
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

# Ruta junto a este archivo, no relativa al directorio desde el que se lanza:
# con ruta relativa, ejecutar la prueba desde otro sitio se saltaba estas
# comprobaciones en silencio.
from pathlib import Path as _Path

try:
    fuente = _Path(__file__).with_name("sports_api.py").read_text(
        encoding="utf-8")
except OSError as e:
    fuente = ""
    comprueba("se puede leer sports_api.py", False, str(e))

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
    # Y que el enganche pase fecha= y hora=. Sin fecha, busca_canales devuelve
    # [] siempre: un refactor que se llevara ese argumento apagaría el módulo
    # entero y ninguna prueba se enteraría. Esta comprobación existía para
    # LaLiga y faltaba aquí.
    _llamadas = re.findall(r"_busca_feb\((?:[^()]|\([^()]*\))*?\)", fuente,
                           re.S)
    comprueba("hay exactamente un enganche de _busca_feb",
              len(_llamadas) == 1, f"encontré {len(_llamadas)}")
    for _l in _llamadas:
        comprueba("el enganche de _busca_feb pasa fecha=", "fecha=" in _l)
        comprueba("el enganche de _busca_feb pasa hora=", "hora=" in _l)


# ─────────────────────────────────────────────────────────────────────
print()
if FALLOS:
    print(f"{len(FALLOS)} FALLOS: " + ", ".join(FALLOS))
    sys.exit(1)
print("todo en orden")
