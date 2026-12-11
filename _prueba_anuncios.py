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


class Estado(object):
    """Imita `game.status`, que en la plantilla se lee como game.status.state."""
    def __init__(self, state):
        self.state = state


class Juego(dict):
    """`game` se usa como game.status.state y como game.broadcasts."""
    def __init__(self, state):
        dict.__init__(self)
        self.status = Estado(state)


class Ausente(object):
    """Variable que no existe: falsa, y cualquier atributo suyo tambien.

    Jinja trata lo indefinido como falso; esto lo reproduce para que
    `stats.all_stats` no reviente cuando stats no existe.
    """
    def __bool__(self):
        return False
    __nonzero__ = __bool__

    def __getattr__(self, _):
        return self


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
    # hay nada entre medias salvo espacios. Buscarlo sin re.S y quedandose
    # con el ultimo evita que el regex se trague medio fichero, que es lo
    # que hacia la primera version de este test.
    ultimo = None
    for m in re.finditer(r"\{%-?\s*if\s+(.+?)\s*-?%\}", antes):
        ultimo = m
    if not ultimo:
        return None
    if antes[ultimo.end():].strip():
        return None          # hay contenido en medio: el bloque no va dentro
    return ultimo.group(1)


def evalua(cond, escenario):
    """Evalua una condicion Jinja simple con el escenario dado."""
    if cond is None:
        return True          # sin condicion, siempre se pinta
    py = cond.replace("'", "'")
    entorno_vars = dict(escenario)
    # Cualquier nombre no definido en el escenario vale Ausente()
    for nombre in re.findall(r"[a-zA-Z_][a-zA-Z0-9_\.]*", cond):
        raiz = nombre.split(".")[0]
        if raiz in ("or", "and", "not", "None", "True", "False"):
            continue
        entorno_vars.setdefault(raiz, Ausente())
    return bool(eval(py, {"__builtins__": {}}, entorno_vars))


# ─────────────────────────────── escenarios ───────────────────────────────
# Cada uno: (nombre, variables, se_espera_anuncio)

ESCENARIOS = {
    ("game.html", "{{ ad('top', max_w=650) }}"): [
        ("beisbol POR EMPEZAR, sin datos",
         {"game": Juego("pre")}, True),
        ("beisbol EN VIVO, sin datos",
         {"game": Juego("in")}, False),
        ("beisbol TERMINADO, sin datos",
         {"game": Juego("post")}, False),
        ("futbol en vivo con forma reciente",
         {"game": Juego("in"), "home_form": [1]}, True),
        ("terminado con previa editorial",
         {"game": Juego("post"), "match_preview": {"tone": "x"}}, True),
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
        ("equipo con estadisticas",
         {"stats": type("S", (), {"all_stats": [1]})()}, True),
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
    for n, respuesta in (("game.html", "D&Oacute;NDE VERLO"),
                         ("team.html", "<h1")):
        s = sin_comentarios(open(os.path.join(D, n), encoding="utf-8").read())
        i_resp, i_ad = s.find(respuesta), s.find("{{ ad(")
        if i_ad >= 0 and i_resp >= 0 and i_ad < i_resp:
            fallos.append("%s: hay un anuncio ANTES de la respuesta" % n)

    # 4. las condiciones, caso por caso
    for (plantilla, marca), casos in ESCENARIOS.items():
        cond = condicion_de(plantilla, marca)
        if cond is False:
            fallos.append("%s: no encuentro el bloque %s" % (plantilla, marca))
            continue
        for nombre, variables, esperado in casos:
            try:
                sale = evalua(cond, variables)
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

    # 6. en /liga/ tiene que quedar contenido DESPUES del segundo anuncio
    s = sin_comentarios(open(os.path.join(D, "league.html"), encoding="utf-8").read())
    i_bot = s.find("{{ ad('bottom')")
    i_foot = s.find("<footer")
    if i_bot < 0 or i_foot < 0 or i_bot > i_foot:
        fallos.append("league.html: el segundo anuncio no esta antes del footer")
    else:
        cola = s[i_bot:i_foot]
        for necesario in ("Equipos de", "Preguntas frecuentes"):
            if necesario not in cola:
                fallos.append("league.html: tras el segundo anuncio falta: %s" % necesario)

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
