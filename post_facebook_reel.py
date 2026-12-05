"""Daily Facebook Reel. Uses the web service's existing Page token; never needs IG credentials."""
import argparse
import asyncio
from datetime import datetime
import json
import logging
import os
from pathlib import Path
import sqlite3
import tempfile
import httpx
from generate_instagram import TZ_MX
from generate_reel_stadium import render
from social_games import fetch_social_games, select_games
from post_reel import reel_caption

log=logging.getLogger('dondever.facebook.reel')
STATE_ROOT=Path(os.getenv('REEL_STORAGE_DIR','/data/reels'))
GRAPH='https://graph.facebook.com/v25.0'

def connect():
    STATE_ROOT.mkdir(parents=True,exist_ok=True)
    connection=sqlite3.connect(STATE_ROOT/'facebook.sqlite',timeout=30)
    connection.execute('CREATE TABLE IF NOT EXISTS reels(day TEXT PRIMARY KEY,state TEXT,video_id TEXT,error TEXT)')
    return connection

def reserve(day):
    with connect() as connection:
        return connection.execute('INSERT OR IGNORE INTO reels(day,state) VALUES (?,?)',(day,'reserved')).rowcount==1

def checkpoint(day,state,video_id=None,error=None):
    with connect() as connection:
        connection.execute('UPDATE reels SET state=?,video_id=COALESCE(?,video_id),error=? WHERE day=?',(state,video_id,error,day))

def graph_result(response):
    data=response.json()
    if 'error' in data:
        raise RuntimeError(data['error'].get('message','Meta rejected the request'))
    # Never put a token-bearing request URL into error logs.
    if response.status_code>=400:
        raise RuntimeError(f'Meta HTTP {response.status_code}')
    return data

async def publish_file(path,caption,day,game,client_factory=httpx.AsyncClient):
    token=os.environ['FB_PAGE_ACCESS_TOKEN']; page=os.getenv('FB_PAGE_ID','1151151121408702')
    headers={'Authorization':'Bearer '+token}
    async with client_factory(timeout=120) as client:
        # Verify that the existing token belongs to the intended page before creating media.
        account=graph_result(await client.get(GRAPH+'/me',headers=headers,params={'fields':'id,name'}))
        if str(account['id'])!=page:
            raise RuntimeError('Facebook token belongs to a different Page')
        start=graph_result(await client.post(f'{GRAPH}/{page}/video_reels',headers=headers,data={'upload_phase':'start'}))
        video_id=start['video_id']; checkpoint(day,'uploading',video_id)
        from urllib.parse import urlparse
        upload_url=start['upload_url']
        if urlparse(upload_url).hostname!='rupload.facebook.com':
            raise RuntimeError('Unexpected Meta upload host')
        result=graph_result(await client.post(upload_url,headers={'Authorization':'OAuth '+token,
            'offset':'0','file_size':str(path.stat().st_size),'Content-Type':'application/octet-stream'},content=path.read_bytes()))
        if result.get('success') is not True:
            raise RuntimeError('Facebook upload did not succeed')
        # Recheck timing immediately before the irreversible publish request.
        if not select_games([game],datetime.now(TZ_MX)):
            raise RuntimeError('Match too close to start; publication skipped')
        checkpoint(day,'publishing',video_id)
        finished=graph_result(await client.post(f'{GRAPH}/{page}/video_reels',headers=headers,
            data={'upload_phase':'finish','video_id':video_id,'video_state':'PUBLISHED','description':caption}))
        if finished.get('success') is not True:
            raise RuntimeError('Facebook did not accept the publication')
        for _ in range(60):
            data=graph_result(await client.get(f'{GRAPH}/{video_id}',headers=headers,params={'fields':'status'}))['status']
            if data.get('publishing_phase',{}).get('status')=='complete':
                checkpoint(day,'published',video_id)
                print('Facebook Reel published: https://www.facebook.com/reel/'+video_id,flush=True)
                return
            if data.get('video_status')=='error' or any(data.get(p,{}).get('status')=='error' for p in ['uploading_phase','processing_phase','publishing_phase']):
                raise RuntimeError('Facebook could not process the Reel')
            await asyncio.sleep(5)
        raise RuntimeError('Facebook publication still pending; inspect video before any retry')

async def main(dry_run=False,render_only=None):
    now=datetime.now(TZ_MX); day=now.strftime('%Y-%m-%d')
    games=select_games(await fetch_social_games(day),now)
    if not games:
        print('No upcoming same-day games; no Facebook Reel published.',flush=True);return
    game=games[0]
    caption=reel_caption(game).replace('Más horarios y canales en DondeVer.app · Enlace en el perfil.',
        'Consulta la agenda: '+game['agenda_url']+'?utm_source=facebook&utm_medium=organic_social&utm_campaign=reel_diario')
    if dry_run:
        print(json.dumps({'date':day,'game':game,'caption':caption},ensure_ascii=False,indent=2))
        if os.getenv('FB_PAGE_ACCESS_TOKEN'):
            async with httpx.AsyncClient(timeout=30) as client:
                info=graph_result(await client.get(GRAPH+'/me',headers={'Authorization':'Bearer '+os.environ['FB_PAGE_ACCESS_TOKEN']},params={'fields':'id,name'}))
            assert str(info['id'])==os.getenv('FB_PAGE_ID','1151151121408702'),'Unexpected Page'
            print('Facebook Page token verified for '+info['name'])
        return
    metadata={'date':day,'game':game,'caption':caption,'preview':bool(render_only)}
    if render_only:
        render(metadata,Path(render_only));return
    if not os.getenv('FB_PAGE_ACCESS_TOKEN'):
        raise RuntimeError('Existing Facebook Page token is missing')
    if not reserve(day):
        print('Facebook Reel already reserved today; skipped to prevent duplicate.',flush=True);return
    try:
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'facebook.mp4';render(metadata,path)
            await publish_file(path,caption,day,game)
    except Exception as error:
        checkpoint(day,'needs_review',error=str(error)[:500])
        log.error('Facebook Reel failed; inspect checkpoint before retrying: %s',str(error)[:500])
        raise SystemExit(1)

if __name__=='__main__':
    logging.basicConfig(level=logging.INFO)
    parser=argparse.ArgumentParser();parser.add_argument('--dry-run',action='store_true');parser.add_argument('--render-only')
    args=parser.parse_args();asyncio.run(main(args.dry_run,args.render_only))
