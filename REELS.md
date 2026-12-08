# Daily Instagram Reel

Render existing Dondever cron: `python post_reel.py`, daily at 18:00 UTC (12:00 Monterrey). Uses existing INSTAGRAM_USER_ID, INSTAGRAM_ACCESS_TOKEN and INTERNAL_API_KEY. No new paid service.

20s vertical 1080x1920 H.264, AAC 48kHz/128kbps. Verified upcoming same-day ESPN game, minimum 30 minutes before kickoff. Missing-country channels remain explicitly unconfirmed; no fallback guesses. NFL uses approved stadium design, other sports neutral studio. No eligible game: skip.

Music: All This, Kevin MacLeod, CC BY 4.0; attribution included in every caption. Font license files shipped.

Videos and publication checkpoints live on existing /data/reels disk. Videos expire after 14 days; checkpoints remain. Only MP4 routes are public. Private API uses constant-time header authentication. Duplicate reservations are rejected. Publish intent is saved before Meta publish; an uncertain failure will stop rather than post twice. Inspect checkpoints and Meta container manually before resetting a failed day.

Validation: `python test_reels.py`; `python post_reel.py --dry-run` checks private storage when configured and selects games without uploading/publishing. Official flow: https://www.postman.com/meta/instagram/folder/y6xustx/reels-publishing

Facebook Reel publication is not enabled by this Instagram cron.

## Memory fix and coordinated Instagram/X schedule
720x1280 output; only the current overlay is retained. x264 uses one thread, ultrafast, zerolatency and no lookahead. Audio is resampled to 48 kHz before and after normalization.
Render test: `python post_reel.py --render-test` generates a synthetic preview locally and never publishes.
Existing cron: `python post_daily_instagram.py`, schedule `0 13,18 * * *`: carousel at 13:00 UTC and Reel at 18:00 UTC (07:00 and 12:00 Monterrey). No second paid service.

X remains on its existing 09:00, 13:00 and 19:00 Monterrey schedule. The Instagram carousel and Reel now use the DondeVer event feed and the same search-demand scoring as X, so the morning agenda and midday featured match follow the same audience priorities. Country-labelled channels are shown only when the event feed confirms them; otherwise the card links people to DondeVer without guessing a station. No new cron was added.

## Shared visual identity across social networks

Instagram feed, X match cards, Facebook feed cards, and both Reels now use the Canva direction approved in the editorial match template (DAHXoyfWpJE) and NFL variant (DAHc6L-9_0I): navy, off-white, lime accents, and diagonal cuts. Each network adapts the same match and viewing facts to its own canvas and caption length. X and Facebook feed cards share `game_card.py`; Instagram uses its 4:5 carousel renderer; Reels keep the vertical stadium composition and approved Canva cover. The scheduled jobs render locally and do not need a live Canva login.

## Cover visibility fix

The opening match card is fully visible from frame zero. Publishing explicitly chooses thumb_offset=1000 ms, a fully rendered opening frame, to prevent black/empty grid covers. Existing published covers are not modified by this API setting.

## Facebook and audience priorities (2026-12-05)

GA4 observed period 2026-11-07 through 2026-12-04: Magallanes landing page 1,407 sessions, LVBP 1,184, Leones del Caracas 846, ByM Sport 576, IVC 502, Cruz Azul 466. These are editorial inputs, not a live analytics integration or a growth guarantee.

Both Reel generators and the Instagram carousel use same-day DondeVer /api/games data, including winter baseball. They rank the event list with the same measured search-demand weights as X. League-default rights and estimates are not presented as confirmed broadcasts for a particular game. With only the schedule available, Reel captions say channels are pending; carousel cards omit unconfirmed channels and keep the DondeVer destination visible. LVBP displays Venezuelan time as well as CDMX.

Facebook runs `post_facebook_reel.py` from the existing web service at 18:15 UTC (12:15 Monterrey). The isolated renderer inherits the existing FB_PAGE_ACCESS_TOKEN, verifies the Page identity, uses Meta's start/upload/finish Reel flow and confirms publishing status. A durable daily reservation at /data/reels/facebook.sqlite prevents duplicates and requires inspection after uncertain failures. No new paid service or token transfer is needed. Instagram remains in the existing Render cron at 18:00 UTC.

Facebook's existing 09:30 agenda and 11:00 match feature use the same editorial priorities and country-labelled broadcasts. They now include the same X match-card artwork for the selected game. Random winners and fabricated reasons have been removed. All Facebook links use UTM parameters.

Validation: `python test_reels.py`, `python test_social_publish.py`; read-only live Page/token check `python post_facebook_reel.py --dry-run`; full preview `python post_facebook_reel.py --render-only /tmp/preview.mp4`. A normal run publishes once; do not reset reservations without checking the remote outcome.
