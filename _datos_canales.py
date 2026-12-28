"""¿Cuánto histórico de transmisiones hay ya guardado, y qué se puede hacer con él?

QUÉ ES ESTO
-----------
Desde el 15/10/2026 cada partido guarda `games.channels_meta`: qué canal lo
transmitió, en qué país y de qué tipo (cable / abierto / streaming), CONGELADO
tal como era ese día. Nadie lo lee todavía. Es el único dato del sitio que no
tiene ni ESPN ni LiveSoccerTV ni las propias ligas, porque no se puede
reconstruir hacia atrás: o lo mediste, o no lo tienes.

Este script NO ESCRIBE NADA. Sólo cuenta, para saber si ya hay masa crítica
suficiente para construir encima.

CÓMO SE CORRE
-------------
Hace falta DATABASE_URL apuntando a la base de producción:

    DATABASE_URL='postgresql+asyncpg://...' .venv/bin/python _datos_canales.py

o, más cómodo, desde la Shell de Render (allí DATABASE_URL ya está puesta):

    python _datos_canales.py
"""

import asyncio
import json
import os
import sys
from collections import Counter, defaultdict

if not os.getenv("DATABASE_URL"):
    print("Falta DATABASE_URL. Ver la cabecera de este archivo.")
    sys.exit(1)

from sqlalchemy import text as sa_text  # noqa: E402
from db import async_session  # noqa: E402


async def main():
    async with async_session() as s:
        # ── 1. Tamaño del archivo ────────────────────────────────────────
        fila = (await s.execute(sa_text("""
            SELECT COUNT(*)                                        AS partidos,
                   COUNT(*) FILTER (WHERE channels_meta NOT IN ('[]','')
                                      AND channels_meta IS NOT NULL) AS con_meta,
                   MIN(game_date)                                  AS desde,
                   MAX(game_date)                                  AS hasta,
                   COUNT(DISTINCT league_slug)                     AS ligas
            FROM games
        """))).mappings().first()

        print("=" * 62)
        print("ARCHIVO DE TRANSMISIONES")
        print("=" * 62)
        print(f"  Partidos en la base      : {fila['partidos']:,}")
        print(f"  Con canal congelado      : {fila['con_meta']:,}"
              f"  ({100*fila['con_meta']/max(fila['partidos'],1):.1f} %)")
        print(f"  Rango de fechas          : {fila['desde']} → {fila['hasta']}")
        print(f"  Ligas distintas          : {fila['ligas']}")

        # ── 2. Por liga: ¿dónde hay suficiente para publicar? ────────────
        filas = (await s.execute(sa_text("""
            SELECT league_slug,
                   COUNT(*) AS total,
                   COUNT(*) FILTER (WHERE channels_meta NOT IN ('[]','')
                                      AND channels_meta IS NOT NULL) AS con_meta
            FROM games
            GROUP BY league_slug
            HAVING COUNT(*) FILTER (WHERE channels_meta NOT IN ('[]','')
                                      AND channels_meta IS NOT NULL) > 0
            ORDER BY con_meta DESC
            LIMIT 25
        """))).mappings().all()

        print()
        print("=" * 62)
        print("POR LIGA  (con_meta = partidos con transmisión guardada)")
        print("=" * 62)
        print(f"  {'liga':<24}{'con_meta':>10}{'total':>10}{'cobertura':>12}")
        for f in filas:
            cob = 100 * f["con_meta"] / max(f["total"], 1)
            print(f"  {f['league_slug']:<24}{f['con_meta']:>10,}{f['total']:>10,}{cob:>11.0f} %")

        # ── 3. El dato que no tiene nadie: canal × país × tipo ───────────
        #
        # Se lee en Python y no en SQL porque channels_meta es un JSON de
        # longitud variable; a esta escala (decenas de miles de filas) sale
        # más barato traerlo que montar un jsonb_array_elements con casts.
        filas = (await s.execute(sa_text("""
            SELECT league_slug, channels_meta
            FROM games
            WHERE channels_meta NOT IN ('[]','') AND channels_meta IS NOT NULL
        """))).mappings().all()

        # ── LO CONFIRMADO NO SE MEZCLA CON LO SUPUESTO ───────────────────
        #
        # `origen` dice de dónde salió cada canal:
        #
        #   espn, sportsdb_event   → transmisión REAL de ESE partido
        #   league_default         → "lo normal en esta liga", una suposición
        #   rights_estimate        → estimación por derechos, otra suposición
        #
        # Todo lo que se publique encima de esto tiene que contar sólo lo
        # primero. Si se mezclan, el sitio acabaría diciendo "28 de los últimos
        # 40 partidos fueron por IVC" cuando en realidad son 28 veces que el
        # código supuso IVC porque es el default de la LVBP. Eso es exactamente
        # inventar un canal, que es la regla que no se rompe.
        CONFIRMADOS = {"espn", "sportsdb_event"}

        por_pais = defaultdict(Counter)
        tipos_por_pais = defaultdict(Counter)
        canales_por_liga = defaultdict(Counter)
        origenes = Counter()
        malformados = 0
        partidos_confirmados = set()

        for f in filas:
            try:
                meta = json.loads(f["channels_meta"])
            except Exception:
                malformados += 1
                continue
            if not isinstance(meta, list):
                malformados += 1
                continue
            for c in meta:
                if not isinstance(c, dict):
                    continue
                canal = (c.get("canal") or "").strip()
                pais = (c.get("pais") or "??").strip() or "??"
                tipo = (c.get("tipo") or "??").strip() or "??"
                origen = (c.get("origen") or "??").strip() or "??"
                if not canal:
                    continue
                origenes[origen] += 1
                if origen not in CONFIRMADOS:
                    continue
                partidos_confirmados.add(f["league_slug"])
                por_pais[pais][canal] += 1
                tipos_por_pais[pais][tipo] += 1
                canales_por_liga[f["league_slug"]][canal] += 1

        print()
        print("=" * 62)
        print("DE DÓNDE SALE CADA CANAL  (lo que decide si se puede publicar)")
        print("=" * 62)
        _tot_or = sum(origenes.values()) or 1
        for origen, n in origenes.most_common():
            marca = "CONFIRMADO" if origen in CONFIRMADOS else "suposición"
            print(f"  {origen:<20}{n:>9,}{100*n/_tot_or:>7.0f} %   {marca}")
        _conf = sum(n for o, n in origenes.items() if o in CONFIRMADOS)
        print(f"  {'':<20}{'':>9} ")
        print(f"  Publicable (confirmado): {_conf:,} de {_tot_or:,}"
              f"  ({100*_conf/_tot_or:.0f} %)")
        print("  Todo lo de abajo cuenta SÓLO lo confirmado.")

        print()
        print("=" * 62)
        print("CANALES MÁS FRECUENTES POR PAÍS")
        print("=" * 62)
        for pais, cuenta in sorted(por_pais.items(), key=lambda x: -sum(x[1].values()))[:10]:
            total = sum(cuenta.values())
            top = ", ".join(f"{c} ({n})" for c, n in cuenta.most_common(4))
            print(f"  {pais:<5} {total:>7,} transmisiones | {top}")

        print()
        print("=" * 62)
        print("GRATIS vs DE PAGO POR PAÍS  (lo que nadie publica)")
        print("=" * 62)
        print(f"  {'país':<6}{'abierto':>10}{'cable':>10}{'streaming':>12}{'% gratis':>11}")
        for pais, cuenta in sorted(tipos_por_pais.items(), key=lambda x: -sum(x[1].values()))[:10]:
            libre = cuenta.get("free", 0)
            cable = cuenta.get("cable", 0)
            strm = cuenta.get("streaming", 0)
            tot = libre + cable + strm
            pct = (100 * libre / tot) if tot else 0
            print(f"  {pais:<6}{libre:>10,}{cable:>10,}{strm:>12,}{pct:>10.0f} %")

        print()
        print("=" * 62)
        print("LIGAS CON MÁS VARIEDAD DE CANALES")
        print("=" * 62)
        for liga, cuenta in sorted(canales_por_liga.items(),
                                   key=lambda x: -len(x[1]))[:10]:
            top = ", ".join(f"{c} ({n})" for c, n in cuenta.most_common(3))
            print(f"  {liga:<22} {len(cuenta):>3} canales | {top}")

        if malformados:
            print()
            print(f"  (aviso: {malformados} filas con channels_meta ilegible)")

        print()
        print("=" * 62)
        print("LECTURA")
        print("=" * 62)
        print("  Una liga con >200 transmisiones guardadas ya da para decir")
        print("  'de los últimos N partidos, X fueron por tal canal' sin")
        print("  inventar nada. Por debajo de ~50 todavía no.")


if __name__ == "__main__":
    asyncio.run(main())
