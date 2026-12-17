"""Reparto A/B para el rediseño. Todo ocurre en el cliente, y es a propósito.

POR QUÉ EXISTE
--------------
El rediseño no se puede aprobar mirándolo. El 67,7 % del ingreso sale de dos
formatos —ancla automático 36,3 % y display manual 31,5 %— cuya posición la
decide Google a partir de la maquetación. Un rediseño mueve esa maquetación sin
tocar un identificador, así que la única forma honesta de saber si gana o pierde
dinero es servir las dos versiones a la vez y comparar.

Y ya sabemos lo que pasa cuando se compara por periodos en vez de en paralelo:
el 14/12/2026 un cambio bajó el RPM de página de 47,67 a 19,38 en un lunes
contra lunes, y el 23/11/2026 la medición mintió por un motivo estructural, con
una brecha del 24 % en tráfico contra el 49 % en ingresos.

POR QUÉ EL REPARTO ES DE CLIENTE Y NO DE SERVIDOR
-------------------------------------------------
Esta es LA decisión del módulo, y la impone la caché que ya existe.

`HTMLCacheMiddleware` (server.py:940) guarda el HTML renderizado con la clave
`fecha_mx | ruta | query`. NO entra la cookie. Si el servidor decidiera la
variante y pintara HTML distinto, pasaría esto:

    el primer visitante del día define la variante
    -> su HTML se cachea
    -> durante el TTL, TODOS reciben esa versión, sean del grupo que sean

Es decir: el experimento mediría ruido. Meter la variante en la clave lo
arreglaría, pero duplica las entradas de caché de un sitio que ya vigila la
memoria con `memoria.py`, y además multiplica por dos el trabajo de Googlebot.

Con el reparto en el cliente el HTML servido es **idéntico byte a byte** para
las dos variantes. Eso trae tres cosas que no son un detalle:

  1. La caché sigue funcionando exactamente igual. Cero cambios en server.py
     más allá de inyectar este fragmento.
  2. El SEO no corre ningún riesgo: Googlebot recibe el mismo HTML que hoy.
     No hay cloaking, no hay contenido distinto por cookie, no hay URLs nuevas.
  3. **El DOM de los anuncios es el mismo en las dos ramas.** Los bloques
     `<ins class="adsbygoogle">` están en la misma posición del documento en A
     y en B. Si el ingreso cambia, es por el diseño, no porque se haya movido
     un hueco. Sin esta propiedad el experimento no probaría lo que dice
     probar.

La contrapartida, y hay que decirla: el rediseño tiene que poder expresarse
como CSS sobre el MISMO marcado. Colores, espaciados, tipografías, alturas y
reordenaciones con `order` de flex/grid, sí. Mover una sección a otro sitio del
documento, no. Es una restricción fuerte y es deliberada: lo que no cabe en CSS
es justo lo que movería los anuncios.

CÓMO SE ACTIVA
--------------
Dos variables de entorno, y las dos vienen apagadas:

    AB_ACTIVO=0        1 para repartir. Apagado, todo el mundo es control.
    AB_PORCENTAJE=0    % que ve el rediseño. Se empieza en 10.

Con los valores por defecto, desplegar esto NO CAMBIA NADA: no se pinta un
atributo distinto, no se escribe una cookie, no se ve otra cosa. Eso es
intencionado, para que el despliegue del mecanismo y el del experimento sean
dos decisiones separadas.

Para probar a mano, sin esperar al sorteo: `?dv=b` en cualquier URL.

QUÉ SE MIDE
-----------
La variante se envía a GA4 como propiedad de USUARIO, no de sesión: GA4 no
admite dimensiones de ámbito de sesión, y además un visitante tiene que ver
siempre la misma versión o el experimento no significa nada.

Hace falta crear en GA4 una dimensión personalizada de ámbito usuario con el
parámetro `variante`. Sin ella el dato se envía pero no se puede segmentar.

El ingreso publicitario ya llega a GA4: la vinculación con AdSense existe desde
el 05/11/2026 y cuadra (1.801,89 en GA4 contra 1,84 mil MXN en AdSense para el
19 nov - 16 dic). O sea que ingreso por sesión y por variante es consultable en
cuanto exista la dimensión.
"""

import os

# Apagado por defecto. Ver la cabecera: desplegar esto no debe cambiar nada.
ACTIVO = os.getenv("AB_ACTIVO", "0") == "1"

# Porcentaje que entra en la variante nueva. Se empieza en 10 y solo se sube a
# 50 si no aparece ningún problema técnico.
try:
    PORCENTAJE = max(0, min(100, int(os.getenv("AB_PORCENTAJE", "0"))))
except ValueError:
    PORCENTAJE = 0

COOKIE = "dv_var"

# Seis meses. Tiene que durar más que el experimento: si a un visitante se le
# caduca la cookie a mitad y cambia de rama, sus sesiones quedan repartidas
# entre las dos y contaminan las dos medias.
DURACION = 180 * 24 * 3600

# Versión de la caché del service worker. pwa-sw.js sirve los estáticos con
# estrategia cache-first, así que un visitante que vuelve se queda con los
# archivos viejos hasta que este nombre cambia. En un A/B eso es fatal: la
# rama B recibiría el CSS de la rama A.
VERSION_ESTATICOS = "3"


def _huella() -> str:
    """Hash del contenido de v2.css, para la URL de la hoja.

    Antes esto era VERSION_ESTATICOS a mano, con una regla escrita de «subir
    el número en cada despliegue que toque static/». Esa regla se iba a
    olvidar en la primera tarde de la Fase 3, y olvidarla deja a cada
    visitante que vuelve con la hoja ANTIGUA durante todo el experimento,
    porque la estrategia es cache-first sin revalidación.

    Con el hash del contenido, la URL cambia sola en cuanto cambia el
    archivo. Si no se puede leer, se cae a la versión manual: perder la
    invalidación automática es malo, no arrancar es peor.
    """
    try:
        import hashlib
        import pathlib
        ruta = pathlib.Path(__file__).with_name("static") / "v2.css"
        return hashlib.md5(ruta.read_bytes()).hexdigest()[:8]
    except Exception:
        return VERSION_ESTATICOS


def hay_experimento() -> bool:
    """¿Se emite el mecanismo?

    AB_ACTIVO es el interruptor maestro y manda él solo. AB_PORCENTAJE decide
    únicamente a cuánta gente se le asigna la rama nueva por sorteo. De ahí
    salen TRES modos, y el de en medio es el que se usa para revisar:

        AB_ACTIVO=0                    nada. No se emite ni un byte.
        AB_ACTIVO=1  AB_PORCENTAJE=0   solo se ve con ?dv=b. A nadie se le
                                       sortea, no se escribe cookie a los
                                       visitantes normales y GA4 no recibe
                                       ninguna variante.
        AB_ACTIVO=1  AB_PORCENTAJE=10  el experimento de verdad.

    La primera versión preguntaba `not ACTIVO and PORCENTAJE <= 0`, un «y»
    donde tocaba otra cosa, y con AB_PORCENTAJE=10 pero sin AB_ACTIVO=1
    pasaba lo peor de los dos mundos: se emitía todo, se escribía cookie al
    100 % de los visitantes y GA4 recibía `variante: "a"` para todo el
    mundo... mientras el reparto mandaba a TODOS a control.
    """
    return ACTIVO


def fragmento() -> str:
    """El <script> que reparte, para inyectar al principio del <head>.

    Va ANTES que cualquier otra cosa y es síncrono a propósito: pinta el
    atributo en <html> antes del primer renderizado. Si fuera diferido, la
    rama B vería un destello de la rama A, y ese destello sesga tanto la
    percepción como el Cumulative Layout Shift que luego queremos medir.

    Devuelve "" si no hay nada que repartir, para no añadir ni un byte a las
    páginas cuando el experimento está apagado.
    """
    if not hay_experimento():
        return ""

    # Qué hace, en orden:
    #   1. ?dv=a|b fuerza la rama (para revisar a mano) Y LA GRABA. En la
    #      primera versión no la grababa, así que al pulsar cualquier enlace
    #      interno volvías a control y además quedabas fijado ahí para
    #      siempre. Revisar la rama B exigía pegar ?dv=b en cada URL, y
    #      cualquiera que llegara por un enlace compartido contaba como b en
    #      su primer page_view y como a en todo lo demás.
    #   2. Si no, se lee la cookie.
    #   3. Si no hay cookie, se sortea y se escribe.
    #   4. SE RELEE la cookie para comprobar que de verdad grabó.
    #
    # El paso 4 es el importante. Con cookies bloqueadas —incógnito estricto,
    # navegadores restrictivos— la escritura falla en silencio y la página
    # siguiente vuelve a tirar la moneda. Medido: con P=10 y cookies
    # bloqueadas, un visitante cambiaba de rama varias veces en diez páginas.
    # Y como `variante` es propiedad de USUARIO en GA4, el último valor
    # reatribuye TODO su ingreso a la última rama que le tocara: contamina las
    # dos medias a la vez y no deja rastro.
    #
    # Si no grabó, el visitante ve control y NO se le manda variante a GA4.
    # Queda fuera de la medición. Un usuario excluido vale infinitamente más
    # que un usuario que ensucia las dos ramas.
    # Con PORCENTAJE=0 no se sortea a nadie: V se queda en null salvo que
    # llegue por ?dv=. Entonces OK=0, el visitante ve control, NO se le
    # escribe cookie y GA4 no recibe ninguna variante. Es el modo "solo para
    # mí", y es importante que no ensucie el histórico con `variante: "a"`
    # para todo el mundo.
    return (
        "<script>(function(){"
        "var P=%d,V=null,F=0;"
        "try{var q=location.search.match(/[?&]dv=([abAB])\\b/);"
        "if(q){V=q[1].toLowerCase();F=1;}}catch(e){}"
        "if(!V){try{var m=document.cookie.match(/(?:^|;\\s*)%s=(a|b)/);"
        "if(m){V=m[1];}}catch(e){}}"
        "if(!V&&P>0){V=(Math.random()*100<P)?'b':'a';F=1;}"
        "if(F&&V){try{document.cookie='%s='+V"
        "+';path=/;max-age=%d;samesite=lax'+(location.protocol==='https:'?';secure':'');"
        "}catch(e){}}"
        # Releer: si la cookie no persiste, este visitante no se puede medir.
        "var OK=0;if(V){try{"
        "OK=new RegExp('(?:^|;\\\\s*)%s='+V).test(document.cookie)?1:0;}catch(e){}}"
        "if(!OK){V='a';}"
        "document.documentElement.setAttribute('data-dv-var',V);"
        "window.dvVariante=OK?V:null;"
        "})();</script>\n"
        % (PORCENTAJE, COOKIE, COOKIE, DURACION, COOKIE)
    )


def propiedad_ga() -> str:
    """Línea que adjunta la variante a GA4 como propiedad de usuario.

    Se emite dentro del bloque de GA4, DESPUÉS de que `gtag` exista. Si el
    experimento está apagado no se emite nada: no queremos una propiedad con
    valor "a" para todo el mundo ensuciando el histórico.
    """
    if not hay_experimento():
        return ""
    # Solo se manda si el reparto quedó GRABADO. Si la cookie no persiste, el
    # visitante se re-sortearía en cada página y su valor más reciente
    # reatribuiría todo su ingreso a la última rama: mejor no contarlo.
    #
    # Va antes de gtag("config"), que es quien dispara el page_view. Ver el
    # comentario en server.py.
    return (
        '  if (window.dvVariante) { gtag("set", "user_properties", '
        '{ variante: window.dvVariante }); }\n'
    )


def hoja_de_estilos() -> str:
    """La hoja del rediseño, EN LÍNEA dentro del <head>.

    Va en línea y no como <link>, y el motivo lo pagó el sitio en vivo:

    La primera versión era `<link rel="stylesheet" href="/static/v2.css">`.
    Una hoja enlazada BLOQUEA EL RENDERIZADO, y como el HTML tiene que ser
    idéntico en las dos ramas, ese bloqueo lo pagaba también el grupo de
    control, o sea el 100 % del tráfico. Encima /static se sirve sin
    Cache-Control (server.py:60), así que el navegador la revalidaba casi en
    cada vista. Resultado: un destello de página sin estilos —logo
    descolorido, titulares en azul subrayado— en un sitio donde el 88,6 % del
    ingreso es móvil y la primera pantalla es el producto.

    En línea son ~2 KB comprimidos dentro de una respuesta que ya viaja, y
    desaparecen de golpe: la petición extra, el bloqueo, la invalidación por
    service worker y el número de versión que había que acordarse de subir.

    Se emite también para la rama de control, a propósito: así el HTML sigue
    siendo idéntico, que es toda la premisa del módulo. Dentro, cada regla
    cuelga de `html[data-dv-var="b"]`, así que al control no le aplica
    ninguna.
    """
    if not hay_experimento():
        return ""
    css = _css()
    if not css:
        return ""
    return "<style>%s</style>\n" % css


def _css() -> str:
    """El contenido de v2.css, sin comentarios y en una línea.

    Se lee una vez por proceso. Si falla, se devuelve "" y el rediseño
    simplemente no se aplica: nunca una excepción.
    """
    global _CSS_CACHE
    if _CSS_CACHE is not None:
        return _CSS_CACHE
    try:
        import pathlib
        import re as _re
        bruto = (pathlib.Path(__file__).with_name("static") / "v2.css").read_text(
            encoding="utf-8")
        # Los comentarios son la mitad del archivo y no hacen falta en el
        # navegador. En el repo se quedan: son la documentación.
        sin = _re.sub(r"/\*.*?\*/", "", bruto, flags=_re.S)
        _CSS_CACHE = " ".join(sin.split())
    except Exception:
        _CSS_CACHE = ""
    return _CSS_CACHE


_CSS_CACHE = None
