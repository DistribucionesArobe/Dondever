# Comprueba la colocacion de bloques manuales. No toca el codigo de AdSense:
# solo verifica DONDE se pintan y CUANTOS, que es lo unico que cambiamos.
import os, re, jinja2

D = "templates"
e = jinja2.Environment(loader=jinja2.FileSystemLoader(D), autoescape=True)
_vistos = set()
for _n in os.listdir(D):
    if _n.endswith('.html'):
        _vistos |= set(re.findall(r'\|\s*([a-zA-Z_][a-zA-Z0-9_]*)',
                                  open(os.path.join(D, _n), encoding='utf-8').read()))
for _f in _vistos:
    e.filters.setdefault(_f, lambda *a, **k: '')

fallos = []

# 1) team.html compila y el segundo bloque esta FUERA del comentario
s = open(os.path.join(D, 'team.html'), encoding='utf-8').read()
try:
    e.get_template('team.html')
except Exception as ex:
    fallos.append("team.html no compila: %s" % ex)

# El macro ad() tiene que aparecer dos veces como codigo real, no dentro de {# #}
sin_comentarios = re.sub(r'\{#.*?#\}', '', s, flags=re.S)
n = sin_comentarios.count("{{ ad(")
if n != 2:
    fallos.append("team.html pinta %d bloques, esperaba 2 (mid + bottom)" % n)

# 2) la condicion del segundo bloque sigue siendo la original
if "{% if upcoming_games or recent_results or clasicos_equipo or (stats and stats.all_stats) %}" not in sin_comentarios:
    fallos.append("team.html: la condicion del segundo bloque no es la original")

# 3) ningun bloque ANTES de la respuesta: el primer ad() va despues del <h1>
pos_h1 = sin_comentarios.find('<h1')
pos_ad = sin_comentarios.find("{{ ad(")
if pos_ad < pos_h1:
    fallos.append("team.html: hay un anuncio antes del H1")

# 4) el resto de plantillas no ha cambiado de cuenta
esperado = {'league.html': 2, 'canal.html': 2, 'index.html': 3, 'gratis_hoy.html': 2}
for nombre, cuantos in esperado.items():
    t = re.sub(r'\{#.*?#\}', '', open(os.path.join(D, nombre), encoding='utf-8').read(), flags=re.S)
    real = t.count("{{ ad(")
    if real != cuantos:
        fallos.append("%s pinta %d bloques, esperaba %d" % (nombre, real, cuantos))

# 5) nada de jinja dentro de comentarios // de JS
for nombre in sorted(os.listdir(D)):
    if not nombre.endswith('.html'):
        continue
    for i, l in enumerate(open(os.path.join(D, nombre), encoding='utf-8'), 1):
        t = l.strip()
        if t.startswith('//') and ('{{' in t or '{%' in t):
            fallos.append("%s:%d jinja dentro de comentario JS" % (nombre, i))

print("\n".join("MAL " + x for x in fallos) if fallos else "TODO BIEN")
