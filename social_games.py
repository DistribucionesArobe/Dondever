"""Current match data and editorial priorities grounded in DondeVer GA4, Nov 7–Dec 4 2026."""
from datetime import datetime, timedelta, timezone
import os
import httpx
from generate_instagram import TZ_MX
from social_scoring import social_search_score

BASE = os.getenv('DONDEVER_URL', 'https://dondever.app').rstrip('/')
COUNTRIES = {'MX':'MÉXICO','VE':'VENEZUELA','US':'ESTADOS UNIDOS','ES':'ESPAÑA'}
def normalize_game(raw):
    starts = datetime.fromisoformat(raw['date'].replace('Z','+00:00'))
    channels = {}
    # League rights are not proof that a specific game is on each listed channel.
    for item in raw.get('broadcasts',[]):
        if item.get('source') in {'league_default','rights_estimate'}:
            continue
        country = item.get('info',{}).get('country')
        name = item.get('channel')
        if country in COUNTRIES and name and name not in channels.setdefault(country,[]):
            channels[country].append(name)
    league = raw.get('league_slug','')
    preferred_countries = {
        'lvbp': ['VE','MX','US','ES'],
        'liga-mx': ['MX','US','VE','ES'],
        'nfl': ['US','MX','VE','ES'],
        'champions': ['MX','ES','US','VE'],
        'la-liga': ['ES','MX','US','VE'],
    }
    countries = preferred_countries.get(league, ['MX','US','VE','ES'])
    rows = [{'label':COUNTRIES[c],'channels':channels[c]} for c in countries if channels.get(c)][:2]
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
    # Match the X publisher's GSC ranking, then the same competition tie-break.
    league_order = {'lvbp':0,'liga-mx':1,'la-liga':2,'champions':3,'nfl':4}
    def score(g):
        return (-social_search_score(g),g['starts_at'],league_order.get(g.get('league_slug'),99))
    return sorted(valid,key=score)
