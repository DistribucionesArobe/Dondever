import os
import re
from zoneinfo import ZoneInfo
from dotenv import load_dotenv

load_dotenv()

# ── Timezones (DST-aware) ───────────────────────────────
TZ_MX = ZoneInfo("America/Mexico_City")
TZ_ET = ZoneInfo("America/New_York")

# ── Database ──────────────────────────────────────────────
DATABASE_URL = os.getenv("DATABASE_URL", "postgresql+asyncpg://localhost:5432/dondever")

# ── Twilio / WhatsApp ────────────────────────────────────
TWILIO_SID = os.getenv("TWILIO_ACCOUNT_SID", "")
TWILIO_TOKEN = os.getenv("TWILIO_AUTH_TOKEN", "")
# Always ensure whatsapp: prefix regardless of how env var is set
_raw_wa = os.getenv("TWILIO_WHATSAPP_NUMBER", "whatsapp:+15715463202").strip()
TWILIO_WA_NUMBER = _raw_wa if _raw_wa.startswith("whatsapp:") else f"whatsapp:{_raw_wa}"

# ── APIs ─────────────────────────────────────────────────
ESPN_BASE = "https://site.api.espn.com/apis/site/v2/sports"
SPORTSDB_KEY = os.getenv("SPORTSDB_API_KEY", "154704")
SPORTSDB_BASE = f"https://www.thesportsdb.com/api/v1/json/{SPORTSDB_KEY}"

# ── App ──────────────────────────────────────────────────
APP_URL = os.getenv("APP_URL", "https://dondever.app")
SECRET_KEY = os.getenv("SECRET_KEY", "dev-secret")

# ── Affiliate links ─────────────────────────────────────
AFFILIATES = {
    "betsson": {
        "name": "Betsson",
        "url": os.getenv("AFFILIATE_BETSSON", "") or "https://record.betsson.mx/_HF2ZLLLzsI5GDKPB4tjc7WNd7ZgqdRLk/1/",
        "logo": "/static/affiliates/betsson.svg",
        "cta": "Registrate y recibe $100 GRATIS + bono",
        "cta_short": "$100 gratis al registrarte",
        "cta_twitter": "Bono + $100 freebet en Betsson",
        "bonus": "$3,000 bono + $100 freebet sin deposito",
    },
    # Aquí estaban NordVPN ("cj") y Surfshark — quitados el 31/10/2026.
    #
    # Sus reclamos eran "Desbloquea canales", "Ve partidos bloqueados con VPN"
    # y "Desbloquea contenido deportivo con VPN": vender saltarse el bloqueo
    # por región, que va contra los términos de servicio de las plataformas y
    # contra la regla con la que está hecho el resto del sitio — no inventar
    # canal ni derechos. Tampoco generaban ingresos.
    #
    # Si vuelve a hacer falta un afiliado para "no tengo cómo verlo", que sea
    # el servicio que SÍ tiene los derechos en el país del visitante.
    "amazon": {
        "name": "Amazon Prime Video",
        "url": os.getenv("AFFILIATE_AMAZON", "") or "https://kdbov.com/g/6osk6x1ky49d38be8ce0ce4f0d0bb0/",
        "logo": "/static/affiliates/amazon.svg",
        "cta": "Ve deportes en Prime Video",
        "cta_short": "Ver en Prime Video",
        "cta_twitter": "Ve deportes en Amazon Prime Video",
        "bonus": "Deportes en vivo en Prime Video",
    },
    "jubilee": {
        "name": "Jubilee",
        "url": os.getenv("AFFILIATE_JUBILEE", "") or "https://www.jubilee.mx/",
        "logo": "/static/affiliates/jubilee.svg",
        "cta": "Apuesta en Jubilee — Betbuilder + Cash Out en vivo",
        "cta_short": "Betbuilder + Cash Out",
        "cta_twitter": "Betbuilder y Pago anticipado en Jubilee",
        "bonus": "Betbuilder + Pago anticipado + Cuotas mejoradas",
    },
    "vivento": {
        "name": "Vivento",
        "url": os.getenv("AFFILIATE_VIVENTO", "") or "https://vivento.mx/",
        "logo": "/static/affiliates/vivento.svg",
        "cta": "Apuesta en Vivento — Cuotas mejoradas + Cash Out",
        "cta_short": "Cuotas mejoradas + Cash Out",
        "cta_twitter": "Cuotas mejoradas y Pago anticipado en Vivento",
        "bonus": "Cuotas mejoradas + Pago anticipado + Acumulador",
    },
    "1xbet": {
        "name": "1xBet",
        "url": os.getenv("AFFILIATE_1XBET", "") or "https://reffpa.com/L?tag=d_5182312m_1599c_&site=5182312&ad=1599",
        "logo": "/static/affiliates/1xbet.svg",
        "cta": "Apuesta en 1xBet — Bono de bienvenida hasta $6,500 MXN",
        "cta_short": "Bono hasta $6,500",
        "cta_twitter": "Bono de bienvenida en 1xBet",
        "bonus": "Bono primer deposito hasta $6,500 MXN",
    },
}

# Paying affiliates by geo:
#   MX → Jubilee, Vivento  (via /go/bet smart routing)
#   US → Betsson
#   LATAM/España/resto → 1xBet
# Bookmaker keys (the-odds-api) that correspond to paying affiliates.
# Only these appear in odds comparison / bookmaker counts.
# (Jubilee/Vivento are too small to appear in the API, but included for completeness.)
# Betsson salió el 24-sep-2026 (terminaron el programa de afiliados).
# Mientras no pague, no tiene por qué ocupar espacio en los momios.
PAYING_BOOKMAKER_KEYS = {"1xbet", "jubilee", "vivento"}

# ── MercadoLibre Afiliados (Mexico / LATAM) ──────────────
# Profile: Distribuciones Arobe — tracked short links via meli.la
# Etiqueta: du20260520124652  (contacto@arobegroup.com)
# Commissions: up to 24% (ropa/calzado 20%, electrónica 10%)
# Cookie window: 30 days from click
# Links generated via "Generador de productos recomendados" in Central de Afiliados
MELI_TAG = "du20260520124652"
MELI_AFF_PARAM = ""                      # not used — ML uses meli.la short links instead
MELI_BASE = "https://listado.mercadolibre.com.mx"

# Curated MercadoLibre affiliate links per team (meli.la tracked URLs)
# ALL links generated with account "Distribuciones Arobe" (du20260520124652)
# Teams not listed fall back to direct search URL in the template.
# To add a team: go to Central de Afiliados > Generador de productos recomendados,
# paste https://listado.mercadolibre.com.mx/jersey-{slug}, click Generar.
TEAM_SHOP_MELI = {
    # ── Liga MX (17) ──
    "chivas":           "https://meli.la/2WwgT8Y",
    "america":          "https://meli.la/27sRtKY",
    "cruz-azul":        "https://meli.la/2w5ZTWB",
    "pumas":            "https://meli.la/2wT43sv",
    "tigres":           "https://meli.la/1AvBrRh",
    "monterrey":        "https://meli.la/2SunN3R",
    "toluca":           "https://meli.la/2XE7pBU",
    "santos":           "https://meli.la/1PyuVpY",
    "leon":             "https://meli.la/1VHy586",
    "pachuca":          "https://meli.la/2SJBpA1",
    "atlas":            "https://meli.la/2ruFZc7",
    "necaxa":           "https://meli.la/2aV1G75",
    "puebla":           "https://meli.la/1skuqJp",
    "queretaro":        "https://meli.la/33L4r7T",
    # Sin entrada para "atlante": no hay enlace corto de Mercado Libre
    # verificado para su playera y no se inventa uno. El del Mazatlán FC se
    # quitó el 31/10/2026 al desaparecer el club de Liga MX.
    "tijuana":          "https://meli.la/2mwWWdZ",
    "juarez":           "https://meli.la/162PcPo",
    # ── Europa (12) ──
    "real-madrid":      "https://meli.la/1cDyGUy",
    "barcelona":        "https://meli.la/2uRtp8K",
    "manchester-city":  "https://meli.la/1aHvoBY",
    "liverpool":        "https://meli.la/2cnCHuQ",
    "manchester-united":"https://meli.la/2VMYG2C",
    "chelsea":          "https://meli.la/2YazxNT",
    "arsenal":          "https://meli.la/29UQkiU",
    "juventus":         "https://meli.la/2rhDp3G",
    "inter-milan":      "https://meli.la/1PMUtvH",
    "ac-milan":         "https://meli.la/2kuJvFe",
    "psg":              "https://meli.la/1enphi7",
    "bayern":           "https://meli.la/1F2c9cp",
    # ── Europa extra (5) ──
    "atletico-madrid":  "https://meli.la/2vu6tt2",
    "napoli":           "https://meli.la/29PaRB5",
    "borussia-dortmund":"https://meli.la/1F8oZTg",
    "tottenham":        "https://meli.la/18Jwx83",
    "aston-villa":      "https://meli.la/2pGNmZt",
    # ── MLS (6) ──
    "lafc":             "https://meli.la/1ji6svF",
    "la-galaxy":        "https://meli.la/1vYyUFr",
    "inter-miami":      "https://meli.la/2Gzbo7V",
    "austin-fc":        "https://meli.la/2A1VXN7",
    "houston-dynamo":   "https://meli.la/1vz12NL",
    "fc-dallas":        "https://meli.la/1owWiQj",
    # ── NBA (16) ──
    "lakers":           "https://meli.la/1QEtPnz",
    "celtics":          "https://meli.la/2M1VQwg",
    "warriors":         "https://meli.la/24C9hL2",
    "bulls":            "https://meli.la/1qYTcGE",
    "heat":             "https://meli.la/16S6CPe",
    "knicks":           "https://meli.la/16ozTqe",
    "nuggets":          "https://meli.la/2vgWwDr",
    "bucks":            "https://meli.la/1dMT8oE",
    "mavericks":        "https://meli.la/1SGgBx3",
    "clippers":         "https://meli.la/1h8CKav",
    "suns":             "https://meli.la/1zNB3ew",
    "spurs-nba":        "https://meli.la/1Uf1qC7",
    "76ers":            "https://meli.la/2ENrkk5",
    "thunder":          "https://meli.la/2WybVXk",
    "timberwolves":     "https://meli.la/25FMuG8",
    "cavaliers":        "https://meli.la/1kdP7vQ",
    # ── NFL (31) ──
    "cowboys":          "https://meli.la/33kNJNh",
    "chiefs":           "https://meli.la/1AgNcTW",
    "49ers":            "https://meli.la/1v9FDCT",
    "eagles":           "https://meli.la/1gMCii8",
    "packers":          "https://meli.la/1LVgMLT",
    "steelers":         "https://meli.la/2TTzdea",
    "raiders":          "https://meli.la/1ujxEz3",
    "dolphins":         "https://meli.la/322VVA8",
    "patriots":         "https://meli.la/324Rcko",
    "texans":           "https://meli.la/2xK4sS4",
    "ravens":           "https://meli.la/2ukPPPy",
    "bears":            "https://meli.la/2y1zvMn",
    "rams":             "https://meli.la/2kaYQoh",
    "chargers":         "https://meli.la/2TGms1j",
    "broncos":          "https://meli.la/2mpYPSE",
    "bills":            "https://meli.la/32BvBKS",
    "lions":            "https://meli.la/1NFXqyv",
    "vikings":          "https://meli.la/2R4fu4N",
    "bengals":          "https://meli.la/1H4Df7B",
    "giants-nfl":       "https://meli.la/15V9Wfb",
    "jets":             "https://meli.la/2C55cAK",
    "saints":           "https://meli.la/1RvY3tM",
    "seahawks":         "https://meli.la/2wRcXdi",
    "commanders":       "https://meli.la/2jdfYeT",
    "cardinals-nfl":    "https://meli.la/176Fch4",
    "buccaneers":       "https://meli.la/1oeAzda",
    "falcons":          "https://meli.la/1zsMaG1",
    "panthers-nfl":     "https://meli.la/1Xbkeva",
    "colts":            "https://meli.la/2eLcA88",
    "jaguars":          "https://meli.la/1sEdZ6V",
    "titans":           "https://meli.la/2xqwFZb",
    # ── MLB (30) ──
    "dodgers":          "https://meli.la/2aNHaUL",
    "yankees":          "https://meli.la/2v9wmgE",
    "red-sox":          "https://meli.la/1QECfNR",
    "astros":           "https://meli.la/1jukqoN",
    "mets":             "https://meli.la/2ai8mnK",
    "padres":           "https://meli.la/2cy2smF",
    "angels":           "https://meli.la/2UVw9pr",
    "athletics":        "https://meli.la/2hVGZpm",
    "blue-jays":        "https://meli.la/1ehJrAc",
    "braves":           "https://meli.la/2BVAosa",
    "brewers":          "https://meli.la/32pPJJ5",
    "cardinals":        "https://meli.la/2HupbyX",
    "cubs":             "https://meli.la/16Gy7xd",
    "diamondbacks":     "https://meli.la/1sSLofH",
    "giants":           "https://meli.la/2ySr7LU",
    "guardians":        "https://meli.la/21S595B",
    "mariners":         "https://meli.la/1xWMFHe",
    "marlins":          "https://meli.la/1nwtUst",
    "nationals":        "https://meli.la/2Nb1L7F",
    "orioles":          "https://meli.la/1uzr9dr",
    "phillies":         "https://meli.la/2PdgDH4",
    "pirates":          "https://meli.la/1QBfXF2",
    "rangers":          "https://meli.la/2bgk6FG",
    "rays":             "https://meli.la/1AC66Wv",
    "reds":             "https://meli.la/2WDoMQi",
    "rockies":          "https://meli.la/2z2Qs25",
    "royals":           "https://meli.la/2k91vkf",
    "tigers":           "https://meli.la/1y6JK25",
    "twins":            "https://meli.la/2gpDasW",
    "white-sox":        "https://meli.la/29nnWB5",
    # ── NHL (11) ──
    "bruins":           "https://meli.la/2k2SQ2b",
    "golden-knights":   "https://meli.la/1K3rSQm",
    "avalanche":        "https://meli.la/2SnqL1v",
    "panthers-nhl":     "https://meli.la/2pjCi1H",
    "rangers-nhl":      "https://meli.la/1WYX4XV",
    "maple-leafs":      "https://meli.la/2ejK5p1",
    "oilers":           "https://meli.la/2kJEQPg",
    "stars":            "https://meli.la/26Njw89",
    "blackhawks":       "https://meli.la/2VLRRdt",
    "penguins":         "https://meli.la/2ZANL9u",
    "capitals":         "https://meli.la/2nG9nSn",
    # ── Premier League (remaining 13) ──
    "bournemouth":      "https://listado.mercadolibre.com.mx/jersey-bournemouth",
    "brentford":        "https://listado.mercadolibre.com.mx/jersey-brentford",
    "brighton":         "https://listado.mercadolibre.com.mx/jersey-brighton",
    "crystal-palace":   "https://listado.mercadolibre.com.mx/jersey-crystal-palace",
    "everton":          "https://listado.mercadolibre.com.mx/jersey-everton",
    "fulham":           "https://listado.mercadolibre.com.mx/jersey-fulham",
    "ipswich":          "https://listado.mercadolibre.com.mx/jersey-ipswich-town",
    "leicester":        "https://listado.mercadolibre.com.mx/jersey-leicester-city",
    "newcastle":        "https://listado.mercadolibre.com.mx/jersey-newcastle",
    "nottingham-forest":"https://listado.mercadolibre.com.mx/jersey-nottingham-forest",
    "southampton":      "https://listado.mercadolibre.com.mx/jersey-southampton",
    "west-ham":         "https://listado.mercadolibre.com.mx/jersey-west-ham",
    "wolverhampton":    "https://listado.mercadolibre.com.mx/jersey-wolverhampton-wolves",
    # ── La Liga (remaining 17) ──
    "alaves":           "https://listado.mercadolibre.com.mx/jersey-alaves",
    "athletic-club":    "https://listado.mercadolibre.com.mx/jersey-athletic-bilbao",
    "celta-vigo":       "https://listado.mercadolibre.com.mx/jersey-celta-vigo",
    "espanyol":         "https://listado.mercadolibre.com.mx/jersey-espanyol",
    "getafe":           "https://listado.mercadolibre.com.mx/jersey-getafe",
    "girona":           "https://listado.mercadolibre.com.mx/jersey-girona-fc",
    "las-palmas":       "https://listado.mercadolibre.com.mx/jersey-las-palmas",
    "leganes":          "https://listado.mercadolibre.com.mx/jersey-leganes",
    "mallorca":         "https://listado.mercadolibre.com.mx/jersey-mallorca",
    "osasuna":          "https://listado.mercadolibre.com.mx/jersey-osasuna",
    "rayo-vallecano":   "https://listado.mercadolibre.com.mx/jersey-rayo-vallecano",
    "real-betis":       "https://listado.mercadolibre.com.mx/jersey-real-betis",
    "real-sociedad":    "https://listado.mercadolibre.com.mx/jersey-real-sociedad",
    "real-valladolid":  "https://listado.mercadolibre.com.mx/jersey-real-valladolid",
    "sevilla":          "https://listado.mercadolibre.com.mx/jersey-sevilla-fc",
    "valencia":         "https://listado.mercadolibre.com.mx/jersey-valencia-cf",
    "villarreal":       "https://listado.mercadolibre.com.mx/jersey-villarreal",
    # ── Serie A (remaining 16) ──
    "as-roma":          "https://listado.mercadolibre.com.mx/jersey-as-roma",
    "atalanta":         "https://listado.mercadolibre.com.mx/jersey-atalanta",
    "bologna":          "https://listado.mercadolibre.com.mx/jersey-bologna-fc",
    "cagliari":         "https://listado.mercadolibre.com.mx/jersey-cagliari",
    "como":             "https://listado.mercadolibre.com.mx/jersey-como-1907",
    "empoli":           "https://listado.mercadolibre.com.mx/jersey-empoli",
    "fiorentina":       "https://listado.mercadolibre.com.mx/jersey-fiorentina",
    "genoa":            "https://listado.mercadolibre.com.mx/jersey-genoa-cfc",
    "lazio":            "https://listado.mercadolibre.com.mx/jersey-lazio",
    "lecce":            "https://listado.mercadolibre.com.mx/jersey-lecce",
    "monza":            "https://listado.mercadolibre.com.mx/jersey-monza",
    "parma":            "https://listado.mercadolibre.com.mx/jersey-parma",
    "torino":           "https://listado.mercadolibre.com.mx/jersey-torino-fc",
    "udinese":          "https://listado.mercadolibre.com.mx/jersey-udinese",
    "venezia":          "https://listado.mercadolibre.com.mx/jersey-venezia-fc",
    "verona":           "https://listado.mercadolibre.com.mx/jersey-hellas-verona",
    # ── Bundesliga (remaining 15) ──
    "augsburg":         "https://listado.mercadolibre.com.mx/jersey-augsburg",
    "frankfurt":        "https://listado.mercadolibre.com.mx/jersey-eintracht-frankfurt",
    "freiburg":         "https://listado.mercadolibre.com.mx/jersey-freiburg",
    "gladbach":         "https://listado.mercadolibre.com.mx/jersey-borussia-monchengladbach",
    "heidenheim":       "https://listado.mercadolibre.com.mx/jersey-heidenheim",
    "hoffenheim":       "https://listado.mercadolibre.com.mx/jersey-hoffenheim",
    "koln":             "https://listado.mercadolibre.com.mx/jersey-koln-colonia",
    "leverkusen":       "https://listado.mercadolibre.com.mx/jersey-bayer-leverkusen",
    "mainz":            "https://listado.mercadolibre.com.mx/jersey-mainz",
    "rb-leipzig":       "https://listado.mercadolibre.com.mx/jersey-rb-leipzig",
    "st-pauli":         "https://listado.mercadolibre.com.mx/jersey-st-pauli",
    "stuttgart":        "https://listado.mercadolibre.com.mx/jersey-stuttgart",
    "union-berlin":     "https://listado.mercadolibre.com.mx/jersey-union-berlin",
    "werder-bremen":    "https://listado.mercadolibre.com.mx/jersey-werder-bremen",
    "wolfsburg":        "https://listado.mercadolibre.com.mx/jersey-wolfsburg",
    # ── Ligue 1 (remaining 16) ──
    "angers":           "https://listado.mercadolibre.com.mx/jersey-angers",
    "auxerre":          "https://listado.mercadolibre.com.mx/jersey-auxerre",
    "brest":            "https://listado.mercadolibre.com.mx/jersey-stade-brestois",
    "le-havre":         "https://listado.mercadolibre.com.mx/jersey-le-havre",
    "lens":             "https://listado.mercadolibre.com.mx/jersey-rc-lens",
    "lille":            "https://listado.mercadolibre.com.mx/jersey-lille",
    "lyon":             "https://listado.mercadolibre.com.mx/jersey-olympique-lyon",
    "marseille":        "https://listado.mercadolibre.com.mx/jersey-olympique-marsella",
    "monaco":           "https://listado.mercadolibre.com.mx/jersey-as-monaco",
    "montpellier":      "https://listado.mercadolibre.com.mx/jersey-montpellier",
    "nantes":           "https://listado.mercadolibre.com.mx/jersey-nantes",
    "nice":             "https://listado.mercadolibre.com.mx/jersey-niza-ogc-nice",
    "reims":            "https://listado.mercadolibre.com.mx/jersey-stade-reims",
    "rennes":           "https://listado.mercadolibre.com.mx/jersey-rennes",
    "strasbourg":       "https://listado.mercadolibre.com.mx/jersey-strasbourg",
    "toulouse":         "https://listado.mercadolibre.com.mx/jersey-toulouse",
    # ── Liga Portugal (15) ──
    "arouca":           "https://listado.mercadolibre.com.mx/jersey-arouca",
    "benfica":          "https://listado.mercadolibre.com.mx/jersey-benfica",
    "braga":            "https://listado.mercadolibre.com.mx/jersey-sporting-braga",
    "casa-pia":         "https://listado.mercadolibre.com.mx/jersey-casa-pia",
    "estoril":          "https://listado.mercadolibre.com.mx/jersey-estoril",
    "estrela":          "https://listado.mercadolibre.com.mx/jersey-estrela-amadora",
    "famalicao":        "https://listado.mercadolibre.com.mx/jersey-famalicao",
    "gil-vicente":      "https://listado.mercadolibre.com.mx/jersey-gil-vicente",
    "guimaraes":        "https://listado.mercadolibre.com.mx/jersey-vitoria-guimaraes",
    "moreirense":       "https://listado.mercadolibre.com.mx/jersey-moreirense",
    "nacional":         "https://listado.mercadolibre.com.mx/jersey-cd-nacional-madeira",
    "porto":            "https://listado.mercadolibre.com.mx/jersey-fc-porto",
    "rio-ave":          "https://listado.mercadolibre.com.mx/jersey-rio-ave",
    "santa-clara":      "https://listado.mercadolibre.com.mx/jersey-santa-clara",
    "sporting-cp":      "https://listado.mercadolibre.com.mx/jersey-sporting-lisboa",
    # ── Eredivisie (14) ──
    "ajax":             "https://listado.mercadolibre.com.mx/jersey-ajax-amsterdam",
    "az-alkmaar":       "https://listado.mercadolibre.com.mx/jersey-az-alkmaar",
    "fc-twente":        "https://listado.mercadolibre.com.mx/jersey-fc-twente",
    "fc-utrecht":       "https://listado.mercadolibre.com.mx/jersey-fc-utrecht",
    "feyenoord":        "https://listado.mercadolibre.com.mx/jersey-feyenoord",
    "fortuna-sittard":  "https://listado.mercadolibre.com.mx/jersey-fortuna-sittard",
    "go-ahead-eagles":  "https://listado.mercadolibre.com.mx/jersey-go-ahead-eagles",
    "groningen":        "https://listado.mercadolibre.com.mx/jersey-groningen",
    "heerenveen":       "https://listado.mercadolibre.com.mx/jersey-heerenveen",
    "heracles":         "https://listado.mercadolibre.com.mx/jersey-heracles-almelo",
    "nac-breda":        "https://listado.mercadolibre.com.mx/jersey-nac-breda",
    "nec":              "https://listado.mercadolibre.com.mx/jersey-nec-nijmegen",
    "psv":              "https://listado.mercadolibre.com.mx/jersey-psv-eindhoven",
    "sparta-rotterdam": "https://listado.mercadolibre.com.mx/jersey-sparta-rotterdam",
    # ── Liga Colombia (12) ──
    "america-cali":     "https://listado.mercadolibre.com.mx/jersey-america-de-cali",
    "atletico-nacional":"https://listado.mercadolibre.com.mx/jersey-atletico-nacional",
    "bucaramanga":      "https://listado.mercadolibre.com.mx/jersey-atletico-bucaramanga",
    "deportes-tolima":  "https://listado.mercadolibre.com.mx/jersey-deportes-tolima",
    "deportivo-cali":   "https://listado.mercadolibre.com.mx/jersey-deportivo-cali",
    "deportivo-pasto":  "https://listado.mercadolibre.com.mx/jersey-deportivo-pasto",
    "deportivo-pereira":"https://listado.mercadolibre.com.mx/jersey-deportivo-pereira",
    "independiente-medellin":"https://listado.mercadolibre.com.mx/jersey-independiente-medellin",
    "independiente-santa-fe":"https://listado.mercadolibre.com.mx/jersey-santa-fe-bogota",
    "junior-barranquilla":"https://listado.mercadolibre.com.mx/jersey-junior-barranquilla",
    "millonarios":      "https://listado.mercadolibre.com.mx/jersey-millonarios",
    "once-caldas":      "https://listado.mercadolibre.com.mx/jersey-once-caldas",
    # ── Liga Argentina (19) ──
    "argentinos-juniors":"https://listado.mercadolibre.com.mx/jersey-argentinos-juniors",
    "banfield":         "https://listado.mercadolibre.com.mx/jersey-banfield",
    "belgrano":         "https://listado.mercadolibre.com.mx/jersey-belgrano-cordoba",
    "boca-juniors":     "https://listado.mercadolibre.com.mx/jersey-boca-juniors",
    "defensa-y-justicia":"https://listado.mercadolibre.com.mx/jersey-defensa-justicia",
    "estudiantes":      "https://listado.mercadolibre.com.mx/jersey-estudiantes-la-plata",
    "gimnasia-lp":      "https://listado.mercadolibre.com.mx/jersey-gimnasia-la-plata",
    "huracan":          "https://listado.mercadolibre.com.mx/jersey-huracan",
    "independiente-arg":"https://listado.mercadolibre.com.mx/jersey-independiente-argentina",
    "lanus":            "https://listado.mercadolibre.com.mx/jersey-lanus",
    "newells":          "https://listado.mercadolibre.com.mx/jersey-newells-old-boys",
    "platense":         "https://listado.mercadolibre.com.mx/jersey-platense",
    "racing-club":      "https://listado.mercadolibre.com.mx/jersey-racing-club",
    "river-plate":      "https://listado.mercadolibre.com.mx/jersey-river-plate",
    "rosario-central":  "https://listado.mercadolibre.com.mx/jersey-rosario-central",
    "san-lorenzo":      "https://listado.mercadolibre.com.mx/jersey-san-lorenzo",
    "talleres":         "https://listado.mercadolibre.com.mx/jersey-talleres-cordoba",
    "tigre":            "https://listado.mercadolibre.com.mx/jersey-club-tigre",
    "velez-sarsfield":  "https://listado.mercadolibre.com.mx/jersey-velez-sarsfield",
    # ── LigaPro Ecuador (10) ──
    "aucas":            "https://listado.mercadolibre.com.mx/jersey-aucas-ecuador",
    "barcelona-sc":     "https://listado.mercadolibre.com.mx/jersey-barcelona-guayaquil",
    "delfin":           "https://listado.mercadolibre.com.mx/jersey-delfin-sc",
    "deportivo-cuenca": "https://listado.mercadolibre.com.mx/jersey-deportivo-cuenca",
    "emelec":           "https://listado.mercadolibre.com.mx/jersey-emelec",
    "independiente-del-valle":"https://listado.mercadolibre.com.mx/jersey-independiente-del-valle",
    "ldu-quito":        "https://listado.mercadolibre.com.mx/jersey-liga-de-quito",
    "mushuc-runa":      "https://listado.mercadolibre.com.mx/jersey-mushuc-runa",
    "orense":           "https://listado.mercadolibre.com.mx/jersey-orense-sc",
    "tecnico-universitario":"https://listado.mercadolibre.com.mx/jersey-tecnico-universitario",
    # ── Primera Chile (10) ──
    "audax-italiano":   "https://listado.mercadolibre.com.mx/jersey-audax-italiano",
    "cobreloa":         "https://listado.mercadolibre.com.mx/jersey-cobreloa",
    "cobresal":         "https://listado.mercadolibre.com.mx/jersey-cobresal",
    "colo-colo":        "https://listado.mercadolibre.com.mx/jersey-colo-colo",
    "everton-chile":    "https://listado.mercadolibre.com.mx/jersey-everton-vina-del-mar",
    "huachipato":       "https://listado.mercadolibre.com.mx/jersey-huachipato",
    "ohiggins":         "https://listado.mercadolibre.com.mx/jersey-ohiggins",
    "palestino":        "https://listado.mercadolibre.com.mx/jersey-palestino-chile",
    "universidad-catolica":"https://listado.mercadolibre.com.mx/jersey-universidad-catolica-chile",
    "universidad-chile":"https://listado.mercadolibre.com.mx/jersey-universidad-de-chile",
    # ── Liga 1 Perú (8) ──
    "alianza-lima":     "https://listado.mercadolibre.com.mx/jersey-alianza-lima",
    "cienciano":        "https://listado.mercadolibre.com.mx/jersey-cienciano",
    "cusco-fc":         "https://listado.mercadolibre.com.mx/jersey-cusco-fc",
    "melgar":           "https://listado.mercadolibre.com.mx/jersey-melgar-arequipa",
    "sport-boys":       "https://listado.mercadolibre.com.mx/jersey-sport-boys-callao",
    "sport-huancayo":   "https://listado.mercadolibre.com.mx/jersey-sport-huancayo",
    "sporting-cristal": "https://listado.mercadolibre.com.mx/jersey-sporting-cristal",
    "universitario":    "https://listado.mercadolibre.com.mx/jersey-universitario-deportes-peru",
}

# ── Curated Amazon Products per team ─────────────────────
# Featured products with real ASINs for top teams.
# Teams not listed fall back to search URL in the template.
# tag is appended in the template: amazon.com/dp/{asin}?tag=dondever2000-20
# To update: search the product on Amazon, copy ASIN from URL.
TEAM_SHOP = {
    # ── Liga MX ──
    "america": {
        "jersey": {"asin": "B0FH7M43MM", "name": "Jersey Local 25/26", "brand": "adidas",
                   "img": "https://m.media-amazon.com/images/I/51-gle5XsOL._AC_SX200_.jpg"},
        "gorra":  {"asin": "B08BMJ5F8Y", "name": "Gorra oficial", "brand": "Fan Ink",
                   "img": "https://m.media-amazon.com/images/I/817C4FrDFvL._AC_SX200_.jpg"},
    },
    "chivas": {
        "jersey": {"asin": "B0F1DSZR1C", "name": "Jersey Réplica 25/26", "brand": "Puma",
                   "img": "https://m.media-amazon.com/images/I/51Fq57hvNVL._AC_SX200_.jpg"},
        "gorra":  {"asin": "B0FJQ7GT33", "name": "Gorra oficial", "brand": "Icon Sports",
                   "img": "https://m.media-amazon.com/images/I/71Ki1YPXvtL._AC_SX200_.jpg"},
    },
    "cruz-azul": {
        "jersey": {"asin": "B0H7M99NVQ", "name": "Jersey Local 26/27", "brand": "Pirma",
                   "img": "https://m.media-amazon.com/images/I/71PRdGlPmqL._AC_SX200_.jpg"},
    },
    "tigres": {
        "jersey": {"asin": "B0FKCZYXZR", "name": "Jersey Visitante 25/26", "brand": "adidas",
                   "img": "https://m.media-amazon.com/images/I/81dfyEFYX8L._AC_SX200_.jpg"},
    },
    "pumas": {
        "jersey": {"asin": "B0FP2RZ263", "name": "Jersey Visitante 25/26", "brand": "Puma",
                   "img": "https://m.media-amazon.com/images/I/719BgkwP4qL._AC_SX200_.jpg"},
    },
    "monterrey": {
        "jersey": {"asin": "B0GL7DXJZC", "name": "Jersey Local", "brand": "Puma",
                   "img": "https://m.media-amazon.com/images/I/51FaBYwo-KL._AC_SX200_.jpg"},
    },
    # ── MLB ──
    "dodgers": {
        "jersey": {"asin": "B0D9KPCKDH", "name": "Jersey Ohtani Alt.", "brand": "Outerstuff",
                   "img": "https://m.media-amazon.com/images/I/710WPsyxp+L._AC_SX200_.jpg"},
    },
    "yankees": {
        "jersey": {"asin": "B0D9MTYCRX", "name": "Jersey Aaron Judge", "brand": "Outerstuff",
                   "img": "https://m.media-amazon.com/images/I/81nnAt+GOYL._AC_SX200_.jpg"},
    },
    # ── NFL ──
    "cowboys": {
        "jersey": {"asin": "B0F45WPRLY", "name": "Camiseta oficial", "brand": "FOCO",
                   "img": "https://m.media-amazon.com/images/I/71qp-FWjBrL._AC_SX200_.jpg"},
    },
    "chiefs": {
        "jersey": {"asin": "B0FY7NNM3Y", "name": "Jersey Mahomes", "brand": "NFL Pro Line",
                   "img": "https://m.media-amazon.com/images/I/81yl1CeEQEL._AC_SX200_.jpg"},
    },
    "raiders": {
        "jersey": {"asin": "B0FTTNDCNH", "name": "Jersey Raiders", "brand": "NFL Pro Line",
                   "img": "https://m.media-amazon.com/images/I/71svSxym4WL._AC_SX200_.jpg"},
    },
    # ── NBA ──
    "lakers": {
        "jersey": {"asin": "B0CKCZF66D", "name": "Jersey LeBron James", "brand": "Nike",
                   "img": "https://m.media-amazon.com/images/I/71rKzitOGfL._AC_SX200_.jpg"},
    },
    "warriors": {
        "jersey": {"asin": "B0CKD6LX56", "name": "Jersey Stephen Curry", "brand": "Nike",
                   "img": "https://m.media-amazon.com/images/I/61oNp4b6EqL._AC_SX200_.jpg"},
    },
    # ── Europa ──
    "real-madrid": {
        "jersey": {"asin": "B0FH7CJT1C", "name": "Jersey Local 25/26", "brand": "adidas",
                   "img": "https://m.media-amazon.com/images/I/61VBS366HwL._AC_SX200_.jpg"},
    },
    "barcelona": {
        "jersey": {"asin": "B0FP2QD1QM", "name": "Jersey 25/26", "brand": "Nike",
                   "img": "https://m.media-amazon.com/images/I/616x14NyV1L._AC_SX200_.jpg"},
    },
    "inter-miami": {
        "jersey": {"asin": "B0D6Z3918S", "name": "Jersey Messi 25/26", "brand": "adidas",
                   "img": "https://m.media-amazon.com/images/I/61n9+sNi1JL._AC_SX200_.jpg"},
    },
    # ── Europa (nuevos) ──
    "as-roma": {
        "jersey": {"asin": "B0FKDBM9YY", "name": "Jersey Local 25/26", "brand": "adidas",
                   "img": ""},
    },
    "leverkusen": {
        "jersey": {"asin": "B0GWFY1P53", "name": "Jersey Visitante 25/26", "brand": "New Balance",
                   "img": ""},
    },
    "ajax": {
        "jersey": {"asin": "B0FJPXX6KC", "name": "Jersey Local 25/26", "brand": "adidas",
                   "img": ""},
    },
    "benfica": {
        "jersey": {"asin": "B0GHPBP8D4", "name": "Jersey Local 25/26", "brand": "adidas",
                   "img": ""},
    },
    "porto": {
        "jersey": {"asin": "B0CD4X4Z65", "name": "Jersey Local", "brand": "New Balance",
                   "img": ""},
    },
    # ── Sudamérica (nuevos) ──
    "boca-juniors": {
        "jersey": {"asin": "B0FKBCK6DW", "name": "Jersey Local 25/26", "brand": "adidas",
                   "img": ""},
    },
    "river-plate": {
        "jersey": {"asin": "B0FKD17BG1", "name": "Jersey Local 25/26", "brand": "adidas",
                   "img": ""},
    },
    "barcelona-sc": {
        "jersey": {"asin": "B0FQY7VSSG", "name": "Jersey Centenario", "brand": "BSC Oficial",
                   "img": ""},
    },
}

# ── Streaming Providers (central config) ─────────────────
# Single source of truth for streaming platforms. Maps channel display
# names → provider info for contextual monetization: when a game
# broadcasts on one of these channels, the channel tag becomes a link.
# Keys must match the CHANNEL_ALIASES display name (after normalization).
#
# IMPORTANT (policy):
# - "is_affiliate": True ONLY when we have a REAL affiliate program
#   (tracked URL). Otherwise False and "affiliate_url" stays None.
# - CTAs must be NEUTRAL ("Ver en X"). NO invented promos ("30 días
#   gratis", "prueba gratis", "descuento") unless the deal is confirmed —
#   then set "cta_promo" explicitly along with the affiliate program.
# - When an affiliate deal lands: set AFFILIATE_<KEY> env var (or
#   affiliate_url here) and flip is_affiliate=True. Nothing else changes.
STREAMING_AFFILIATES = {
    "Prime Video": {
        "key": "amazon",
        "name": "Prime Video",
        "aliases": ["prime video", "amazon prime", "amazon"],
        "url": os.getenv("AFFILIATE_AMAZON", "") or "https://kdbov.com/g/6osk6x1ky49d38be8ce0ce4f0d0bb0/",
        "affiliate_url": os.getenv("AFFILIATE_AMAZON", "") or "https://kdbov.com/g/6osk6x1ky49d38be8ce0ce4f0d0bb0/",
        "cta": "Ver en Prime Video",
        "countries": ["MX", "US"],
        "is_affiliate": True,  # Admitad — Amazon Prime Video LATAM
        "bg": "#00a8e1", "color": "white",
    },
    "ViX": {
        "key": "vix",
        "name": "ViX",
        "aliases": ["vix", "vix premium"],
        "url": os.getenv("AFFILIATE_VIX", "") or "https://www.vix.com/es-es/on-demand",
        "affiliate_url": os.getenv("AFFILIATE_VIX", "") or None,
        "cta": "Ver en ViX",
        "countries": ["MX", "US"],
        "is_affiliate": False,
        "bg": "#6d28d9", "color": "white",
    },
    "ESPN+": {
        "key": "espnplus",
        "name": "ESPN+",
        "aliases": ["espn+", "espn plus"],
        "url": os.getenv("AFFILIATE_ESPNPLUS", "") or "https://plus.espn.com/",
        "affiliate_url": os.getenv("AFFILIATE_ESPNPLUS", "") or None,
        "cta": "Ver en ESPN+",
        "countries": ["US"],
        "is_affiliate": False,
        "bg": "#d00", "color": "white",
    },
    "Peacock": {
        "key": "peacock",
        "name": "Peacock",
        "aliases": ["peacock", "peacock tv"],
        "url": os.getenv("AFFILIATE_PEACOCK", "") or "https://www.peacocktv.com/sports",
        "affiliate_url": os.getenv("AFFILIATE_PEACOCK", "") or None,
        "cta": "Ver en Peacock",
        "countries": ["US"],
        "is_affiliate": False,
        "bg": "#000", "color": "#c8ff00",
    },
    "Paramount+": {
        "key": "paramount",
        "name": "Paramount+",
        "aliases": ["paramount+", "paramount plus"],
        "url": os.getenv("AFFILIATE_PARAMOUNT", "") or "https://www.paramountplus.com/sports/",
        "affiliate_url": os.getenv("AFFILIATE_PARAMOUNT", "") or None,
        "cta": "Ver en Paramount+",
        "countries": ["MX", "US"],
        "is_affiliate": False,
        "bg": "#0064ff", "color": "white",
    },
    "Apple TV+": {
        "key": "appletv",
        "name": "Apple TV+",
        "aliases": ["apple tv+", "apple tv"],
        "url": os.getenv("AFFILIATE_APPLETV", "") or "https://tv.apple.com/",
        "affiliate_url": os.getenv("AFFILIATE_APPLETV", "") or None,
        "cta": "Ver en Apple TV+",
        "countries": ["MX", "US"],
        "is_affiliate": False,
        "bg": "#1d1d1f", "color": "white",
    },
    "MLS Season Pass": {
        "key": "appletv",
        "name": "MLS Season Pass",
        "aliases": ["mls season pass"],
        "url": os.getenv("AFFILIATE_APPLETV", "") or "https://tv.apple.com/channel/tvs.sbd.7000",
        "affiliate_url": os.getenv("AFFILIATE_APPLETV", "") or None,
        "cta": "Ir a MLS Season Pass",
        "countries": ["MX", "US"],
        "is_affiliate": False,
        "bg": "#1d1d1f", "color": "white",
    },
    "MLB.TV": {
        "key": "mlbtv",
        "name": "MLB.TV",
        "aliases": ["mlb.tv", "mlb tv"],
        "url": os.getenv("AFFILIATE_MLBTV", "") or "https://www.mlb.com/tv",
        "affiliate_url": os.getenv("AFFILIATE_MLBTV", "") or None,
        "cta": "Ir a MLB.TV",
        "countries": ["MX", "US", "VE", "DO"],
        "is_affiliate": False,
        "bg": "#002d72", "color": "white",
    },
    "NFL+": {
        "key": "nflplus",
        "name": "NFL+",
        "aliases": ["nfl+", "nfl plus"],
        "url": os.getenv("AFFILIATE_NFLPLUS", "") or "https://www.nfl.com/plus/",
        "affiliate_url": os.getenv("AFFILIATE_NFLPLUS", "") or None,
        "cta": "Ir a NFL+",
        "countries": ["US"],
        "is_affiliate": False,
        "bg": "#013369", "color": "white",
    },
    "Max": {
        "key": "max",
        "name": "Max",
        "aliases": ["max", "hbo max"],
        "url": os.getenv("AFFILIATE_MAX", "") or "https://www.max.com/",
        "affiliate_url": os.getenv("AFFILIATE_MAX", "") or None,
        "cta": "Ver en Max",
        "countries": ["MX", "US"],
        "is_affiliate": False,
        "bg": "#002be7", "color": "white",
    },
    "Disney+": {
        "key": "disneyplus",
        "name": "Disney+",
        "aliases": ["disney+", "disney plus", "star+"],
        "url": os.getenv("AFFILIATE_DISNEYPLUS", "") or "https://grfpr.com/g/z1w3b3celh9d38be8ce05c1634180b/",
        "affiliate_url": os.getenv("AFFILIATE_DISNEYPLUS", "") or "https://grfpr.com/g/z1w3b3celh9d38be8ce05c1634180b/",
        "cta": "Ver en Disney+",
        "countries": ["MX", "AR", "CL", "CO", "PE", "EC", "VE", "DO", "PA"],
        # Admitad — Disney+ LATAM. Programa aceptado el 07/10/2026.
        # Disney+ es uno de los canales que más aparece en el sitio: lleva ESPN
        # en México, y sale en casi todo partido de MLB y NHL.
        # Los países son los de LATAM donde hay tráfico; conviene confirmar en
        # el panel de Admitad cuáles cubre el programa — un clic desde un país
        # no cubierto no infringe nada, simplemente no paga.
        "is_affiliate": True,
        "bg": "#113ccf", "color": "white",
    },
    "ESPN MX": {
        "key": "disneyplus",
        "name": "ESPN MX",
        "aliases": ["espn mx", "espn mexico"],
        "url": os.getenv("AFFILIATE_DISNEYPLUS", "") or "https://grfpr.com/g/z1w3b3celh9d38be8ce05c1634180b/",
        "affiliate_url": os.getenv("AFFILIATE_DISNEYPLUS", "") or "https://grfpr.com/g/z1w3b3celh9d38be8ce05c1634180b/",
        "cta": "ESPN en Disney+",
        "countries": ["MX"],
        # Mismo programa que Disney+: en México, ESPN se ve dentro de Disney+.
        "is_affiliate": True,
        "bg": "#d00", "color": "white",
    },
}

# ── is_affiliate se deduce solo ──────────────────────────
#
# Antes había que tocar dos cosas para activar un afiliado: poner la variable
# de entorno en Render Y cambiar `is_affiliate` a True aquí, con un deploy de
# por medio. Dos pasos para una sola decisión es una forma segura de que algún
# día quede la variable puesta y el flag en False: el enlace cobraría comisión
# y el sitio seguiría sin declararlo como publicidad. Eso no es un descuido
# cosmético, es publicidad sin declarar.
#
# Ahora la fuente de verdad es una sola: si hay `affiliate_url`, es afiliado.
# Poner la variable en Render basta para que el enlace se marque, se declare y
# se mida. Quitarla lo apaga entero, sin deploy.
for _proveedor in STREAMING_AFFILIATES.values():
    _proveedor["is_affiliate"] = bool(_proveedor.get("affiliate_url"))
del _proveedor


def _norma_canal(nombre: str) -> str:
    """'Disney Plus', 'disney+', 'DISNEY  PLUS' → la misma llave."""
    return re.sub(r"[^a-z0-9+]+", "", (nombre or "").lower())


class _AfiliadosPorCanal(dict):
    """STREAMING_AFFILIATES, pero .get() también entiende los alias.

    Por qué existe. Las plantillas preguntan `streaming_aff.get(b.channel)`
    con el nombre tal como llega de la API: "Disney Plus", "Star+",
    "Amazon Prime". Ninguno de esos es una clave del diccionario —las claves
    son "Disney+" y "Prime Video"—, así que .get() devolvía None y el canal
    se pintaba como etiqueta gris sin enlace.

    Eso significa que los clics de los DOS únicos programas que hoy pagan
    (Disney+ y Prime Video) se estaban tirando a la basura en game.html,
    team.html e index.html. El campo "aliases" estaba escrito en cada entrada
    desde el principio; simplemente nadie lo leía: era código muerto.

    Se resuelve aquí, en la estructura, y no en cada plantilla, porque así
    las cuatro que ya llaman .get() quedan arregladas sin tocarlas y las que
    se escriban mañana nacen bien. Iterar (.items(), .keys()) no cambia: solo
    la búsqueda por nombre es más tolerante.
    """

    def __init__(self, base: dict):
        super().__init__(base)
        self._por_alias = {}
        for nombre, datos in base.items():
            for etiqueta in [nombre] + list(datos.get("aliases") or []):
                # El nombre canónico manda: si un alias de otro servicio choca
                # con un nombre real, gana el nombre real.
                clave = _norma_canal(etiqueta)
                if clave not in self._por_alias or etiqueta == nombre:
                    self._por_alias[clave] = nombre

    def _resolver(self, nombre):
        if not isinstance(nombre, str):
            return None
        # dict.__contains__ a propósito: `nombre in self` llamaría a nuestro
        # __contains__, que vuelve aquí, y se va en recursión infinita.
        if dict.__contains__(self, nombre):
            return nombre
        return self._por_alias.get(_norma_canal(nombre))

    def get(self, nombre, default=None):
        canonico = self._resolver(nombre)
        return dict.get(self, canonico, default) if canonico else default

    def __contains__(self, nombre):
        return self._resolver(nombre) is not None


STREAMING_AFFILIATES = _AfiliadosPorCanal(STREAMING_AFFILIATES)

# Alias for new code — same object, clearer name
PROVIDERS = STREAMING_AFFILIATES

# ── ESPN Sports & Leagues ────────────────────────────────
# slug -> (sport, league, display_name, emoji)
LEAGUES = {
    # Futbol
    "liga-mx":       ("soccer", "mex.1",        "Liga MX",          "\u26bd"),
    "liga-mx-femenil": ("soccer", "mex.w.1",     "Liga MX Femenil",  "\u26bd"),
    "mls":           ("soccer", "usa.1",         "MLS",              "\u26bd"),
    # "Expansi\u00f3n" CON TILDE, corregido el 18/11/2026. No es cosm\u00e9tica: este
    # string es la CLAVE con la que la liga se busca en _PAIS_DE_LIGA,
    # _MERCADOS_LIGA y _DEPORTE_POR_LIGA. Mientras estuvo sin tilde, cualquier
    # entrada escrita bien en esos mapas no habr\u00eda encajado nunca. Mismo caso
    # que "Primera Federacion" el 12/11.
    "liga-expansion": ("soccer", "mex.2",        "Liga Expansi\u00f3n MX","\u26bd"),
    "premier-league":("soccer", "eng.1",         "Premier League",   "\u26bd"),
    "la-liga":       ("soccer", "esp.1",         "La Liga",          "\u26bd"),
    # Segunda espa\u00f1ola, a\u00f1adida el 04/11/2026. El nombre oficial desde 2023 es
    # LaLiga Hypermotion; "Segunda Divisi\u00f3n" se cubre en los alias y en el
    # texto SEO, que es como lo escribe la gente.
    "segunda":       ("soccer", "esp.2",         "LaLiga Hypermotion", "\u26bd"),
    # Primera Federacion (tercera categoria del futbol espanol), anadida el
    # 11/11/2026. Van DOS entradas y no una porque la competicion se juega en
    # dos grupos geograficos con tablas separadas, y porque nuestro parseo de
    # fuentes es "sportsdb:<un id>" (sports_api, league.split(":")[1]): no
    # admite dos ids en un renglon. Antes que tocar seis puntos de llamada
    # para soportarlo, dos ligas, que ademas es como las nombra la RFEF.
    #
    # POR QUE ESTA LIGA Y NO OTRA. Es la que respalda el dato, no una
    # corazonada. Espana convierte al 3,6% de CTR contra el 1,9% del sitio
    # entero, en la MISMA posicion media (8,5), y sus mejores paginas son
    # clubes modestos: Poblense 9,4%, Auriense/Cented Academy 98 clics,
    # Sporting Hortaleza 3,7%. Hoy solo los vemos la noche que les toca Copa
    # del Rey. Son equipos de Primera y Segunda Federacion: esto los pone 38
    # jornadas en vez de una noche.
    #
    # VERIFICADO EL 11/11/2026 antes de escribir una linea:
    #   \u00b7 TheSportsDB eventsseason 2026-2027: G1 380 partidos (28/08/26 a
    #     23/05/27), G2 380 (29/08/26 a 23/05/27). Conteos completos.
    #   \u00b7 Los 40 equipos NO chocan con ninguno de los 492 slugs que ya
    #     existen, ni uno.
    #   \u00b7 Que Cultural Leonesa, Mirandes, Huesca, Cartagena, Zaragoza, Real
    #     Murcia, Alcorcon y Hercules esten aqui y no en Segunda parecia un
    #     error de datos. No lo es: los 22 equipos de esp.2 en ESPN no
    #     solapan con estas dos listas en NINGUN nombre. Dos fuentes
    #     independientes, de acuerdo.
    #
    # OJO: lookup_all_teams.php devuelve VACIO para las dos. Los equipos
    # salen de los propios partidos (idHomeTeam, strHomeTeamBadge y strVenue
    # si vienen). No habra enriquecido de lookupteam: ni descripcion, ni
    # redes, ni estadio fuera del que trae el partido.
    "primera-federacion-g1": ("soccer", "sportsdb:5086", "Primera Federación G1", "\u26bd"),
    "primera-federacion-g2": ("soccer", "sportsdb:5088", "Primera Federación G2", "\u26bd"),
    # Liga F — primera division del futbol femenino espanol (13/11/2026).
    #
    # VERIFICADO ANTES DE ANADIRLA:
    #   · TheSportsDB id 5106, temporada 2026-2027: 240 partidos del
    #     29/08/2026 al 23/05/2027. Conteo completo, no truncado.
    #   · Los 16 equipos no chocan con ningun slug de los que ya hay: todos
    #     llevan sufijo (Femenino, Femeni, Women, Gloriosas, CFF).
    #     Comprobado contra La Liga, Hypermotion y Liga Endesa, que es donde
    #     estan los homonimos masculinos.
    #
    # DERECHOS DE TV 2026/27, y aqui hay que ser honesto con la fuente:
    #   DAZN lleva los 8 partidos de cada jornada; RTVE y TV3/3Cat emiten
    #   CUATRO por jornada EN ABIERTO, repartidos entre las dos. Contrato
    #   hasta 2028/29.
    #   Sale de prensa de agosto de 2026 (Sportcal, Advanced Television,
    #   iusport, lasfutbolistas), que coinciden entre si. NO se llego a la
    #   fuente primaria. Si alguien lo revisa, el sitio es ligaf.es.
    #
    # Lo del abierto es lo que mas nos importa: cuatro partidos gratis por
    # jornada en RTVE y TV3 es justo la respuesta que busca quien escribe
    # "donde ver" sin querer pagar.
    "liga-f":        ("soccer", "sportsdb:5106", "Liga F",           "⚽"),
    "serie-a":       ("soccer", "ita.1",         "Serie A",          "\u26bd"),
    "bundesliga":    ("soccer", "ger.1",         "Bundesliga",       "\u26bd"),
    "ligue-1":       ("soccer", "fra.1",         "Ligue 1",         "\u26bd"),
    "champions":     ("soccer", "uefa.champions","Champions League", "\u26bd"),
    "europa-league": ("soccer", "uefa.europa",   "Europa League",    "\u26bd"),
    "liga-portugal": ("soccer", "por.1",         "Liga Portugal",    "\u26bd"),
    "eredivisie":    ("soccer", "ned.1",         "Eredivisie",       "\u26bd"),
    "concacaf-cl":   ("soccer", "concacaf.champions", "Concacaf Champions Cup", "\u26bd"),
    "copa-america":  ("soccer", "conmebol.america", "Copa America",  "\u26bd"),
    "world-cup":     ("soccer", "fifa.world",    "Copa del Mundo",   "\u26bd"),
    "liga-colombia":  ("soccer", "col.1",         "Liga BetPlay",     "\u26bd"),
    "liga-argentina": ("soccer", "arg.1",         "Liga Argentina",   "\u26bd"),
    "liga-ecuador":   ("soccer", "ecu.1",         "LigaPro Ecuador",  "\u26bd"),
    # ESPN no publica la LPF: probe nueve codigos y los nueve dan 400. TheSportsDB
    # si la tiene (id 4819, "Panama Liga Panamena de Futbol"). Verificado el
    # 18/09/2026: 19 partidos proximos desde la jornada 9 y 15 jugados con
    # marcador, con equipos y estadios reales. Panama es el 8% de los clics.
    "liga-panama":    ("soccer", "sportsdb:4819", "LPF Panam\u00e1",  "\u26bd"),
    "liga-chile":     ("soccer", "chi.1",         "Primera Chile",    "\u26bd"),
    "liga-peru":      ("soccer", "per.1",         "Liga 1 Per\u00fa", "\u26bd"),
    "libertadores":   ("soccer", "conmebol.libertadores", "Copa Libertadores", "\u26bd"),
    "sudamericana":   ("soccer", "conmebol.sudamericana", "Copa Sudamericana", "\u26bd"),
    # Copas dom\u00e9sticas
    "copa-del-rey":   ("soccer", "esp.copa_del_rey",     "Copa del Rey",      "\u26bd"),
    "fa-cup":         ("soccer", "eng.fa",               "FA Cup",            "\u26bd"),
    "carabao-cup":    ("soccer", "eng.league_cup",       "Carabao Cup",       "\u26bd"),
    "dfb-pokal":      ("soccer", "ger.dfb_pokal",        "DFB-Pokal",         "\u26bd"),
    "coppa-italia":   ("soccer", "ita.coppa_italia",     "Coppa Italia",      "\u26bd"),
    "coupe-de-france":("soccer", "fra.coupe_de_france",  "Coupe de France",   "\u26bd"),
    "us-open-cup":    ("soccer", "usa.open",             "US Open Cup",       "\u26bd"),
    "copa-argentina": ("soccer", "arg.copa",             "Copa Argentina",    "\u26bd"),
    # Copas internacionales
    "leagues-cup":    ("soccer", "concacaf.leagues.cup",  "Leagues Cup",       "\u26bd"),
    "club-world-cup": ("soccer", "fifa.cwc",             "Club World Cup",    "\u26bd"),
    # Selecciones
    "euro":           ("soccer", "uefa.euro",            "Eurocopa",          "\u26bd"),
    "gold-cup":       ("soccer", "concacaf.gold",        "Copa Oro",          "\u26bd"),
    "wcq-conmebol":   ("soccer", "fifa.worldq.conmebol", "Eliminatorias CONMEBOL", "\u26bd"),
    "wcq-concacaf":   ("soccer", "fifa.worldq.concacaf", "Eliminatorias CONCACAF", "\u26bd"),
    "nations-league": ("soccer", "uefa.nations",         "UEFA Nations League", "\u26bd"),
    "concacaf-nations":("soccer","concacaf.nations.league","CONCACAF Nations League","\u26bd"),
    "club-friendly": ("soccer", "fifa.friendly", "Amistosos",        "\u26bd"),
    # Futbol Americano
    "nfl":           ("football", "nfl",         "NFL",              "\U0001f3c8"),
    "college-football": ("football", "college-football", "Fútbol Americano Universitario", "🏈"),
    # Basquetbol
    "nba":           ("basketball", "nba",       "NBA",              "\U0001f3c0"),
    "wnba":          ("basketball", "wnba",      "WNBA",            "\U0001f3c0"),
    "lnbp":          ("basketball", "sportsdb:5119", "LNBP",        "\U0001f3c0"),
    # Liga Endesa (ACB): la liga grande de basquet de Espana. ESPN no la publica
    # (basketball/esp.acb da 400); TheSportsDB si, con el id 4408.
    "liga-endesa":   ("basketball", "sportsdb:4408", "Liga Endesa", "\U0001f3c0"),
    # Basquet español de nicho. Marca y AS cubren la ACB; estas tres casi no.
    # Comprobado contra TheSportsDB antes de añadirlas: las tres tienen la
    # temporada 2026-27 cargada (315, 364 y 240 partidos). La ASOBAL y el
    # rugby se quedaron fuera por lo contrario — ahí sólo hay 2025-26.
    "primera-feb":   ("basketball", "sportsdb:5134", "Primera FEB", "\U0001f3c0"),
    "segunda-feb":   ("basketball", "sportsdb:5509", "Segunda FEB", "\U0001f3c0"),
    "liga-femenina": ("basketball", "sportsdb:5486", "Liga Femenina Endesa", "\U0001f3c0"),
    # Beisbol
    "mlb":           ("baseball", "mlb",         "MLB",              "\u26be"),
    "lmp":           ("baseball", "sportsdb:5109", "Liga Mexicana del Pac\u00edfico", "\u26be"),
    "lmb":           ("baseball", "sportsdb:5064", "Liga Mexicana de B\u00e9isbol",   "\u26be"),
    "lvbp":          ("baseball", "sportsdb:5112", "LVBP",             "\u26be"),
    "lidom":         ("baseball", "sportsdb:lidom", "LIDOM",           "\u26be"),
    # Liga FUTVE (primera divisi\u00f3n de f\u00fatbol de Venezuela).
    #
    # Entra por el video, no por el SEO. Medido en Google Trends Venezuela el
    # 24/10/2026, 12 meses: "futve", "caracas fc" y "leones del caracas" est\u00e1n
    # los tres en 2-5 sobre 100, contra "lvbp" en 50-85. Pero
    # /equipo/leones-del-caracas es nuestra mejor p\u00e1gina venezolana (1.014
    # impresiones en 90 d\u00edas), as\u00ed que ese nivel de demanda s\u00ed da tr\u00e1fico.
    #
    # Lo que la hace distinta: IVC Networks la transmite gratis, en directo y
    # con la inserci\u00f3n habilitada, y nadie la agrega. Es la \u00fanica liga donde
    # podemos pasar de "d\u00f3nde ver" a "aqu\u00ed mismo". Ver video_canales.json.
    #
    # Calendario verificado el 24/10/2026: TheSportsDB 4513 devolvi\u00f3 20
    # partidos pr\u00f3ximos con hora y 14 equipos.
    "futve":         ("soccer", "sportsdb:4513", "Liga FUTVE",        "\u26bd"),
    # Hockey
    "nhl":           ("hockey", "nhl",           "NHL",              "\U0001f3d2"),
    # Combate
    "ufc":           ("mma", "ufc",             "UFC",              "🥊"),
    "boxeo":         ("boxing", "boxing",       "Boxeo",            "🥊"),  # sin API: boxing_events.json
    # Motorsport
    "f1":            ("racing", "f1",            "Formula 1",        "🏎️"),
    "motogp":        ("racing", "motogp",        "MotoGP",           "🏍️"),  # sin ESPN: TheSportsDB via events_api
}

# Leagues that don't show team names well (individual sports)
# Only loaded when explicitly filtered, not on homepage
LEAGUES_INDIVIDUAL = {
    "nascar":        ("racing", "nascar-premier", "NASCAR",          "🏁"),
    "indycar":       ("racing", "irl",           "IndyCar",          "🏎️"),
    # El emoji decía literalmente "TEN", y así salía en el H1 de la página:
    # "TEN ATP Tennis en vivo hoy". Las demás ligas sí traen emoji.
    "atp":           ("tennis", "atp",           "ATP Tennis",       "\U0001F3BE"),
    "wta":           ("tennis", "wta",           "WTA Tennis",       "\U0001F3BE"),
    "pga":           ("golf", "pga",             "PGA Tour",         "\u26f3"),
}

# Combined for lookups
ALL_LEAGUES = {**LEAGUES, **LEAGUES_INDIVIDUAL}


# Deep link sport slugs per casino
_BETSSON_SPORTS = {
    "soccer": "futbol", "baseball": "beisbol", "basketball": "basquetbol",
    "football": "futbol-americano", "hockey": "hockey-sobre-hielo",
    "mma": "artes-marciales-mixtas", "boxing": "boxeo",
    "motorsports": "automovilismo", "tennis": "tenis",
}


# ── Un mismo servicio, un programa distinto por país ─────────────────────────
#
# Disney+ tiene DOS programas en Admitad y no se solapan:
#
#   Disney+ LATAM (34712)      → México, Colombia, Argentina, Brasil, Chile
#   DisneyPlus Many GEOs       → España y el resto de Europa
#
# Verificado en el panel el 24/09/2026, leyendo la lista de regiones de cada
# ficha. Importa porque mandar a un español por el enlace de LATAM no paga:
# la venta cae fuera de la región del programa y no se registra. Sería un
# redirect de más que además no cobra.
#
# Y si el visitante está en un país que no cubre NINGÚN programa —Venezuela,
# Panamá, República Dominicana, Estados Unidos— va al enlace normal. Meterlo
# por un enlace de afiliado que no le corresponde no genera comisión, solo le
# añade un salto y nos deja un clic marcado como publicidad que nunca lo fue.
_PAISES_POR_PROGRAMA = {
    "disneyplus": {
        "limpio": "https://www.disneyplus.com/",
        "programas": {
            # Admitad — Disney+ LATAM, programa aceptado el 07/10/2026.
            # Los países son los que declara el propio programa; a un visitante
            # de fuera se le manda al enlace limpio, que no paga pero tampoco
            # atribuye mal la venta.
            ("AFFILIATE_DISNEYPLUS",
             "https://grfpr.com/g/z1w3b3celh9d38be8ce05c1634180b/"):
                {"MX", "CO", "AR", "BR", "CL"},
            "AFFILIATE_DISNEYPLUS_ES": {"ES", "PT", "IT", "FR", "DE", "GB", "IE", "NL",
                                        "BE", "AT", "CH", "DK", "SE", "NO", "FI", "PL",
                                        "CZ", "SK", "HU", "RO", "BG", "HR", "GR", "LT",
                                        "LU", "TR"},
        },
    },
}


def url_afiliado_por_pais(key: str, country: str) -> str | None:
    """Enlace de afiliado que corresponde a ese país, o None si ninguno.

    None no es un error: significa "este visitante no entra en ningún
    programa, mándalo al sitio normal".
    """
    config_key = _PAISES_POR_PROGRAMA.get(key)
    if not config_key:
        return None
    pais = (country or "").upper()
    if not pais:
        return None
    for entrada, paises in config_key["programas"].items():
        if pais not in paises:
            continue
        # Cada programa puede declararse de dos formas:
        #   "AFFILIATE_X"                      → solo variable de entorno
        #   ("AFFILIATE_X", "https://...")     → variable, y enlace por defecto
        #
        # El segundo caso existe porque el 08/10/2026 el enlace de Disney+
        # LATAM estaba escrito en STREAMING_AFFILIATES pero nunca se usaba:
        # esta función lo pisaba antes, buscaba AFFILIATE_DISNEYPLUS en el
        # entorno, no la encontraba —no estaba dada de alta en Render— y
        # devolvía None, así que el visitante acababa en disneyplus.com sin
        # pasar por el afiliado. Un clic regalado.
        #
        # Con el valor por defecto en el código, el enlace funciona desde el
        # despliegue y la variable de entorno sigue mandando si algún día hay
        # que rotarlo sin tocar el repositorio.
        if isinstance(entrada, tuple):
            variable, por_defecto = entrada
        else:
            variable, por_defecto = entrada, None
        return os.getenv(variable, "").strip() or por_defecto
    return None


def get_affiliate_url(key: str, source: str = "web", sport: str = "",
                      country: str = "") -> str:
    """
    Get affiliate URL with source tracking and optional sport deep link.
    sport: ESPN sport key (soccer, baseball, basketball, etc.)
    country: ISO-2 del visitante. Para los servicios con un programa por
             región (ver _PAISES_POR_PROGRAMA) decide cuál enlace usar.
    """
    aff = AFFILIATES.get(key, {})
    url = aff.get("url", "")
    # Also check streaming affiliates by key
    if not url or url == "#":
        for _ch, saff in STREAMING_AFFILIATES.items():
            if saff["key"] == key:
                url = saff["url"]
                break

    # El enlace por país manda sobre el genérico cuando el servicio tiene
    # programas separados por región.
    if key in _PAISES_POR_PROGRAMA:
        por_pais = url_afiliado_por_pais(key, country)
        if por_pais:
            url = por_pais
        elif country:
            # País conocido y fuera de todo programa: enlace limpio.
            url = _PAISES_POR_PROGRAMA[key]["limpio"]
        # Si no sabemos el país (country vacío), se queda el genérico: es lo
        # que ya pasaba antes y no empeora nada.
    if not url or url == "#":
        return "#"

    # Deep link to sport section when possible
    if sport:
        if key == "betsson" and sport in _BETSSON_SPORTS:
            # Betsson: /apuestas-deportivas/{deporte}
            base = url.split("?")[0].rstrip("/")
            # Betsson affiliate URL is a tracking redirect — append sport as sub2
            separator = "&" if "?" in url else "?"
            return f"{url}{separator}sub1={source}&sub2={sport}"
        elif key in ("jubilee", "vivento"):
            # Jubilee/Vivento: /deportes (SPA, no deeper routes)
            base_domain = "https://www.jubilee.mx" if key == "jubilee" else "https://vivento.mx"
            separator = "&" if "?" in url else "?"
            return f"{base_domain}/deportes?sub1={source}&sub2={sport}"

    separator = "&" if "?" in url else "?"
    return f"{url}{separator}sub1={source}"


def get_short_affiliate_url(key: str, source: str = "web") -> str:
    """
    Short branded link like https://dondever.app/go/betsson?s=twitter.
    Used in tweets/WhatsApp for cleaner display — server redirects to real URL.
    """
    if key not in AFFILIATES:
        return APP_URL
    return f"{APP_URL}/go/{key}?s={source}"


# ── Team Aliases (common names → ESPN names) ───────────
# Allows WhatsApp bot and search to find teams by nicknames
# ── Popular teams for smart search panel ─────────────────
POPULAR_TEAMS = {
    # Liga MX
    "america": {"name": "Club América", "league": "Liga MX"},
    "chivas": {"name": "Chivas Guadalajara", "league": "Liga MX"},
    "cruz-azul": {"name": "Cruz Azul", "league": "Liga MX"},
    "pumas": {"name": "Pumas UNAM", "league": "Liga MX"},
    "tigres": {"name": "Tigres UANL", "league": "Liga MX"},
    "monterrey": {"name": "Rayados de Monterrey", "league": "Liga MX"},
    "toluca": {"name": "Toluca", "league": "Liga MX"},
    "santos": {"name": "Santos Laguna", "league": "Liga MX"},
    "leon": {"name": "Club León", "league": "Liga MX"},
    "pachuca": {"name": "Pachuca", "league": "Liga MX"},
    "atlas": {"name": "Atlas", "league": "Liga MX"},
    "necaxa": {"name": "Necaxa", "league": "Liga MX"},
    "puebla": {"name": "Puebla", "league": "Liga MX"},
    "queretaro": {"name": "Querétaro", "league": "Liga MX"},
    # Era el único de los 18 de Liga MX sin página (07/10/2026).
    "atletico-san-luis": {"name": "Atlético de San Luis", "league": "Liga MX"},
    # Sustituye al Mazatlán FC: el Atlante compró la franquicia y volvió a
    # Liga MX tras 12 años (El Informador, 16/07/2026). Comprobado el
    # 31/10/2026 contra ESPN /soccer/mex.1/teams, que devuelve 18 equipos con
    # Atlante (id 226) y sin Mazatlán. /equipo/atlante ya recibía 76 clics y
    # 3.676 impresiones en 3 meses SIN estar registrado aquí; /equipo/mazatlan
    # tenía 0 y 0, así que no hace falta redirección.
    "atlante": {"name": "Atlante", "league": "Liga MX"},
    "tijuana": {"name": "Club Tijuana", "league": "Liga MX"},
    "juarez": {"name": "FC Juárez", "league": "Liga MX"},
    # Liga MX Femenil
    "america-femenil": {"name": "América Femenil", "league": "Liga MX Femenil"},
    "chivas-femenil": {"name": "Chivas Femenil", "league": "Liga MX Femenil"},
    "tigres-femenil": {"name": "Tigres UANL Femenil", "league": "Liga MX Femenil"},
    "monterrey-femenil": {"name": "Monterrey Femenil", "league": "Liga MX Femenil"},
    "cruz-azul-femenil": {"name": "Cruz Azul Femenil", "league": "Liga MX Femenil"},
    "pumas-femenil": {"name": "Pumas Femenil", "league": "Liga MX Femenil"},
    "pachuca-femenil": {"name": "Pachuca Femenil", "league": "Liga MX Femenil"},
    "toluca-femenil": {"name": "Toluca Femenil", "league": "Liga MX Femenil"},
    "santos-femenil": {"name": "Santos Laguna Femenil", "league": "Liga MX Femenil"},
    "atlas-femenil": {"name": "Atlas Femenil", "league": "Liga MX Femenil"},
    "leon-femenil": {"name": "León Femenil", "league": "Liga MX Femenil"},
    "tijuana-femenil": {"name": "Tijuana Femenil", "league": "Liga MX Femenil"},
    "necaxa-femenil": {"name": "Necaxa Femenil", "league": "Liga MX Femenil"},
    "puebla-femenil": {"name": "Puebla Femenil", "league": "Liga MX Femenil"},
    "queretaro-femenil": {"name": "Querétaro Femenil", "league": "Liga MX Femenil"},
    "mazatlan-femenil": {"name": "Mazatlán Femenil", "league": "Liga MX Femenil"},
    "juarez-femenil": {"name": "FC Juárez Femenil", "league": "Liga MX Femenil"},
    "san-luis-femenil": {"name": "Atlético San Luis Femenil", "league": "Liga MX Femenil"},
    # Premier League
    "liverpool": {"name": "Liverpool", "league": "Premier League"},
    "manchester-city": {"name": "Manchester City", "league": "Premier League"},
    "manchester-united": {"name": "Manchester United", "league": "Premier League"},
    "arsenal": {"name": "Arsenal", "league": "Premier League"},
    "chelsea": {"name": "Chelsea", "league": "Premier League"},
    "tottenham": {"name": "Tottenham", "league": "Premier League"},
    "aston-villa": {"name": "Aston Villa", "league": "Premier League"},
    # La Liga
    "real-madrid": {"name": "Real Madrid", "league": "La Liga"},
    "barcelona": {"name": "FC Barcelona", "league": "La Liga"},
    "atletico-madrid": {"name": "Atlético de Madrid", "league": "La Liga"},
    # Serie A
    "juventus": {"name": "Juventus", "league": "Serie A"},
    "inter-milan": {"name": "Inter de Milán", "league": "Serie A"},
    "ac-milan": {"name": "AC Milan", "league": "Serie A"},
    "napoli": {"name": "Napoli", "league": "Serie A"},
    # Bundesliga
    "bayern": {"name": "Bayern Múnich", "league": "Bundesliga"},
    "borussia-dortmund": {"name": "Borussia Dortmund", "league": "Bundesliga"},
    # Ligue 1
    "psg": {"name": "Paris Saint-Germain", "league": "Ligue 1"},
    # MLS
    "inter-miami": {"name": "Inter Miami", "league": "MLS"},
    "lafc": {"name": "LAFC", "league": "MLS"},
    "la-galaxy": {"name": "LA Galaxy", "league": "MLS"},
    "austin-fc": {"name": "Austin FC", "league": "MLS"},
    "houston-dynamo": {"name": "Houston Dynamo", "league": "MLS"},
    "fc-dallas": {"name": "FC Dallas", "league": "MLS"},
    # NFL
    "cowboys": {"name": "Dallas Cowboys", "league": "NFL"},
    "chiefs": {"name": "Kansas City Chiefs", "league": "NFL"},
    "raiders": {"name": "Las Vegas Raiders", "league": "NFL"},
    "49ers": {"name": "San Francisco 49ers", "league": "NFL"},
    "eagles": {"name": "Philadelphia Eagles", "league": "NFL"},
    "packers": {"name": "Green Bay Packers", "league": "NFL"},
    "steelers": {"name": "Pittsburgh Steelers", "league": "NFL"},
    "dolphins": {"name": "Miami Dolphins", "league": "NFL"},
    "patriots": {"name": "New England Patriots", "league": "NFL"},
    "texans": {"name": "Houston Texans", "league": "NFL"},
    "ravens": {"name": "Baltimore Ravens", "league": "NFL"},
    "bears": {"name": "Chicago Bears", "league": "NFL"},
    "rams": {"name": "Los Angeles Rams", "league": "NFL"},
    "chargers": {"name": "Los Angeles Chargers", "league": "NFL"},
    "broncos": {"name": "Denver Broncos", "league": "NFL"},
    "bills": {"name": "Buffalo Bills", "league": "NFL"},
    "lions": {"name": "Detroit Lions", "league": "NFL"},
    "vikings": {"name": "Minnesota Vikings", "league": "NFL"},
    "bengals": {"name": "Cincinnati Bengals", "league": "NFL"},
    # Era el único de los 32 de NFL sin página (07/10/2026).
    "browns": {"name": "Cleveland Browns", "league": "NFL"},
    "giants-nfl": {"name": "New York Giants", "league": "NFL"},
    "jets": {"name": "New York Jets", "league": "NFL"},
    "saints": {"name": "New Orleans Saints", "league": "NFL"},
    "seahawks": {"name": "Seattle Seahawks", "league": "NFL"},
    "commanders": {"name": "Washington Commanders", "league": "NFL"},
    "cardinals-nfl": {"name": "Arizona Cardinals", "league": "NFL"},
    "buccaneers": {"name": "Tampa Bay Buccaneers", "league": "NFL"},
    "falcons": {"name": "Atlanta Falcons", "league": "NFL"},
    "panthers-nfl": {"name": "Carolina Panthers", "league": "NFL"},
    "colts": {"name": "Indianapolis Colts", "league": "NFL"},
    "jaguars": {"name": "Jacksonville Jaguars", "league": "NFL"},
    "titans": {"name": "Tennessee Titans", "league": "NFL"},
    # NBA
    "lakers": {"name": "Los Angeles Lakers", "league": "NBA"},
    "warriors": {"name": "Golden State Warriors", "league": "NBA"},
    "celtics": {"name": "Boston Celtics", "league": "NBA"},
    "bulls": {"name": "Chicago Bulls", "league": "NBA"},
    "heat": {"name": "Miami Heat", "league": "NBA"},
    "knicks": {"name": "New York Knicks", "league": "NBA"},
    "nuggets": {"name": "Denver Nuggets", "league": "NBA"},
    "bucks": {"name": "Milwaukee Bucks", "league": "NBA"},
    "mavericks": {"name": "Dallas Mavericks", "league": "NBA"},
    "clippers": {"name": "LA Clippers", "league": "NBA"},
    "suns": {"name": "Phoenix Suns", "league": "NBA"},
    "spurs-nba": {"name": "San Antonio Spurs", "league": "NBA"},
    "76ers": {"name": "Philadelphia 76ers", "league": "NBA"},
    "thunder": {"name": "Oklahoma City Thunder", "league": "NBA"},
    "timberwolves": {"name": "Minnesota Timberwolves", "league": "NBA"},
    "cavaliers": {"name": "Cleveland Cavaliers", "league": "NBA"},
    # ── Los 14 que faltaban para tener la NBA completa (07/10/2026) ──
    # Se agregan ahora porque la temporada arranca este mes y la NBA, con ~7
    # partidos diarios de octubre a abril, es lo que sostiene el tráfico cuando
    # MLB se apaga en noviembre. Teníamos 16 de 30.
    "hawks": {"name": "Atlanta Hawks", "league": "NBA"},
    "nets": {"name": "Brooklyn Nets", "league": "NBA"},
    "hornets": {"name": "Charlotte Hornets", "league": "NBA"},
    "pistons": {"name": "Detroit Pistons", "league": "NBA"},
    "rockets": {"name": "Houston Rockets", "league": "NBA"},
    "pacers": {"name": "Indiana Pacers", "league": "NBA"},
    "grizzlies": {"name": "Memphis Grizzlies", "league": "NBA"},
    "pelicans": {"name": "New Orleans Pelicans", "league": "NBA"},
    "magic": {"name": "Orlando Magic", "league": "NBA"},
    "trail-blazers": {"name": "Portland Trail Blazers", "league": "NBA"},
    # Sacramento Kings lleva sufijo: los Kings de la NHL son los de Los Ángeles.
    "kings-nba": {"name": "Sacramento Kings", "league": "NBA"},
    "raptors": {"name": "Toronto Raptors", "league": "NBA"},
    "jazz": {"name": "Utah Jazz", "league": "NBA"},
    "wizards": {"name": "Washington Wizards", "league": "NBA"},
    # WNBA.
    #
    # Es, con diferencia, la página de liga que más clics trae: 420 de los 596
    # de todo /liga/* en tres meses (GSC, 15 jul – 14 oct 2026). El 70%. Y no
    # tenía un solo equipo aquí: funcionaba sola, de rebote, sin ficha propia
    # ni entrada en el sitemap ni "equipos relacionados".
    #
    # Los quince nombres salen del atributo alt de los escudos de ESPN en
    # nuestra propia tabla de posiciones, no de memoria. Importa sobre todo en
    # las dos de 2026: Portland Fire y Toronto Tempo son equipos de expansión
    # y no me fiaba de recordar sus nombres bien.
    #
    # Los slugs de Portland y Connecticut van con ciudad porque "fire" choca
    # con el Chicago Fire de la MLS y "sun" es demasiado genérico.
    "lynx": {"name": "Minnesota Lynx", "league": "WNBA"},
    "valkyries": {"name": "Golden State Valkyries", "league": "WNBA"},
    "aces": {"name": "Las Vegas Aces", "league": "WNBA"},
    "dream": {"name": "Atlanta Dream", "league": "WNBA"},
    "fever": {"name": "Indiana Fever", "league": "WNBA"},
    "mystics": {"name": "Washington Mystics", "league": "WNBA"},
    "wings": {"name": "Dallas Wings", "league": "WNBA"},
    "liberty": {"name": "New York Liberty", "league": "WNBA"},
    "portland-fire": {"name": "Portland Fire", "league": "WNBA"},
    "mercury": {"name": "Phoenix Mercury", "league": "WNBA"},
    "sky": {"name": "Chicago Sky", "league": "WNBA"},
    "sparks": {"name": "Los Angeles Sparks", "league": "WNBA"},
    "tempo": {"name": "Toronto Tempo", "league": "WNBA"},
    "connecticut-sun": {"name": "Connecticut Sun", "league": "WNBA"},
    "storm": {"name": "Seattle Storm", "league": "WNBA"},
    # Primera Federación — tercera categoría del fútbol español (11/11/2026).
    #
    # Los nombres están copiados EXACTAMENTE como los devuelve TheSportsDB en
    # strHomeTeam (ids 5086 y 5088, temporada 2026-2027). No escritos de
    # memoria ni "arreglados": el emparejamiento es por nombre, y si no
    # coinciden la ficha sale vacía. Por eso dice "Gimnàstic" con à catalana,
    # "Cacereño" con ñ y "Athletic Bilbao B" y no "Bilbao Athletic".
    #
    # Las cinco filiales (Athletic Bilbao B, Deportivo Fabril, Atlético
    # Madrileño, Real Madrid Castilla, Villarreal B) se quedan. Son equipos
    # reales de la competición, juegan y la gente los busca.
    "arenas-club": {"name": "Arenas Club", "league": "Primera Federación G1"},
    "athletic-bilbao-b": {"name": "Athletic Bilbao B", "league": "Primera Federación G1"},
    "barakaldo": {"name": "Barakaldo", "league": "Primera Federación G1"},
    "cd-coria": {"name": "CD Coria", "league": "Primera Federación G1"},
    "cacereno": {"name": "Cacereño", "league": "Primera Federación G1"},
    "cultural-leonesa": {"name": "Cultural Leonesa", "league": "Primera Federación G1"},
    "deportivo-fabril": {"name": "Deportivo Fabril", "league": "Primera Federación G1"},
    "extremadura": {"name": "Extremadura", "league": "Primera Federación G1"},
    "lugo": {"name": "Lugo", "league": "Primera Federación G1"},
    "mirandes": {"name": "Mirandés", "league": "Primera Federación G1"},
    "merida": {"name": "Mérida", "league": "Primera Federación G1"},
    "ponferradina": {"name": "Ponferradina", "league": "Primera Federación G1"},
    "pontevedra": {"name": "Pontevedra", "league": "Primera Federación G1"},
    "racing-club-de-ferrol": {"name": "Racing Club de Ferrol", "league": "Primera Federación G1"},
    "real-aviles-industrial": {"name": "Real Avilés Industrial", "league": "Primera Federación G1"},
    "real-union": {"name": "Real Unión", "league": "Primera Federación G1"},
    "ud-logrones": {"name": "UD Logroñés", "league": "Primera Federación G1"},
    "ud-ourense": {"name": "UD Ourense", "league": "Primera Federación G1"},
    "unionistas-de-salamanca": {"name": "Unionistas de Salamanca", "league": "Primera Federación G1"},
    "zamora": {"name": "Zamora", "league": "Primera Federación G1"},
    "alcorcon": {"name": "Alcorcón", "league": "Primera Federación G2"},
    "algeciras": {"name": "Algeciras", "league": "Primera Federación G2"},
    "antequera": {"name": "Antequera", "league": "Primera Federación G2"},
    "atletico-madrileno": {"name": "Atlético Madrileño", "league": "Primera Federación G2"},
    "ce-europa": {"name": "CE Europa", "league": "Primera Federación G2"},
    "cartagena": {"name": "Cartagena", "league": "Primera Federación G2"},
    "gimnastic": {"name": "Gimnàstic", "league": "Primera Federación G2"},
    "huesca": {"name": "Huesca", "league": "Primera Federación G2"},
    "hercules": {"name": "Hércules", "league": "Primera Federación G2"},
    "ibiza": {"name": "Ibiza", "league": "Primera Federación G2"},
    "juventud-torremolinos": {"name": "Juventud Torremolinos", "league": "Primera Federación G2"},
    "rayo-majadahonda": {"name": "Rayo Majadahonda", "league": "Primera Federación G2"},
    "real-jaen": {"name": "Real Jaén", "league": "Primera Federación G2"},
    "real-madrid-castilla": {"name": "Real Madrid Castilla", "league": "Primera Federación G2"},
    "real-murcia": {"name": "Real Murcia", "league": "Primera Federación G2"},
    "real-zaragoza": {"name": "Real Zaragoza", "league": "Primera Federación G2"},
    "sant-andreu": {"name": "Sant Andreu", "league": "Primera Federación G2"},
    "teruel": {"name": "Teruel", "league": "Primera Federación G2"},
    "villarreal-b": {"name": "Villarreal B", "league": "Primera Federación G2"},
    "aguilas": {"name": "Águilas", "league": "Primera Federación G2"},
    # Liga Endesa (ACB) — basquet de España.
    #
    # La liga llevaba meses configurada y la página /liga/liga-endesa servía
    # calendario y resultados, pero sin un solo equipo en esta lista: los
    # nombres salían como texto plano, sin ficha propia, sin entrar al sitemap
    # y sin páginas equipo × país. España es el cuarto país del sitio y el que
    # más crece (+242% en 30 días, 606 usuarios), así que era el hueco más
    # caro que quedaba.
    #
    # Los nombres están copiados EXACTAMENTE como los devuelve nuestro propio
    # pipeline en /liga/liga-endesa (TheSportsDB 4408), no escritos de memoria:
    # si no coinciden, el emparejamiento por nombre falla y la ficha sale vacía.
    # Liga F — los 16 equipos (13/11/2026).
    #
    # DOS CAMPOS DISTINTOS Y NO SON LO MISMO:
    #   "name"       es lo que devuelve TheSportsDB. Va copiado EXACTO,
    #                aunque suene raro, porque el emparejamiento de partidos
    #                es por nombre y si no coincide la ficha sale vacia.
    #   "nombre_seo" es lo que lee la persona. Existe para esto justamente,
    #                igual que con el Deportivo de La Coruna.
    #
    # TheSportsDB mezcla tres idiomas en la misma liga: "Women" en unos,
    # "Femenino" en otros, "Femeni" en los catalanes. Escribir "Athletic Club
    # Women" en un sitio en castellano queda mal, asi que esos cuatro llevan
    # nombre_seo. Los demas ya vienen bien y se dejan como estan: "Barcelona
    # Femeni" y "Espanyol Femeni" son sus nombres reales en catalan, y
    # "Alaves Gloriosas", "Madrid CFF" y "Logrono United" tambien son los
    # suyos; no se "traducen" porque no son traducciones, son nombres.
    # ══ LIGA DE EXPANSIÓN MX — los 16, añadidos el 18/11/2026 ══
    #
    # POR QUÉ: la consulta que más clics nos trae de Estados Unidos en 28 días
    # es "dónde mirar alebrijes de oaxaca contra mineros de zacatecas" —4 clics,
    # 103 impresiones, CTR 3,9 %, posición 5,5— y hasta hoy esta liga tenía
    # CERO equipos aquí. Rankeábamos quintos solo con las fichas /partido/ que
    # se autogeneran; no existía ni una página /equipo/ ni equipo×país.
    #
    # Y EE.UU. es el tráfico que mejor paga del sitio: RPM 126,00, contra 50,72
    # de España y 14,22 de Venezuela. Una visita de allá vale 8,9 venezolanas.
    #
    # LOS NOMBRES SALEN DE NUESTRA PROPIA FUENTE, no de Wikipedia: se leyeron
    # de la tabla de posiciones de /liga/liga-expansion, que la arma ESPN
    # mex.2, que es exactamente contra lo que se emparejan los partidos. Si se
    # copian de otro sitio, el `name` no encaja y la ficha sale vacía.
    #
    # OJO CON CORRECAMINOS: ya existe "correcaminos-uam" (Correcaminos UAM,
    # basquetbol LNBP). Éste es UAT, fútbol, y son equipos distintos. Por eso
    # el slug lleva el sufijo.
    #
    # CANALES: la liga ya tenía ESPN MX + ViX en DEFAULT_LEAGUE_CHANNELS desde
    # antes; NO los he verificado yo. Y para Estados Unidos NO hay canal puesto
    # a propósito: no encontré fuente que confirme quién la emite allá, así que
    # dirá "por confirmar", que es la verdad. Está pendiente de investigar.
    "alebrijes-de-oaxaca": {"name": "Alebrijes de Oaxaca", "league": "Liga Expansión MX"},
    "mineros-de-zacatecas": {"name": "Mineros de Zacatecas", "league": "Liga Expansión MX"},
    "atletico-la-paz": {"name": "Club Atlético La Paz", "league": "Liga Expansión MX"},
    "atletico-morelia": {"name": "Club Atlético Morelia", "league": "Liga Expansión MX"},
    "leones-negros": {"name": "Leones Negros", "league": "Liga Expansión MX"},
    "piratas-campeche": {"name": "Piratas", "league": "Liga Expansión MX"},
    "cancun-fc": {"name": "Cancún FC", "league": "Liga Expansión MX"},
    "venados-fc": {"name": "Venados FC", "league": "Liga Expansión MX"},
    "durango": {"name": "Durango", "league": "Liga Expansión MX"},
    "tlaxcala-fc": {"name": "Tlaxcala FC", "league": "Liga Expansión MX"},
    "tapatio": {"name": "Tapatío", "league": "Liga Expansión MX"},
    "correcaminos-uat": {"name": "Correcaminos UAT", "league": "Liga Expansión MX"},
    "dorados-de-sinaloa": {"name": "Dorados de Sinaloa", "league": "Liga Expansión MX"},
    "jaiba-brava": {"name": "Club Jaiba Brava", "league": "Liga Expansión MX"},
    "cruz-azul-hidalgo": {"name": "Cruz Azul Hidalgo", "league": "Liga Expansión MX"},
    "tepatitlan-fc": {"name": "Tepatitlán FC", "league": "Liga Expansión MX"},

    # ══ PRIMERA FEB — los 18, añadidos el 22/11/2026 ══
    #
    # POR QUÉ: la liga llevaba meses configurada (TheSportsDB 5134) y la
    # página /liga/primera-feb servía calendario y resultados, pero con CERO
    # equipos aquí y CERO canales. Rankeamos primeros en España para sus
    # consultas solo con las fichas /partido/ autogeneradas: ni una página
    # /equipo/, ni sitemap, ni equipo × país. España es hoy el 2º país en
    # ingresos del sitio y el 1º en clics.
    #
    # LOS NOMBRES SALEN DE NUESTRA PROPIA FUENTE: se leyeron de
    # eventsseason.php?id=5134&s=2026-2027, que es exactamente contra lo que
    # se emparejan los partidos. Copiarlos de Wikipedia o del patrocinador
    # ("Movistar Estudiantes", "Cajasiete Gran Canaria") rompería el
    # emparejamiento y la ficha saldría vacía.
    #
    # CUATRO COLISIONES DE SLUG, todas resueltas con sufijo, igual que
    # correcaminos-uat: ya existen "estudiantes" (Estudiantes de La Plata,
    # fútbol argentino), "zamora" (Zamora CF, Primera Federación G1),
    # "granada" y "cordoba" (LaLiga Hypermotion). Son clubes distintos.
    #
    # nombre_seo donde el nombre de la fuente está sin acento o es ambiguo
    # fuera de su contexto: "Estudiantes" a secas, en un sitio que ya tiene
    # al de La Plata, no sirve; y "Cordoba CB" va sin tilde en la fuente.
    "albacete-basket": {"name": "Albacete Basket", "league": "Primera FEB"},
    "fuenlabrada-basket": {"name": "Baloncesto Fuenlabrada", "league": "Primera FEB"},
    "bahia-san-agustin": {"name": "CB Bahía San Agustín", "league": "Primera FEB"},
    "cb-gran-canaria": {"name": "CB Gran Canaria", "league": "Primera FEB"},
    "cb-menorca": {"name": "CB Menorca", "league": "Primera FEB"},
    "cb-tizona": {"name": "CB Tizona", "league": "Primera FEB"},
    "cb-zamora": {"name": "CB Zamora", "league": "Primera FEB"},
    "cd-estela": {"name": "CD Estela", "league": "Primera FEB"},
    "caja-87": {"name": "Caja 87 Baloncesto", "league": "Primera FEB"},
    "ourense-baloncesto": {"name": "Club Ourense Baloncesto", "league": "Primera FEB"},
    "cordoba-cb": {"name": "Cordoba CB", "nombre_seo": "Córdoba CB",
                   "league": "Primera FEB"},
    "estudiantes-baloncesto": {"name": "Estudiantes", "nombre_seo": "CB Estudiantes",
                               "league": "Primera FEB"},
    "granada-baloncesto": {"name": "Fundación CB Granada", "league": "Primera FEB"},
    "lucentum-alicante": {"name": "Fundación Lucentum Baloncesto",
                          "nombre_seo": "Lucentum Alicante", "league": "Primera FEB"},
    "gipuzkoa-basket": {"name": "Gipuzkoa Basket", "league": "Primera FEB"},
    "oviedo-cb": {"name": "Oviedo CB", "league": "Primera FEB"},
    "palencia-baloncesto": {"name": "Palencia Baloncesto", "league": "Primera FEB"},
    "palmer-basket": {"name": "Palmer Basket", "league": "Primera FEB"},

    "alaves-gloriosas": {"name": "Alavés Gloriosas", "league": "Liga F"},
    "athletic-club-women": {"name": "Athletic Club Women",
                            "nombre_seo": "Athletic Club Femenino", "league": "Liga F"},
    "atletico-madrid-femenino": {"name": "Atlético Madrid Femenino", "league": "Liga F"},
    # SIN nombre_seo A PROPÓSITO. "Women" aquí no es un fallo de traducción:
    # es el nombre del club. Lo usa la propia Liga F en sus notas ("FC
    # Badalona Women secures their second consecutive victory") y lo usa el
    # Barça en su web EN ESPAÑOL ("Badalona Women - Barça Femení").
    # Comprobado el 15/11/2026. Traducirlo a "Badalona Femenino" sería
    # inventarle un nombre que nadie usa ni busca.
    "badalona-women": {"name": "Badalona Women", "league": "Liga F"},
    "barcelona-femeni": {"name": "Barcelona Femení", "league": "Liga F"},
    "deportivo-de-la-coruna-women": {"name": "Deportivo de La Coruña Women",
                                     "nombre_seo": "Deportivo de La Coruña Femenino",
                                     "league": "Liga F"},
    "eibar-women": {"name": "Eibar Women",
                    "nombre_seo": "Eibar Femenino", "league": "Liga F"},
    "espanyol-femeni": {"name": "Espanyol Femení", "league": "Liga F"},
    "granada-femenino": {"name": "Granada Femenino", "league": "Liga F"},
    "logrono-united": {"name": "Logroño United", "league": "Liga F"},
    "madrid-cff": {"name": "Madrid CFF", "league": "Liga F"},
    "real-madrid-femenino": {"name": "Real Madrid Femenino", "league": "Liga F"},
    "real-sociedad-femenino": {"name": "Real Sociedad Femenino", "league": "Liga F"},
    "sevilla-women": {"name": "Sevilla Women",
                      "nombre_seo": "Sevilla Femenino", "league": "Liga F"},
    "tenerife-femenino": {"name": "Tenerife Femenino", "league": "Liga F"},
    "valencia-femenino": {"name": "Valencia Femenino", "league": "Liga F"},
    "real-madrid-baloncesto": {"name": "Real Madrid Baloncesto", "league": "Liga Endesa"},
    "barcelona-basquet": {"name": "FC Barcelona Basquet", "league": "Liga Endesa"},
    "baskonia": {"name": "Baskonia", "league": "Liga Endesa"},
    "valencia-basket": {"name": "Valencia Basket", "league": "Liga Endesa"},
    "baloncesto-malaga": {"name": "Baloncesto Málaga", "league": "Liga Endesa"},
    "joventut-badalona": {"name": "Joventut Badalona", "league": "Liga Endesa"},
    "bilbao-basket": {"name": "Bilbao Basket", "league": "Liga Endesa"},
    "basket-zaragoza": {"name": "Basket Zaragoza", "league": "Liga Endesa"},
    "basquet-manresa": {"name": "Basquet Manresa", "league": "Liga Endesa"},
    "basquet-girona": {"name": "Bàsquet Girona", "league": "Liga Endesa"},
    "basquet-coruna": {"name": "Básquet Coruña", "league": "Liga Endesa"},
    "cb-canarias": {"name": "CB 1939 Canarias", "league": "Liga Endesa"},
    "cb-breogan": {"name": "CB Breogan", "league": "Liga Endesa"},
    "cb-murcia": {"name": "CB Murcia", "league": "Liga Endesa"},
    "cb-san-pablo-burgos": {"name": "CB San Pablo Burgos", "league": "Liga Endesa"},
    "obradoiro": {"name": "Obradoiro CAB", "league": "Liga Endesa"},
    "forca-lleida": {"name": "Força Lleida CE", "league": "Liga Endesa"},
    "andorra-basket": {"name": "BC Andorra", "league": "Liga Endesa"},
    # LNBP (Liga Nacional de Baloncesto Profesional)
    "astros-jalisco": {"name": "Astros de Jalisco", "league": "LNBP"},
    "abejas-leon": {"name": "Abejas de León", "league": "LNBP"},
    "fuerza-regia": {"name": "Fuerza Regia", "league": "LNBP"},
    "capitanes-cdmx": {"name": "Capitanes de la Ciudad de México", "league": "LNBP"},
    "soles-mexicali": {"name": "Soles de Mexicali", "league": "LNBP"},
    "libertadores-queretaro": {"name": "Libertadores de Querétaro", "league": "LNBP"},
    "plateros-fresnillo": {"name": "Plateros de Fresnillo", "league": "LNBP"},
    "dorados-chihuahua": {"name": "Dorados de Chihuahua", "league": "LNBP"},
    "correcaminos-uam": {"name": "Correcaminos UAM", "league": "LNBP"},
    "lenadores-durango": {"name": "Leñadores de Durango", "league": "LNBP"},
    # MLB
    "dodgers": {"name": "Los Angeles Dodgers", "league": "MLB"},
    "yankees": {"name": "New York Yankees", "league": "MLB"},
    "red-sox": {"name": "Boston Red Sox", "league": "MLB"},
    "astros": {"name": "Houston Astros", "league": "MLB"},
    "mets": {"name": "New York Mets", "league": "MLB"},
    "padres": {"name": "San Diego Padres", "league": "MLB"},
    "angels": {"name": "Los Angeles Angels", "league": "MLB"},
    "athletics": {"name": "Oakland Athletics", "league": "MLB"},
    "blue-jays": {"name": "Toronto Blue Jays", "league": "MLB"},
    "braves": {"name": "Atlanta Braves", "league": "MLB"},
    "brewers": {"name": "Milwaukee Brewers", "league": "MLB"},
    "cardinals": {"name": "St. Louis Cardinals", "league": "MLB"},
    "cubs": {"name": "Chicago Cubs", "league": "MLB"},
    "diamondbacks": {"name": "Arizona Diamondbacks", "league": "MLB"},
    "giants": {"name": "San Francisco Giants", "league": "MLB"},
    "guardians": {"name": "Cleveland Guardians", "league": "MLB"},
    "mariners": {"name": "Seattle Mariners", "league": "MLB"},
    "marlins": {"name": "Miami Marlins", "league": "MLB"},
    "nationals": {"name": "Washington Nationals", "league": "MLB"},
    "orioles": {"name": "Baltimore Orioles", "league": "MLB"},
    "phillies": {"name": "Philadelphia Phillies", "league": "MLB"},
    "pirates": {"name": "Pittsburgh Pirates", "league": "MLB"},
    "rangers": {"name": "Texas Rangers", "league": "MLB"},
    "rays": {"name": "Tampa Bay Rays", "league": "MLB"},
    "reds": {"name": "Cincinnati Reds", "league": "MLB"},
    "rockies": {"name": "Colorado Rockies", "league": "MLB"},
    "royals": {"name": "Kansas City Royals", "league": "MLB"},
    "tigers": {"name": "Detroit Tigers", "league": "MLB"},
    "twins": {"name": "Minnesota Twins", "league": "MLB"},
    "white-sox": {"name": "Chicago White Sox", "league": "MLB"},
    # LMP (Liga Mexicana del Pacífico)
    "aguilas-mexicali": {"name": "Águilas de Mexicali", "league": "LMP"},
    "algodoneros-guasave": {"name": "Algodoneros de Guasave", "league": "LMP"},
    "caneros-los-mochis": {"name": "Cañeros de Los Mochis", "league": "LMP"},
    "charros-jalisco": {"name": "Charros de Jalisco", "league": "LMP"},
    "mayos-navojoa": {"name": "Mayos de Navojoa", "league": "LMP"},
    "naranjeros-hermosillo": {"name": "Naranjeros de Hermosillo", "league": "LMP"},
    "sultanes-monterrey-lmp": {"name": "Sultanes de Monterrey", "league": "LMP"},
    "tomateros-culiacan": {"name": "Tomateros de Culiacán", "league": "LMP"},
    "venados-mazatlan": {"name": "Venados de Mazatlán", "league": "LMP"},
    "yaquis-obregon": {"name": "Yaquis de Obregón", "league": "LMP"},
    # LMB (Liga Mexicana de Béisbol)
    "acereros-monclova": {"name": "Acereros de Monclova", "league": "LMB"},
    "bravos-leon": {"name": "Bravos de León", "league": "LMB"},
    "diablos-rojos": {"name": "Diablos Rojos del México", "league": "LMB"},
    "generales-durango": {"name": "Generales de Durango", "league": "LMB"},
    "guerreros-oaxaca": {"name": "Guerreros de Oaxaca", "league": "LMB"},
    "leones-yucatan": {"name": "Leones de Yucatán", "league": "LMB"},
    "mariachis-guadalajara": {"name": "Mariachis de Guadalajara", "league": "LMB"},
    "olmecas-tabasco": {"name": "Olmecas de Tabasco", "league": "LMB"},
    "pericos-puebla": {"name": "Pericos de Puebla", "league": "LMB"},
    "rieleros-aguascalientes": {"name": "Rieleros de Aguascalientes", "league": "LMB"},
    "saraperos-saltillo": {"name": "Saraperos de Saltillo", "league": "LMB"},
    "sultanes-monterrey-lmb": {"name": "Sultanes de Monterrey", "league": "LMB"},
    "tecolotes-dos-laredos": {"name": "Tecolotes de los Dos Laredos", "league": "LMB"},
    "tigres-quintana-roo": {"name": "Tigres de Quintana Roo", "league": "LMB"},
    "toros-tijuana": {"name": "Toros de Tijuana", "league": "LMB"},
    # LVBP (Liga Venezolana de Béisbol Profesional)
    "navegantes-del-magallanes": {"name": "Navegantes del Magallanes", "league": "LVBP"},
    "leones-del-caracas": {"name": "Leones del Caracas", "league": "LVBP"},
    "tigres-de-aragua": {"name": "Tigres de Aragua", "league": "LVBP"},
    "cardenales-de-lara": {"name": "Cardenales de Lara", "league": "LVBP"},
    "aguilas-del-zulia": {"name": "Águilas del Zulia", "league": "LVBP"},
    "tiburones-de-la-guaira": {"name": "Tiburones de La Guaira", "league": "LVBP"},
    "caribes-de-anzoategui": {"name": "Caribes de Anzoátegui", "league": "LVBP"},
    "bravos-de-margarita": {"name": "Bravos de Margarita", "league": "LVBP"},
    # LIDOM (Liga Dominicana de Béisbol)
    "tigres-del-licey": {"name": "Tigres del Licey", "league": "LIDOM"},
    "aguilas-cibaenas": {"name": "Águilas Cibaeñas", "league": "LIDOM"},
    "leones-del-escogido": {"name": "Leones del Escogido", "league": "LIDOM"},
    "estrellas-orientales": {"name": "Estrellas Orientales", "league": "LIDOM"},
    "gigantes-del-cibao": {"name": "Gigantes del Cibao", "league": "LIDOM"},
    "toros-del-este": {"name": "Toros del Este", "league": "LIDOM"},
    # Liga FUTVE (fútbol de Venezuela). Los 14 equipos salieron del calendario
    # real de TheSportsDB 4513 el 24/10/2026, no de memoria.
    #
    # "name" tiene que ser EXACTO al de la API, porque el filtrado de partidos
    # por equipo compara por nombre.
    #
    # Los slugs llevan sufijo donde el nombre corto ya es de un equipo de la
    # LVBP, que está en temporada al mismo tiempo y tiene mucho más tráfico:
    #   caracas    -> Leones del Caracas (béisbol)  => aquí caracas-fc
    #   anzoategui -> Caribes de Anzoátegui         => aquí anzoategui-fc
    #   guaira     -> Tiburones de La Guaira        => aquí deportivo-la-guaira
    # Robarle "caracas" al equipo que nos da 1.014 impresiones sería un mal
    # negocio.
    "caracas-fc": {"name": "Caracas", "league": "Liga FUTVE"},
    "deportivo-tachira": {"name": "Deportivo Táchira", "league": "Liga FUTVE"},
    "deportivo-la-guaira": {"name": "Deportivo La Guaira", "league": "Liga FUTVE"},
    "academia-puerto-cabello": {"name": "Academia Puerto Cabello", "league": "Liga FUTVE"},
    "carabobo-fc": {"name": "Carabobo", "league": "Liga FUTVE"},
    "monagas-sc": {"name": "Monagas", "league": "Liga FUTVE"},
    "zamora-fc": {"name": "Zamora FC", "league": "Liga FUTVE"},
    "portuguesa-fc": {"name": "Portuguesa FC", "league": "Liga FUTVE"},
    "metropolitanos-fc": {"name": "Metropolitanos", "league": "Liga FUTVE"},
    "estudiantes-merida": {"name": "Estudiantes de Mérida", "league": "Liga FUTVE"},
    "rayo-zuliano": {"name": "Deportivo Rayo Zuliano", "league": "Liga FUTVE"},
    "ucv-fc": {"name": "Universidad Central", "league": "Liga FUTVE"},
    "trujillanos-fc": {"name": "Trujillanos", "league": "Liga FUTVE"},
    "anzoategui-fc": {"name": "Anzoátegui", "league": "Liga FUTVE"},
    # NHL
    "bruins": {"name": "Boston Bruins", "league": "NHL"},
    "golden-knights": {"name": "Vegas Golden Knights", "league": "NHL"},
    "avalanche": {"name": "Colorado Avalanche", "league": "NHL"},
    "panthers-nhl": {"name": "Florida Panthers", "league": "NHL"},
    "rangers-nhl": {"name": "New York Rangers", "league": "NHL"},
    "maple-leafs": {"name": "Toronto Maple Leafs", "league": "NHL"},
    "oilers": {"name": "Edmonton Oilers", "league": "NHL"},
    "stars": {"name": "Dallas Stars", "league": "NHL"},
    "blackhawks": {"name": "Chicago Blackhawks", "league": "NHL"},
    "penguins": {"name": "Pittsburgh Penguins", "league": "NHL"},
    "capitals": {"name": "Washington Capitals", "league": "NHL"},
    # ── Los 21 que faltaban para tener la NHL completa (07/10/2026) ──
    # Mismo motivo que la NBA: temporada de octubre a abril, ~7 partidos
    # diarios. Entre las dos cubren el hueco que deja MLB. Teníamos 11 de 32.
    "ducks": {"name": "Anaheim Ducks", "league": "NHL"},
    "sabres": {"name": "Buffalo Sabres", "league": "NHL"},
    "flames": {"name": "Calgary Flames", "league": "NHL"},
    "hurricanes": {"name": "Carolina Hurricanes", "league": "NHL"},
    "blue-jackets": {"name": "Columbus Blue Jackets", "league": "NHL"},
    "red-wings": {"name": "Detroit Red Wings", "league": "NHL"},
    # Los Angeles Kings lleva sufijo: los Kings de la NBA son los de Sacramento.
    "kings-nhl": {"name": "Los Angeles Kings", "league": "NHL"},
    "wild": {"name": "Minnesota Wild", "league": "NHL"},
    "canadiens": {"name": "Montreal Canadiens", "league": "NHL"},
    "predators": {"name": "Nashville Predators", "league": "NHL"},
    "devils": {"name": "New Jersey Devils", "league": "NHL"},
    "islanders": {"name": "New York Islanders", "league": "NHL"},
    "senators": {"name": "Ottawa Senators", "league": "NHL"},
    "flyers": {"name": "Philadelphia Flyers", "league": "NHL"},
    "sharks": {"name": "San Jose Sharks", "league": "NHL"},
    "kraken": {"name": "Seattle Kraken", "league": "NHL"},
    "blues": {"name": "St. Louis Blues", "league": "NHL"},
    "lightning": {"name": "Tampa Bay Lightning", "league": "NHL"},
    # "Utah Mammoth" es el nombre PERMANENTE desde el 7 de mayo de 2025, elegido
    # por votación de aficionados. Sustituye a "Utah Hockey Club", que era el
    # provisional de la temporada 2024-25. Verificado antes de escribirlo.
    "mammoth": {"name": "Utah Mammoth", "league": "NHL"},
    "canucks": {"name": "Vancouver Canucks", "league": "NHL"},
    # Winnipeg Jets lleva sufijo: los Jets sin sufijo son los de Nueva York, NFL.
    "jets-nhl": {"name": "Winnipeg Jets", "league": "NHL"},
    # ── Premier League (remaining) ──
    "bournemouth": {"name": "AFC Bournemouth", "league": "Premier League"},
    "brentford": {"name": "Brentford", "league": "Premier League"},
    "brighton": {"name": "Brighton", "league": "Premier League"},
    "crystal-palace": {"name": "Crystal Palace", "league": "Premier League"},
    "everton": {"name": "Everton", "league": "Premier League"},
    "fulham": {"name": "Fulham", "league": "Premier League"},
    "ipswich": {"name": "Ipswich Town", "league": "Premier League"},
    "leicester": {"name": "Leicester City", "league": "Premier League"},
    "newcastle": {"name": "Newcastle United", "league": "Premier League"},
    "nottingham-forest": {"name": "Nottingham Forest", "league": "Premier League"},
    "southampton": {"name": "Southampton", "league": "Premier League"},
    "west-ham": {"name": "West Ham United", "league": "Premier League"},
    "wolverhampton": {"name": "Wolverhampton", "league": "Premier League"},
    # ── La Liga (remaining) ──
    "alaves": {"name": "Alavés", "league": "La Liga"},
    "athletic-club": {"name": "Athletic Club", "league": "La Liga"},
    "celta-vigo": {"name": "Celta de Vigo", "league": "La Liga"},
    "espanyol": {"name": "Espanyol", "league": "La Liga"},
    "getafe": {"name": "Getafe", "league": "La Liga"},
    "osasuna": {"name": "Osasuna", "league": "La Liga"},
    "rayo-vallecano": {"name": "Rayo Vallecano", "league": "La Liga"},
    "real-betis": {"name": "Real Betis", "league": "La Liga"},
    "real-sociedad": {"name": "Real Sociedad", "league": "La Liga"},
    "sevilla": {"name": "Sevilla FC", "league": "La Liga"},
    "valencia": {"name": "Valencia", "league": "La Liga"},
    "villarreal": {"name": "Villarreal", "league": "La Liga"},
    # ── Los cinco que FALTABAN en Primera (04/11/2026) ────────────────────
    #
    # Nuestro plantel español estaba una temporada atrasado. Verificado contra
    # DOS endpoints de ESPN, que coinciden:
    #   esp.1/standings?season=2026 → la tabla 2026-27 trae estos cinco y NO
    #     trae a Girona, Las Palmas, Leganés, Mallorca ni Valladolid.
    #   esp.2/teams                 → esos cinco SÍ están en Segunda.
    #
    # El más caro de los que faltaban es el Deportivo: la consulta número uno
    # de España en 90 días es "dónde mirar cented academy fs contra deportivo
    # la coruña" (83 clics, 2.236 impresiones) y no teníamos ficha del club.
    # `nombre_seo` es para MOSTRAR; `name` tiene que seguir siendo el de ESPN.
    #
    # Por que existe este campo (07/11/2026). "deportivo la coruña" es la 2ª
    # consulta de todo el sitio: 2.314 impresiones y 86 clics en 28 dias, CTR
    # 3,7%. La pagina se llamaba solo "Deportivo", que ni distingue al club ni
    # casa con lo que la gente escribe.
    #
    # Y no se podia arreglar cambiando `name` a secas: ese valor se pasa a
    # get_team_history y get_team_upcoming, que buscan en la base con
    # ILIKE '%nombre%'. La base guarda lo que escribe ESPN, "Deportivo", asi
    # que ILIKE '%Deportivo de La Coruña%' no casaria con NADA y las paginas
    # de pais del Depor se quedarian sin proximo partido ni historial.
    #
    # Nombre verificado en la ficha oficial de LaLiga: razon social "Real Club
    # Deportivo de A Coruña SAD", nombre corto "RC Deportivo", estadio
    # Abanca-Riazor "en La Coruña". Se usa la forma larga castellana porque es
    # la que buscan, no una inventada.
    "deportivo": {"name": "Deportivo", "nombre_seo": "Deportivo de La Coruña",
                  "league": "La Liga"},
    "levante": {"name": "Levante", "league": "La Liga"},
    "racing-santander": {"name": "Racing Santander", "league": "La Liga"},
    "malaga": {"name": "Málaga", "league": "La Liga"},
    "elche": {"name": "Elche", "league": "La Liga"},
    # ── LaLiga Hypermotion (Segunda División) ─────────────────────────────
    #
    # Plantel tal cual lo devuelve ESPN en esp.2/teams, temporada 2026: 22
    # equipos. Los cinco primeros estaban etiquetados como "La Liga" y sólo
    # se les cambia la liga; el slug y la URL no se tocan, para no romper lo
    # que Google ya tenga indexado.
    "girona": {"name": "Girona", "league": "LaLiga Hypermotion"},
    "las-palmas": {"name": "Las Palmas", "league": "LaLiga Hypermotion"},
    "leganes": {"name": "Leganés", "league": "LaLiga Hypermotion"},
    "mallorca": {"name": "Mallorca", "league": "LaLiga Hypermotion"},
    "real-valladolid": {"name": "Real Valladolid", "league": "LaLiga Hypermotion"},
    "albacete": {"name": "Albacete", "league": "LaLiga Hypermotion"},
    "almeria": {"name": "Almería", "league": "LaLiga Hypermotion"},
    "burgos": {"name": "Burgos", "league": "LaLiga Hypermotion"},
    # ESPN lo llama "CD Sabadell" y de ahí salió. Está mal: el club es el
    # Centre d'Esports Sabadell, CE. Comprobado en laliga.com (clasificación
    # oficial de Hypermotion 2026/27). El slug también se corrige: se añadió
    # hoy, no hay nada indexado, así que sale gratis.
    "sabadell": {"name": "CE Sabadell", "league": "LaLiga Hypermotion"},
    "castellon": {"name": "Castellón", "league": "LaLiga Hypermotion"},
    # El de la consulta "dónde mirar poblense contra ad ceuta".
    "ceuta": {"name": "Ceuta", "league": "LaLiga Hypermotion"},
    "cadiz": {"name": "Cádiz", "league": "LaLiga Hypermotion"},
    "cordoba": {"name": "Córdoba", "league": "LaLiga Hypermotion"},
    "eibar": {"name": "Eibar", "league": "LaLiga Hypermotion"},
    "eldense": {"name": "Eldense", "league": "LaLiga Hypermotion"},
    "fc-andorra": {"name": "FC Andorra", "league": "LaLiga Hypermotion"},
    "granada": {"name": "Granada", "league": "LaLiga Hypermotion"},
    "celta-fortuna": {"name": "RC Celta Fortuna", "league": "LaLiga Hypermotion"},
    "real-oviedo": {"name": "Real Oviedo", "league": "LaLiga Hypermotion"},
    # El filial. ESPN lo llama "Real Sociedad II"; laliga.com y la propia
    # Real lo llaman "Real Sociedad B", y así lo busca la gente. Se cambia el
    # nombre visible, NO el slug: la búsqueda de la ficha usa el slug y tiene
    # que seguir cuadrando con el nombre que trae ESPN en los partidos.
    "real-sociedad-ii": {"name": "Real Sociedad B", "league": "LaLiga Hypermotion"},
    "sporting-gijon": {"name": "Sporting Gijón", "league": "LaLiga Hypermotion"},
    "tenerife": {"name": "Tenerife", "league": "LaLiga Hypermotion"},
    # ── Serie A (remaining) ──
    "as-roma": {"name": "AS Roma", "league": "Serie A"},
    "atalanta": {"name": "Atalanta", "league": "Serie A"},
    "bologna": {"name": "Bologna", "league": "Serie A"},
    "cagliari": {"name": "Cagliari", "league": "Serie A"},
    "como": {"name": "Como", "league": "Serie A"},
    "empoli": {"name": "Empoli", "league": "Serie A"},
    "fiorentina": {"name": "Fiorentina", "league": "Serie A"},
    "genoa": {"name": "Genoa", "league": "Serie A"},
    "lazio": {"name": "Lazio", "league": "Serie A"},
    "lecce": {"name": "Lecce", "league": "Serie A"},
    "monza": {"name": "Monza", "league": "Serie A"},
    "parma": {"name": "Parma", "league": "Serie A"},
    "torino": {"name": "Torino", "league": "Serie A"},
    "udinese": {"name": "Udinese", "league": "Serie A"},
    "venezia": {"name": "Venezia", "league": "Serie A"},
    "verona": {"name": "Hellas Verona", "league": "Serie A"},
    # ── Bundesliga (remaining) ──
    "augsburg": {"name": "FC Augsburg", "league": "Bundesliga"},
    "frankfurt": {"name": "Eintracht Frankfurt", "league": "Bundesliga"},
    "freiburg": {"name": "SC Freiburg", "league": "Bundesliga"},
    "heidenheim": {"name": "1. FC Heidenheim", "league": "Bundesliga"},
    "hoffenheim": {"name": "TSG Hoffenheim", "league": "Bundesliga"},
    "koln": {"name": "1. FC Köln", "league": "Bundesliga"},
    "leverkusen": {"name": "Bayer Leverkusen", "league": "Bundesliga"},
    "mainz": {"name": "Mainz 05", "league": "Bundesliga"},
    "gladbach": {"name": "Borussia M'gladbach", "league": "Bundesliga"},
    "rb-leipzig": {"name": "RB Leipzig", "league": "Bundesliga"},
    "st-pauli": {"name": "St. Pauli", "league": "Bundesliga"},
    "stuttgart": {"name": "VfB Stuttgart", "league": "Bundesliga"},
    "union-berlin": {"name": "Union Berlin", "league": "Bundesliga"},
    "werder-bremen": {"name": "Werder Bremen", "league": "Bundesliga"},
    "wolfsburg": {"name": "VfL Wolfsburg", "league": "Bundesliga"},
    # ── Ligue 1 (remaining) ──
    "angers": {"name": "Angers SCO", "league": "Ligue 1"},
    "auxerre": {"name": "AJ Auxerre", "league": "Ligue 1"},
    "brest": {"name": "Stade Brestois", "league": "Ligue 1"},
    "le-havre": {"name": "Le Havre AC", "league": "Ligue 1"},
    "lens": {"name": "RC Lens", "league": "Ligue 1"},
    "lille": {"name": "LOSC Lille", "league": "Ligue 1"},
    "lyon": {"name": "Olympique Lyonnais", "league": "Ligue 1"},
    "marseille": {"name": "Olympique de Marseille", "league": "Ligue 1"},
    "monaco": {"name": "AS Monaco", "league": "Ligue 1"},
    "montpellier": {"name": "Montpellier", "league": "Ligue 1"},
    "nantes": {"name": "FC Nantes", "league": "Ligue 1"},
    "nice": {"name": "OGC Nice", "league": "Ligue 1"},
    "reims": {"name": "Stade de Reims", "league": "Ligue 1"},
    "rennes": {"name": "Stade Rennais", "league": "Ligue 1"},
    "strasbourg": {"name": "RC Strasbourg", "league": "Ligue 1"},
    "toulouse": {"name": "Toulouse FC", "league": "Ligue 1"},
    # ── Liga Portugal ──
    "arouca": {"name": "FC Arouca", "league": "Liga Portugal"},
    "benfica": {"name": "SL Benfica", "league": "Liga Portugal"},
    "braga": {"name": "SC Braga", "league": "Liga Portugal"},
    "casa-pia": {"name": "Casa Pia AC", "league": "Liga Portugal"},
    "estoril": {"name": "Estoril Praia", "league": "Liga Portugal"},
    "estrela": {"name": "Estrela Amadora", "league": "Liga Portugal"},
    "famalicao": {"name": "FC Famalicão", "league": "Liga Portugal"},
    "gil-vicente": {"name": "Gil Vicente", "league": "Liga Portugal"},
    "guimaraes": {"name": "Vitória de Guimarães", "league": "Liga Portugal"},
    "moreirense": {"name": "Moreirense FC", "league": "Liga Portugal"},
    "nacional": {"name": "CD Nacional", "league": "Liga Portugal"},
    "porto": {"name": "FC Porto", "league": "Liga Portugal"},
    "rio-ave": {"name": "Rio Ave FC", "league": "Liga Portugal"},
    "santa-clara": {"name": "Santa Clara", "league": "Liga Portugal"},
    "sporting-cp": {"name": "Sporting CP", "league": "Liga Portugal"},
    # ── Eredivisie ──
    "ajax": {"name": "Ajax Amsterdam", "league": "Eredivisie"},
    "az-alkmaar": {"name": "AZ Alkmaar", "league": "Eredivisie"},
    "fc-twente": {"name": "FC Twente", "league": "Eredivisie"},
    "fc-utrecht": {"name": "FC Utrecht", "league": "Eredivisie"},
    "feyenoord": {"name": "Feyenoord Rotterdam", "league": "Eredivisie"},
    "fortuna-sittard": {"name": "Fortuna Sittard", "league": "Eredivisie"},
    "go-ahead-eagles": {"name": "Go Ahead Eagles", "league": "Eredivisie"},
    "groningen": {"name": "FC Groningen", "league": "Eredivisie"},
    "heerenveen": {"name": "SC Heerenveen", "league": "Eredivisie"},
    "heracles": {"name": "Heracles Almelo", "league": "Eredivisie"},
    "nac-breda": {"name": "NAC Breda", "league": "Eredivisie"},
    "nec": {"name": "NEC Nijmegen", "league": "Eredivisie"},
    "psv": {"name": "PSV Eindhoven", "league": "Eredivisie"},
    "sparta-rotterdam": {"name": "Sparta Rotterdam", "league": "Eredivisie"},
    # ── Liga Colombia ──
    "america-cali": {"name": "América de Cali", "league": "Liga BetPlay"},
    "atletico-nacional": {"name": "Atlético Nacional", "league": "Liga BetPlay"},
    "bucaramanga": {"name": "Atlético Bucaramanga", "league": "Liga BetPlay"},
    "deportes-tolima": {"name": "Deportes Tolima", "league": "Liga BetPlay"},
    "deportivo-cali": {"name": "Deportivo Cali", "league": "Liga BetPlay"},
    "deportivo-pasto": {"name": "Deportivo Pasto", "league": "Liga BetPlay"},
    "deportivo-pereira": {"name": "Deportivo Pereira", "league": "Liga BetPlay"},
    "independiente-medellin": {"name": "Independiente Medellín", "league": "Liga BetPlay"},
    "independiente-santa-fe": {"name": "Independiente Santa Fe", "league": "Liga BetPlay"},
    # Mismo caso: ESPN lo llama "Atlético Junior". "Junior de Barranquilla" es
    # como se le dice, no como viene el dato, así que va a nombre_seo.
    "junior-barranquilla": {"name": "Atlético Junior",
                            "nombre_seo": "Junior de Barranquilla",
                            "league": "Liga BetPlay"},

    # ══ LIGA BETPLAY — los 8 que faltaban, añadidos el 23/11/2026 ══
    #
    # Salieron de cruzar las 1.000 consultas con más impresiones de Search
    # Console (28 días) contra los 582 equipos y 65 ligas ya configurados.
    # De esas 1.000, sólo 14 no estaban cubiertas, y una era:
    #
    #   "dónde mirar llaneros contra boyacá chicó"  272 impr · 1 clic · pos 8,3
    #
    # Teníamos 12 de los 20 equipos de la liga. Los nombres salen de ESPN
    # col.1 —la misma fuente contra la que se emparejan los partidos—, no de
    # Wikipedia: si no coinciden, la ficha sale vacía.
    "aguilas-doradas": {"name": "Águilas Doradas", "league": "Liga BetPlay"},
    "alianza-fc": {"name": "Alianza FC", "league": "Liga BetPlay"},
    "boyaca-chico-fc": {"name": "Boyacá Chicó FC", "league": "Liga BetPlay"},
    "cucuta-deportivo": {"name": "Cúcuta Deportivo", "league": "Liga BetPlay"},
    "fortaleza-ceif": {"name": "Fortaleza CEIF", "league": "Liga BetPlay"},
    "internacional-de-bogota": {"name": "Internacional de Bogotá", "league": "Liga BetPlay"},
    "jaguares-de-cordoba": {"name": "Jaguares de Córdoba", "league": "Liga BetPlay"},
    "llaneros-fc": {"name": "Llaneros FC", "league": "Liga BetPlay"},

    # ══ LIGA FEMENINA ENDESA — los 16, añadidos el 23/11/2026 ══
    #
    # Otra liga con CERO equipos, como estaba la Primera FEB. La encontró el
    # mismo cruce: "avenida - cd ibaeta" trae 265 impresiones y 2 clics en
    # posición 9,6, y los dos equipos están en esta liga.
    #
    # Los nombres vienen de TheSportsDB 5486 (eventsseason 2026-2027), que es
    # contra lo que se emparejan. TODOS llevan nombre_seo porque la fuente les
    # pega "Women" en inglés: es el fallo que ya salió en la Liga F y que se
    # leía "Real Sociedad Femenino vs Athletic Club Women" en el mercado que
    # más paga del sitio. El `name` no se toca; sólo lo que lee la persona.
    #
    # TRES COLISIONES DE SLUG, resueltas con sufijo -femenino: "valencia-
    # basket" y "basket-zaragoza" ya existen en la Liga Endesa masculina, y
    # "estudiantes" es el de La Plata. Son clubes distintos (o secciones
    # distintas del mismo club, que para una ficha es lo mismo).
    "araski-aes": {"name": "Araski AES Women", "nombre_seo": "Araski AES",
                   "league": "Liga Femenina"},
    "baloncesto-leganes": {"name": "Baloncesto Leganés Women",
                           "nombre_seo": "Baloncesto Leganés", "league": "Liga Femenina"},
    "baloncesto-mallorca": {"name": "Baloncesto Mallorca Women",
                            "nombre_seo": "Baloncesto Mallorca", "league": "Liga Femenina"},
    "basket-zaragoza-femenino": {"name": "Basket Zaragoza Women",
                                 "nombre_seo": "Basket Zaragoza Femenino",
                                 "league": "Liga Femenina"},
    "cab-estepona": {"name": "CAB Estepona Women", "nombre_seo": "CAB Estepona",
                     "league": "Liga Femenina"},
    "cb-avenida": {"name": "CB Avenida Women", "nombre_seo": "CB Avenida",
                   "league": "Liga Femenina"},
    "cb-jairis": {"name": "CB Jairis Women", "nombre_seo": "CB Jairis",
                  "league": "Liga Femenina"},
    "cd-ibaeta": {"name": "CD Ibaeta Women", "nombre_seo": "CD Ibaeta",
                  "league": "Liga Femenina"},
    "celta-baloncesto-femenino": {"name": "Celta Baloncesto Femenino",
                                  "league": "Liga Femenina"},
    "ensino-lugo-cb": {"name": "Ensino Lugo CB Women", "nombre_seo": "Ensino Lugo",
                       "league": "Liga Femenina"},
    "estudiantes-femenino": {"name": "Estudiantes Women",
                             "nombre_seo": "Estudiantes Femenino",
                             "league": "Liga Femenina"},
    "gernika-kesb": {"name": "Gernika KESB Women", "nombre_seo": "Gernika KESB",
                     "league": "Liga Femenina"},
    "sedis-basquet": {"name": "Sedis Bàsquet Women", "nombre_seo": "Sedis Bàsquet",
                      "league": "Liga Femenina"},
    "uni-ferrol": {"name": "Uni Ferrol Women", "nombre_seo": "Uni Ferrol",
                   "league": "Liga Femenina"},
    "uni-girona-cb": {"name": "Uni Girona CB Women", "nombre_seo": "Uni Girona",
                      "league": "Liga Femenina"},
    "valencia-basket-femenino": {"name": "Valencia Basket Women",
                                 "nombre_seo": "Valencia Basket Femenino",
                                 "league": "Liga Femenina"},
    # CORREGIDO EL 23/11/2026: decía "Millonarios FC" y ESPN col.1 —que es
    # contra lo que se emparejan los partidos— devuelve "Millonarios" a secas.
    # La ficha existía y no casaba con nada. Mismo fallo que el del Deportivo
    # de La Coruña y el de "Athletic Club Women".
    "millonarios": {"name": "Millonarios", "league": "Liga BetPlay"},
    "once-caldas": {"name": "Once Caldas", "league": "Liga BetPlay"},
    # ── Liga Argentina ──
    "argentinos-juniors": {"name": "Argentinos Juniors", "league": "Liga Argentina"},
    "banfield": {"name": "Banfield", "league": "Liga Argentina"},
    "belgrano": {"name": "Belgrano", "league": "Liga Argentina"},
    "boca-juniors": {"name": "Boca Juniors", "league": "Liga Argentina"},
    "defensa-y-justicia": {"name": "Defensa y Justicia", "league": "Liga Argentina"},
    "estudiantes": {"name": "Estudiantes de La Plata", "league": "Liga Argentina"},
    "gimnasia-lp": {"name": "Gimnasia La Plata", "league": "Liga Argentina"},
    "huracan": {"name": "Huracán", "league": "Liga Argentina"},
    "independiente-arg": {"name": "Independiente", "league": "Liga Argentina"},
    "lanus": {"name": "Lanús", "league": "Liga Argentina"},
    "newells": {"name": "Newell's Old Boys", "league": "Liga Argentina"},
    "platense": {"name": "Platense", "league": "Liga Argentina"},
    "racing-club": {"name": "Racing Club", "league": "Liga Argentina"},
    "river-plate": {"name": "River Plate", "league": "Liga Argentina"},
    "rosario-central": {"name": "Rosario Central", "league": "Liga Argentina"},
    "san-lorenzo": {"name": "San Lorenzo", "league": "Liga Argentina"},
    "talleres": {"name": "Talleres de Córdoba", "league": "Liga Argentina"},
    "tigre": {"name": "Tigre", "league": "Liga Argentina"},
    "velez-sarsfield": {"name": "Vélez Sarsfield", "league": "Liga Argentina"},
    # ── LigaPro Ecuador ──
    "aucas": {"name": "SD Aucas", "league": "LigaPro Ecuador"},
    "barcelona-sc": {"name": "Barcelona SC", "league": "LigaPro Ecuador"},
    "delfin": {"name": "Delfín SC", "league": "LigaPro Ecuador"},
    "deportivo-cuenca": {"name": "Deportivo Cuenca", "league": "LigaPro Ecuador"},
    "emelec": {"name": "Emelec", "league": "LigaPro Ecuador"},
    "independiente-del-valle": {"name": "Independiente del Valle", "league": "LigaPro Ecuador"},
    "ldu-quito": {"name": "LDU Quito", "league": "LigaPro Ecuador"},
    "mushuc-runa": {"name": "Mushuc Runa", "league": "LigaPro Ecuador"},
    "orense": {"name": "Orense SC", "league": "LigaPro Ecuador"},
    "tecnico-universitario": {"name": "Técnico Universitario", "league": "LigaPro Ecuador"},
    # ── Primera Chile ──
    "audax-italiano": {"name": "Audax Italiano", "league": "Primera Chile"},
    "cobreloa": {"name": "Cobreloa", "league": "Primera Chile"},
    "cobresal": {"name": "Cobresal", "league": "Primera Chile"},
    "colo-colo": {"name": "Colo-Colo", "league": "Primera Chile"},
    "everton-chile": {"name": "Everton de Viña del Mar", "league": "Primera Chile"},
    "huachipato": {"name": "Huachipato", "league": "Primera Chile"},
    "ohiggins": {"name": "O'Higgins", "league": "Primera Chile"},
    "palestino": {"name": "Palestino", "league": "Primera Chile"},
    "universidad-catolica": {"name": "Universidad Católica", "league": "Primera Chile"},
    "universidad-chile": {"name": "Universidad de Chile", "league": "Primera Chile"},
    # ── Liga 1 Perú ──
    "alianza-lima": {"name": "Alianza Lima", "league": "Liga 1 Perú"},
    "cienciano": {"name": "Cienciano", "league": "Liga 1 Perú"},
    "cusco-fc": {"name": "Cusco FC", "league": "Liga 1 Perú"},
    "melgar": {"name": "FBC Melgar", "league": "Liga 1 Perú"},
    "sport-boys": {"name": "Sport Boys", "league": "Liga 1 Perú"},
    "sport-huancayo": {"name": "Sport Huancayo", "league": "Liga 1 Perú"},
    "sporting-cristal": {"name": "Sporting Cristal", "league": "Liga 1 Perú"},
    "universitario": {"name": "Universitario", "league": "Liga 1 Perú"},
    # ── F1 (pilotos) ──
    "checo-perez": {"name": "Sergio 'Checo' Pérez", "league": "Formula 1"},
    "verstappen": {"name": "Max Verstappen", "league": "Formula 1"},
    "pato-oward": {"name": "Pato O'Ward", "league": "IndyCar", "aka": "Pato O'Ward"},
    "marc-marquez": {"name": "Marc Márquez", "league": "MotoGP", "aka": "Marc Márquez"},
    "pecco-bagnaia": {"name": "Francesco 'Pecco' Bagnaia", "league": "MotoGP", "aka": "Pecco Bagnaia"},
    "jorge-martin": {"name": "Jorge Martín", "league": "MotoGP", "aka": "Jorge Martín"},
    "pedro-acosta": {"name": "Pedro Acosta", "league": "MotoGP", "aka": "Pedro Acosta"},
    "daniel-suarez": {"name": "Daniel Suárez", "league": "NASCAR", "aka": "Daniel Suárez"},
    "alex-palou": {"name": "Álex Palou", "league": "IndyCar", "aka": "Álex Palou"},
    "hamilton": {"name": "Lewis Hamilton", "league": "Formula 1"},
    "sainz": {"name": "Carlos Sainz", "league": "Formula 1"},
    "norris": {"name": "Lando Norris", "league": "Formula 1"},
    "leclerc": {"name": "Charles Leclerc", "league": "Formula 1"},
    "alonso": {"name": "Fernando Alonso", "league": "Formula 1"},
    # ── UFC (peleadores) ──
    "brandon-moreno": {"name": "Brandon Moreno", "league": "UFC"},
    "alexa-grasso": {"name": "Alexa Grasso", "league": "UFC"},
    "islam-makhachev": {"name": "Islam Makhachev", "league": "UFC"},
    "alex-pereira": {"name": "Alex Pereira", "league": "UFC"},
    "jon-jones": {"name": "Jon Jones", "league": "UFC"},
    "ilia-topuria": {"name": "Ilia Topuria", "league": "UFC"},
    "joshua-van": {"name": "Joshua Van", "league": "UFC"},
    "alexandre-pantoja": {"name": "Alexandre Pantoja", "league": "UFC"},
    # ── Boxeo (peleadores) ──
    "canelo-alvarez": {"name": "Saúl 'Canelo' Álvarez", "league": "Boxeo", "aka": "Canelo"},
    "pitbull-cruz": {"name": "Isaac 'Pitbull' Cruz", "league": "Boxeo", "aka": "Pitbull Cruz"},
    "ryan-garcia": {"name": "Ryan García", "league": "Boxeo"},
    "christian-mbilli": {"name": "Christian Mbilli", "league": "Boxeo"},
}


TEAM_ALIASES = {
    # ── Slugs con sufijo de liga ─────────────────────────────────────────
    # El término de búsqueda sale de TEAM_ALIASES.get(slug con guiones vueltos
    # espacios). Sin estas entradas, /equipo/kings-nhl busca literalmente
    # "kings nhl", que no aparece en "Los Angeles Kings" y no encuentra nada.
    #
    # El sufijo existe porque el nombre corto choca entre ligas, así que aquí
    # se mapea al nombre COMPLETO: "kings" a secas traería los dos equipos.
    #
    # panthers-nhl, rangers-nhl y spurs-nba ya existían sin alias. Eso rompía
    # sus títulos: /equipo/panthers-nhl publicaba "Dónde ver Panthers vs
    # Panthers" (visto en producción el 07/10/2026).
    "kings nba": "sacramento kings",
    "kings nhl": "los angeles kings",
    "jets nhl": "winnipeg jets",
    "panthers nhl": "florida panthers",
    "rangers nhl": "new york rangers",
    "spurs nba": "san antonio spurs",
    "panthers nfl": "carolina panthers",
    "cardinals nfl": "arizona cardinals",
    "giants nfl": "new york giants",
    # Liga MX
    "chivas": "guadalajara",
    "atletico san luis": "san luis",
    "san luis": "san luis",
    "america": "america",
    "aguilas": "america",
    "las aguilas": "america",
    "pumas": "unam",
    "cougars": "unam",
    "azul": "cruz azul",
    "la maquina": "cruz azul",
    "tuzos": "pachuca",
    "rayados": "monterrey",
    "tigres": "tigres uanl",
    "santos": "santos laguna",
    "diablos": "toluca",
    "xolos": "tijuana",
    "atlas": "atlas",
    "zorros": "atlas",
    "leon": "leon",
    "necaxa": "necaxa",
    "puebla": "puebla",
    "queretaro": "queretaro",
    # 31/10/2026: fuera "mazatlan". El Atlante compró la franquicia del
    # Mazatlán FC y volvió a Liga MX (El Informador, 16/07/2026). ESPN
    # /soccer/mex.1/teams devuelve 18 equipos CON Atlante y SIN Mazatlán.
    # Ojo: "venados de mazatlan" (LMP) es otro equipo y sigue intacto.
    "atlante": "atlante",
    "potros de hierro": "atlante",
    "potros": "atlante",
    "juarez": "juarez",
    # NFL
    "pats": "patriots",
    "niners": "49ers",
    "pack": "packers",
    "bolts": "chargers",
    "birds": "eagles",
    "fins": "dolphins",
    "boys": "cowboys",
    "vaqueros": "cowboys",
    # NBA
    "lakers": "lakers",
    "warriors": "warriors",
    "dubs": "warriors",
    "celtics": "celtics",
    "heat": "heat",
    "bulls": "bulls",
    # MLB
    "dodgers": "dodgers",
    "yankees": "yankees",
    "yanquis": "yankees",
    "medias rojas": "red sox",
    "cachorros": "cubs",
    # Nombres en español que faltaban. La prensa deportiva de Venezuela y el
    # Caribe escribe así: "6:35 PM ByM SPORT: Dodgers vs Rojos", "8:00 PM IVC:
    # Medias Rojas vs Rangers". Sin estos, una búsqueda por "mellizos" o
    # "angelinos" no encontraba nada.
    # NO se agregan "tigres", "bravos", "leones", "águilas", "caribes" ni
    # "tiburones": en español chocan con Tigres UANL, Bravos de Margarita,
    # Leones del Caracas y compañía, y darían resultados equivocados.
    "mellizos": "twins",
    "rocosos": "rockies",
    "atléticos": "athletics",
    "vigilantes": "rangers",
    "carmelitas": "padres",
    "serpientes": "diamondbacks",
    "cascabeles": "diamondbacks",
    "mets": "mets",
    "padres": "padres",
    "angels": "angels",
    "angelinos": "angels",
    "athletics": "athletics",
    "atleticos": "athletics",
    "blue jays": "blue jays",
    "azulejos": "blue jays",
    "braves": "braves",
    "brewers": "brewers",
    "cerveceros": "brewers",
    "cardinals": "cardinals",
    "cardenales": "cardinals",
    "cubs": "cubs",
    "diamondbacks": "diamondbacks",
    "giants": "giants",
    "gigantes": "giants",
    "guardians": "guardians",
    "guardianes": "guardians",
    "mariners": "mariners",
    "marineros": "mariners",
    "marlins": "marlins",
    "nationals": "nationals",
    "nacionales": "nationals",
    "orioles": "orioles",
    "phillies": "phillies",
    "filis": "phillies",
    "pirates": "pirates",
    "piratas": "pirates",
    "rangers": "rangers",
    "rays": "rays",
    "reds": "reds",
    "rojos": "reds",
    "rockies": "rockies",
    "royals": "royals",
    "reales": "royals",
    "tigers": "tigers",
    "tigres detroit": "tigers",
    "twins": "twins",
    "gemelos": "twins",
    "white sox": "white sox",
    "medias blancas": "white sox",
    "astros": "astros",
    "red sox": "red sox",
    # LMP (Liga Mexicana del Pacífico)
    "tomateros": "tomateros de culiacan",
    "culiacan": "tomateros de culiacan",
    "naranjeros": "naranjeros de hermosillo",
    "hermosillo": "naranjeros de hermosillo",
    "yaquis": "yaquis de obregon",
    "obregon": "yaquis de obregon",
    "aguilas de mexicali": "aguilas de mexicali",
    "mexicali": "aguilas de mexicali",
    "venados": "venados de mazatlan",
    "caneros": "caneros de los mochis",
    "los mochis": "caneros de los mochis",
    "mayos": "mayos de navojoa",
    "navojoa": "mayos de navojoa",
    "algodoneros": "algodoneros de guasave",
    "guasave": "algodoneros de guasave",
    "charros": "charros de jalisco",
    "charros de jalisco": "charros de jalisco",
    # LMB (Liga Mexicana de Béisbol)
    "diablos rojos": "diablos rojos del mexico",
    "diablos rojos del mexico": "diablos rojos del mexico",
    "leones de yucatan": "leones de yucatan",
    "leones": "leones de yucatan",
    "sultanes": "sultanes de monterrey",
    "sultanes de monterrey": "sultanes de monterrey",
    "acereros": "acereros de monclova",
    "monclova": "acereros de monclova",
    "pericos": "pericos de puebla",
    "pericos de puebla": "pericos de puebla",
    "olmecas": "olmecas de tabasco",
    "tabasco": "olmecas de tabasco",
    "tigres de quintana roo": "tigres de quintana roo",
    "quintana roo": "tigres de quintana roo",
    "tecolotes": "tecolotes de los dos laredos",
    "dos laredos": "tecolotes de los dos laredos",
    "toros de tijuana": "toros de tijuana",
    "bravos de leon": "bravos de leon",
    "guerreros de oaxaca": "guerreros de oaxaca",
    "oaxaca": "guerreros de oaxaca",
    "mariachis": "mariachis de guadalajara",
    "rieleros": "rieleros de aguascalientes",
    "aguascalientes": "rieleros de aguascalientes",
    "saraperos": "saraperos de saltillo",
    "saltillo": "saraperos de saltillo",
    "generales": "generales de durango",
    "durango": "generales de durango",
    # Liga MX Femenil
    "america femenil": "america femenil",
    "chivas femenil": "chivas femenil",
    "tigres femenil": "tigres uanl femenil",
    "monterrey femenil": "monterrey femenil",
    "rayadas": "monterrey femenil",
    "cruz azul femenil": "cruz azul femenil",
    "pumas femenil": "pumas femenil",
    "liga mx femenil": "liga mx femenil",
    "futbol femenil": "liga mx femenil",
    "futbol femenil mexico": "liga mx femenil",
    # LNBP
    "fuerza regia": "fuerza regia",
    "capitanes": "capitanes de la ciudad de mexico",
    "capitanes cdmx": "capitanes de la ciudad de mexico",
    "soles": "soles de mexicali",
    "astros jalisco": "astros de jalisco",
    "abejas": "abejas de leon",
    "libertadores": "libertadores de queretaro",
    "plateros": "plateros de fresnillo",
    "dorados chihuahua": "dorados de chihuahua",
    "lenadores": "lenadores de durango",
    "correcaminos": "correcaminos uam",
    "lnbp": "lnbp",
    "basquetbol mexico": "lnbp",
    "basquetbol mexicano": "lnbp",
    # WNBA
    "wnba": "wnba",
    "basquetbol femenino": "wnba",
    "baloncesto femenil": "wnba",
    "nba femenil": "wnba",
    "caitlin clark": "fever",
    "indiana fever": "fever",
    "las vegas aces": "aces",
    "new york liberty": "liberty",
    # Basquet español
    "acb": "liga-endesa",
    "liga femenina": "liga-femenina",
    "lf endesa": "liga-femenina",
    "liga femenina endesa": "liga-femenina",
    "baloncesto femenino": "liga-femenina",
    "primera feb": "primera-feb",
    "leb oro": "primera-feb",
    # Equipos de Primera FEB (22/11/2026). Sólo alias inequívocos: los clubes
    # cuyo nombre corto ya pertenece a otro equipo del sitio —Estudiantes,
    # Zamora, Granada, Córdoba— llevan el deporte en el alias, porque si
    # "granada" mandara aquí le quitaría el sitio al Granada CF, que tiene
    # mucho más tráfico. Quien busca el de baloncesto lo dice.
    "feb": "primera-feb",
    "movistar estudiantes": "estudiantes-baloncesto",
    "cb estudiantes": "estudiantes-baloncesto",
    "estudiantes baloncesto": "estudiantes-baloncesto",
    "cb granada": "granada-baloncesto",
    "granada baloncesto": "granada-baloncesto",
    "cb zamora": "cb-zamora",
    "zamora baloncesto": "cb-zamora",
    "cordoba cb": "cordoba-cb",
    "cordoba baloncesto": "cordoba-cb",
    "lucentum": "lucentum-alicante",
    "lucentum alicante": "lucentum-alicante",
    "cb menorca": "cb-menorca",
    "basquet menorca": "cb-menorca",
    "ourense baloncesto": "ourense-baloncesto",
    "cob": "ourense-baloncesto",
    "palencia baloncesto": "palencia-baloncesto",
    "gipuzkoa basket": "gipuzkoa-basket",
    "albacete basket": "albacete-basket",
    "baloncesto fuenlabrada": "fuenlabrada-basket",
    "cb tizona": "cb-tizona",
    "tizona burgos": "cb-tizona",
    "oviedo cb": "oviedo-cb",
    "oviedo baloncesto": "oviedo-cb",
    "palmer basket": "palmer-basket",
    "bahia san agustin": "bahia-san-agustin",
    "caja 87": "caja-87",
    "cd estela": "cd-estela",
    "segunda feb": "segunda-feb",
    "leb plata": "segunda-feb",
    # Primera Federación. Los dos primeros alias mandan al Grupo 1 a secas
    # porque hay que elegir uno y no hay forma de saber cuál quiere quien
    # escribe "primera federacion" sin nombrar equipo. Quien busca un club
    # concreto llega por el nombre del club, que sí es inequívoco.
    "primera federacion": "primera-federacion-g1",
    "primera rfef": "primera-federacion-g1",
    "1a federacion": "primera-federacion-g1",
    "primera federacion grupo 1": "primera-federacion-g1",
    "primera federacion grupo 2": "primera-federacion-g2",
    "primera rfef grupo 1": "primera-federacion-g1",
    "primera rfef grupo 2": "primera-federacion-g2",
    # Liga F. "Liga Iberdrola" y "Primera Iberdrola" eran los nombres
    # anteriores y la gente mayor de treinta todavia los escribe; "Liga F" es
    # el actual. Se cubren los dos porque buscar no es saber el nombre bueno.
    "liga f": "liga-f",
    "liga iberdrola": "liga-f",
    "primera iberdrola": "liga-f",
    "primera division femenina": "liga-f",
    "futbol femenino espana": "liga-f",
    "liga femenina de futbol": "liga-f",
    # LVBP
    "magallanes": "navegantes del magallanes",
    "navegantes": "navegantes del magallanes",
    "leones caracas": "leones del caracas",
    # OJO: "caracas" a secas se queda en el béisbol. Leones del Caracas nos da
    # 1.014 impresiones en 90 días (GSC, 24/10/2026) y las 97 consultas que
    # llegan por "caracas" son todas de béisbol, ninguna de fútbol. El Caracas
    # FC se busca por su nombre completo, y para eso está "caracas fc".
    "caracas": "leones del caracas",
    "caracas fc": "caracas",
    "deportivo tachira": "deportivo táchira",
    "tachira": "deportivo táchira",
    # "la guaira" NO se mapea: es ambiguo entre el Deportivo La Guaira
    # (fútbol) y los Tiburones de La Guaira (béisbol), y el alias corto
    # "guaira" ya apunta al de béisbol, que está en temporada y tiene más
    # tráfico. Quien busque el de fútbol escribe "deportivo la guaira".
    "deportivo la guaira": "deportivo la guaira",
    "puerto cabello": "academia puerto cabello",
    "rayo zuliano": "deportivo rayo zuliano",
    "ucv": "universidad central",
    "ucv fc": "universidad central",
    "zamora": "zamora fc",
    "portuguesa": "portuguesa fc",
    "tigres aragua": "tigres de aragua",
    "cardenales lara": "cardenales de lara",
    "aguilas zulia": "aguilas del zulia",
    "tiburones": "tiburones de la guaira",
    "tiburones guaira": "tiburones de la guaira",
    "caribes": "caribes de anzoategui",
    "bravos margarita": "bravos de margarita",
    # Nombres cortos por región, que es como se nombra a estos equipos en
    # Venezuela: "el Zulia", "la Guaira", "Lara", "Aragua". Faltaban todos, así
    # que el buscador del sitio no encontraba a seis de los ocho equipos si no
    # escribías el nombre completo.
    #
    # Se añaden el 19/10/2026 porque la LVBP fue el 22% del tráfico del día
    # récord (18/10): Magallanes y su partido contra Cardenales encabezaron las
    # páginas más vistas del sitio.
    #
    # Sólo los que NO chocan con otro equipo. Quedan fuera a propósito:
    #   "bravos"     → también Bravos de Atlanta (MLB)
    #   "leones"     → también Escogido (LIDOM) y Yucatán (LMB)
    #   "tigres"     → ya apunta a Tigres UANL (Liga MX)
    #   "cardenales" → ya apunta a los Cardinals de San Luis (MLB)
    "zulia": "aguilas del zulia",
    "la guaira": "tiburones de la guaira",
    "guaira": "tiburones de la guaira",
    "lara": "cardenales de lara",
    "aragua": "tigres de aragua",
    "margarita": "bravos de margarita",
    "anzoategui": "caribes de anzoategui",
    "lvbp": "lvbp",
    "beisbol venezolano": "lvbp",
    "beisbol venezuela": "lvbp",
    # Liga FUTVE. "futbol venezolano" va aquí y NO a la LVBP: quien escribe
    # "fútbol" no está buscando béisbol, aunque la LVBP sea más grande.
    "futve": "futve",
    "liga futve": "futve",
    "futbol venezolano": "futve",
    "futbol venezuela": "futve",
    "primera division venezuela": "futve",
    # LIDOM
    "licey": "tigres del licey",
    "tigres licey": "tigres del licey",
    "aguilas cibaenas": "aguilas cibaenas",
    "escogido": "leones del escogido",
    "estrellas orientales": "estrellas orientales",
    "gigantes cibao": "gigantes del cibao",
    "toros del este": "toros del este",
    "lidom": "lidom",
    "beisbol dominicano": "lidom",
    "pelota dominicana": "lidom",
    # F1
    "checo": "sergio 'checo' perez",
    "checo perez": "sergio 'checo' perez",
    "sergio perez": "sergio 'checo' perez",
    "perez f1": "sergio 'checo' perez",
    "verstappen": "max verstappen",
    "max": "max verstappen",
    "hamilton": "lewis hamilton",
    "lewis": "lewis hamilton",
    "sainz": "carlos sainz",
    "carlos sainz": "carlos sainz",
    "norris": "lando norris",
    "leclerc": "charles leclerc",
    "alonso": "fernando alonso",
    "boxeo": "boxeo",
    "box": "boxeo",
    "canelo": "canelo alvarez",
    "canelo alvarez": "canelo alvarez",
    "saul alvarez": "canelo alvarez",
    "pitbull cruz": "pitbull cruz",
    "isaac cruz": "pitbull cruz",
    "peleas de box": "boxeo",
    "formula 1": "f1",
    "formula uno": "f1",
    "gran premio": "f1",
    "gp mexico": "f1",
    "motogp": "motogp",
    "moto gp": "motogp",
    "moto": "motogp",
    "nascar": "nascar",
    "indycar": "indycar",
    "indy": "indycar",
    "pato oward": "pato oward",
    "pato o'ward": "pato oward",
    "oward": "pato oward",
    "marc marquez": "marc marquez",
    "marquez": "marc marquez",
    "bagnaia": "pecco bagnaia",
    "pecco": "pecco bagnaia",
    "jorge martin": "jorge martin",
    "martinator": "jorge martin",
    "pedro acosta": "pedro acosta",
    "acosta": "pedro acosta",
    "daniel suarez": "daniel suarez",
    "suarez nascar": "daniel suarez",
    "palou": "alex palou",
    "alex palou": "alex palou",
    "indy 500": "indycar",
    "500 millas de indianapolis": "indycar",
    "daytona 500": "nascar",
    # UFC / MMA
    "moreno": "brandon moreno",
    "brandon moreno": "brandon moreno",
    "grasso": "alexa grasso",
    "alexa grasso": "alexa grasso",
    "makhachev": "islam makhachev",
    "pereira ufc": "alex pereira",
    "jon jones": "jon jones",
    "bones": "jon jones",
    "topuria": "ilia topuria",
    "ufc": "ufc",
    "mma": "ufc",
    "artes marciales": "ufc",
    "peleas ufc": "ufc",
}

# ── Sports display conventions ──────────────────────────
# Sports where home team (local) goes on the LEFT side
# In soccer/futbol, convention is Local vs Visitante
HOME_LEFT_SPORTS = {"soccer", "boxing", "mma"}


# Known TV channel mappings for Mexico/US (manual enrichment)
CHANNEL_ALIASES = {
    # ── Mexico ──
    "TUDN": {"name": "TUDN", "country": "MX", "type": "cable"},
    "Canal 5": {"name": "Canal 5", "country": "MX", "type": "broadcast"},
    "Azteca 7": {"name": "Azteca 7", "country": "MX", "type": "broadcast"},
    "Azteca Deportes": {"name": "Azteca 7", "country": "MX", "type": "broadcast"},
    "TV Azteca": {"name": "TV Azteca", "country": "MX", "type": "broadcast"},
    "Fox Sports MX": {"name": "Fox Sports MX", "country": "MX", "type": "cable"},
    "FOX Sports MX": {"name": "Fox Sports MX", "country": "MX", "type": "cable"},
    "ViX": {"name": "ViX", "country": "MX", "type": "streaming"},
    "ViX Premium": {"name": "ViX", "country": "MX", "type": "streaming"},
    "VIX": {"name": "ViX", "country": "MX", "type": "streaming"},
    "ESPN MX": {"name": "ESPN MX", "country": "MX", "type": "cable"},
    "Claro Sports": {"name": "Claro Sports", "country": "MX", "type": "cable"},
    "Claro Video": {"name": "Claro Video", "country": "MX", "type": "streaming"},
    "Imagen TV": {"name": "Imagen TV", "country": "MX", "type": "broadcast"},
    "Las Estrellas": {"name": "Las Estrellas", "country": "MX", "type": "broadcast"},
    "Caliente TV": {"name": "Caliente TV", "country": "MX", "type": "streaming"},
    "Afizzionados": {"name": "Afizzionados", "country": "MX", "type": "cable"},
    "ESPN Deportes": {"name": "ESPN Deportes", "country": "US", "type": "cable"},  # canal de EE.UU. en español
    "Blue To Go": {"name": "Blue To Go", "country": "MX", "type": "streaming"},
    "SKY": {"name": "SKY", "country": "MX", "type": "cable"},
    "Sky Sports": {"name": "SKY", "country": "MX", "type": "cable"},
    "SKY+": {"name": "SKY", "country": "MX", "type": "cable"},
    "TNT Sports": {"name": "TNT Sports", "country": "MX", "type": "cable"},
    "TNT Sports MX": {"name": "TNT Sports", "country": "MX", "type": "cable"},
    "Canal 9": {"name": "Canal 9", "country": "MX", "type": "broadcast"},
    # FOX One: la plataforma de streaming del nuevo FOX en México, que es
    # quien tiene Liga MX (León, Pachuca, Querétaro, Tijuana, Necaxa, Juárez)
    # y parte de la NFL desde 2026. NO es "Fox Sports MX", el canal lineal
    # viejo de Lauman que perdió Liga MX, MLB, F1, Premier y Champions.
    # Confundirlos manda al lector a un canal que ya no tiene el partido.
    "FOX One": {"name": "FOX One", "country": "MX", "type": "streaming"},
    "FOX+": {"name": "FOX One", "country": "MX", "type": "streaming"},
    # ── Canales que devuelve la parrilla mexicana de GatoTV ────────────────
    # Se activó México en GATOTV_SPORTS_CHANNELS (ver el comentario largo en
    # gatotv.py). Estos nombres salen de ahí y no estaban en esta tabla, así
    # que salían sin país ni tipo: la pastilla quedaba gris, sin la etiqueta de
    # TV abierta / cable / streaming, y el filtro "Mis plataformas" no los veía.
    # Los números de ESPN y Fox apuntan al canal 1 a propósito: para el lector
    # lo que importa es "es ESPN" y para el filtro lo que importa es que sean
    # el mismo paquete de cable.
    "ESPN 2 MX": {"name": "ESPN 2 MX", "country": "MX", "type": "cable"},
    "ESPN 3 MX": {"name": "ESPN 3 MX", "country": "MX", "type": "cable"},
    "ESPN 4 MX": {"name": "ESPN 4 MX", "country": "MX", "type": "cable"},
    "Fox Sports 2 MX": {"name": "Fox Sports 2 MX", "country": "MX", "type": "cable"},
    "Fox Sports 3 MX": {"name": "Fox Sports 3 MX", "country": "MX", "type": "cable"},
    # Azteca Uno y Canal 5 son TV abierta: quien no paga cable los tiene, y de
    # eso vive la sección "Gratis hoy".
    "Azteca Uno": {"name": "Azteca Uno", "country": "MX", "type": "broadcast"},
    # AYM Sports es de Multimedios y lleva Tigres y Rayados, dos de los equipos
    # con más búsquedas del sitio.
    "AYM Sports": {"name": "AYM Sports", "country": "MX", "type": "cable"},
    "Multimedios": {"name": "Multimedios", "country": "MX", "type": "broadcast"},
    "Disney+": {"name": "Disney+", "country": "MX", "type": "streaming"},
    "Disney Plus": {"name": "Disney+", "country": "MX", "type": "streaming"},
    "Netflix": {"name": "Netflix", "country": "MX", "type": "streaming"},
    "Tubi": {"name": "Tubi", "country": "MX", "type": "streaming"},
    "FOX One MX": {"name": "Fox Sports MX", "country": "MX", "type": "cable"},
    # ── USA ──
    "ESPN": {"name": "ESPN", "country": "US", "type": "cable"},
    "ESPN2": {"name": "ESPN2", "country": "US", "type": "cable"},
    "ESPN+": {"name": "ESPN+", "country": "US", "type": "streaming"},
    "ESPNU": {"name": "ESPNU", "country": "US", "type": "cable"},
    "ESPNews": {"name": "ESPNews", "country": "US", "type": "cable"},
    "FOX": {"name": "FOX", "country": "US", "type": "broadcast"},
    "FS1": {"name": "FS1", "country": "US", "type": "cable"},
    "FS2": {"name": "FS2", "country": "US", "type": "cable"},
    "Fox Sports 1": {"name": "FS1", "country": "US", "type": "cable"},
    "Fox Sports 2": {"name": "FS2", "country": "US", "type": "cable"},
    "FOX One": {"name": "FOX", "country": "US", "type": "broadcast"},
    "NBC": {"name": "NBC", "country": "US", "type": "broadcast"},
    "NBCSN": {"name": "NBC Sports", "country": "US", "type": "cable"},
    "USA Network": {"name": "USA Network", "country": "US", "type": "cable"},
    "USA": {"name": "USA Network", "country": "US", "type": "cable"},
    "Peacock": {"name": "Peacock", "country": "US", "type": "streaming"},
    "CBS": {"name": "CBS", "country": "US", "type": "broadcast"},
    "Paramount+": {"name": "Paramount+", "country": "US", "type": "streaming"},
    "CBS Sports": {"name": "CBS Sports", "country": "US", "type": "cable"},
    "CBSSN": {"name": "CBS Sports", "country": "US", "type": "cable"},
    "TNT": {"name": "TNT", "country": "US", "type": "cable"},
    "TBS": {"name": "TBS", "country": "US", "type": "cable"},
    "truTV": {"name": "truTV", "country": "US", "type": "cable"},
    "ABC": {"name": "ABC", "country": "US", "type": "broadcast"},
    "Amazon Prime": {"name": "Prime Video", "country": "US", "type": "streaming"},
    "Prime Video": {"name": "Prime Video", "country": "US", "type": "streaming"},
    "Apple TV+": {"name": "Apple TV+", "country": "US", "type": "streaming"},
    "Apple TV": {"name": "Apple TV+", "country": "US", "type": "streaming"},
    "MLS Season Pass": {"name": "MLS Season Pass", "country": "US", "type": "streaming"},
    "MLB.TV": {"name": "MLB.TV", "country": "US", "type": "streaming"},
    "NFL+": {"name": "NFL+", "country": "US", "type": "streaming"},
    "NFL Network": {"name": "NFL Network", "country": "US", "type": "cable"},
    "NFLN": {"name": "NFL Network", "country": "US", "type": "cable"},
    "NFL Game Pass": {"name": "NFL Game Pass (DAZN)", "country": "MX", "type": "streaming"},
    "NFL Game Pass (DAZN)": {"name": "NFL Game Pass (DAZN)", "country": "MX", "type": "streaming"},
    "NBA TV": {"name": "NBA TV", "country": "US", "type": "cable"},
    "MLB Network": {"name": "MLB Network", "country": "US", "type": "cable"},
    "MLBN": {"name": "MLB Network", "country": "US", "type": "cable"},
    "MAX": {"name": "Max", "country": "MX", "type": "streaming"},
    "Max": {"name": "Max", "country": "MX", "type": "streaming"},
    "HBO Max": {"name": "Max", "country": "MX", "type": "streaming"},
    # ── Both / Spanish US (shown under MX for our audience) ──
    "Univision": {"name": "Univision", "country": "US", "type": "broadcast"},  # EE.UU.; en México es Televisa/TUDN
    "UniMas": {"name": "UniMas", "country": "MX", "type": "broadcast"},
    "UniMás": {"name": "UniMas", "country": "MX", "type": "broadcast"},
    "TUDN USA": {"name": "TUDN", "country": "MX", "type": "cable"},
    "Telemundo": {"name": "Telemundo", "country": "MX", "type": "broadcast"},
    "FOX Deportes": {"name": "FOX Deportes", "country": "MX", "type": "cable"},
    "FOXD": {"name": "FOX Deportes", "country": "MX", "type": "cable"},
    # ── Venezuela ──
    "Televen": {"name": "Televen", "country": "VE", "type": "broadcast"},
    "TELEVEN": {"name": "Televen", "country": "VE", "type": "broadcast"},
    "SimpleTV": {"name": "SimpleTV", "country": "VE", "type": "cable"},
    "IVC": {"name": "IVC", "country": "VE", "type": "cable"},
    "ByM Sport": {"name": "ByM Sport", "country": "VE", "type": "cable"},
    "DirecTV Venezuela": {"name": "DirecTV", "country": "VE", "type": "cable"},
    "DirecTV Sports": {"name": "DirecTV Sports", "country": "VE", "type": "cable"},
    "DSports": {"name": "DSports", "country": "VE", "type": "cable"},
    "ESPN Venezuela": {"name": "ESPN", "country": "VE", "type": "cable"},
    "Meridiano TV": {"name": "Meridiano TV", "country": "VE", "type": "broadcast"},
    "Meridiano": {"name": "Meridiano TV", "country": "VE", "type": "broadcast"},
    "Meridiano Television": {"name": "Meridiano TV", "country": "VE", "type": "broadcast"},
    "RCTV": {"name": "RCTV", "country": "VE", "type": "broadcast"},
    # Canales con derechos de la LVBP. Fuente: El Estímulo, 23/12/2025,
    # "¿Dónde ver la LVBP por TV?" — lista de la temporada 2025-26.
    # Venevisión, TVES, Canal i, Televen y Meridiano son señal abierta en
    # Venezuela; IVC, ByM Sport y 1 Baseball van por cable (Inter / Simple TV).
    "Venevision": {"name": "Venevisión", "country": "VE", "type": "broadcast"},
    "Venevisión": {"name": "Venevisión", "country": "VE", "type": "broadcast"},
    "TVES": {"name": "TVES", "country": "VE", "type": "broadcast"},
    "Canal i": {"name": "Canal i", "country": "VE", "type": "broadcast"},
    "Canal I": {"name": "Canal i", "country": "VE", "type": "broadcast"},
    "1 Baseball": {"name": "1 Baseball", "country": "VE", "type": "cable"},
    "1Baseball": {"name": "1 Baseball", "country": "VE", "type": "cable"},
    "ByM Sports": {"name": "ByM Sport", "country": "VE", "type": "cable"},
    "Beisbol Play": {"name": "BeisbolPlay", "country": "VE", "type": "streaming"},
    "BeisbolPlay": {"name": "BeisbolPlay", "country": "VE", "type": "streaming"},
    "Inter": {"name": "Inter", "country": "VE", "type": "cable"},
    "NetUno": {"name": "NetUno", "country": "VE", "type": "cable"},
    # ── República Dominicana ──
    "CDN Deportes": {"name": "CDN Deportes", "country": "DO", "type": "cable"},
    "CDN": {"name": "CDN Deportes", "country": "DO", "type": "cable"},
    "Teleantillas": {"name": "Teleantillas", "country": "DO", "type": "broadcast"},
    "Coral 39": {"name": "Coral 39", "country": "DO", "type": "broadcast"},
    "Digital 15": {"name": "Digital 15", "country": "DO", "type": "broadcast"},
    "VTV Canal 32": {"name": "VTV Canal 32", "country": "DO", "type": "broadcast"},
    "Teleuniverso": {"name": "Teleuniverso", "country": "DO", "type": "broadcast"},
    "Telenord": {"name": "Telenord", "country": "DO", "type": "broadcast"},
    "SportsMax": {"name": "SportsMax", "country": "DO", "type": "cable"},
    "Claro TV+ DO": {"name": "Claro TV+", "country": "DO", "type": "cable"},
    "Altice DO": {"name": "Altice", "country": "DO", "type": "cable"},
    "ESPN Caribe": {"name": "ESPN Caribe", "country": "DO", "type": "cable"},
    # ── Panamá ──
    "TVN": {"name": "TVN Panamá", "country": "PA", "type": "broadcast"},
    "TVN Panamá": {"name": "TVN Panamá", "country": "PA", "type": "broadcast"},
    "TVMax": {"name": "TVMax", "country": "PA", "type": "broadcast"},
    "RPC": {"name": "RPC", "country": "PA", "type": "broadcast"},
    "RPC TV": {"name": "RPC", "country": "PA", "type": "broadcast"},
    "Tigo Sports": {"name": "Tigo Sports", "country": "PA", "type": "cable"},
    "Tigo Sports PA": {"name": "Tigo Sports", "country": "PA", "type": "cable"},
    "MedcomGO": {"name": "MedcomGO", "country": "PA", "type": "streaming"},
    "TVN Pass": {"name": "TVN Pass", "country": "PA", "type": "streaming"},
    "Cable Onda": {"name": "Cable Onda", "country": "PA", "type": "cable"},
    "ESPN Panamá": {"name": "ESPN", "country": "PA", "type": "cable"},
    # ── LATAM general (available in VE/DO/PA and others) ──
    "ESPN LATAM": {"name": "ESPN LATAM", "country": "LATAM", "type": "cable"},
    "Star+": {"name": "Star+", "country": "LATAM", "type": "streaming"},
    "DirecTV GO": {"name": "DirecTV GO", "country": "LATAM", "type": "streaming"},
    "DirecTV": {"name": "DirecTV", "country": "LATAM", "type": "cable"},
    "DAZN": {"name": "DAZN", "country": "LATAM", "type": "streaming"},

    # ── ESPAÑA ────────────────────────────────────────────────────────────────
    # Se reporto publico espanol creciendo. Revisado el 22/09/2026: NO teniamos
    # ni un canal marcado como ES, y en 10 partidos de ese dia ningun visitante
    # espanol habria visto un solo canal. No le dabamos un dato malo: no le
    # dabamos nada.
    #
    # Estos no salen de mi memoria. Los derechos 2026-27 estan verificados:
    #   LaLiga EA Sports -> Movistar Plus+ y Orange TV (todos los partidos),
    #     DAZN (5 por jornada en 35 de 38) y Vodafone TV (los mismos 5). No hay
    #     emision en abierto.
    #   Champions, Europa, Conference y Copa del Rey -> Movistar Plus+ y Orange,
    #     por los canales "Liga de Campeones por M+".
    # Fuentes: OCU, Selectra y la nota de prensa de Movistar Plus+.
    #
    # Ninguno se marca como gratuito. DAZN regala un partido por jornada al
    # registrarse, pero es UNO: ponerlo en "Gratis hoy" seria mentir en los otros.
    "Movistar Plus+":    {"name": "Movistar Plus+", "country": "ES", "type": "cable"},
    "Movistar Plus":     {"name": "Movistar Plus+", "country": "ES", "type": "cable"},
    "Movistar LaLiga":   {"name": "Movistar LaLiga", "country": "ES", "type": "cable"},
    "M+ LaLiga":         {"name": "Movistar LaLiga", "country": "ES", "type": "cable"},
    "Liga de Campeones por M+": {"name": "Liga de Campeones por M+", "country": "ES", "type": "cable"},
    "Movistar Liga de Campeones": {"name": "Liga de Campeones por M+", "country": "ES", "type": "cable"},
    "Orange TV":         {"name": "Orange TV", "country": "ES", "type": "cable"},
    "Vodafone TV":       {"name": "Vodafone TV", "country": "ES", "type": "cable"},
    "DAZN España":       {"name": "DAZN España", "country": "ES", "type": "streaming"},
    "DAZN Spain":        {"name": "DAZN España", "country": "ES", "type": "streaming"},
    "DAZN LaLiga":       {"name": "DAZN LaLiga", "country": "ES", "type": "streaming"},
    # ── Canales que publica la propia LaLiga, anadidos el 14/12/2026 ──
    #
    # Salen de laliga.com (ver canales_laliga.py), que da el canal de CADA
    # partido de Primera, Segunda y Liga F. Ninguno estaba aqui, asi que
    # llegaban sin pais ni tipo y el sitio no los reconocia como espanoles.
    #
    # Los autonomicos llevan type "free" porque lo son: TDT en abierto. Es la
    # misma marca que Teledeporte, no una clave nueva. En estas ligas el
    # autonomico es a menudo la unica forma gratuita de ver el partido, y
    # "gratis hoy" se construye con ese dato.
    #
    # "DAZN (en abierto)" tambien va como free, y aqui si es correcto aunque
    # mas arriba se diga lo contrario para "DAZN Espana": alli se hablaba de
    # la liga entera, donde solo UN partido por jornada es gratis. Esto viene
    # de la propia LaLiga y para ESE partido concreto, asi que afirmarlo no
    # es generalizar.
    "LaLiga TV Hypermotion": {"name": "LaLiga TV Hypermotion", "country": "ES", "type": "cable"},
    "LALIGA TV HYPERMOTION": {"name": "LaLiga TV Hypermotion", "country": "ES", "type": "cable"},
    "LaLiga TV":         {"name": "LaLiga TV", "country": "ES", "type": "cable"},
    "Orange Fútbol 2":   {"name": "Orange Fútbol 2", "country": "ES", "type": "cable"},
    "Orange Futbol 2":   {"name": "Orange Fútbol 2", "country": "ES", "type": "cable"},
    "LaLiga+ Replay":    {"name": "LaLiga+ Replay", "country": "ES", "type": "streaming"},
    "RTVE Play":         {"name": "RTVE Play", "country": "ES", "type": "free"},
    "DAZN (en abierto)": {"name": "DAZN (en abierto)", "country": "ES", "type": "free"},
    # Autonomicos en abierto
    "TVG":               {"name": "TVG", "country": "ES", "type": "free"},
    "CRTVG":             {"name": "TVG", "country": "ES", "type": "free"},
    "Televisión Canaria": {"name": "Televisión Canaria", "country": "ES", "type": "free"},
    "TV Canaria":        {"name": "Televisión Canaria", "country": "ES", "type": "free"},
    "3Cat":              {"name": "3Cat", "country": "ES", "type": "free"},
    "IB3":               {"name": "IB3", "country": "ES", "type": "free"},
    "EITB":              {"name": "EITB", "country": "ES", "type": "free"},
    "Aragón TV":         {"name": "Aragón TV", "country": "ES", "type": "free"},
    # Deportes que YA tienen trafico en el sitio, pero cuyos canales espanoles
    # son otros. Un espanol buscando "donde ver la NBA" recibia canales
    # mexicanos. Derechos 2026-27 verificados uno por uno:
    #   NBA   -> Prime Video y DAZN.
    #   NFL   -> DAZN en exclusiva (el acuerdo Movistar-DAZN NO incluye NFL).
    #   F1    -> canal DAZN F1 (dial 69), tambien dentro de Movistar Plus+.
    #   MotoGP-> canal DAZN MotoGP (dial 70), estrenado en 2026.
    #   ACB   -> DAZN al completo, mas Teledeporte y autonomicas en abierto.
    "DAZN F1":           {"name": "DAZN F1", "country": "ES", "type": "cable"},
    "DAZN MotoGP":       {"name": "DAZN MotoGP", "country": "ES", "type": "cable"},
    "DAZN Baloncesto":   {"name": "DAZN Baloncesto", "country": "ES", "type": "cable"},
    # Teledeporte SI es TV abierta: emite un partido de ACB por jornada sin
    # suscripcion. Es el unico de esta tanda que entra en "Gratis hoy", y para
    # un publico espanol ese es justo el dato que nadie mas le da masticado.
    "Teledeporte":       {"name": "Teledeporte", "country": "ES", "type": "free"},
    "TDP":               {"name": "Teledeporte", "country": "ES", "type": "free"},
    # BalONcesto TV — la plataforma oficial de la FEB (Primera, Segunda y
    # Tercera FEB, LF Challenge, Liga Femenina 2 y Copa España).
    #
    # VERIFICADO EN FUENTE PRIMARIA el 22/11/2026, en sus propios Términos y
    # Condiciones (baloncestotv.com/es/terms-and-conditions), no de memoria:
    #   · "El Servicio es proporcionado por Sportway Iberia SL, proveedor
    #      exclusivo de la Federación Española de Baloncesto".
    #   · "acceso personal a contenido audiovisual (...) de forma gratuita o
    #      mediante el pago de compras individuales y paquetes de suscripción".
    #   · "Para utilizar el Servicio, debe registrar una cuenta de usuario."
    #     Crear la cuenta es gratis; la suscripción se cobra por mes.
    #
    # Por eso el type es "streaming" y NO "free": parte del catálogo es
    # gratuito, pero siempre detrás de registro, y el resto es de pago. Lo
    # comprobé abriendo un partido de Primera FEB: salta "Iniciar sesión".
    # Marcarlo como free lo metería en "Gratis hoy", que sería mentir.
    #
    # Y NO SE PUEDE INCRUSTAR: los mismos términos prohíben "difundir ni
    # copiar material, ponerlo a disposición del público ni utilizarlo con
    # fines comerciales". Es exactamente el caso que prohíbe video_embeds.py.
    "BalONcesto TV":     {"name": "BalONcesto TV", "country": "ES", "type": "streaming"},
    # Siroko TV — la plataforma donde la FEB emite la LF Endesa.
    #
    # VERIFICADO EN FUENTE PRIMARIA el 16/12/2026, abriendo siroko.com/tv:
    #   · "LF Endesa 2026/27 | Full Games Free to Watch".
    #   · "Watch every game of Spain's top women's basketball league for free."
    #   · En /tv/lfendesa no aparece ni "subscribe", ni "premium", ni precio.
    #   · El enlace sale de la propia FEB (feb.es, artículo 106659).
    #
    # Se queda en "streaming" y NO en "free" a propósito: la plataforma tiene
    # un botón de "Sign in" y NO he comprobado que un partido arranque sin
    # cuenta. "free" la metería en "Gratis hoy", y si hiciera falta
    # registrarse sería prometer de más. Promoverla a "free" en cuanto se
    # confirme la reproducción sin cuenta.
    "Siroko TV":         {"name": "Siroko TV", "country": "ES", "type": "streaming"},
    "SirokoTV":          {"name": "Siroko TV", "country": "ES", "type": "streaming"},
    "MLB.TV": {"name": "MLB.TV", "country": "LATAM", "type": "streaming"},
    "NBA League Pass": {"name": "NBA League Pass", "country": "LATAM", "type": "streaming"},
}

# ESPN shortName often truncates channel names. This maps truncated → canonical.
ESPN_CHANNEL_NORMALIZE = {
    "Tele": "Telemundo",
    "Uni": "Univision",
    "UniMas": "UniMas",
    "UniMás": "UniMas",
    "FOXD": "FOX Deportes",
    "Fox Dep": "FOX Deportes",
    "FS1": "FS1",
    "FS2": "FS2",
    "FOX One": "FOX",
    "NBCSN": "NBC Sports",
    "CBSSN": "CBS Sports",
    "NFLN": "NFL Network",
    "MLBN": "MLB Network",
    "Paramount": "Paramount+",
    "Amazon": "Prime Video",
    "Apple": "Apple TV+",
    "VIX": "ViX",
    "TUDNxtra": "TUDN",
    "Disney": "Disney+",
    "HBO": "Max",
    "TNT Sp": "TNT Sports",
    "SKY Sp": "SKY",
}


# ── Cómo se ve cada liga de invierno desde fuera de su país ───────────────
#
# POR QUÉ EXISTE ESTO
# -------------------
# La pregunta que más hace la diáspora —y la que más paga, porque Estados
# Unidos es el mercado con el RPM más alto del sitio, 304 MXN frente a 102 de
# México— es "¿cómo veo la LVBP desde aquí?". Hasta ahora el sitio no la
# respondía en ningún sitio.
#
# Y NO SE PUEDE RESPONDER IGUAL PARA LAS TRES. Comprobado el 24/12/2026
# revisando las webs oficiales una por una:
#
#   LVBP   lvbp.com enlaza a BeisbolPlay y no publica canal por juego.
#   LMP    api.lmp.mx SÍ publica el canal de cada juego (ver canales_lmp.py).
#   LIDOM  lidom.com no publica NADA sobre dónde ver: ni plataforma, ni canal,
#          ni enlace. Se revisó calendario, posiciones, estadísticas, rosters,
#          draft, noticias y vídeos.
#
# De ahí los tres estados. El de LIDOM es el importante: la tentación es
# rellenarlo con lo que diga la prensa dominicana, y eso sería exactamente
# "inventar un canal". La página dice que no lo tenemos, que es la verdad.
#
# QUÉ NO SE GUARDA AQUÍ, A PROPÓSITO
# ----------------------------------
# El PRECIO. BeisbolPlay cobraba 7,99 USD/mes y 20,99 USD/temporada el
# 24/12/2026, pero un precio escrito en el código envejece sin avisar y
# convierte la página en mentira el día que cambie. Se enlaza a la página de
# suscripción, que siempre tiene el precio de hoy, y aquí sólo queda lo
# estructural: quién transmite, qué cubre, desde dónde y en qué aparatos.
ACCESO_INVIERNO = {
    "lvbp": {
        "estado": "plataforma_oficial",
        "plataforma": "BeisbolPlay",
        "url": "https://www.beisbolplay.com/lvbp-envivo",
        # Verificado el 24/12/2026 en beisbolplay.com/lvbp-envivo.
        "cobertura": "temporada regular, Round Robin y Gran Final",
        "alcance": "desde cualquier país",
        "dispositivos": "web, móvil y TV (Roku, Fire TV y Android TV), "
                        "hasta 3 dispositivos a la vez",
        "pago": True,
        # El enlace sale de lvbp.com, no de una búsqueda: la propia liga pone
        # "Ver en Vivo - BeisbolPlay" en su menú.
        "fuente": "lvbp.com",
        "en": {
            "cobertura": "regular season, Round Robin and the Final",
            "alcance": "from any country",
            "dispositivos": "web, mobile and TV (Roku, Fire TV and Android TV), "
                            "up to 3 devices at once",
        },
    },
    "lmp": {
        # Aquí no hace falta una plataforma única: la liga publica el canal de
        # CADA juego y el sitio ya lo lee y lo pinta arriba. Mandar al lector a
        # una plataforma genérica sería peor información que la que ya tiene.
        "estado": "canal_por_partido",
        "fuente": "lmp.mx",
        "en": {},
    },
    "lidom": {
        "estado": "sin_verificar",
        "fuente": "lidom.com",
        "en": {},
    },
}
