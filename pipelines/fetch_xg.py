import io
import re

import pandas as pd
import requests

import config

_FBREF_URL = (
    'https://fbref.com/en/comps/9/schedule/'
    'Premier-League-Scores-and-Fixtures'
)
_HEADERS = {
    'User-Agent': (
        'Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
        'AppleWebKit/537.36 (KHTML, like Gecko) '
        'Chrome/120.0.0.0 Safari/537.36'
    ),
    'Accept': 'text/html,application/xhtml+xml;q=0.9,*/*;q=0.8',
    'Accept-Language': 'en-US,en;q=0.9',
}

# FBref uses abbreviated names; map to standard names for the merge
_NAME_MAP = {
    'Manchester Utd':  'Manchester United',
    'Newcastle Utd':   'Newcastle United',
    'Sheffield Utd':   'Sheffield United',
    "Nott'ham Forest": 'Nottingham Forest',
    'Wolves':          'Wolverhampton Wanderers',
    'Tottenham':       'Tottenham Hotspur',
    'Brighton':        'Brighton & Hove Albion',
    'West Ham':        'West Ham United',
    'Bournemouth':     'AFC Bournemouth',
    'Spurs':           'Tottenham Hotspur',
}


def _normalise_fbref_name(name):
    return _NAME_MAP.get(str(name).strip(), str(name).strip())


def fetch_xg_data():
    print(f"  fetch_xg: fetching from FBref…")
    r = requests.get(_FBREF_URL, headers=_HEADERS, timeout=30)
    r.raise_for_status()

    # FBref schedule table — first table on the page
    tables = pd.read_html(io.StringIO(r.text))
    if not tables:
        raise RuntimeError("fetch_xg_data: no tables found on FBref schedule page.")

    df = tables[0].copy()

    # Flatten multi-level columns if present
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = [
            ' '.join(str(c) for c in col if 'Unnamed' not in str(c)).strip()
            for col in df.columns
        ]

    # Drop header-repeat rows FBref inserts every 20 rows
    df = df[df.get('Date', df.iloc[:, 0]) != 'Date'].reset_index(drop=True)

    # Identify xG columns: FBref names them 'xG' and 'xG.1' after dedup
    xg_cols = [c for c in df.columns if re.fullmatch(r'xG(\.\d+)?', str(c))]
    if len(xg_cols) < 2:
        raise RuntimeError(
            f"fetch_xg_data: expected 2 xG columns on FBref page, found: {xg_cols}. "
            "FBref may have changed their table structure."
        )
    xg_home_col, xg_away_col = xg_cols[0], xg_cols[1]

    # Find score column (contains '–' en-dash for played matches)
    score_col = next(
        (c for c in df.columns if df[c].astype(str).str.contains('–', na=False).any()),
        None
    )
    if score_col is None:
        raise RuntimeError("fetch_xg_data: could not locate score column on FBref page.")

    # Keep only played matches (have an xG value)
    df['_xg_h'] = pd.to_numeric(df[xg_home_col], errors='coerce')
    df['_xg_a'] = pd.to_numeric(df[xg_away_col], errors='coerce')
    played = df[df['_xg_h'].notna() & df['_xg_a'].notna()].copy()

    if played.empty:
        raise RuntimeError(
            "fetch_xg_data: no finished matches with xG data found on FBref. "
            "Season may not have started yet."
        )

    # Find home/away team columns
    home_col = next(c for c in df.columns if str(c).lower() == 'home')
    away_col = next(c for c in df.columns if str(c).lower() == 'away')
    date_col = next(c for c in df.columns if str(c).lower() == 'date')

    result = pd.DataFrame({
        'date':                   played[date_col].values,
        'home_team':              played[home_col].map(_normalise_fbref_name).values,
        'away_team':              played[away_col].map(_normalise_fbref_name).values,
        'xg_home':                played['_xg_h'].values,
        'xg_away':                played['_xg_a'].values,
        # FBref schedule page doesn't include shot counts — fall back handled in model
        'shots_home':             pd.array([pd.NA] * len(played), dtype='Int64'),
        'shots_away':             pd.array([pd.NA] * len(played), dtype='Int64'),
        'shots_on_target_home':   pd.array([pd.NA] * len(played), dtype='Int64'),
        'shots_on_target_away':   pd.array([pd.NA] * len(played), dtype='Int64'),
    })

    result['date'] = pd.to_datetime(result['date'], dayfirst=False, errors='coerce')
    result = result.dropna(subset=['date', 'xg_home', 'xg_away']).reset_index(drop=True)

    config.RAW_DIR.mkdir(parents=True, exist_ok=True)
    out_path = config.RAW_DIR / f'xg_data_{config.SEASON}.csv'
    result.to_csv(out_path, index=False)

    _validate_xg(result, out_path)
    return result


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
    avg_xg = df_check[['xg_home', 'xg_away']].mean().mean()
    print(f"  Avg xG per team per match: {avg_xg:.2f}")
    print("Validation passed.")
