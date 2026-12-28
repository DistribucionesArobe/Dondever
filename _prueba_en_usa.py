"""Guardas del trabajo de USA e inglés del 19/12/2026.

POR QUÉ EXISTE ESTE ARCHIVO
---------------------------
Los dos cambios de ese día salieron de Search Console, no de una corazonada,
y los dos son fáciles de deshacer sin darse cuenta al tocar otra cosa.

1. TÍTULO DE /equipo/{x}/en/estados-unidos

   Medido el 19/12/2026, USA, 28 días. Las consultas con más impresiones desde
   Estados Unidos dicen "hoy" y dicen "usa"; ninguna dice "estados unidos":

       donde ver chivas hoy en usa            624 impr ·  2 clics · pos 12,0
       leon vs cruz azul donde ver en usa     601     ·  4
       donde ver toluca hoy en usa            277     ·  2
       donde ver pachuca hoy en usa           226     ·  3
       en que canal juega toluca hoy en usa   126     ·  2

   El título decía "Dónde ver Chivas en vivo en Estados Unidos". En posición 12
   con 624 impresiones sacaba 0,2 % de CTR, cuando ahí lo normal es ~1,5 %.

   El cambio es SOLO para estados-unidos. El resto de países conserva
   "en vivo"/"en directo" porque en México, España y Venezuela esa sí es la
   forma que se busca ("ivc en vivo", "meridiano tv en vivo"). Si alguien
   generaliza el cambio a todos los países, se pierde la comparación y esta
   prueba se pone en rojo.

2. ENLACES A LAS PÁGINAS EN INGLÉS

   Las 23 páginas /en/{equipo} y las 3 de /en/baseball/ no recibían UN SOLO
   enlace interno visible: solo las tres de béisbol se enlazaban entre ellas.
   Llevaban meses con la etiqueta hreflang puesta, que no es un voto de enlace.
   Resultado medido ese día:

       /en/baseball/dominican-winter-league  1.088 impr · 12 clics · pos  9,3
       /en/phillies                          1.172     ·  0       · pos 24,5
       /en/dodgers                             762     ·  0       · pos 26,6
       /en/cowboys                             643     ·  0       · pos 30,2
       /en/yankees                             546     ·  0       · pos 30,9

Estas pruebas son estáticas a propósito: levantar el TestClient aquí tarda
minutos porque cada ruta llama a las APIs de verdad. Lo que se comprobó en vivo
el 19/12/2026, con TestClient, fue esto, y está reproducido abajo como
afirmaciones sobre el código:

    200 /liga/la-liga      enlaceEN= False  hreflangEN= False
    200 /liga/lvbp         enlaceEN= True   hreflangEN= True
    200 /liga/lidom        enlaceEN= True   hreflangEN= True
    200 /equipo/phillies   enlaceEN= True   hreflangEN= True
    200 /equipo/chivas/en/estados-unidos  "Dónde ver Chivas Guadalajara hoy en USA: canales | DondeVer"  (59)
    200 /equipo/chivas/en/espana          "Dónde ver Chivas Guadalajara en directo en España: canales | DondeVer"  (69, sin tocar)
"""

import re
import pathlib

RAIZ = pathlib.Path(__file__).parent
SERVER = (RAIZ / "server.py").read_text(encoding="utf-8")
LEAGUE = (RAIZ / "templates" / "league.html").read_text(encoding="utf-8")
TEAM = (RAIZ / "templates" / "team.html").read_text(encoding="utf-8")
WINTER_EN = (RAIZ / "templates" / "winter_league_en.html").read_text(encoding="utf-8")

fallos = []


def comprueba(nombre, condicion, detalle=""):
    if condicion:
        print(f"  OK    {nombre}")
    else:
        print(f"  FALLO {nombre}" + (f" — {detalle}" if detalle else ""))
        fallos.append(nombre)


# ── 1. El título de USA ───────────────────────────────────────────────────
print("1. Título de /equipo/{x}/en/estados-unidos")

# ── Lo que falló la primera vez, y no se puede volver a romper ───────────
#
# El 19/12/2026 escribí el título de USA en el bloque de `_es_usa` y lo di por
# bueno porque esta prueba pasaba. No valía: las ramas de "partido de hoy" y
# "próximo partido", 100 líneas más abajo, vuelven a ASIGNAR seo_title. Mi
# título sólo sobrevivía cuando el equipo no tenía ni partido hoy ni próximo,
# y ese día la Liga MX estaba en receso: por eso la prueba pasó y el cambio
# estuvo MUERTO NUEVE DÍAS en producción. Medido el 28/12/2026, ya con el
# calendario de enero publicado:
#
#   "Chivas Guadalajara vs Tijuana en Estados Unidos: Sábado 9 de enero
#    10:00 PM en FOX | Dónde ver"                        94 caracteres
#
# Por eso ahora hay un guardia AL FINAL de la función, después de todas las
# ramas, y por eso esta prueba comprueba el guardia y no sólo el bloque.
comprueba(
    "el título de USA dice 'en USA', no 'en Estados Unidos'",
    'f"Dónde ver {_tshort} en USA"' in SERVER,
    "sin esa frase el título deja de casar con la consulta real")

comprueba(
    "existe el guardia final, después de todas las ramas",
    "if _es_usa and len(seo_title) > 60:" in SERVER,
    "sin él, las ramas de hoy/próximo partido pisan el título y el cambio "
    "queda muerto, como estuvo del 19 al 28 de diciembre")

comprueba(
    "el guardia va justo antes de devolver la plantilla",
    SERVER.index("if _es_usa and len(seo_title) > 60:")
    < SERVER.index('return templates.TemplateResponse(request, "team_country.html"'),
    "tiene que ser lo último que toca seo_title")

comprueba(
    "no queda ninguna asignación de seo_title DESPUÉS del guardia",
    "seo_title" not in SERVER[
        SERVER.index("if _es_usa and len(seo_title) > 60:") + 40:
        SERVER.index('return templates.TemplateResponse(request, "team_country.html"')
    ].replace("seo_title = _base_usa + _cola", "").replace("len(seo_title)", ""),
    "si alguien mete otra rama por debajo, el guardia vuelve a ser inútil")

# ── "hoy" sólo si de verdad juega hoy ────────────────────────────────────
comprueba(
    "'hoy' está condicionado a today_g",
    '_hoy_txt = " hoy" if today_g else ""' in SERVER,
    "meter 'hoy' siempre casa mejor la consulta pero miente: con el próximo "
    "partido el 9 de enero, el título prometería algo que la página no cumple")

comprueba(
    "el bloque de arriba ya no dice 'hoy' suelto",
    'f"Dónde ver {_tshort} hoy en USA"' not in SERVER,
    "ese bloque es el que sobrevive cuando NO hay partido: ahí 'hoy' es falso")

comprueba(
    "la descripción de USA tampoco afirma 'hoy' sin partido",
    "¿Dónde ver a {team_name} hoy en USA?" not in SERVER)

comprueba(
    "el país corto sólo se usa en el título, no en el H1",
    '_cname_t = "USA" if _es_usa else cname' in SERVER
    and 'seo_h1 = f"Dónde ver {team_name} {_vivo} en {cname}' in SERVER,
    "en el H1 se lee mejor el país completo")

comprueba(
    "la rama de USA está condicionada a country_slug",
    '_es_usa = country_slug == "estados-unidos"' in SERVER,
    "si se quita la condición, el cambio se aplica a todos los países y se "
    "pierde la comparación")

comprueba(
    "los demás países conservan 'en vivo'/'en directo'",
    'seo_title = f"Dónde ver {_tshort} {_vivo} en {cname}: canales | DondeVer"' in SERVER,
    "la rama del else desapareció")

comprueba(
    "el H1 sigue diciendo el país completo, no 'USA'",
    'seo_h1 = f"Dónde ver {team_name} {_vivo} en {cname}' in SERVER,
    "'USA' sirve para casar la consulta en el título; en la página se lee peor")

comprueba(
    "la descripción de USA empieza respondiendo",
    '¿Dónde ver a {team_name} en USA?' in SERVER)


# ── 2. El título no se pasa de 60 caracteres ─────────────────────────────
print("\n2. Longitud del título de USA (Google corta cerca de 60)")

# Misma lista de colas que usa server.py, de más larga a más corta.
COLAS = (": canales y horario | DondeVer", ": canales | DondeVer", ": canales", "")

comprueba(
    "server.py recorta por colas, no de golpe",
    SERVER.count('for _cola in (": canales y horario | DondeVer", ": canales | DondeVer",') >= 2,
    "sin el recorte, 'Navegantes del Magallanes' da un título de 76 caracteres")


def titulo_usa(nombre_corto, juega_hoy=False):
    base = f"Dónde ver {nombre_corto}{' hoy' if juega_hoy else ''} en USA"
    for cola in COLAS:
        t = base + cola
        if len(t) <= 60:
            return t
    return base


# Nombres reales: los cortos que traen el tráfico de USA y los largos que
# rompían el límite. 'Navegantes del Magallanes' es el peor caso del sitio.
for nombre in ["Chivas", "Chivas Guadalajara", "Cruz Azul", "Toluca", "Pachuca",
               "León", "Monterrey", "Dodgers", "Yankees", "Tigres UANL",
               "Leones del Caracas", "Navegantes del Magallanes",
               "Atlético de San Luis", "Águilas Cibaeñas"]:
    for _hoy in (False, True):
        t = titulo_usa(nombre, _hoy)
        _et = "con partido hoy" if _hoy else "sin partido hoy"
        comprueba(f"«{nombre}» {_et} → {len(t)} car.", len(t) <= 60, t)
        comprueba(f"«{nombre}» {_et} conserva 'en USA'", "en USA" in t, t)


# ── 3. Enlaces a las páginas en inglés ───────────────────────────────────
print("\n3. Enlaces internos a /en/")

comprueba(
    "la ruta de liga calcula pagina_en",
    '"pagina_en": next(' in SERVER and 'if c["liga"] == league_slug' in SERVER)

# ── Sobre cómo están escritas estas aserciones ───────────────────────────
#
# El primer intento comprobaba `"{% if pagina_en %}" in LEAGUE` y
# `'href="{{ en_alt }}"' in TEAM`. Las dos pasaban SIEMPRE, porque esas mismas
# cadenas están en el <head> en las etiquetas hreflang. Mutantes probados el
# 19/12/2026 que NO ponían la prueba en rojo:
#
#   m1  borrar el {% if %} que envuelve el enlace de liga   → seguía en verde
#   m3  cambiar el href del enlace visible por "#"          → seguía en verde
#
# Es exactamente el error que ya había aparecido en _prueba_enlaces.py: una
# aserción que se cumple por otro motivo no comprueba nada. Ahora se localiza
# el enlace concreto por su posición y se mira su entorno.

def _guardado_por(texto, ancla, guarda, ventana=600):
    """¿El trozo `ancla` está envuelto por `guarda` ... {% endif %}?

    Mira hacia atrás desde el ancla: tiene que aparecer la guarda y NO puede
    haber un {% endif %} entre medias (que la cerraría antes de llegar).
    """
    if ancla not in texto:
        return False
    i = texto.index(ancla)
    previo = texto[max(0, i - ventana):i]
    if guarda not in previo:
        return False
    return "{% endif %}" not in previo[previo.rindex(guarda):]


_ANCLA_LIGA = 'href="/en/baseball/{{ pagina_en }}"'

comprueba(
    "el enlace de liga existe",
    _ANCLA_LIGA in LEAGUE)

comprueba(
    "el enlace de liga está envuelto por {% if pagina_en %}",
    _guardado_por(LEAGUE, _ANCLA_LIGA, "{% if pagina_en %}"),
    "sin el if, una liga sin página en inglés enlazaría a /en/baseball/None")

comprueba(
    "el enlace de liga está DENTRO de <main>",
    _ANCLA_LIGA in LEAGUE and LEAGUE.index(_ANCLA_LIGA) < LEAGUE.index("</main>"),
    "fuera de <main> cuenta menos como enlace de contenido")

comprueba(
    "el enlace de liga va ANTES del anuncio de 'mid'",
    _ANCLA_LIGA in LEAGUE and LEAGUE.index(_ANCLA_LIGA) < LEAGUE.index("ad('mid'"),
    "si queda después, empuja el anuncio hacia abajo")

comprueba(
    "league.html declara el hreflang en",
    '<link rel="alternate" hreflang="en" href="{{ app_url }}/en/baseball/{{ pagina_en }}">' in LEAGUE)

comprueba(
    "la página en inglés enlaza de vuelta al español",
    'href="{{ cfg.es_url }}"' in WINTER_EN,
    "hreflang sólo cuenta si el par es recíproco")

# El ancla tiene que ser algo que SÓLO exista en el enlace visible. Las
# etiquetas del <head> son `<link rel="alternate" hreflang="en" href="{{ en_alt }}">`:
# comparten el href, así que el href solo no sirve de ancla. El atributo
# `title=` en inglés sí es exclusivo del <a> del cuerpo.
_ANCLA_TEAM = '<a href="{{ en_alt }}" hreflang="en" title="{{ team_name }} TV schedule in English"'

comprueba(
    "team.html pinta un enlace VISIBLE a /en/, no sólo el hreflang",
    _ANCLA_TEAM in TEAM,
    "el hreflang del <head> llevaba meses puesto y las páginas seguían en "
    "posición 24-31; un <link> no es un voto de enlace")

comprueba(
    "el enlace visible está dentro del cuerpo, no del <head>",
    _ANCLA_TEAM in TEAM and TEAM.index(_ANCLA_TEAM) > TEAM.index("</head>"))

comprueba(
    "ese enlace está envuelto por {% if en_alt %}",
    _guardado_por(TEAM, _ANCLA_TEAM, "{% if en_alt %}"),
    "sin el if, 400 equipos enlazarían a /en/<slug> y casi todos dan 404")

comprueba(
    "en_alt se calcula contra EN_TEAMS",
    '"en_alt": f"{APP_URL}/en/{team_slug}" if team_slug in EN_TEAMS else ""' in SERVER)

# Todos los slugs de EN_TEAMS tienen que sobrevivir a _en_team_list(), que es
# lo que la ruta /en/{team_slug} usa para decidir si sirve o devuelve 404.
# Comprobado el 19/12/2026: los 23 sirven. Si alguien añade un slug a EN_TEAMS
# que no esté en POPULAR_TEAMS, el enlace visible apunta a un 404.
_m = re.search(r"EN_TEAMS = \[(.*?)\]", SERVER, re.S)
_en_teams = re.findall(r'"([a-z0-9\-]+)"', _m.group(1)) if _m else []
comprueba("EN_TEAMS se lee del código", len(_en_teams) >= 20, f"{len(_en_teams)} slugs")

try:
    import importlib.util
    _spec = importlib.util.spec_from_file_location("_cfg_prueba", RAIZ / "config.py")
    _cfg = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(_cfg)
    _OK = {"MLB", "NFL", "NBA", "NHL", "WNBA"}
    _rotos = [s for s in _en_teams
              if not (_cfg.POPULAR_TEAMS.get(s)
                      and _cfg.POPULAR_TEAMS[s].get("league") in _OK)]
    comprueba("ningún slug de EN_TEAMS apunta a un 404", not _rotos, str(_rotos))
except Exception as e:  # pragma: no cover
    print(f"  AVISO no se pudo cargar config.py: {type(e).__name__}: {e}")


print()
if fallos:
    print(f"RESULTADO: {len(fallos)} FALLO(S)")
    for f in fallos:
        print(f"  · {f}")
    raise SystemExit(1)
print("RESULTADO: todo OK")
