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
comprueba("se puede forzar a mano con ?dv=b", "dv=(a|b)" in f)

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
comprueba("la propiedad de GA4 tiene valor por defecto si algo falló",
          'window.dvVariante || "a"' in ab.propiedad_ga())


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

PROHIBIDAS = ["dv-ad", "adsbygoogle", "google-auto-placed", "standings-compact"]
for sel in PROHIBIDAS:
    comprueba(f"la hoja del rediseño no toca .{sel}",
              sel not in css_real,
              "aparece en una regla, no solo en un comentario")

# Ni ocultar nada: además de falsear la medida, incumple las políticas.
for prop in ["display:none", "display: none", "visibility:hidden",
             "visibility: hidden", "opacity:0", "opacity: 0"]:
    comprueba(f"la hoja no usa {prop}", prop not in css_real)

# Toda regla cuelga del atributo de variante. Una regla suelta afectaría
# también al grupo de control y el experimento dejaría de comparar nada.
selectores = re.findall(r"(^|\})\s*([^{}@/]+)\{", css_real, re.M)
sueltos = [s.strip() for _, s in selectores
           if s.strip() and 'data-dv-var="b"' not in s]
comprueba("ninguna regla se aplica al grupo de control",
          not sueltos, str(sueltos[:3]))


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
    comprueba("los anuncios están en la MISMA posición en las dos ramas",
              pos_a == pos_b, f"A={pos_a} B={pos_b}")
    comprueba("el HTML servido es idéntico byte a byte",
              hashlib.md5(a.encode()).hexdigest()
              == hashlib.md5(b.encode()).hexdigest())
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
