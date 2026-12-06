"""Shared search-demand ranking for DondeVer's social publishers."""
import re
import unicodedata


SEARCH_WEIGHTS = {
    'lvbp': 740,
    'magallanes': 1290,
    'leones': 846,
    'tigres de aragua': 158,
    'ivc': 474,
    'bym sport': 406,
    'cruz azul': 482,
    'leon': 34,
    'ibiza': 129,
    'atletico madrileno': 129,
}


def _normalize(value):
    decomposed = unicodedata.normalize('NFKD', str(value or '').casefold())
    unaccented = ''.join(char for char in decomposed if not unicodedata.combining(char))
    return re.sub(r'[^a-z0-9]+', ' ', unaccented).strip()


def social_search_score(game, weights=None):
    """Score known game metadata with the current GSC demand snapshot."""
    fields = [game.get('league_slug'), game.get('league_name'), game.get('league')]
    fields.extend((game.get(side) or {}).get('name') for side in ('home', 'away'))
    for broadcast in game.get('broadcasts') or []:
        if isinstance(broadcast, dict):
            fields.extend((broadcast.get('channel'), broadcast.get('name'), broadcast.get('provider')))
    corpus = ' ' + _normalize(' '.join(str(field or '') for field in fields)) + ' '
    selected_weights = SEARCH_WEIGHTS if weights is None else weights
    return sum(weight for term, weight in selected_weights.items()
               if f' {_normalize(term)} ' in corpus)
