"""
Facebook bot for DondeVer.app
Auto-posts daily game schedules to the DondeVer Facebook page.
Uses Facebook Graph API v19.0 via Page Access Token.
"""

import logging
import os
import asyncio
from pathlib import Path
import sys
import httpx
from datetime import datetime
from config import AFFILIATES, APP_URL, TZ_MX, HOME_LEFT_SPORTS, get_short_affiliate_url
from sports_api import get_todays_games
from social_games import normalize_game, select_games

logger = logging.getLogger("dondever.facebook")

# ── Facebook Config ─────────────────────────────────────
FB_PAGE_ID = os.getenv("FB_PAGE_ID", "1151151121408702")
FB_PAGE_TOKEN = os.getenv("FB_PAGE_ACCESS_TOKEN", "")
FB_API_VERSION = "v25.0"
FB_API_BASE = f"https://graph.facebook.com/{FB_API_VERSION}"

# WhatsApp link for CTAs
WA_PICKS_LINK = "https://wa.me/15715463202?text=picks"


def fb_configured() -> bool:
    """Check if Facebook credentials are set."""
    return bool(FB_PAGE_TOKEN and FB_PAGE_ID)


async def fb_post(message: str, link: str = "", image_bytes: bytes | None = None) -> dict:
    """
    Post to Facebook page via Graph API.
    Returns {"success": True, "post_id": "..."} or {"success": False, "error": "..."}
    """
    if not fb_configured():
        logger.error("Facebook not configured — missing FB_PAGE_ACCESS_TOKEN or FB_PAGE_ID")
        return {"success": False, "error": "Facebook not configured"}

    photo_post = image_bytes is not None
    url = f"{FB_API_BASE}/{FB_PAGE_ID}/photos" if photo_post else f"{FB_API_BASE}/{FB_PAGE_ID}/feed"
    data = {"access_token": FB_PAGE_TOKEN}
    if photo_post:
        data.update({"caption": message + (("\n" + link) if link and link not in message else ""), "published": "true"})
    else:
        data["message"] = message
        if link:
            data["link"] = link

    try:
        async with httpx.AsyncClient(timeout=30) as client:
            if photo_post:
                resp = await client.post(url, data=data, files={"source": ("dondever-partido.png", image_bytes, "image/png")})
            else:
                resp = await client.post(url, data=data)
            result = resp.json()

        if "id" in result:
            logger.info(f"Facebook post published: {result['id']}")
            return {"success": True, "post_id": result.get("post_id") or result["id"]}
        else:
            error = result.get("error", {}).get("message", str(result))
            logger.error(f"Facebook post failed: {error}")
            return {"success": False, "error": error}
    except Exception as e:
        logger.error(f"Facebook post exception: {e}")
        return {"success": False, "error": str(e)}


def _match_card(game: dict) -> bytes | None:
    """Reuse X's branded match artwork for Facebook feed posts."""
    try:
        from game_card import generate_game_card
        from datetime import datetime, timedelta, timezone
        starts = datetime.fromisoformat(game["starts_at"].replace("Z", "+00:00"))
        venezuela_time = game.get("display_zone") == "VENEZUELA"
        local = starts.astimezone(timezone(timedelta(hours=-4)) if venezuela_time else TZ_MX)
        weekdays = ("LUN", "MAR", "MIÉ", "JUE", "VIE", "SÁB", "DOM")
        months = ("ENE", "FEB", "MAR", "ABR", "MAY", "JUN", "JUL", "AGO", "SEP", "OCT", "NOV", "DIC")
        date_label = f"{weekdays[local.weekday()]} {local.day} {months[local.month - 1]}"
        time_label = "HORA VENEZUELA UTC−4" if venezuela_time else "HORA CDMX UTC−6"
        channels = " · ".join(
            f"{('MX' if row['label'] == 'MÉXICO' else 'EE.UU.' if row['label'] == 'ESTADOS UNIDOS' else row['label'])}: {', '.join(row['channels'][:1])}"
            for row in game.get("broadcast_rows", []) if row.get("channels")
        )
        if not channels:
            channels = ""
        return generate_game_card(
            home_name=game["home"]["name"], away_name=game["away"]["name"],
            home_logo_url=game["home"].get("logo", ""), away_logo_url=game["away"].get("logo", ""),
            league_name=game.get("league", "Deportes"),
            time_str=f"{date_label} · {local:%H:%M} h {time_label}",
            channels=channels, sport=game.get("sport", "soccer"), home_left=False,
        )
    except Exception as error:
        logger.warning("Facebook match artwork unavailable: %s", error)
        return None


# ── Formatters ──────────────────────────────────────────

def get_team_order(game: dict) -> tuple[str, str]:
    """Return (first_team, second_team) respecting sport conventions."""
    sport = game.get("sport", "")
    if sport in HOME_LEFT_SPORTS:
        return game["home"]["name"], game["away"]["name"]
    return game["away"]["name"], game["home"]["name"]


def format_time_mx(date_str: str) -> str:
    """Convert ISO date to MX time string."""
    try:
        dt = datetime.fromisoformat(date_str.replace("Z", "+00:00"))
        mx = dt.astimezone(TZ_MX)
        return mx.strftime("%I:%M %p")
    except Exception:
        return ""


def format_channels(broadcasts: list[dict]) -> str:
    """Format channels for Facebook post."""
    if not broadcasts:
        return "Por confirmar"
    channels = [b["channel"] for b in broadcasts[:4]]
    return ", ".join(channels)


# ── Post Composers ──────────────────────────────────────

async def _social_candidates():
    candidates=[]
    for game in await get_todays_games():
        try:
            candidates.append(normalize_game(game))
        except (KeyError,ValueError,TypeError):
            continue
    return select_games(candidates,datetime.now(TZ_MX))


def _broadcast_lines(game):
    rows=game.get('broadcast_rows',[])
    return [row['label']+': '+(' / '.join(row['channels'][:2]) or 'Canal por confirmar') for row in rows]


async def compose_daily_post() -> str | None:
    games=await _social_candidates()
    if not games:
        return None
    lines=[f"📺 ¿Dónde ver los partidos de hoy? {datetime.now(TZ_MX):%d/%m/%Y}",
           'Horarios en CDMX (UTC−6). Los canales se indican por país.','']
    counts={}
    for game in games:
        slug=game['league_slug']
        if counts.get(slug,0)>=2:
            continue
        counts[slug]=counts.get(slug,0)+1
        lines.extend([f"{game['league']} · {game['away']['name']} vs {game['home']['name']}",
                      f"🕒 {game['time']} h CDMX",*_broadcast_lines(game),''])
        if sum(counts.values())>=5:
            break
    lines.extend(['Guarda la agenda para consultarla después.',
                  'Horarios y actualizaciones: '+APP_URL+'?utm_source=facebook&utm_medium=organic_social&utm_campaign=agenda_diaria'])
    return '\n'.join(lines)


async def compose_pick_post(game: dict) -> str:
    # This is a where-to-watch feature, not an invented sports prediction.
    if 'starts_at' not in game:
        game=normalize_game(game)
    return '\n'.join([f"📺 ¿Dónde ver {game['away']['name']} vs {game['home']['name']}?",'',
        f"{game['league']} · {game['time']} h CDMX",*_broadcast_lines(game),'',
        'Consulta el partido y la agenda: '+game['agenda_url']+'?utm_source=facebook&utm_medium=organic_social&utm_campaign=partido_destacado'])


# ── Scheduler Functions ─────────────────────────────────

async def post_daily_facebook():
    """Post the daily game schedule to Facebook. Called by scheduler."""
    if not fb_configured():
        logger.warning("Facebook not configured — skipping daily post")
        return None

    message = await compose_daily_post()
    if not message:
        logger.info("No games today — skipping Facebook post")
        return None

    games = await _social_candidates()
    image = _match_card(games[0]) if games else None
    result = await fb_post(message, link=APP_URL+'?utm_source=facebook&utm_medium=organic_social&utm_campaign=agenda_diaria', image_bytes=image)
    if result["success"]:
        logger.info(f"Daily Facebook post published: {result['post_id']}")
    return result


async def post_pick_facebook():
    """Post Pick del Dia to Facebook. Called by scheduler."""
    if not fb_configured():
        return None

    games = await _social_candidates()
    if not games:
        logger.info('No upcoming games for Facebook feature')
        return None
    pick = games[0]

    message = await compose_pick_post(pick)
    result = await fb_post(message, image_bytes=_match_card(pick))
    if result["success"]:
        logger.info(f"Pick del dia Facebook post: {result['post_id']}")
    return result


async def post_daily_facebook_reel():
    """Run the renderer outside the web process, with existing Page credentials."""
    process=await asyncio.create_subprocess_exec(sys.executable,str(Path(__file__).with_name('post_facebook_reel.py')),
        stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.STDOUT)
    try:
        output,_=await asyncio.wait_for(process.communicate(),timeout=600)
    except asyncio.TimeoutError:
        process.kill();await process.wait()
        logger.error('Facebook Reel timed out; inspect durable checkpoint before retrying')
        return
    logger.info('Facebook Reel job exit=%s: %s',process.returncode,output.decode(errors='replace')[-3000:])


# ── Scheduler Setup ─────────────────────────────────────

def setup_facebook_scheduler(scheduler):
    """
    Add Facebook bot jobs to APScheduler.
    Call this from server.py on startup.
    """
    from apscheduler.triggers.cron import CronTrigger

    if not fb_configured():
        logger.warning("Facebook credentials not configured — scheduler NOT started")
        return

    # Daily post at 9:30 AM MX (15:30 UTC) — after WhatsApp broadcast
    scheduler.add_job(
        post_daily_facebook,
        CronTrigger(hour=15, minute=30),
        id="facebook_daily_post",
        name="Daily Facebook game schedule",
        replace_existing=True,
    )

    # Pick del dia at 11:00 AM MX (17:00 UTC)
    scheduler.add_job(
        post_pick_facebook,
        CronTrigger(hour=17, minute=0),
        id="facebook_pick_post",
        name="Facebook pick del dia",
        replace_existing=True,
    )

    scheduler.add_job(
        post_daily_facebook_reel,
        CronTrigger(hour=18, minute=15, timezone='UTC'),
        id='facebook_daily_reel',
        name='Daily Facebook Reel at 12:15 Monterrey',
        replace_existing=True, max_instances=1, misfire_grace_time=600,
    )
    logger.info('Facebook schedule configured: agenda, match feature, and 12:15 MX Reel')
