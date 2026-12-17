"""Pruebas del mecanismo A/B. Se ejecuta con: .venv/bin/python _prueba_ab.py

Lo que se prueba, y por qué cada cosa:

  · Que desplegarlo apagado NO CAMBIA NADA. Es la condición para poder subirlo
    a producción sin pedir permiso para el experimento.
  · Que el HTML es idéntico en las dos ramas. Si no lo fuera, la caché de
    server.py serviría la variante del primer visitante a todo el mundo, y
    además habría contenido distinto por cookie, que es cloaking.
  · Que los anuncios NO se mueven. Es la premisa entera: si el DOM publicitario
    cambia entre ramas, la diferencia de ingresos no se puede atribuir al
    diseño.
  · Que la hoja del rediseño no puede ocultar ni desplazar un anuncio.
  · Que el service worker no servirá CSS viejo a la rama nueva.
"""

import importlib
import os
import re
import sys
from pathlib import Path

AQUI = Path(__file__).parent
FALLOS = []


def comprueba(nombre, ok, detalle=""):
    print(("  ok   " if ok else "  FALLA ") + nombre + ("  " + detalle if not ok else ""))
    if not ok:
        FALLOS.append(nombre)


def con_entorno(**kw):
    """Recarga ab.py con otras variables de entorno."""
    for k, v in kw.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v
    import ab
    return importlib.reload(ab)


# ─────────────────────────────────────────────────────────────────────
print("\nAPAGADO = NO CAMBIA NADA")
# ─────────────────────────────────────────────────────────────────────

ab = con_entorno(AB_ACTIVO="0", AB_PORCENTAJE="0")
comprueba("sin experimento, el fragmento es cadena vacía", ab.fragmento() == "")
comprueba("sin experimento, no se toca GA4", ab.propiedad_ga() == "")
comprueba("sin experimento, no se carga la hoja nueva", ab.hoja_de_estilos() == "")
comprueba("los valores por defecto son apagado",
          ab.ACTIVO is False and ab.PORCENTAJE == 0)

# Un porcentaje inválido no puede reventar el arranque del servidor.
ab = con_entorno(AB_ACTIVO="1", AB_PORCENTAJE="no-es-un-numero")
comprueba("un porcentaje inválido cae a 0 en vez de lanzar", ab.PORCENTAJE == 0)
ab = con_entorno(AB_PORCENTAJE="500")
comprueba("un porcentaje fuera de rango se recorta a 100", ab.PORCENTAJE == 100)
ab = con_entorno(AB_PORCENTAJE="-20")
comprueba("un porcentaje negativo se recorta a 0", ab.PORCENTAJE == 0)


# ─────────────────────────────────────────────────────────────────────
print("\nEL FRAGMENTO QUE REPARTE")
# ─────────────────────────────────────────────────────────────────────

ab = con_entorno(AB_ACTIVO="1", AB_PORCENTAJE="10")
f = ab.fragmento()

comprueba("con el experimento encendido sí se emite", f.startswith("<script>"))
comprueba("el porcentaje llega al fragmento", "var P=10" in f)
comprueba("pinta el atributo en <html>", "data-dv-var" in f)
comprueba("deja la variante en window para GA4", "window.dvVariante" in f)
comprueba("escribe la cookie con SameSite", "samesite=lax" in f)
comprueba("la cookie dura más que el experimento",
          ("max-age=%d" % (180 * 24 * 3600)) in f)
comprueba("se puede forzar a mano con ?dv=b", "dv=([abAB])" in f)
# Y forzar también GRABA la rama. Sin esto, al pulsar el primer enlace interno
# volvías a control y encima quedabas fijado ahí: revisar la rama B exigía
# pegar ?dv=b en cada URL, y cualquiera que llegara por un enlace compartido
# contaba como b en su primer page_view y como a en todo lo demás.
comprueba("forzar la rama a mano también la persiste", "F=1" in f)
# Releer la cookie tras escribirla: si no persiste (incógnito estricto), el
# visitante se re-sortearía en CADA página y, al ser propiedad de usuario,
# su ingreso se reatribuiría entero a la última rama que le tocara.
comprueba("se comprueba que la cookie haya grabado de verdad",
          "document.cookie)" in f and "OK" in f)
comprueba("si la cookie no persiste, el visitante queda fuera de la medición",
          "window.dvVariante=OK?V:null" in f)

# Es síncrono a propósito: si fuera async o defer, la rama B vería un destello
# de la rama A antes de aplicarse, y ese destello sesga el CLS que luego
# queremos comparar entre ramas.
comprueba("el script es síncrono (sin async ni defer)",
          "async" not in f and "defer" not in f)

# Nada de red. Un fragmento que dependiera de una petición retrasaría el
# primer renderizado de TODAS las páginas del sitio.
comprueba("el fragmento no hace ninguna petición",
          not re.search(r"fetch\(|XMLHttpRequest|\.src\s*=", f))

# Todo va dentro de try/catch: un navegador con cookies bloqueadas no puede
# dejar la página sin pintar.
comprueba("el acceso a cookies va protegido", f.count("catch(e)") >= 2)

comprueba("GA4 recibe la variante como propiedad de usuario",
          "user_properties" in ab.propiedad_ga()
          and "variante" in ab.propiedad_ga())
# NO debe tener valor por defecto. La primera versión mandaba
# `window.dvVariante || "a"`, así que un visitante sin reparto grabado entraba
# a GA4 como control en vez de quedar fuera. Un usuario excluido vale mucho
# más que uno que ensucia las dos ramas.
comprueba("la variante solo se manda si el reparto quedó grabado",
          "if (window.dvVariante)" in ab.propiedad_ga()
          and '|| "a"' not in ab.propiedad_ga())

# AB_ACTIVO es el interruptor maestro y manda él solo. Antes la puerta
# preguntaba `not ACTIVO and PORCENTAJE <= 0`, así que con AB_PORCENTAJE=10
# pero sin AB_ACTIVO=1 se emitía todo —cookie al 100 %, hoja en todas las
# páginas, variante "a" en GA4— mientras el reparto mandaba a TODOS a
# control: todo el coste y cero medición.
ab_medias = con_entorno(AB_ACTIVO="0", AB_PORCENTAJE="10")
comprueba("AB_PORCENTAJE sin AB_ACTIVO no emite nada",
          ab_medias.fragmento() == "" and ab_medias.propiedad_ga() == ""
          and ab_medias.hoja_de_estilos() == "")

# Modo "solo para mí": el mecanismo está vivo pero no se sortea a nadie. Es
# el que se usa para revisar el rediseño antes de enseñárselo a nadie.
solo = con_entorno(AB_ACTIVO="1", AB_PORCENTAJE="0")
comprueba("AB_ACTIVO con porcentaje 0 SÍ emite el mecanismo",
          solo.fragmento() != "" and solo.hoja_de_estilos() != "")
comprueba("con porcentaje 0 no se sortea a nadie",
          "var P=0" in solo.fragmento()
          and "if(!V&&P>0)" in solo.fragmento())
# Y en ese modo un visitante normal no recibe cookie ni entra en la medición:
# V se queda en null, OK=0, y dvVariante queda null.
comprueba("con porcentaje 0 la cookie solo se escribe si hay rama",
          "if(F&&V)" in solo.fragmento())

ab = con_entorno(AB_ACTIVO="1", AB_PORCENTAJE="10")
f = ab.fragmento()


# ─────────────────────────────────────────────────────────────────────
print("\nEL HTML ES IDÉNTICO EN LAS DOS RAMAS")
# ─────────────────────────────────────────────────────────────────────

# El fragmento es una constante: no depende de la petición, ni de la cookie,
# ni del usuario. Por eso el HTML cacheado sirve igual para las dos ramas.
comprueba("el fragmento no depende de la petición",
          ab.fragmento() == ab.fragmento() == f)

# Y no recibe ningún argumento: si algún día alguien le pasara la petición,
# esta prueba se cae y obliga a replantear la caché.
import inspect
comprueba("fragmento() no acepta parámetros de petición",
          len(inspect.signature(ab.fragmento).parameters) == 0)
comprueba("propiedad_ga() no acepta parámetros de petición",
          len(inspect.signature(ab.propiedad_ga).parameters) == 0)

# La hoja se carga SIEMPRE, también para el control. Si solo se cargara para
# la rama B, el HTML dejaría de ser idéntico y volveríamos al problema de la
# caché.
hoja = ab.hoja_de_estilos()
comprueba("la hoja del rediseño se carga también en el control",
          hoja.startswith("<link") and "data-dv-var" not in hoja)
comprueba("la hoja va versionada para saltarse el service worker",
          "?v=" in hoja)

# Y la versión es el HASH del archivo, no un número a mano: editar v2.css y
# olvidar subir el número dejaría a cada visitante que vuelve con la hoja
# antigua durante todo el experimento, porque el service worker es
# cache-first sin revalidación.
import hashlib as _h
_css_bytes = (AQUI / "static" / "v2.css").read_bytes()
_esperado = _h.md5(_css_bytes).hexdigest()[:8]
comprueba("la versión de la hoja sale del contenido del archivo",
          f"?v={_esperado}" in hoja, hoja.strip())
# Si cambia el CSS, cambia la URL. Sin tocar nada a mano.
comprueba("la versión NO es un número fijo escrito a mano",
          f"?v={ab.VERSION_ESTATICOS}" not in hoja
          or _esperado == ab.VERSION_ESTATICOS)


# ─────────────────────────────────────────────────────────────────────
print("\nLA CACHÉ DE server.py NO SE TOCA")
# ─────────────────────────────────────────────────────────────────────

fuente = (AQUI / "server.py").read_text(encoding="utf-8")

# La clave de caché es fecha|ruta|query. Si alguien metiera la cookie o la
# variante ahí, duplicaría las entradas de un sitio que ya vigila la memoria.
m = re.search(r"key = \(_dia_mx \+ \"\|\" \+ path\n\s*\+ \(\"\?\"", fuente)
comprueba("la clave de caché sigue siendo fecha|ruta|query", m is not None)
comprueba("la variante NO entra en la clave de caché",
          not re.search(r"key = .*dv_var|key = .*variante", fuente))

comprueba("server.py inyecta el fragmento", "_ab.fragmento()" in fuente)
comprueba("server.py inyecta la hoja", "_ab.hoja_de_estilos()" in fuente)
comprueba("server.py adjunta la variante a GA4", "_variante_ga()" in fuente)

# El fragmento tiene que ir ANTES que GTM, GA4, Clarity y AdSense.
#
# La comparación se hace DENTRO del middleware que arma el snippet, no sobre
# el archivo entero: `gtag("config"` aparece también en otro sitio de
# server.py, mucho antes, y comparando posiciones globales esta prueba fallaba
# señalando un problema que no existía.
_ini = fuente.find('            snippet = ""')
_bloque = fuente[_ini:_ini + 9000] if _ini > -1 else ""
i_ab = _bloque.find("_ab.fragmento()")
i_ga = _bloque.find('gtag("config"')
i_ads = _bloque.find("adsbygoogle.js?client=")
comprueba("se localizó el bloque que arma el snippet", _ini > -1)
comprueba("el reparto va antes que GA4 y que AdSense",
          -1 < i_ab < i_ga and i_ab < i_ads,
          f"ab={i_ab} ga={i_ga} ads={i_ads}")

# Un fallo del experimento no puede dejar al sitio sin analítica ni sin
# anuncios. Las dos llamadas van envueltas.
comprueba("la inyección va dentro de try/except",
          re.search(r"try:\s*\n\s*import ab as _ab", fuente) is not None)


# ─────────────────────────────────────────────────────────────────────
print("\nLOS ANUNCIOS NO SE PUEDEN MOVER (lo más importante)")
# ─────────────────────────────────────────────────────────────────────

css = (AQUI / "static" / "v2.css").read_text(encoding="utf-8")

# Quitar comentarios antes de analizar: la cabecera del archivo NOMBRA las
# clases publicitarias justo para explicar que no se tocan, y sin esto la
# prueba se dispararía con su propia documentación.
css_real = re.sub(r"/\*.*?\*/", "", css, flags=re.S)


def _reglas(texto):
    """Devuelve [(selector, declaraciones)] de verdad, no por subcadenas.

    LA VERSIÓN ANTERIOR DE ESTE BLOQUE DABA LUZ VERDE A ROMPER EL EXPERIMENTO.
    Eran comprobaciones de subcadena vendidas como análisis de CSS, y las tres
    se saltaban con sintaxis normal:

        html[data-dv-var="b"] .main, .main { padding-top: 400px }
            -> el selector CONTIENE data-dv-var="b", así que pasaba. Pero su
               segunda mitad mete 400 px de relleno al GRUPO DE CONTROL. Eso no
               rompe el experimento: lo invierte, porque empeora el control y
               la rama B parece ganar.

        @media (max-width:600px) { .header { height:300px } }
            -> en una sola línea, el regex anterior no veía la regla interior.
               El guardia dependía del formateo, no de la semántica.

        display : none ;   /  position:absolute; top:-9999px
            -> esquivaban los seis literales que se buscaban, y lo segundo
               saca un anuncio de pantalla sin escribir "dv-ad" en ningún
               sitio.

    Este parser quita los @media quedándose con su contenido, parte por
    bloques y devuelve cada selector por separado tras expandir las comas.
    """
    # Desenvolver @media/@supports: nos interesa lo de dentro.
    t = re.sub(r"@(?:media|supports)[^{]*\{", "", texto)
    pares = []
    for sel, decl in re.findall(r"([^{}]+)\{([^{}]*)\}", t):
        sel = " ".join(sel.split())
        if not sel or sel.startswith("@"):
            continue
        for uno in sel.split(","):
            uno = uno.strip()
            if uno:
                pares.append((uno, decl))
    return pares


REGLAS = _reglas(css_real)


def _norma(decl):
    """Declaraciones sin espacios, para comparar sin que ' : ' las esquive."""
    return re.sub(r"\s+", "", decl).lower()


# 1. TODO selector, ya expandido por comas, cuelga del atributo de variante.
sueltos = [s for s, _ in REGLAS if 'data-dv-var="b"' not in s]
comprueba("ningún selector se aplica al grupo de control",
          not sueltos, str(sueltos[:3]))

# 2. Ninguna regla nombra una clase publicitaria.
PROHIBIDAS = ["dv-ad", "adsbygoogle", "google-auto-placed", "standings-compact"]
for sel in PROHIBIDAS:
    tocan = [s for s, _ in REGLAS if sel in s]
    comprueba(f"ninguna regla toca .{sel}", not tocan, str(tocan[:2]))

# 3. Ni ocultar, ni sacar de pantalla. Ocultar incumple además las políticas
#    de AdSense; sacar de pantalla con position+top negativo hace lo mismo sin
#    nombrar ninguna clase, y era el agujero más sutil de los tres.
#
# Se informa EN BLOQUE, no una línea por regla: con 40 reglas, cuatro
# aserciones cada una llenaban la pantalla de "ok" y escondían los dos fallos
# que sí había.
#
# Y `opacity:0` se busca como VALOR, no como subcadena: `opacity:0.92` —que
# es legítimo, lo uso para los partidos terminados— contiene "opacity:0" y
# disparaba un falso positivo.
OCULTAR = [("display:none", r"display:none\b"),
           ("visibility:hidden", r"visibility:hidden\b"),
           ("opacity:0", r"opacity:0(?![\d.])")]
for nombre, patron in OCULTAR:
    culpables = [sel for sel, decl in REGLAS if re.search(patron, _norma(decl))]
    comprueba(f"ninguna regla usa {nombre}", not culpables, str(culpables[:2]))

fuera = [sel for sel, decl in REGLAS
         if ("position:absolute" in _norma(decl) or "position:fixed" in _norma(decl))
         and re.search(r"(top|left|right|bottom):-\d", _norma(decl))]
comprueba("ninguna regla saca nada de pantalla", not fuera, str(fuera[:2]))

# Y nada de selectores posicionales: podrían alcanzar un contenedor de
# anuncio sin nombrarlo, que es el agujero más sutil que encontró la revisión.
posicionales = [s for s, _ in REGLAS
                if re.search(r":nth-|:first-child|:last-child|>|\*", s)]
comprueba("ningún selector es posicional", not posicionales,
          str(posicionales[:2]))
print(f"  ({len(REGLAS)} reglas revisadas)")


# ─────────────────────────────────────────────────────────────────────
print("\nDÍA Y NOCHE")
# ─────────────────────────────────────────────────────────────────────

# El sitio ya trae su interruptor: dark-mode.js pone <html data-theme>. Esta
# hoja tiene que engancharse a ESE atributo, no inventar otro, o habría dos
# sistemas de tema peleándose.
comprueba("el tema se engancha al data-theme que ya existe",
          '[data-theme="dark"]' in css_real)
comprueba("hay respaldo para antes de que corra el JavaScript",
          ':not([data-theme])' in css_real
          and "prefers-color-scheme: dark" in css)
comprueba("dark-mode.js sigue siendo quien pone el atributo",
          'setAttribute(\'data-theme\'' in
          (AQUI / "static" / "dark-mode.js").read_text(encoding="utf-8"))

# Ninguna regla puede llevar un color fijo: si lo llevara, ese color sería el
# mismo de día y de noche.
# Se excluyen los tres bloques de tokens, que son justo donde los colores
# fijos TIENEN que estar.
_TOKENS = ('html[data-dv-var="b"]', 'html[data-dv-var="b"][data-theme="dark"]',
           'html[data-dv-var="b"]:not([data-theme])')
colores_fijos = [sel for sel, decl in REGLAS
                 if sel not in _TOKENS
                 and re.search(r"#[0-9A-Fa-f]{3,8}\b|rgba?\(", decl)]
comprueba("ninguna regla lleva un color fijo (todos por token)",
          not colores_fijos, str(colores_fijos[:3]))

# Y los dos temas tienen que definir TODOS los tokens que usan las reglas.
usados = set(re.findall(r"var\((--dv2-[a-z-]+)\)", css_real))
bloques = dict(re.findall(r"(html\[data-dv-var=\"b\"\][^{]*)\{([^}]*)\}", css_real))


def _definidos(clave):
    for sel, cuerpo in bloques.items():
        if clave in sel:
            return set(re.findall(r"(--dv2-[a-z-]+)\s*:", cuerpo))
    return set()


dia = _definidos('html[data-dv-var="b"] {') or _definidos('"b"]')
noche = _definidos('[data-theme="dark"]')
# --dv2-ui y --dv2-num son tipografía, no color: se definen una vez en el
# bloque base y los dos temas los heredan. No tienen que repetirse.
_COMPARTIDOS = {"--dv2-ui", "--dv2-num"}
for nombre, tokens in (("día", dia), ("noche", noche | _COMPARTIDOS)):
    faltan = usados - tokens
    comprueba(f"el tema de {nombre} define todos los tokens que se usan",
              not faltan, str(sorted(faltan)[:4]))


def _lum(hx):
    hx = hx.lstrip("#")
    c = [int(hx[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    c = [x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]


def _contraste(a, b):
    la, lb = _lum(a), _lum(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


# Contraste MEDIDO, no estimado. El encargo pide AA, y el verde #54DA84 sobre
# blanco se queda en 2,3:1: por eso el día lleva un verde más profundo.
def _valor(cuerpo_sel, token):
    for sel, cuerpo in bloques.items():
        if sel.strip() == cuerpo_sel.strip() or (
                cuerpo_sel != 'html[data-dv-var="b"] ' and cuerpo_sel in sel):
            m = re.search(rf"{token}\s*:\s*(#[0-9A-Fa-f]{{6}})", cuerpo)
            if m:
                return m.group(1)
    return None


# La clave del día es el selector EXACTO del bloque base. Antes se buscaba
# con la llave incluida ('...{') y nunca casaba, así que las cuatro medidas
# del día se saltaban en silencio. Justo el tipo de prueba vacía que llevo
# toda la semana quitando.
for nombre, clave in (("día", 'html[data-dv-var="b"] '),
                      ("noche", '[data-theme="dark"]')):
    bg = _valor(clave, "--dv2-bg")
    for token, minimo in (("--dv2-text", 4.5), ("--dv2-muted", 4.5),
                          ("--dv2-green", 3.0), ("--dv2-live", 3.0)):
        col = _valor(clave, token)
        if not (bg and col):
            continue
        r = _contraste(col, bg)
        comprueba(f"{nombre}: {token} sobre el fondo contrasta "
                  f"{r:.1f}:1 (mínimo {minimo})",
                  r >= minimo)


# ─────────────────────────────────────────────────────────────────────
print("\nEL SERVICE WORKER NO SERVIRÁ CSS VIEJO")
# ─────────────────────────────────────────────────────────────────────

sw = (AQUI / "pwa-sw.js").read_text(encoding="utf-8")
m = re.search(r"CACHE_NAME\s*=\s*'dondever-v(\d+)'", sw)
comprueba("pwa-sw.js tiene un nombre de caché versionado", m is not None)
if m:
    comprueba("el nombre del service worker va sincronizado con ab.py",
              m.group(1) == ab.VERSION_ESTATICOS,
              f"sw=v{m.group(1)} ab=v{ab.VERSION_ESTATICOS}")

# Si esto dejara de ser cache-first, la advertencia sobraría; si sigue
# siéndolo, el nombre versionado es obligatorio.
comprueba("sigue siendo cache-first para estáticos (por eso importa)",
          "caches.match(event.request).then((cached) => cached" in sw)
comprueba("el HTML sigue siendo network-first",
          "don't cache HTML" in sw or "network-first" in sw)


# ─────────────────────────────────────────────────────────────────────
print("\nDE PUNTA A PUNTA: EL SERVIDOR SIRVE LO MISMO A LAS DOS RAMAS")
# ─────────────────────────────────────────────────────────────────────
#
# Esta es LA prueba. Todo lo anterior razona sobre el código; esta levanta el
# servidor de verdad, con bloques de anuncio configurados, y compara byte a
# byte lo que recibe cada rama.
#
# Si alguna vez falla, el experimento deja de ser válido aunque todo lo demás
# esté en verde: significaría que la caché puede servir la versión equivocada
# o que un anuncio se ha movido entre ramas.

try:
    import hashlib
    os.environ["GA_MEASUREMENT_ID"] = "G-TEST"
    os.environ["ADSENSE_PUB_ID"] = "ca-pub-0000000000000000"
    os.environ["ADSENSE_SLOTS"] = '{"top":"111","mid":"222","bottom":"333"}'
    os.environ["AB_ACTIVO"] = "1"
    os.environ["AB_PORCENTAJE"] = "50"
    import server  # noqa: E402
    from fastapi.testclient import TestClient  # noqa: E402

    # Sin "with": el lifespan arranca un scheduler que no hace falta aquí.
    cli = TestClient(server.app)
    a = cli.get("/canales", cookies={"dv_var": "a"}).text
    b = cli.get("/canales", cookies={"dv_var": "b"}).text

    pos_a = [m.start() for m in re.finditer(r'class="adsbygoogle"', a)]
    pos_b = [m.start() for m in re.finditer(r'class="adsbygoogle"', b)]

    comprueba("la página de prueba trae bloques de anuncio de verdad",
              len(pos_a) >= 2, f"solo {len(pos_a)}; la comparación sería vacía")

    # OJO CON ESTA AFIRMACIÓN, QUE ANTES ERA UNA TAUTOLOGÍA.
    #
    # Comparar la rama A con la rama B no prueba nada: `server.py` no lee
    # NINGUNA cookie, así que las dos peticiones son literalmente la misma y
    # la igualdad se cumple siempre. Se comprobó moviendo ad('top') de
    # canales.html al pie, pegado a ad('bottom') —el peor cambio posible para
    # el ingreso— y la suite seguía diciendo "todo en orden".
    #
    # Lo que sí vale es comprobar la PREMISA (el servidor ignora la cookie) y
    # medir contra una referencia fija, no contra sí mismo.
    comprueba("el HTML servido es idéntico byte a byte",
              hashlib.md5(a.encode()).hexdigest()
              == hashlib.md5(b.encode()).hexdigest())
    comprueba("y lo es porque el servidor NO lee ninguna cookie",
              not re.search(r"request\.cookies|headers\.get\(['\"]cookie", fuente),
              "si alguien lee la cookie en el servidor, la caché puede servir "
              "la rama equivocada y esto deja de ser cierto")

    # Referencia fija: qué unidades se pintan, en qué orden, y dónde cae la
    # primera. Si alguien mueve ad('top') al pie, la fracción se dispara y
    # esto falla. En móvil, que es el 88,6 % del ingreso, un bloque que cae
    # pasada la mitad del documento ya no está en el primer viewport.
    slots = re.findall(r'data-ad-slot="(\d+)"', a)
    comprueba("se pintan las unidades esperadas y en orden",
              slots == ["111", "333"], str(slots))
    # No se usa la fracción del documento: las plantillas llevan bloques
    # <style> enormes en el <head>, así que el primer anuncio cae al 80 % de
    # los bytes estando visualmente arriba del todo. La fracción medía el CSS,
    # no la maqueta.
    #
    # El invariante que sí dice algo: los dos bloques tienen que estar
    # SEPARADOS por contenido, y el primero por delante del pie. Mover
    # ad('top') al final —pegado a ad('bottom'), que es el cambio que de
    # verdad cuesta dinero— los deja adyacentes y esto falla.
    # AQUÍ NO HAY COMPROBACIÓN DE POSICIÓN, Y ES A PROPÓSITO.
    #
    # Lo intenté de tres formas y ninguna vale, así que lo digo en vez de
    # dejar una aserción que parezca cubrirlo:
    #
    #   · fracción sobre el documento: las plantillas llevan <style> enormes
    #     en el <head>, así que el primer anuncio sale al 80 % estando
    #     visualmente arriba. Medía el CSS, no la maqueta.
    #   · bytes entre un anuncio y el siguiente: el propio macro emite ~500,
    #     así que dos llamadas PEGADAS ya salen "separadas".
    #   · fracción dentro de <main>: en esta plantilla el bloque de arriba
    #     está fuera de <main>, y moviéndolo al pie la cifra pasaba de 0,59 a
    #     0,61. No distingue nada.
    #
    # Y hay una razón de fondo para no insistir: este mecanismo NO PUEDE mover
    # un anuncio. El servidor no lee la cookie (se comprueba arriba) y el CSS
    # no puede tocar las clases publicitarias ni ocultar ni desplazar nada
    # (se comprueba en el bloque anterior, ya con un parser de verdad). Lo que
    # sí puede mover un anuncio es editar una plantilla, y de eso se ocupa
    # _prueba_anuncios.py, que evalúa las condiciones Jinja reales.
    #
    # Lo que sí se afirma aquí es que las unidades pintadas y su orden no
    # cambian, que detecta que alguien borre, añada o reordene un bloque.
    comprueba("la variante sí llega al HTML", "data-dv-var" in a)
    comprueba("la hoja del rediseño sí se carga", "v2.css" in a)

    # Y apagado: ni rastro.
    import ab as _ab2
    os.environ["AB_ACTIVO"] = "0"
    os.environ["AB_PORCENTAJE"] = "0"
    importlib.reload(_ab2)
    apagado = cli.get("/canales").text
    comprueba("apagado, el HTML no menciona el experimento",
              "data-dv-var" not in apagado and "v2.css" not in apagado
              and "user_properties" not in apagado)
    # Se comparan los SLOTS en orden, no los desplazamientos en bytes: al
    # apagar el experimento desaparecen los ~560 bytes del fragmento en el
    # <head>, así que todo lo de abajo se corre hacia delante. Eso es correcto
    # y afecta igual a todo el mundo; lo que no puede cambiar es qué unidades
    # se pintan ni en qué orden.
    slots_on = re.findall(r'data-ad-slot="(\d+)"', a)
    slots_off = re.findall(r'data-ad-slot="(\d+)"', apagado)
    comprueba("apagado, se pintan las mismas unidades y en el mismo orden",
              slots_on == slots_off and len(slots_off) >= 2,
              f"encendido={slots_on} apagado={slots_off}")
except Exception as e:
    comprueba("se pudo levantar el servidor para la prueba de punta a punta",
              False, f"{type(e).__name__}: {e}")


# ─────────────────────────────────────────────────────────────────────
print()
if FALLOS:
    print(f"{len(FALLOS)} FALLOS: " + ", ".join(FALLOS))
    sys.exit(1)
print("todo en orden")
