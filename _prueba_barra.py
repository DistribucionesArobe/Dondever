import os, re, jinja2

D = "templates"
e = jinja2.Environment(loader=jinja2.FileSystemLoader(D), autoescape=True)
# Los filtros de verdad los registra server.py; aqui solo interesa que la
# PLANTILLA sea sintacticamente valida, asi que cualquier filtro desconocido
# se resuelve a vacio. Si no, el test confunde "falta un filtro" con "la
# plantilla esta rota", que fue justo lo que paso la primera vez.
# Los filtros de verdad los registra server.py; aqui solo interesa que la
# PLANTILLA sea sintacticamente valida, asi que se registran vacios todos los
# nombres que aparezcan como |filtro en cualquier plantilla. Sin esto el test
# confunde "falta un filtro" con "la plantilla esta rota", que fue justo lo
# que paso la primera vez.
_vistos = set()
for _n in os.listdir(D):
    if _n.endswith('.html'):
        _vistos |= set(re.findall(r'\|\s*([a-zA-Z_][a-zA-Z0-9_]*)', open(os.path.join(D, _n), encoding='utf-8').read()))
for _f in _vistos:
    e.filters.setdefault(_f, lambda *a, **k: '')

fallos = []
LOGO = re.compile(r'logo-dondever|class="logo"|sticky-brand-logo|aria-label="DondeVer')

for nombre in sorted(os.listdir(D)):
    if not nombre.endswith('.html') or nombre == '_app_banner.html':
        continue
    s = open(os.path.join(D, nombre), encoding='utf-8').read()
    if '{{ app_banner() }}' not in s:
        continue
    # 1) compila
    try:
        e.get_template(nombre)
    except Exception as ex:
        fallos.append("%s NO COMPILA: %s" % (nombre, ex)); continue
    # 2) una sola llamada
    if s.count('{{ app_banner() }}') != 1:
        fallos.append("%s tiene %d llamadas" % (nombre, s.count('{{ app_banner() }}'))); continue
    # 3) el logo aparece ANTES de la barra
    pos = s.index('{{ app_banner() }}')
    cuerpo = s.index('<body>')
    antes = s[cuerpo:pos]
    if not LOGO.search(antes):
        fallos.append("%s: la barra va ANTES del logo" % nombre)
    # 4) nada de ad() entre <body> y el logo
    if '{{ ad(' in antes[:antes.find('logo-dondever') if 'logo-dondever' in antes else len(antes)]:
        fallos.append("%s: hay un anuncio antes del logo" % nombre)

# 5) el banner inferior no sale si la barra esta visible
idx = open(os.path.join(D, 'index.html'), encoding='utf-8').read()
if "getElementById('dv-appbar')" not in idx:
    fallos.append("index.html: falta la guarda del banner inferior")
if 'dv_appbar_off' not in idx:
    fallos.append("index.html: falta la clave compartida de cierre")

# 6) ningun {{ }} dentro de comentarios // de JS
for nombre in sorted(os.listdir(D)):
    if not nombre.endswith('.html'): continue
    for n, l in enumerate(open(os.path.join(D, nombre), encoding='utf-8'), 1):
        t = l.strip()
        if t.startswith('//') and ('{{' in t or '{%' in t):
            fallos.append("%s:%d jinja dentro de comentario JS" % (nombre, n))

print("\n".join("MAL " + x for x in fallos) if fallos else "TODO BIEN")
print("revisadas:", sum(1 for n in os.listdir(D) if n.endswith('.html') and '{{ app_banner() }}' in open(os.path.join(D,n),encoding='utf-8').read()))
