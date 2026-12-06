import asyncio
from datetime import datetime,timedelta
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
import httpx
import post_facebook_reel as publisher
from social_games import normalize_game,select_games
from generate_instagram import _process_game
from social_scoring import social_search_score
from generate_instagram import TZ_MX

class SocialTests(unittest.TestCase):
    def test_shared_search_score_and_market_rows(self):
        magallanes={'id':'lvbp-1','date':'2026-12-07T23:00:00Z','league_slug':'lvbp','league_name':'LVBP',
                    'status':{'state':'pre'},'away':{'name':'Navegantes del Magallanes'},
                    'home':{'name':'Tigres de Aragua'},'broadcasts':[
                        {'channel':'Canal MX estimado','source':'rights_estimate','info':{'country':'MX'}},
                        {'channel':'ByM Sport','source':'sportsdb_event','info':{'country':'VE'}},
                        {'channel':'ESPN+','source':'sportsdb_event','info':{'country':'US'}},
                    ]}
        cruz_azul={'id':'liga-1','date':'2026-12-07T22:00:00Z','league_slug':'liga-mx','league_name':'Liga MX',
                   'status':{'state':'pre'},'away':{'name':'Cruz Azul'},'home':{'name':'Toluca'},'broadcasts':[]}
        mag_game=normalize_game(magallanes); mx_game=normalize_game(cruz_azul)
        now=datetime(2026,12,7,10,tzinfo=TZ_MX)
        self.assertGreater(social_search_score(magallanes),social_search_score(cruz_azul))
        self.assertEqual(select_games([mx_game,mag_game],now)[0]['id'],'lvbp-1')
        card=_process_game(mag_game)
        self.assertEqual([row['label'] for row in card['broadcast_rows']],['VENEZUELA','ESTADOS UNIDOS'])
        self.assertNotIn('Canal MX estimado',str(card['broadcast_rows']))

    def test_default_channels_are_not_claimed_as_confirmed(self):
        raw={'id':'1','date':'2026-12-05T22:00:00Z','league_slug':'lvbp','league_name':'LVBP',
             'status':{'state':'pre'},'away':{'name':'Navegantes del Magallanes'},'home':{'name':'Leones del Caracas'},
             'broadcasts':[{'channel':'IVC','source':'league_default','info':{'country':'VE'}}]}
        game=normalize_game(raw)
        self.assertFalse(game['channel_verified'])
        self.assertEqual(game['ve_channels'],[])
        self.assertTrue(game['schedule_only'])
        from post_reel import reel_caption
        self.assertIn('por confirmar',reel_caption(game))
        self.assertNotIn('IVC',reel_caption(game))
        now=datetime(2026,12,5,12,tzinfo=TZ_MX)
        self.assertEqual(select_games([game],now),[game])
        confirmed=normalize_game({**raw,'broadcasts':[{'channel':'IVC','source':'epg','info':{'country':'VE'}}]})
        self.assertEqual(confirmed['ve_channels'],['IVC'])

    def test_reservation_survives_uncertain_publication(self):
        with tempfile.TemporaryDirectory() as folder:
            publisher.STATE_ROOT=Path(folder)
            self.assertTrue(publisher.reserve('2026-12-05'))
            publisher.checkpoint('2026-12-05','publishing','123')
            self.assertFalse(publisher.reserve('2026-12-05'))
            publisher.checkpoint('2026-12-05','needs_review',error='network timeout')
            self.assertFalse(publisher.reserve('2026-12-05'))

    def test_publish_flow_and_page_identity(self):
        async def run(wrong_page=False):
            with tempfile.TemporaryDirectory() as folder:
                publisher.STATE_ROOT=Path(folder);publisher.reserve('2026-12-05')
                path=Path(folder)/'video.mp4';path.write_bytes(b'video bytes')
                os.environ['FB_PAGE_ACCESS_TOKEN']='test-token';os.environ['FB_PAGE_ID']='1151151121408702'
                requests=[]
                def handler(request):
                    requests.append(request)
                    if request.url.path.endswith('/me'):
                        return httpx.Response(200,json={'id':'other' if wrong_page else '1151151121408702','name':'Donde Ver'})
                    if request.url.host=='rupload.facebook.com':
                        self.assertEqual(request.content,b'video bytes')
                        return httpx.Response(200,json={'success':True})
                    if request.method=='GET':
                        return httpx.Response(200,json={'status':{'publishing_phase':{'status':'complete'}}})
                    if b'upload_phase=start' in request.content:
                        return httpx.Response(200,json={'video_id':'123','upload_url':'https://rupload.facebook.com/video-upload/v25.0/123'})
                    self.assertIn(b'video_state=PUBLISHED',request.content)
                    return httpx.Response(200,json={'success':True})
                factory=lambda **kwargs:httpx.AsyncClient(transport=httpx.MockTransport(handler),**kwargs)
                game={'status':'STATUS_SCHEDULED','starts_at':(datetime.now(TZ_MX)+timedelta(minutes=45)).isoformat(),'channel_verified':True}
                if wrong_page:
                    with self.assertRaisesRegex(RuntimeError,'different Page'):
                        await publisher.publish_file(path,'caption','2026-12-05',game,client_factory=factory)
                    self.assertEqual(len(requests),1)
                else:
                    await publisher.publish_file(path,'caption','2026-12-05',game,client_factory=factory)
                    with publisher.connect() as connection:
                        self.assertEqual(connection.execute('SELECT state FROM reels').fetchone()[0],'published')
        asyncio.run(run());asyncio.run(run(True))

if __name__=='__main__':unittest.main()
