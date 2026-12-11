# -*- coding: utf-8 -*-
"""
Prueba de COLOCACION de los bloques manuales de anuncios.

No toca el codigo de AdSense: comprueba donde se pintan, cuantos, y sobre
todo EN QUE CASOS. La version anterior solo contaba cuantas veces aparecia
`{{ ad(` por plantilla, y por eso no detecto el fallo del 11/12/2026: la
cuenta no cambiaba, pero la condicion que envolvia al bloque si, y dejaba
dos anuncios pegados en los partidos en vivo.

Lo que se comprueba:

  1. Todas las plantillas compilan.
  2. Cada plantilla pinta el numero de bloques esperado.
  3. Nada de publicidad ANTES de la respuesta.
  4. La CONDICION que envuelve a cada bloque se lee del fichero y se
     evalua contra escenarios con nombre. Asi, si alguien la cambia, el
     test falla con el escenario concreto que se rompe.
  5. Entre dos bloques hay siempre suficiente plantilla.

Se ejecuta con:  .venv/bin/python _prueba_anuncios.py
"""
import os
import re
import jinja2

D = "templates"


# ─────────────────────────────── utilidades ───────────────────────────────

def entorno():
    """Jinja con los filtros reales sustituidos por vacios.

    Los filtros de verdad los registra server.py al arrancar. Aqui solo
    interesa que la plantilla sea sintacticamente valida, asi que se
    registran vacios todos los nombres que aparezcan como |filtro. Sin
    esto el test confunde "falta un filtro" con "la plantilla esta rota".
    """
    e = jinja2.Environment(loader=jinja2.FileSystemLoader(D), autoescape=True)
    nombres = set()
    for n in os.listdir(D):
        if n.endswith(".html"):
            con = open(os.path.join(D, n), encoding="utf-8").read()
            nombres |= set(re.findall(r"\|\s*([a-zA-Z_][a-zA-Z0-9_]*)", con))
    for f in nombres:
        e.filters.setdefault(f, lambda *a, **k: "")
    return e


def sin_comentarios(texto):
    return re.sub(r"\{#.*?#\}", "", texto, flags=re.S)


def juego(state):
    """`game` tal y como llega de verdad: un diccionario.

    En produccion game es un dict (ver server.py), y Jinja resuelve
    game.status.state cayendo de atributo a clave. La primera version de
    este test usaba objetos hechos a mano, asi que validaba un modelo que
    no era el de produccion: un escenario realista con diccionarios
    reventaba. Evaluando con Jinja, los diccionarios funcionan.
    """
    return {"status": {"state": state}}


def condicion_de(ruta, marca):
    """Devuelve la condicion Jinja que envuelve al bloque `marca`.

    marca es el texto del ad(), por ejemplo "{{ ad('bottom') }}". Se busca
    el `{% if ... %}` inmediatamente anterior, ya fuera de comentarios.
    Si no hay ninguno pegado, devuelve None: el bloque es incondicional.
    """
    s = sin_comentarios(open(os.path.join(D, ruta), encoding="utf-8").read())
    i = s.find(marca)
    if i < 0:
        return False  # el bloque no existe
    antes = s[:i]
    # El `{% if %}` que cuenta es el ULTIMO antes del bloque, y solo si no
    # hay nada entre medias salvo espacios.
    #
    # Con re.S a proposito: las condiciones largas se escriben en varias
    # lineas, y sin re.S este regex no las encuentra, devuelve None, y None
    # significa "incondicional, siempre sale". El test pasaria a verde por
    # no saber leer la condicion, que es la peor forma de fallar.
    ultimo = None
    for m in re.finditer(r"\{%-?\s*if\s+(.+?)\s*-?%\}", antes, re.S):
        ultimo = m
    if not ultimo:
        return None
    if antes[ultimo.end():].strip():
        return None          # hay contenido en medio: el bloque no va dentro
    return ultimo.group(1)


def evalua(entorno_jinja, cond, escenario):
    """Evalua la condicion CON JINJA, no con eval() de Python.

    No es lo mismo. Jinja resuelve `x.y` cayendo a `x['y']` si no hay
    atributo, y trata lo indefinido como falso sin reventar. Python no hace
    ninguna de las dos cosas. La primera version de este test usaba eval()
    y por eso necesitaba objetos de mentira para imitar los diccionarios de
    produccion: validaba un modelo que no existe.
    """
    if cond is None:
        return True          # sin condicion, siempre se pinta
    return bool(entorno_jinja.compile_expression(cond)(**escenario))


# ─────────────────────────────── escenarios ───────────────────────────────
# Cada uno: (nombre, variables, se_espera_anuncio)

ESCENARIOS = {
    ("game.html", "{{ ad('top', max_w=650) }}"): [
        # Los tres estados sin NADA: solo 'pre' trae contenido propio
        ("beisbol POR EMPEZAR, sin datos",
         {"game": juego("pre")}, True),
        ("beisbol EN VIVO, sin datos",
         {"game": juego("in")}, False),
        ("beisbol TERMINADO, sin datos",
         {"game": juego("post")}, False),
        # Y los casos con contenido, que tambien tienen que salir
        ("futbol en vivo con forma reciente",
         {"game": juego("in"), "home_form": [1]}, True),
        ("terminado con previa editorial",
         {"game": juego("post"), "match_preview": {"tone": "x"}}, True),
        # Este es el que la primera version del arreglo perdia: un MLB o NFL
        # terminado trae box score y momios, 9 KB de contenido en medio.
        ("MLB TERMINADO con box score y momios",
         {"game": juego("post"), "odds": {"spread_home": 1},
          "summary": {"boxscore_players": [1]}}, True),
        ("terminado con solo momios",
         {"game": juego("post"), "odds": {"spread_home": 1}}, True),
        ("en vivo con proximos partidos de los equipos",
         {"game": juego("in"), "home_upcoming": [1]}, True),
        ("terminado con comparativa de estadisticas",
         {"game": juego("post"), "left_stats": {"record": "1-0"},
          "right_stats": {"record": "0-1"}}, True),
    ],
    ("league.html", "{{ ad('bottom') }}"): [
        ("liga parada, SOLO clasicos",
         {"clasicos_liga": [1]}, False),
        ("liga parada del todo",
         {}, False),
        ("liga con tabla de posiciones",
         {"standings": [1]}, True),
        ("liga con proximos partidos",
         {"upcoming_games": [1], "games": [1]}, True),
    ],
    ("team.html", "{{ ad('bottom') }}"): [
        ("equipo con SOLO clasicos",
         {"clasicos_equipo": [1]}, False),
        ("equipo sin nada, temporada parada",
         {}, False),
        ("equipo con proximos partidos",
         {"upcoming_games": [1]}, True),
        # stats llega como diccionario desde server.py, no como objeto
        ("equipo con estadisticas",
         {"stats": {"all_stats": [1]}}, True),
        ("equipo con tarjetas de posicion pero sin all_stats",
         {"stats": {"record": "10-2"}}, True),
        ("equipo NFL fuera de temporada, con avanzadas",
         {"nfl_advanced": {"record": "9-8"}}, True),
    ],
}

# Cuantos bloques pinta cada plantilla
CUANTOS = {
    "index.html": 3,
    "game.html": 3,
    "team.html": 2,
    "league.html": 2,
    "canal.html": 2,
    "gratis_hoy.html": 2,
}


# ──────────────────────────────── la prueba ────────────────────────────────

def main():
    e = entorno()
    fallos = []

    # 1. compilan
    for n in sorted(os.listdir(D)):
        if not n.endswith(".html"):
            continue
        try:
            e.get_template(n)
        except Exception as ex:
            fallos.append("%s no compila: %s" % (n, ex))

    # 2. cuantos bloques
    for n, cuantos in CUANTOS.items():
        s = sin_comentarios(open(os.path.join(D, n), encoding="utf-8").read())
        real = s.count("{{ ad(")
        if real != cuantos:
            fallos.append("%s pinta %d bloques, esperaba %d" % (n, real, cuantos))

    # 3. nada antes de la respuesta
    #
    # Si la marca deja de existir, esto fallaba EN SILENCIO: el test pasaba
    # sin comprobar nada. Ahora la ausencia de la marca es un fallo, porque
    # significa que alguien renombro la respuesta y hay que revisar esto.
    for n, respuesta in (("game.html", "D&Oacute;NDE VERLO"),
                         ("team.html", "<h1")):
        s = sin_comentarios(open(os.path.join(D, n), encoding="utf-8").read())
        i_resp, i_ad = s.find(respuesta), s.find("{{ ad(")
        if i_resp < 0:
            fallos.append("%s: no encuentro la respuesta (%r): revisar la marca"
                          % (n, respuesta))
        elif i_ad >= 0 and i_ad < i_resp:
            fallos.append("%s: hay un anuncio ANTES de la respuesta" % n)

    # 4. las condiciones, caso por caso
    for (plantilla, marca), casos in ESCENARIOS.items():
        cond = condicion_de(plantilla, marca)
        if cond is False:
            fallos.append("%s: no encuentro el bloque %s" % (plantilla, marca))
            continue
        for nombre, variables, esperado in casos:
            try:
                sale = evalua(e, cond, variables)
            except Exception as ex:
                fallos.append("%s [%s]: la condicion revienta: %s"
                              % (plantilla, nombre, ex))
                continue
            if sale != esperado:
                fallos.append("%s [%s]: %s el anuncio, y deberia %s.  cond: %s"
                              % (plantilla, nombre,
                                 "sale" if sale else "NO sale",
                                 "salir" if esperado else "no salir", cond))

    # 5. separacion entre bloques en la plantilla
    for n, minimo in (("league.html", 3000), ("game.html", 3000), ("team.html", 3000)):
        s = sin_comentarios(open(os.path.join(D, n), encoding="utf-8").read())
        pos = [m.start() for m in re.finditer(r"\{\{ ad\(", s)]
        for a, b in zip(pos, pos[1:]):
            if b - a < minimo:
                fallos.append("%s: solo %d bytes de plantilla entre dos anuncios"
                              % (n, b - a))

    # 6. en /liga/ tiene que quedar contenido INCONDICIONAL tras el anuncio
    #
    # La version anterior buscaba "Equipos de" y "Preguntas frecuentes", que
    # estan los dos dentro de un {% if %}: en el caso peor podian no salir y
    # el anuncio volveria a quedar pegado al pie, justo lo que el cambio
    # queria evitar, y el test no se enteraba. Lo que hay que exigir es un
    # bloque que se pinte SIEMPRE.
    s = sin_comentarios(open(os.path.join(D, "league.html"), encoding="utf-8").read())
    i_bot = s.find("{{ ad('bottom')")
    i_foot = s.find("<footer")
    if i_bot < 0 or i_foot < 0 or i_bot > i_foot:
        fallos.append("league.html: el segundo anuncio no esta antes del footer")
    else:
        cola = s[i_bot:i_foot]
        i_seo = cola.find('class="seo-content"')
        if i_seo < 0:
            fallos.append("league.html: tras el segundo anuncio ya no esta el "
                          "bloque incondicional seo-content; el anuncio puede "
                          "quedar pegado al pie")
        else:
            # Y que ese bloque no se haya metido dentro de un {% if %}.
            # Hay que contar el BALANCE: los {% if %} que ya estan cerrados
            # con su {% endif %} no envuelven nada. Mirar solo si aparece la
            # palabra "if" da un falso positivo garantizado.
            tramo = cola[:i_seo]
            abiertos = (len(re.findall(r"\{%-?\s*if\s", tramo))
                        - len(re.findall(r"\{%-?\s*endif\s*-?%\}", tramo)))
            if abiertos > 0:
                fallos.append("league.html: seo-content ha quedado dentro de %d "
                              "{%% if %%} sin cerrar: ya no garantiza contenido "
                              "tras el anuncio" % abiertos)

    # 7. jinja dentro de comentarios de JavaScript (ya tumbo la portada una vez)
    for n in sorted(os.listdir(D)):
        if not n.endswith(".html"):
            continue
        for i, l in enumerate(open(os.path.join(D, n), encoding="utf-8"), 1):
            t = l.strip()
            if t.startswith("//") and ("{{" in t or "{%" in t):
                fallos.append("%s:%d jinja dentro de comentario JS" % (n, i))

    print("\n".join("MAL " + x for x in fallos) if fallos else "TODO BIEN")
    return 1 if fallos else 0


if __name__ == "__main__":
    raise SystemExit(main())
