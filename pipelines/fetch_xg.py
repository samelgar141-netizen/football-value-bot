import io

import pandas as pd
import requests

import config

_CSV_URL = 'https://www.football-data.co.uk/mmz4281/{}/E0.csv'
_HEADERS = {
    'User-Agent': (
        'Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
        'AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
    ),
}
_REQUIRED = ['Date', 'HomeTeam', 'AwayTeam', 'HxG', 'AxG', 'HS', 'AS', 'HST', 'AST']

# football-data.co.uk short names -> football-data.org names (before FC/AFC suffix stripping)
_NAME_MAP = {
    'Man United':    'Manchester United',
    'Man City':      'Manchester City',
    "Nott'm Forest": 'Nottingham Forest',
    'Newcastle':     'Newcastle United',
    'Tottenham':     'Tottenham Hotspur',
    'Brighton':      'Brighton & Hove Albion',
    'Leeds':         'Leeds United',
    'West Ham':      'West Ham United',
    'Wolves':        'Wolverhampton Wanderers',
    'Bournemouth':   'AFC Bournemouth',
    'Hull':          'Hull City',
    'Ipswich':       'Ipswich Town',
    'Coventry':      'Coventry City',
    'Leicester':     'Leicester City',
    'Norwich':       'Norwich City',
    'Luton':         'Luton Town',
    'Sheffield United': 'Sheffield United',
}


def _clean_name(name):
    name = str(name).strip()
    return _NAME_MAP.get(name, name)


def fetch_xg_data():
    url = _CSV_URL.format(config.SEASON)
    print(f"  fetch_xg: fetching {url}")
    r = requests.get(url, headers=_HEADERS, timeout=30)
    r.raise_for_status()

    raw = pd.read_csv(io.StringIO(r.content.decode('utf-8-sig')), on_bad_lines='skip')
    missing = [c for c in _REQUIRED if c not in raw.columns]
    if missing:
        raise RuntimeError(
            f"fetch_xg_data: columns {missing} missing from {url}. "
            "football-data.co.uk may have changed its CSV format."
        )

    raw = raw.dropna(subset=['Date', 'HomeTeam', 'AwayTeam', 'HxG', 'AxG'])
    if raw.empty:
        raise RuntimeError(
            "fetch_xg_data: no matches with xG in the CSV yet. "
            "football-data.co.uk may not have updated since the last gameweek."
        )

    df = pd.DataFrame({
        'date':                 pd.to_datetime(raw['Date'], dayfirst=True, format='mixed'),
        'home_team':            raw['HomeTeam'].map(_clean_name),
        'away_team':            raw['AwayTeam'].map(_clean_name),
        'xg_home':              pd.to_numeric(raw['HxG'], errors='coerce'),
        'xg_away':              pd.to_numeric(raw['AxG'], errors='coerce'),
        'shots_home':           pd.to_numeric(raw['HS'],  errors='coerce'),
        'shots_away':           pd.to_numeric(raw['AS'],  errors='coerce'),
        'shots_on_target_home': pd.to_numeric(raw['HST'], errors='coerce'),
        'shots_on_target_away': pd.to_numeric(raw['AST'], errors='coerce'),
    }).dropna(subset=['xg_home', 'xg_away']).reset_index(drop=True)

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
    print(f"\nTeams: {sorted(set(df_check['home_team']) | set(df_check['away_team']))}")
    print(f"  Avg xG per team per match:    {df_check[['xg_home', 'xg_away']].mean().mean():.2f}")
    print(f"  Avg shots per team per match: {df_check[['shots_home', 'shots_away']].mean().mean():.1f}")
    print("Validation passed.")
