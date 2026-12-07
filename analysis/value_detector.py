import re
import pandas as pd

import config


def _normalise_team(name):
    """Standardise team names so football-data.org and The Odds API names match."""
    name = str(name).strip()
    name = name.replace('&', 'and')
    name = re.sub(r'^AFC\s+', '', name)       # "AFC Bournemouth" → "Bournemouth"
    name = re.sub(r'\s+AFC$', '', name)       # "Sunderland AFC" → "Sunderland"
    name = re.sub(r'\s+FC$', '', name)        # "Arsenal FC" → "Arsenal"
    name = re.sub(r'\s+SC$', '', name)
    return name.strip()


def implied_prob(decimal_odds):
    if decimal_odds <= 1.0:
        raise ValueError(f"implied_prob: decimal odds must be > 1.0, got {decimal_odds}")
    return 1.0 / decimal_odds


def remove_vig(home_odds, draw_odds, away_odds):
    raw_home = implied_prob(home_odds)
    raw_draw = implied_prob(draw_odds)
    raw_away = implied_prob(away_odds)
    total = raw_home + raw_draw + raw_away
    return raw_home / total, raw_draw / total, raw_away / total


def remove_vig_2way(yes_odds, no_odds):
    raw_yes = implied_prob(yes_odds)
    raw_no  = implied_prob(no_odds)
    total = raw_yes + raw_no
    return raw_yes / total, raw_no / total


def calculate_ev(model_prob, decimal_odds):
    return (model_prob * decimal_odds) - 1.0


def kelly_stake(model_prob, decimal_odds, bankroll, max_fraction):
    b = decimal_odds - 1.0
    if b <= 0:
        return 0.0
    full_kelly = (model_prob * decimal_odds - 1.0) / b
    if full_kelly <= 0:
        return 0.0
    return full_kelly * max_fraction * bankroll


def find_value_bets(predictions_df, odds_df):
    preds = predictions_df.copy()
    odds  = odds_df.copy()

    # normalise commence_time → date for merging
    if 'commence_time' in odds.columns:
        odds['date'] = pd.to_datetime(odds['commence_time'], utc=True).dt.date

    # add normalised name columns for matching
    preds['_home'] = preds['home_team'].map(_normalise_team)
    preds['_away'] = preds['away_team'].map(_normalise_team)
    odds['_home']  = odds['home_team'].map(_normalise_team)
    odds['_away']  = odds['away_team'].map(_normalise_team)

    merged = preds.merge(
        odds,
        on=['_home', '_away'],
        how='inner',
        suffixes=('', '_odds'),
    )

    if merged.empty:
        print("find_value_bets: no matching fixtures between predictions and odds.")
        print("  Sample prediction teams:", preds['_home'].tolist()[:5])
        print("  Sample odds teams:      ", odds['_home'].tolist()[:5])
        return pd.DataFrame()

    rows = []
    for _, row in merged.iterrows():
        true_home, true_draw, true_away = remove_vig(
            row['home_odds'], row['draw_odds'], row['away_odds']
        )

        markets = [
            ('home',  row['home_win_prob'], row['home_odds'], true_home),
            ('draw',  row['draw_prob'],     row['draw_odds'], true_draw),
            ('away',  row['away_win_prob'], row['away_odds'], true_away),
        ]

        # Over/Under 2.5 goals
        try:
            if pd.notna(row.get('over25_odds')) and pd.notna(row.get('under25_odds')):
                true_over, true_under = remove_vig_2way(row['over25_odds'], row['under25_odds'])
                markets += [
                    ('over_2_5',  row['over25_prob'],  row['over25_odds'],  true_over),
                    ('under_2_5', row['under25_prob'], row['under25_odds'], true_under),
                ]
        except (ValueError, KeyError):
            pass

        # Both Teams To Score
        try:
            if pd.notna(row.get('btts_yes_odds')) and pd.notna(row.get('btts_no_odds')):
                true_btts_yes, true_btts_no = remove_vig_2way(row['btts_yes_odds'], row['btts_no_odds'])
                markets += [
                    ('btts_yes', row['btts_prob'],         row['btts_yes_odds'], true_btts_yes),
                    ('btts_no',  1.0 - row['btts_prob'],   row['btts_no_odds'],  true_btts_no),
                ]
        except (ValueError, KeyError):
            pass

        for market, model_prob, odds_val, no_vig_prob in markets:
            ev = calculate_ev(model_prob, odds_val)
            if ev <= config.MIN_EV_THRESHOLD:
                continue
            stake = kelly_stake(
                model_prob, odds_val,
                config.STAKING_BANKROLL, config.MAX_KELLY_FRACTION,
            )
            rows.append({
                'date':             row.get('date', row.get('date_odds', '')),
                'home_team':        _normalise_team(row['home_team']),
                'away_team':        _normalise_team(row['away_team']),
                'market':           market,
                'model_prob':       round(model_prob, 4),
                'bookmaker_odds':   round(odds_val, 3),
                'no_vig_prob':      round(no_vig_prob, 4),
                'ev':               round(ev, 4),
                'kelly_stake_gbp':  round(stake, 2),
                'bookmaker':        row.get('bookmaker', ''),
            })

    if not rows:
        print(f"find_value_bets: pipeline ran correctly — 0 value bets found "
              f"(EV threshold: {config.MIN_EV_THRESHOLD:.0%}).")
        return pd.DataFrame(columns=[
            'date', 'home_team', 'away_team', 'market',
            'model_prob', 'bookmaker_odds', 'no_vig_prob',
            'ev', 'kelly_stake_gbp', 'bookmaker',
        ])

    result_df = pd.DataFrame(rows).sort_values('ev', ascending=False).reset_index(drop=True)
    return result_df
