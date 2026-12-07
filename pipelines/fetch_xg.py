import re
import json

import pandas as pd
import requests

import config

_LEAGUE_URL = 'https://understat.com/league/EPL/{}'
_MATCH_URL  = 'https://understat.com/match/{}'
_HEADERS = {
    'User-Agent': (
        'Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
        'AppleWebKit/537.36 (KHTML, like Gecko) '
        'Chrome/120.0.0.0 Safari/537.36'
    ),
    'Accept-Language': 'en-US,en;q=0.9',
}
_MAX_SHOT_MATCHES = 50   # cap to avoid hammering the site


def _extract_var(html, var_name):
    """Pull JSON embedded as: var NAME = JSON.parse('...') in a script tag."""
    pattern = rf"var {var_name}\s*=\s*JSON\.parse\('(.+?)'\)"
    m = re.search(pattern, html, re.DOTALL)
    if not m:
        return None
    # The string is JSON with unicode escapes — decode then parse
    raw = m.group(1).encode('raw_unicode_escape').decode('unicode_escape')
    return json.loads(raw)


def _fetch_html(url):
    r = requests.get(url, headers=_HEADERS, timeout=30)
    r.raise_for_status()
    return r.text


def _fetch_match_shots(match_id):
    """Return (shots_home, shots_away, sot_home, sot_away) or (None,)*4 on failure."""
    try:
        html = _fetch_html(_MATCH_URL.format(match_id))
        shots_data = _extract_var(html, 'shotsData')
        if not shots_data:
            return None, None, None, None
        shots_h = shots_data.get('h', [])
        shots_a = shots_data.get('a', [])
        sot_results = {'Goal', 'SavedShot'}
        return (
            len(shots_h),
            len(shots_a),
            sum(1 for s in shots_h if s.get('result') in sot_results),
            sum(1 for s in shots_a if s.get('result') in sot_results),
        )
    except Exception as e:
        print(f"  fetch_xg: shots unavailable for match {match_id} — {e}")
        return None, None, None, None


def fetch_xg_data():
    season_year = int('20' + config.SEASON[:2])
    url = _LEAGUE_URL.format(season_year)

    print(f"  fetch_xg: scraping {url}")
    html = _fetch_html(url)

    dates_data = _extract_var(html, 'datesData')
    if not dates_data:
        raise RuntimeError(
            f"fetch_xg_data: could not extract datesData from {url}. "
            "Understat may have changed their page structure."
        )

    # Only finished matches have xG
    finished = [m for m in dates_data if m.get('isResult')]
    if not finished:
        raise RuntimeError(
            "fetch_xg_data: no finished matches found in Understat data. "
            "Season may not have started yet."
        )

    print(f"  fetch_xg: {len(finished)} finished matches found — fetching shot data for the most recent {_MAX_SHOT_MATCHES}…")

    # Fetch per-match shots for the most recent N matches (rate-limit friendly)
    shot_cache = {}
    recent = sorted(finished, key=lambda m: m.get('datetime', ''), reverse=True)[:_MAX_SHOT_MATCHES]
    for i, m in enumerate(recent, 1):
        mid = m.get('id')
        if mid:
            shot_cache[mid] = _fetch_match_shots(mid)
        if i % 10 == 0:
            print(f"    shots fetched: {i}/{len(recent)}")

    rows = []
    for m in finished:
        try:
            mid = m.get('id')
            sh, sa, sot_h, sot_a = shot_cache.get(mid, (None, None, None, None))
            rows.append({
                'date':                   m['datetime'],
                'home_team':              m['h']['title'],
                'away_team':              m['a']['title'],
                'xg_home':                float(m['xG']['h']),
                'xg_away':                float(m['xG']['a']),
                'shots_home':             sh,
                'shots_away':             sa,
                'shots_on_target_home':   sot_h,
                'shots_on_target_away':   sot_a,
            })
        except (KeyError, ValueError, TypeError) as e:
            print(f"  fetch_xg: skipping match {m.get('id', '?')} — {e}")

    df = pd.DataFrame(rows)
    if df.empty:
        raise RuntimeError("fetch_xg_data: DataFrame is empty after processing.")

    df['date'] = pd.to_datetime(df['date'])

    config.RAW_DIR.mkdir(parents=True, exist_ok=True)
    out_path = config.RAW_DIR / f'xg_data_{config.SEASON}.csv'
    df.to_csv(out_path, index=False)

    _validate_xg(df, out_path)
    return df


def _validate_xg(df, path):
    df_check = pd.read_csv(path)
    print(f"\n--- xg_data_{config.SEASON}.csv validation ---")
    print(f"Shape:   {df_check.shape[0]} rows × {df_check.shape[1]} columns")
    print(f"Columns: {list(df_check.columns)}")
    print(f"\nFirst 3 rows:")
    print(df_check.head(3).to_string(index=False))
    print(f"\nNull counts per column:")
    print(df_check.isnull().sum().to_string())
    null_xg = df_check[['xg_home', 'xg_away']].isnull().any(axis=1).sum()
    if null_xg:
        raise ValueError(f"xg_data: {null_xg} rows have null xG values.")
    shots_ok = not (df_check['shots_home'].isnull().all())
    print(f"  Shots data present: {shots_ok}")
    if shots_ok:
        avg = df_check[['shots_home', 'shots_away']].mean().mean()
        print(f"  Avg shots per team per match: {avg:.1f}")
    print("Validation passed.")
