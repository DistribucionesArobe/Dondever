"""Current match data and editorial priorities grounded in DondeVer GA4, Nov 7–Dec 4 2026."""
from datetime import datetime, timedelta, timezone
import os
import httpx
from generate_instagram import TZ_MX

BASE = os.getenv('DONDEVER_URL', 'https://dondever.app').rstrip('/')
COUNTRIES = {'MX':'MÉXICO','VE':'VENEZUELA','US':'ESTADOS UNIDOS','ES':'ESPAÑA'}

def normalize_game(raw):
    starts = datetime.fromisoformat(raw['date'].replace('Z','+00:00'))
    channels = {}
    # League rights are not proof that a specific game is on each listed channel.
    for item in raw.get('broadcasts',[]):
        if item.get('source') == 'league_default':
            continue
        country = item.get('info',{}).get('country')
        name = item.get('channel')
        if country in COUNTRIES and name and name not in channels.setdefault(country,[]):
            channels[country].append(name)
    league = raw.get('league_slug','')
    countries = ['VE','MX','US'] if league=='lvbp' else ['MX','US','VE','ES']
    rows = [{'label':COUNTRIES[c],'channels':channels[c]} for c in countries if channels.get(c)][:2]
    if not rows:
        rows = [{'label':'VENEZUELA' if league=='lvbp' else 'TRANSMISIÓN','channels':[]}]
    return {**raw, 'league':raw.get('league_name',league), 'starts_at':starts.isoformat(),
            'time':starts.astimezone(TZ_MX).strftime('%H:%M'),
            'display_time':starts.astimezone(timezone(timedelta(hours=-4)) if league=='lvbp' else TZ_MX).strftime('%H:%M'),
            'display_zone':'VENEZUELA' if league=='lvbp' else 'CDMX',
            'time_label':'HORA VENEZUELA · UTC−4' if league=='lvbp' else 'HORA CDMX · UTC−6',
            'status':'STATUS_SCHEDULED' if raw.get('status',{}).get('state')=='pre' else 'STATUS_UNKNOWN',
            'event_id':str(raw.get('id','')), 'channel_verified':bool(channels),
            'schedule_only':not bool(channels), 'broadcast_rows':rows,
            'mx_channels':channels.get('MX',[]), 'us_channels':channels.get('US',[]),
            've_channels':channels.get('VE',[]), 'channels_by_country':channels,
            'agenda_url':BASE+'/liga/'+league}

async def fetch_social_games(day):
    async with httpx.AsyncClient(timeout=90) as client:
        response = await client.get(BASE+'/api/games',params={'date':day.replace('-','')})
        response.raise_for_status()
    result=[]
    for raw in response.json().get('games',[]):
        try:
            result.append(normalize_game(raw))
        except (ValueError,KeyError,TypeError):
            continue
    return result

def select_games(games, now):
    valid=[]
    for game in games:
        try:
            start = datetime.fromisoformat(game['starts_at'].replace('Z','+00:00'))
            if (game['status']=='STATUS_SCHEDULED' and start.astimezone(TZ_MX).date()==now.date()
                    and start>now+timedelta(minutes=30)
                    and (game.get('channel_verified') or game.get('schedule_only'))):
                valid.append(game)
        except (KeyError,TypeError,ValueError):
            continue
    # Rotate the two proven audiences instead of repeating NBA every day.
    preferred = 'lvbp' if now.weekday() in (0,2,4,5) else 'liga-mx'
    def score(g):
        teams = (g['away']['name']+' '+g['home']['name']).lower() if g.get('away') and g.get('home') else ''
        audience = sum(weight for team,weight in [('magallanes',1407),('caracas',846),('cruz azul',466)] if team in teams)
        priority = {'lvbp':5,'liga-mx':4,'nfl':3,'mlb':2,'nba':1}.get(g.get('league_slug'),0)
        return (g.get('league_slug')!=preferred,-audience,-priority,g['starts_at'])
    return sorted(valid,key=score)
