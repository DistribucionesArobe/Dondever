"""
Game card image generator for DondeVer.app Twitter bot.
Generates matchup cards with team logos, time, channel, and pick.
Uses Pillow to create images and urllib to fetch ESPN team logos.
"""

import io
import logging
import os
import hashlib
import urllib.request
from pathlib import Path
from PIL import Image, ImageDraw, ImageFilter, ImageFont

logger = logging.getLogger("dondever.gamecard")

# ── Config ───────────────────────────────────────────────
CARD_WIDTH = 1200
CARD_HEIGHT = 675  # Twitter recommended 1.91:1 ratio
CACHE_DIR = Path("/tmp/dondever_logos")
CACHE_DIR.mkdir(exist_ok=True)

# Colors
BG_COLOR = "#031421"       # navy from the approved Canva direction
ACCENT_COLOR = "#def22c"   # lime accent from the approved Canva direction
TEXT_WHITE = "#FFFFFF"
TEXT_GRAY = "#94A3B8"
TEXT_LIGHT = "#E2E8F0"
PICK_BG = "#059669"        # darker green for pick badge
DIVIDER_COLOR = "#1E293B"  # subtle divider


def _get_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    """Get a font, falling back to default if system fonts aren't available."""
    font_paths = [
        # Linux (Render)
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold
        else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        # macOS
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf" if bold
        else "/System/Library/Fonts/Supplemental/Arial.ttf",
        "/System/Library/Fonts/HelveticaNeue.ttc",
        "/System/Library/Fonts/SFPro.ttf",
    ]
    for fp in font_paths:
        if os.path.exists(fp):
            try:
                return ImageFont.truetype(fp, size)
            except Exception:
                continue
    return ImageFont.load_default()


def _fetch_logo(logo_url: str, size: int = 120) -> Image.Image | None:
    """
    Fetch team logo from URL, cache locally, resize to square.
    ESPN logo URLs: https://a.espncdn.com/i/teamlogos/...
    """
    if not logo_url:
        return None

    # Cache by URL hash
    url_hash = hashlib.md5(logo_url.encode()).hexdigest()
    cache_path = CACHE_DIR / f"{url_hash}_{size}.png"

    if cache_path.exists():
        try:
            return Image.open(cache_path).convert("RGBA")
        except Exception:
            pass

    try:
        req = urllib.request.Request(logo_url, headers={"User-Agent": "DondeVer/1.0"})
        with urllib.request.urlopen(req, timeout=5) as resp:
            img_data = resp.read()
        img = Image.open(io.BytesIO(img_data)).convert("RGBA")
        img = img.resize((size, size), Image.Resampling.LANCZOS)
        img.save(cache_path, "PNG")
        return img
    except Exception as e:
        logger.warning(f"Logo fetch failed for {logo_url}: {e}")
        return None


def _draw_rounded_rect(draw: ImageDraw.ImageDraw, xy: tuple, radius: int, fill: str):
    """Draw a rounded rectangle."""
    x0, y0, x1, y1 = xy
    draw.rounded_rectangle(xy, radius=radius, fill=fill)


def _draw_team_block(
    img: Image.Image,
    draw: ImageDraw.ImageDraw,
    team_name: str,
    logo_url: str,
    x_center: int,
    y_top: int,
    font_name: ImageFont.FreeTypeFont,
    logo_size: int = 100,
):
    """Draw a team logo or monogram with a centered, wrapping team label."""
    logo = _fetch_logo(logo_url, size=logo_size)
    if logo:
        img.paste(logo, (x_center - logo_size // 2, y_top), logo)
    else:
        radius = logo_size // 2 - 3
        draw.ellipse(
            [x_center - radius, y_top + 3, x_center + radius, y_top + logo_size - 3],
            fill="#203549",
        )
        initials = "".join(word[0] for word in str(team_name).split()[:2]).upper() or "?"
        initials_font = _get_font(26, bold=True)
        bbox = draw.textbbox((0, 0), initials, font=initials_font)
        draw.text((x_center - (bbox[2] - bbox[0]) // 2, y_top + logo_size // 2 - 15),
                  initials, fill=ACCENT_COLOR, font=initials_font)

    words = str(team_name).split()
    lines: list[str] = []
    current = ""
    for word in words:
        candidate = f"{current} {word}".strip()
        if draw.textbbox((0, 0), candidate, font=font_name)[2] <= 405:
            current = candidate
        else:
            if current:
                lines.append(current)
            current = word
            if len(lines) >= 2:
                lines[-1] = lines[-1].rstrip("…") + "…"
                current = ""
                break
    if current and len(lines) < 2:
        lines.append(current)
    name_y = y_top + logo_size + 8
    for index, line in enumerate(lines[:2]):
        bbox = draw.textbbox((0, 0), line, font=font_name)
        draw.text((x_center - (bbox[2] - bbox[0]) // 2, name_y + index * 31),
                  line, fill="#F4F7FB", font=font_name)


def generate_game_card(
    home_name: str,
    away_name: str,
    home_logo_url: str = "",
    away_logo_url: str = "",
    league_name: str = "",
    emoji: str = "",
    time_str: str = "",
    channels: str = "",
    pick_team: str = "",
    pick_reason: str = "",
    sport: str = "soccer",
    home_left: bool = True,
) -> bytes:
    """Generate the shared horizontal match card used by X and Facebook."""
    bg = Image.new("RGB", (CARD_WIDTH, CARD_HEIGHT), BG_COLOR)
    glow = Image.new("RGBA", (CARD_WIDTH, CARD_HEIGHT), (0, 0, 0, 0))
    glow_draw = ImageDraw.Draw(glow)
    glow_draw.ellipse((760, -330, 1430, 330), fill=(222, 242, 44, 70))
    glow_draw.ellipse((-280, 400, 420, 1050), fill=(58, 103, 43, 55))
    glow = glow.filter(ImageFilter.GaussianBlur(105))
    img = Image.alpha_composite(bg.convert("RGBA"), glow).convert("RGB")
    draw = ImageDraw.Draw(img)

    ink, muted = "#F5F8FC", "#9BAABA"
    green, dark_green = ACCENT_COLOR, "#132C32"
    white, pale, border = "#112235", "#1A3041", "#294253"
    font_brand = _get_font(21, bold=True)
    font_date = _get_font(18, bold=True)
    font_eyebrow = _get_font(16, bold=True)
    font_title = _get_font(39, bold=True)
    font_subtitle = _get_font(17)
    font_league = _get_font(17, bold=True)
    font_team = _get_font(23, bold=True)
    font_vs = _get_font(17, bold=True)
    font_time = _get_font(23, bold=True)
    font_channel_label = _get_font(13, bold=True)
    font_channel = _get_font(17, bold=True)
    font_footer = _get_font(20, bold=True)
    font_footer_small = _get_font(14)

    shadow = Image.new("RGBA", (CARD_WIDTH, CARD_HEIGHT), (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle((51, 237, 1151, 554), radius=25, fill=(0, 0, 0, 105))
    shadow = shadow.filter(ImageFilter.GaussianBlur(13))
    img = Image.alpha_composite(img.convert("RGBA"), shadow).convert("RGB")
    draw = ImageDraw.Draw(img)

    draw.rectangle((0, 0, CARD_WIDTH, 7), fill=ACCENT_COLOR)
    draw.rounded_rectangle((54, 28, 280, 82), radius=16, fill="#11283A")
    try:
        logo_path = Path(__file__).parent / "static" / "logo-dondever-sm.png"
        brand_logo = Image.open(logo_path).convert("RGBA")
        brand_logo.thumbnail((188, 38), Image.Resampling.LANCZOS)
        img.paste(brand_logo, (72, 36), brand_logo)
        draw = ImageDraw.Draw(img)
    except Exception:
        draw.text((74, 43), "DondeVer.app", fill=white, font=font_brand)

    date_parts = str(time_str or "").split("·")
    day_label = date_parts[0].strip().upper() if len(date_parts) > 1 else "PRÓXIMO PARTIDO"
    draw.rounded_rectangle((900, 35, 1146, 76), radius=14, fill="#203728")
    bbox = draw.textbbox((0, 0), day_label, font=font_date)
    draw.text((1023 - (bbox[2] - bbox[0]) / 2, 46), day_label, fill="#D8F5AA", font=font_date)
    draw.text((58, 111), f"PARTIDO DESTACADO  ·  {league_name or 'DEPORTES'}".upper(), fill=green, font=font_eyebrow)
    draw.text((55, 137), "¿Dónde verlo?", fill=ink, font=font_title)
    draw.text((58, 190), "Horarios y transmisiones por país", fill=muted, font=font_subtitle)

    draw.rounded_rectangle((50, 230, 1150, 545), radius=25, fill=white, outline=border, width=2)
    draw.rounded_rectangle((76, 248, 295, 281), radius=10, fill="#1B352D")
    league_text = (league_name or "PARTIDO").upper()
    bbox = draw.textbbox((0, 0), league_text, font=font_league)
    if bbox[2] - bbox[0] > 195:
        font_league = _get_font(14, bold=True)
        bbox = draw.textbbox((0, 0), league_text, font=font_league)
    draw.text((185 - (bbox[2] - bbox[0]) / 2, 255), league_text, fill=green, font=font_league)

    if home_left:
        left_name, left_logo = home_name, home_logo_url
        right_name, right_logo = away_name, away_logo_url
    else:
        left_name, left_logo = away_name, away_logo_url
        right_name, right_logo = home_name, home_logo_url
    _draw_team_block(img, draw, left_name, left_logo, 330, 286, font_team, logo_size=68)
    _draw_team_block(img, draw, right_name, right_logo, 870, 286, font_team, logo_size=68)
    draw.text((586, 317), "VS", fill="#A8B6C3", font=font_vs)

    time_display = date_parts[-1].strip() if len(date_parts) > 1 else str(time_str or "")
    if time_display:
        draw.rounded_rectangle((480, 426, 720, 463), radius=13, fill=ACCENT_COLOR)
        bbox = draw.textbbox((0, 0), time_display, font=font_time)
        draw.text((600 - (bbox[2] - bbox[0]) / 2, 432), time_display, fill="#102126", font=font_time)

    channel_parts = [part.strip() for part in str(channels or "").split("·")]
    market_labels = {"MX": "MÉXICO", "EE.UU.": "ESTADOS UNIDOS", "US": "ESTADOS UNIDOS",
                     "VE": "VENEZUELA", "ES": "ESPAÑA", "CO": "COLOMBIA", "AR": "ARGENTINA",
                     "CL": "CHILE", "PA": "PANAMÁ", "PE": "PERÚ", "BR": "BRASIL",
                     "GT": "GUATEMALA", "SV": "EL SALVADOR", "HN": "HONDURAS", "NI": "NICARAGUA",
                     "CR": "COSTA RICA", "CU": "CUBA", "DO": "REP. DOMINICANA", "PR": "PUERTO RICO",
                     "EC": "ECUADOR", "BO": "BOLIVIA", "PY": "PARAGUAY", "UY": "URUGUAY",
                     "HT": "HAITÍ", "*": "INTERNACIONAL"}
    confirmed_channels = []
    for part in channel_parts:
        code, separator, value = part.partition(":")
        code, value = code.strip(), value.strip()
        if separator and value and code in market_labels:
            confirmed_channels.append((market_labels[code], value))
        if len(confirmed_channels) == 2:
            break
    if len(confirmed_channels) == 2:
        channel_boxes = [(76, 583, *confirmed_channels[0]), (617, 1124, *confirmed_channels[1])]
    elif len(confirmed_channels) == 1:
        channel_boxes = [(347, 853, *confirmed_channels[0])]
    else:
        channel_boxes = []
        info = "Consulta la ficha del partido para más información"
        bbox = draw.textbbox((0, 0), info, font=font_channel)
        draw.text((600 - (bbox[2] - bbox[0]) / 2, 499), info, fill=muted, font=font_channel)

    for x0, x1, label, value in channel_boxes:
        draw.rounded_rectangle((x0, 472, x1, 535), radius=14, fill="#1A2D3E", outline="#2B4355", width=1)
        draw.text((x0 + 17, 480), label, fill=green, font=font_channel_label)
        bbox = draw.textbbox((0, 0), value, font=font_channel)
        display_channel = value
        while bbox[2] - bbox[0] > (x1 - x0 - 34) and len(display_channel) > 4:
            display_channel = display_channel[:-2].rstrip() + "…"
            bbox = draw.textbbox((0, 0), display_channel, font=font_channel)
        draw.text((x0 + 17, 504), display_channel, fill="#F4F7FB", font=font_channel)

    draw.rounded_rectangle((50, 570, 1150, 649), radius=18, fill=ACCENT_COLOR)
    draw.text((78, 584), "Pásalo al chat: ¿quién pone la tele?", fill="#102126", font=font_footer)
    draw.text((80, 614), "La hora y el canal, listos para compartir", fill="#31452D", font=font_footer_small)
    domain = "DondeVer.app  →"
    bbox = draw.textbbox((0, 0), domain, font=font_footer)
    draw.text((1110 - (bbox[2] - bbox[0]), 597), domain, fill="#102126", font=font_footer)

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    buf.seek(0)
    return buf.getvalue()

def generate_live_card(
    home_name: str,
    away_name: str,
    home_score: str,
    away_score: str,
    home_logo_url: str = "",
    away_logo_url: str = "",
    league_name: str = "",
    emoji: str = "",
    event_type: str = "goal",
    channels: str = "",
    sport: str = "soccer",
    home_left: bool = True,
) -> bytes:
    """
    Generate a live event card (goal, final, etc.) with scores.
    """
    img = Image.new("RGB", (CARD_WIDTH, CARD_HEIGHT), BG_COLOR)
    draw = ImageDraw.Draw(img)

    font_league = _get_font(22)
    font_team = _get_font(26, bold=True)
    font_score = _get_font(72, bold=True)
    font_event = _get_font(28, bold=True)
    font_brand = _get_font(18, bold=True)

    if home_left:
        left_name, left_logo, left_score = home_name, home_logo_url, home_score
        right_name, right_logo, right_score = away_name, away_logo_url, away_score
    else:
        left_name, left_logo, left_score = away_name, away_logo_url, away_score
        right_name, right_logo, right_score = home_name, home_logo_url, home_score

    # Top accent
    draw.rectangle([0, 0, CARD_WIDTH, 6], fill=ACCENT_COLOR)

    # Event type banner
    event_labels = {
        "goal": "⚽ GOOOL!",
        "score_change": "🔔 ANOTACIÓN",
        "started": "🟢 EN VIVO",
        "halftime": "⏸️ MEDIO TIEMPO",
        "final": "🏁 FINAL",
    }
    event_text = event_labels.get(event_type, "EN VIVO")
    event_color = "#EF4444" if event_type == "goal" else ACCENT_COLOR
    event_bbox = draw.textbbox((0, 0), event_text, font=font_event)
    ew = event_bbox[2] - event_bbox[0]
    _draw_rounded_rect(
        draw,
        (CARD_WIDTH // 2 - ew // 2 - 20, 20, CARD_WIDTH // 2 + ew // 2 + 20, 60),
        radius=14,
        fill=event_color,
    )
    draw.text(
        (CARD_WIDTH // 2 - ew // 2, 24),
        event_text, fill=TEXT_WHITE, font=font_event,
    )

    # League
    league_text = f"{emoji} {league_name}" if emoji else league_name
    lb = draw.textbbox((0, 0), league_text, font=font_league)
    lw = lb[2] - lb[0]
    draw.text((CARD_WIDTH // 2 - lw // 2, 75), league_text, fill=TEXT_GRAY, font=font_league)

    # Teams + logos
    team_y = 120
    left_center = CARD_WIDTH // 4
    right_center = 3 * CARD_WIDTH // 4

    _draw_team_block(img, draw, left_name, left_logo, left_center, team_y, font_team)
    _draw_team_block(img, draw, right_name, right_logo, right_center, team_y, font_team)

    # Scores (big, centered)
    score_text = f"{left_score}  -  {right_score}"
    sb = draw.textbbox((0, 0), score_text, font=font_score)
    sw = sb[2] - sb[0]
    draw.text(
        (CARD_WIDTH // 2 - sw // 2, 280),
        score_text, fill=TEXT_WHITE, font=font_score,
    )

    # Channels (if started)
    if event_type == "started" and channels:
        ch_text = f"📺 {channels}"
        cb = draw.textbbox((0, 0), ch_text, font=font_league)
        draw.text((CARD_WIDTH // 2 - (cb[2] - cb[0]) // 2, 380), ch_text, fill=TEXT_GRAY, font=font_league)

    # Bottom bar
    draw.rectangle([0, CARD_HEIGHT - 60, CARD_WIDTH, CARD_HEIGHT], fill="#0B1120")
    draw.text((30, CARD_HEIGHT - 45), "dondever.app", fill=ACCENT_COLOR, font=font_brand)
    wa = "📲 Picks gratis: wa.me/15715463202"
    wb = draw.textbbox((0, 0), wa, font=font_brand)
    draw.text((CARD_WIDTH - (wb[2] - wb[0]) - 30, CARD_HEIGHT - 45), wa, fill=TEXT_LIGHT, font=font_brand)

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    buf.seek(0)
    return buf.getvalue()
