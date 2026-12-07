import json
from datetime import date
from fractions import Fraction
from tabulate import tabulate

import pandas as pd

import config

_REPORT_COLUMNS = [
    'date', 'home_team', 'away_team', 'market',
    'model_prob', 'model_prob_pct', 'odds_prob_pct', 'fractional_odds', 'ev', 'kelly_stake_gbp', 'bookmaker',
]


def _to_fractional(decimal_odds):
    """Convert decimal odds to UK fractional string, e.g. 11.0 → '10/1'."""
    try:
        f = Fraction(decimal_odds - 1).limit_denominator(100)
        return f"{f.numerator}/{f.denominator}"
    except Exception:
        return ''


def generate_report(value_bets_df):
    config.REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    out_path = config.REPORTS_DIR / 'value_bets_latest.csv'

    if value_bets_df is None or value_bets_df.empty or 'bookmaker_odds' not in value_bets_df.columns:
        pd.DataFrame(columns=_REPORT_COLUMNS).to_csv(out_path, index=False)
        _validate_report(out_path)
        _print_console_report(pd.DataFrame(columns=_REPORT_COLUMNS))
        return out_path

    df = value_bets_df.copy()
    df['fractional_odds'] = df['bookmaker_odds'].apply(_to_fractional)
    df['odds_prob_pct']   = (100 / df['bookmaker_odds']).round(1)
    df['model_prob_pct']  = (df['model_prob'] * 100).round(1)
    report_df = df.reindex(columns=_REPORT_COLUMNS)
    report_df.to_csv(out_path, index=False)

    _validate_report(out_path)
    _print_console_report(report_df)

    return out_path


def _validate_report(path):
    df = pd.read_csv(path)
    if list(df.columns) != _REPORT_COLUMNS:
        raise ValueError(
            f"report_generator: CSV columns mismatch.\n"
            f"  Expected: {_REPORT_COLUMNS}\n"
            f"  Got:      {list(df.columns)}"
        )
    print(f"report saved → {path}  ({len(df)} value bet(s))")


def _print_console_report(df):
    print()
    print("=" * 70)
    print(f"  VALUE BET REPORT — {date.today().strftime('%d %B %Y')}")
    print(f"  Staking bankroll: £{config.STAKING_BANKROLL:,.0f}  |  Kelly: {config.MAX_KELLY_FRACTION:.0%}  |  EV threshold: {config.MIN_EV_THRESHOLD:.0%}")
    print("=" * 70)

    if df.empty:
        print("  No value bets found this week.")
    else:
        display = df.copy()
        display['fixture'] = display['home_team'] + ' v ' + display['away_team']
        display = display[['fixture', 'market', 'model_prob_pct', 'fractional_odds',
                            'odds_prob_pct', 'ev', 'kelly_stake_gbp', 'bookmaker']]
        display.columns = ['Fixture', 'Market', 'Model %', 'Odds (UK)', 'Odds Prob %', 'EV', 'Kelly £', 'Bookmaker']
        display['Model %']     = display['Model %'].astype(str) + '%'
        display['Odds Prob %'] = display['Odds Prob %'].astype(str) + '%'
        display['EV'] = (display['EV'] * 100).round(1).astype(str) + '%'
        print(tabulate(display, headers='keys', tablefmt='github', showindex=False))

    print("=" * 70)
    print()


def _check_data_staleness(stale_days=7):
    """Return list of warning strings for data sources more than stale_days behind results."""
    from datetime import timezone as _tz
    warnings = []

    results_path = config.RAW_DIR / f'results_{config.SEASON}.csv'
    most_recent_result = None

    if not results_path.exists():
        warnings.append("Results data file not found.")
        return warnings

    try:
        rdf = pd.read_csv(results_path)
        rdf['date'] = pd.to_datetime(rdf['date'], utc=True)
        most_recent_result = rdf['date'].max()
        days_since = (pd.Timestamp.now(tz='UTC') - most_recent_result).days
        if days_since > stale_days:
            warnings.append(
                f"Results data is {days_since} days old "
                f"(last result: {most_recent_result.date()}). "
                "football-data.org fetch may have failed."
            )
    except Exception as e:
        warnings.append(f"Results data could not be read: {e}")
        return warnings

    xg_path = config.RAW_DIR / f'xg_data_{config.SEASON}.csv'
    if not xg_path.exists():
        warnings.append("xG data file not found — model is running on goals only.")
    else:
        try:
            xdf = pd.read_csv(xg_path)
            xdf['date'] = pd.to_datetime(xdf['date'], utc=True)
            most_recent_xg = xdf['date'].max()
            if most_recent_result is not None:
                days_behind = (most_recent_result - most_recent_xg).days
                if days_behind > stale_days:
                    warnings.append(
                        f"xG data is {days_behind} days behind results "
                        f"(last xG: {most_recent_xg.date()}, "
                        f"last result: {most_recent_result.date()}). "
                        "Understat fetch may have failed."
                    )
        except Exception as e:
            warnings.append(f"xG data could not be read: {e}")

    odds_path = config.ODDS_DIR / 'odds_latest.csv'
    if not odds_path.exists():
        warnings.append("Odds data file not found.")
    else:
        try:
            odf = pd.read_csv(odds_path)
            odf['commence_time'] = pd.to_datetime(odf['commence_time'], utc=True)
            most_recent_odds = odf['commence_time'].max()
            if most_recent_result is not None:
                days_behind = (most_recent_result - most_recent_odds).days
                if days_behind > stale_days:
                    warnings.append(
                        f"Odds data is {days_behind} days behind results "
                        f"(latest odds fixture: {most_recent_odds.date()}). "
                        "The Odds API fetch may have failed."
                    )
        except Exception as e:
            warnings.append(f"Odds data could not be read: {e}")

    return warnings


def _build_reconciliation_html():
    """Return HTML for the Data Reconciliation tab: source coverage + per-team underlying stats."""
    from models.poisson_model import _normalise_name

    def _d(ts):
        return '–' if pd.isna(ts) else str(ts.date())

    def _n(v, dp=2):
        return '–' if pd.isna(v) else f"{v:.{dp}f}"

    results_path = config.RAW_DIR / f'results_{config.SEASON}.csv'
    if not results_path.exists():
        return '<p class="no-bets">Results data file not found — run python run_weekly.py.</p>'

    res = pd.read_csv(results_path)
    res['date'] = pd.to_datetime(res['date'], utc=True)
    latest_result = res['date'].max()

    # ── Source coverage ──────────────────────────────────────────────────
    sources = [
        ('Results (football-data.org)', results_path,                              'date'),
        ('xG / shots (football-data.co.uk)', config.RAW_DIR / f'xg_data_{config.SEASON}.csv', 'date'),
        ('Fixtures',                   config.RAW_DIR / 'fixtures.csv',            'date'),
        ('Odds',                       config.ODDS_DIR / 'odds_latest.csv',        'commence_time'),
        ('Bet ledger',                 config.LEDGER_DIR / 'bets.csv',             'date_placed'),
    ]
    source_rows = ''
    for label, path, col in sources:
        if not path.exists():
            source_rows += f'<tr><td>{label}</td><td colspan="4" class="loss">File not found</td></tr>'
            continue
        try:
            sdf = pd.read_csv(path)
            dates = pd.to_datetime(sdf[col], utc=True, errors='coerce').dropna()
            if dates.empty:
                source_rows += f'<tr><td>{label}</td><td>{len(sdf)}</td><td>–</td><td>–</td><td>–</td></tr>'
                continue
            behind = (latest_result - dates.max()).days
            behind_txt = f"{behind}d behind results" if behind > 0 else 'up to date'
            cls = 'loss' if behind > 7 else ''
            source_rows += (
                f'<tr><td>{label}</td><td>{len(sdf)}</td><td>{_d(dates.min())}</td>'
                f'<td>{_d(dates.max())}</td><td class="{cls}">{behind_txt}</td></tr>'
            )
        except Exception as e:
            source_rows += f'<tr><td>{label}</td><td colspan="4" class="loss">Could not read: {e}</td></tr>'

    # ── Merge results with xG/shots (same keys the model uses) ──────────
    xg_path = config.RAW_DIR / f'xg_data_{config.SEASON}.csv'
    xg_cols = ['xg_home', 'xg_away', 'shots_home', 'shots_away',
               'shots_on_target_home', 'shots_on_target_away']
    res['_k_date'] = res['date'].dt.date.astype(str)
    res['_k_home'] = res['home_team'].map(_normalise_name)
    res['_k_away'] = res['away_team'].map(_normalise_name)
    keys = ['_k_date', '_k_home', '_k_away']
    unmatched_xg = None
    if xg_path.exists():
        xg = pd.read_csv(xg_path)
        xg['_k_date'] = pd.to_datetime(xg['date']).dt.date.astype(str)
        xg['_k_home'] = xg['home_team'].map(_normalise_name)
        xg['_k_away'] = xg['away_team'].map(_normalise_name)
        xg = xg.drop_duplicates(subset=keys)
        merged = res.merge(xg[keys + xg_cols], on=keys, how='left')
        res_keys = set(map(tuple, res[keys].values))
        unmatched_xg = sum(1 for k in map(tuple, xg[keys].values) if k not in res_keys)
    else:
        merged = res.copy()
        for c in xg_cols:
            merged[c] = float('nan')

    # ── Per-team stats ───────────────────────────────────────────────────
    ratings = pd.DataFrame()
    ts_path = config.PROCESSED_DIR / 'team_stats.csv'
    if ts_path.exists():
        ratings = pd.read_csv(ts_path).set_index('team')

    def _avg(home, away, hcol, acol):
        return pd.concat([home[hcol], away[acol]]).mean()

    team_rows = ''
    teams = sorted(set(merged['home_team']) | set(merged['away_team']))
    for t in teams:
        home = merged[merged['home_team'] == t]
        away = merged[merged['away_team'] == t]
        n = len(home) + len(away)
        hx = home[home['xg_home'].notna()]
        ax = away[away['xg_away'].notna()]
        n_xg = len(hx) + len(ax)
        coverage = n_xg / n * 100 if n else 0
        cov_cls = 'loss' if coverage < 90 else ''
        all_dates = pd.concat([home['date'], away['date']])
        xg_dates = pd.concat([hx['date'], ax['date']])

        gf  = _avg(home, away, 'home_goals', 'away_goals')
        ga  = _avg(home, away, 'away_goals', 'home_goals')
        xgf = _avg(hx, ax, 'xg_home', 'xg_away')
        xga = _avg(hx, ax, 'xg_away', 'xg_home')
        sf  = _avg(hx, ax, 'shots_home', 'shots_away')
        sotf = _avg(hx, ax, 'shots_on_target_home', 'shots_on_target_away')
        sota = _avg(hx, ax, 'shots_on_target_away', 'shots_on_target_home')

        if t in ratings.index:
            r = ratings.loc[t]
            rate = ''.join(f"<td>{r[c]:.3f}</td>" for c in
                           ['home_attack', 'home_defence', 'away_attack', 'away_defence'])
        else:
            rate = '<td>–</td>' * 4

        team_rows += (
            f"<tr><td>{t}</td><td>{n}</td><td>{_d(all_dates.min())}</td><td>{_d(all_dates.max())}</td>"
            f"<td>{n_xg}</td><td class=\"{cov_cls}\">{coverage:.0f}%</td><td>{_d(xg_dates.min())}</td><td>{_d(xg_dates.max())}</td>"
            f"<td>{_n(gf)}</td><td>{_n(ga)}</td><td>{_n(xgf)}</td><td>{_n(xga)}</td>"
            f"<td>{_n(sf, 1)}</td><td>{_n(sotf, 1)}</td><td>{_n(sota, 1)}</td>{rate}</tr>"
        )

    check_html = ''
    if unmatched_xg is not None:
        cls = 'loss' if unmatched_xg else 'win'
        check_html = (
            f'<p class="recon-note">xG rows with no matching result: '
            f'<span class="{cls}">{unmatched_xg}</span> '
            '(non-zero usually means a team-name or date mismatch between sources).</p>'
        )

    return f"""
  <section>
    <h2>Data Sources</h2>
    <div class="table-scroll">
    <table>
      <thead><tr><th>Source</th><th>Rows</th><th>Earliest entry</th><th>Most recent entry</th><th>Freshness</th></tr></thead>
      <tbody>{source_rows}</tbody>
    </table>
    </div>
    {check_html}
  </section>
  <section>
    <h2>Underlying Stats by Team</h2>
    <p class="recon-note">Per-game averages from this season's results. xG, shots and SoT averages use only matches matched to the xG/shots source.
    Ratings are the blended model outputs (1.0 = league average; for defence, lower is better).</p>
    <div class="table-scroll">
    <table>
      <thead><tr>
        <th>Team</th><th>Matches</th><th>First match</th><th>Last match</th>
        <th>xG matches</th><th>xG coverage</th><th>First xG</th><th>Last xG</th>
        <th>Goals For</th><th>Goals Ag.</th><th>xG For</th><th>xG Ag.</th>
        <th>Shots For</th><th>SoT For</th><th>SoT Ag.</th>
        <th>Home Att</th><th>Home Def</th><th>Away Att</th><th>Away Def</th>
      </tr></thead>
      <tbody>{team_rows}</tbody>
    </table>
    </div>
  </section>"""


def generate_html_report(value_bets_df=None):
    """Generate an HTML dashboard from the settled bets ledger and upcoming value bets."""
    ledger_path = config.LEDGER_DIR / 'bets.csv'
    if not ledger_path.exists():
        return None

    df = pd.read_csv(ledger_path, dtype={'result': str, 'notes': str})
    settled = df[
        df['result'].notna() & (df['result'] != '') & (df['result'] != 'nan')
    ].copy().reset_index(drop=True)

    if settled.empty:
        wins = losses = 0
        total_staked = total_pl = roi = 0.0
        current_bankroll = float(config.BANKROLL)
    else:
        wins             = int((settled['result'] == 'win').sum())
        losses           = int((settled['result'] == 'loss').sum())
        total_staked     = round(float(settled['stake_gbp'].sum()), 2)
        total_pl         = round(float(settled['profit_loss'].sum()), 2)
        roi              = round(total_pl / total_staked * 100, 1) if total_staked else 0.0
        current_bankroll = round(float(settled.iloc[-1]['running_bankroll']), 2)

    # chart data — date view: one point per bet; cohort view: one point per cohort
    chart_date_labels = ['Start']
    chart_date_values = [float(config.BANKROLL)]
    if not settled.empty:
        _daily = settled.copy()
        _daily['_date'] = _daily['date_placed'].astype(str).str[:10]
        for _d, _br in _daily.groupby('_date', sort=True)['running_bankroll'].last().items():
            chart_date_labels.append(_d)
            chart_date_values.append(round(float(_br), 2))

    chart_cohort_labels = ['Start']
    chart_cohort_values = [float(config.BANKROLL)]
    if not settled.empty and 'betting_cohort' in settled.columns:
        for cohort_num, group in settled.groupby(
            pd.to_numeric(settled['betting_cohort'], errors='coerce'), sort=True
        ):
            chart_cohort_labels.append(f"BC {int(cohort_num)}")
            chart_cohort_values.append(round(float(group.iloc[-1]['running_bankroll']), 2))

    # per-cohort bar chart data (wins/losses by count and by staked value)
    bar_cohort_labels = []
    bar_wins_count    = []
    bar_losses_count  = []
    bar_wins_value    = []
    bar_losses_value  = []
    if not settled.empty and 'betting_cohort' in settled.columns:
        for cohort_num, group in settled.groupby(
            pd.to_numeric(settled['betting_cohort'], errors='coerce'), sort=True
        ):
            wins_g   = group[group['result'] == 'win']
            losses_g = group[group['result'] == 'loss']
            bar_cohort_labels.append(f"BC {int(cohort_num)}")
            bar_wins_count.append(int(len(wins_g)))
            bar_losses_count.append(int(len(losses_g)))
            bar_wins_value.append(round(float(wins_g['profit_loss'].sum()), 2))
            bar_losses_value.append(round(abs(float(losses_g['profit_loss'].sum())), 2))

    # settled bets table rows
    settled_rows = ''
    for _, row in settled.iterrows():
        result_class = 'win' if row['result'] == 'win' else 'loss'
        pl = float(row['profit_loss'])
        pl_str = f"+£{pl:.2f}" if pl >= 0 else f"-£{abs(pl):.2f}"
        ev_pct = f"{float(row['ev'])*100:.0f}%"
        cohort = int(row['betting_cohort']) if 'betting_cohort' in row and pd.notna(row['betting_cohort']) else '-'
        settled_rows += f"""
        <tr>
            <td>BC {cohort}</td>
            <td>{row['date_placed']}</td>
            <td>{row['home_team']} v {row['away_team']}</td>
            <td>{row['market'].upper()}</td>
            <td>{_to_fractional(float(row['odds']))}</td>
            <td>{round(100/float(row['odds']),1)}%</td>
            <td>£{float(row['stake_gbp']):.2f}</td>
            <td>{float(row['model_prob'])*100:.1f}%</td>
            <td>{ev_pct}</td>
            <td class="{result_class}">{row['result'].upper()}</td>
            <td class="{result_class}">{pl_str}</td>
            <td>£{float(row['running_bankroll']):.2f}</td>
            <td>{row.get('notes', '') or ''}</td>
        </tr>"""

    # prospective bets — embed as JSON for JS (future fixtures only)
    from datetime import datetime, timezone as _tz
    _now = datetime.now(_tz.utc)
    prospective_js = '[]'
    prospective_rows = ''
    if value_bets_df is not None and not value_bets_df.empty:
        bets_list = []
        for _, row in value_bets_df.iterrows():
            if pd.to_datetime(row['date'], utc=True) < _now:
                continue
            bets_list.append({
                'date':            str(row['date'])[:10],
                'home_team':       str(row['home_team']),
                'away_team':       str(row['away_team']),
                'market':          str(row['market']),
                'odds':            round(float(row['bookmaker_odds']), 2),
                'odds_prob_pct':   round(100 / float(row['bookmaker_odds']), 1),
                'fractional_odds': _to_fractional(float(row['bookmaker_odds'])),
                'model_prob':      round(float(row['model_prob']), 4),
                'ev':              round(float(row['ev']), 4),
                'kelly':           round(float(row['kelly_stake_gbp']), 2),
                'bookmaker':       str(row.get('bookmaker', '') or ''),
            })
        prospective_js = json.dumps(bets_list)

        for i, b in enumerate(bets_list):
            ev_pct = f"{b['ev']*100:.0f}%"
            prospective_rows += f"""
        <tr id="prow-{i}">
            <td>{b['date']}</td>
            <td>{b['home_team']} v {b['away_team']}</td>
            <td>{b['market'].upper()}</td>
            <td>{b['fractional_odds']}</td>
            <td>{b['odds_prob_pct']}%</td>
            <td>{b['model_prob']*100:.1f}%</td>
            <td>{ev_pct}</td>
            <td>£{b['kelly']:.2f}</td>
            <td>{b['bookmaker']}</td>
            <td><button class="bet-btn" data-idx="{i}" onclick="toggleBet(this)">No</button></td>
        </tr>"""

    pl_colour = '#22c55e' if total_pl >= 0 else '#ef4444'
    pl_str    = f"+£{total_pl:.2f}" if total_pl >= 0 else f"-£{abs(total_pl):.2f}"

    try:
        recon_html = _build_reconciliation_html()
    except Exception as e:
        recon_html = f'<p class="no-bets">Reconciliation unavailable: {e}</p>'

    stale_warnings = _check_data_staleness(stale_days=7)
    stale_banner_html = ''
    if stale_warnings:
        items_html = ''.join(f'<li>{w}</li>' for w in stale_warnings)
        stale_banner_html = f"""
<div class="stale-banner">
  <strong>⚠ Data Freshness Warning</strong>
  <ul>{items_html}</ul>
</div>"""

    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Football Value Bot — Dashboard</title>
<script src="https://cdn.jsdelivr.net/npm/chart.js"></script>
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
          background: #0f172a; color: #e2e8f0; min-height: 100vh; padding: 2rem; }}
  h1 {{ font-size: 1.6rem; font-weight: 700; margin-bottom: 0.25rem; }}
  .subtitle {{ color: #94a3b8; font-size: 0.9rem; margin-bottom: 1.5rem; }}
  .tab-nav {{ display: flex; gap: 0.5rem; margin-bottom: 2rem; border-bottom: 1px solid #334155; padding-bottom: 0; }}
  .tab-btn {{ background: none; border: none; color: #94a3b8; padding: 0.6rem 1.2rem;
              cursor: pointer; font-size: 0.9rem; border-bottom: 2px solid transparent;
              margin-bottom: -1px; transition: all .15s; }}
  .tab-btn.active {{ color: #60a5fa; border-bottom-color: #60a5fa; font-weight: 600; }}
  .tab-panel {{ display: none; }}
  .tab-panel.active {{ display: block; }}
  .cards {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(160px, 1fr));
            gap: 1rem; margin-bottom: 2rem; }}
  .card {{ background: #1e293b; border-radius: 10px; padding: 1.2rem; }}
  .card .label {{ font-size: 0.75rem; color: #94a3b8; text-transform: uppercase;
                  letter-spacing: 0.05em; margin-bottom: 0.4rem; }}
  .card .value {{ font-size: 1.5rem; font-weight: 700; }}
  .card .value.green {{ color: #22c55e; }}
  .card .value.red   {{ color: #ef4444; }}
  .card .value.blue  {{ color: #60a5fa; }}
  section {{ background: #1e293b; border-radius: 10px; padding: 1.5rem; margin-bottom: 2rem; }}
  section h2 {{ font-size: 1rem; font-weight: 600; margin-bottom: 1rem; color: #cbd5e1; }}
  .chart-wrap {{ position: relative; height: 280px; }}
  .toggle {{ display: inline-flex; background: #0f172a; border-radius: 8px; padding: 3px;
             margin-bottom: 1rem; }}
  .toggle button {{ background: none; border: none; color: #94a3b8; padding: 0.35rem 0.9rem;
                    border-radius: 6px; cursor: pointer; font-size: 0.82rem; transition: all .15s; }}
  .toggle button.active {{ background: #334155; color: #e2e8f0; font-weight: 600; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 0.85rem; }}
  th {{ text-align: left; padding: 0.6rem 0.8rem; color: #94a3b8;
        font-size: 0.75rem; text-transform: uppercase; letter-spacing: 0.04em;
        border-bottom: 1px solid #334155; }}
  td {{ padding: 0.65rem 0.8rem; border-bottom: 1px solid #1e293b; }}
  tr:hover td {{ background: #263148; }}
  .win  {{ color: #22c55e; font-weight: 600; }}
  .loss {{ color: #ef4444; font-weight: 600; }}
  .bet-btn {{ padding: 0.3rem 0.9rem; border-radius: 6px; border: 1px solid #475569;
              background: #1e293b; color: #94a3b8; cursor: pointer; font-size: 0.82rem;
              transition: all .15s; min-width: 54px; }}
  .bet-btn.yes {{ background: #166534; border-color: #22c55e; color: #22c55e; font-weight: 600; }}
  .log-bar {{ display: flex; align-items: center; gap: 1rem; margin-bottom: 1.5rem; }}
  .log-btn {{ background: #1d4ed8; color: #fff; border: none; padding: 0.6rem 1.4rem;
              border-radius: 8px; cursor: pointer; font-size: 0.9rem; font-weight: 600;
              transition: background .15s; }}
  .log-btn:hover {{ background: #2563eb; }}
  .log-btn:disabled {{ background: #334155; color: #64748b; cursor: not-allowed; }}
  .copy-confirm {{ color: #22c55e; font-size: 0.85rem; display: none; }}
  .no-bets {{ color: #64748b; font-style: italic; padding: 1rem 0; }}
  .footer {{ text-align: center; color: #475569; font-size: 0.8rem; margin-top: 1rem; }}
  .stale-banner {{ background: #422006; border: 1px solid #d97706; border-radius: 8px;
                   padding: 0.9rem 1.2rem; margin-bottom: 1.5rem; color: #fcd34d;
                   font-size: 0.85rem; }}
  .table-scroll {{ overflow-x: auto; }}
  .recon-note {{ color: #94a3b8; font-size: 0.8rem; margin: 0.6rem 0 1rem; }}
  .stale-banner strong {{ display: block; margin-bottom: 0.4rem; font-size: 0.9rem; }}
  .stale-banner ul {{ padding-left: 1.2rem; }}
  .stale-banner li {{ margin-top: 0.25rem; }}
  .instruction {{ background: #1e3a5f; border: 1px solid #1d4ed8; border-radius: 8px;
                  padding: 1rem 1.2rem; margin-bottom: 1.5rem; font-size: 0.85rem; color: #93c5fd; }}
  .instruction code {{ background: #0f172a; padding: 0.1rem 0.4rem; border-radius: 4px;
                       font-family: monospace; color: #e2e8f0; }}
  .chart-row {{ display: flex; gap: 1rem; margin-bottom: 2rem; }}
  .chart-row section {{ flex: 1; margin-bottom: 0; }}
</style>
</head>
<body>
<h1>Football Value Bot</h1>
<p class="subtitle">Generated {date.today().strftime('%d %B %Y')} &nbsp;|&nbsp; Starting bankroll: £{config.BANKROLL} &nbsp;|&nbsp; EV threshold: {config.MIN_EV_THRESHOLD:.0%}</p>
{stale_banner_html}

<div class="tab-nav">
  <button class="tab-btn active" onclick="showTab('pl')">P&amp;L Dashboard</button>
  <button class="tab-btn" onclick="showTab('upcoming')">Upcoming Bets</button>
  <button class="tab-btn" onclick="showTab('recon')">Data Reconciliation</button>
</div>

<!-- ── P&L Dashboard tab ─────────────────────────────────────────────── -->
<div id="tab-pl" class="tab-panel active">

  <div class="cards">
    <div class="card">
      <div class="label">Current Bankroll</div>
      <div class="value blue">£{current_bankroll:.2f}</div>
    </div>
    <div class="card">
      <div class="label">Total P/L</div>
      <div class="value" style="color:{pl_colour}">{pl_str}</div>
    </div>
    <div class="card">
      <div class="label">ROI</div>
      <div class="value" style="color:{pl_colour}">{roi:+.1f}%</div>
    </div>
    <div class="card">
      <div class="label">Bets Settled</div>
      <div class="value">{wins + losses}</div>
    </div>
    <div class="card">
      <div class="label">Wins / Losses</div>
      <div class="value"><span class="win">{wins}W</span> / <span class="loss">{losses}L</span></div>
    </div>
    <div class="card">
      <div class="label">Total Staked</div>
      <div class="value">£{total_staked:.2f}</div>
    </div>
  </div>

  <div class="chart-row">
    <section>
      <h2>Bankroll Over Time</h2>
      <div class="toggle">
        <button id="btnDate" onclick="setAxis('date')">Date</button>
        <button id="btnCohort" class="active" onclick="setAxis('cohort')">Betting Cohort</button>
      </div>
      <div class="chart-wrap">
        <canvas id="plChart"></canvas>
      </div>
    </section>

    <section>
      <h2>Bets by Cohort</h2>
      <div class="toggle">
        <button id="btnVol" class="active" onclick="setBarAxis('volume')">Volume</button>
        <button id="btnVal" onclick="setBarAxis('value')">Profit/Loss (£)</button>
      </div>
      <div class="chart-wrap">
        <canvas id="barChart"></canvas>
      </div>
    </section>
  </div>

  <section>
    <h2>Settled Bets</h2>
    <table>
      <thead>
        <tr>
          <th>Cohort</th><th>Date</th><th>Fixture</th><th>Market</th><th>Odds (UK)</th><th>Odds Prob %</th>
          <th>Stake</th><th>Model %</th><th>EV</th><th>Result</th><th>P/L</th>
          <th>Bankroll</th><th>Score</th>
        </tr>
      </thead>
      <tbody>{settled_rows}</tbody>
    </table>
  </section>

</div>

<!-- ── Upcoming Bets tab ─────────────────────────────────────────────── -->
<div id="tab-upcoming" class="tab-panel">

  <div class="instruction">
    Toggle each bet to <strong>Yes</strong>, then click <strong>Log Selected Bets</strong>.
    A <code>python -c "..."</code> command will be copied to your clipboard — paste it into
    Command Prompt or PowerShell inside the <code>football-value-bot</code> folder and press Enter.
  </div>

  <div class="log-bar">
    <button class="log-btn" id="logBtn" onclick="copyLogCommand()" disabled>Log Selected Bets</button>
    <span class="copy-confirm" id="copyConfirm">✓ Copied to clipboard — paste into Command Prompt</span>
  </div>

  <section>
    <h2>Value Bets this Gameweek</h2>
    {'<table><thead><tr><th>Date</th><th>Fixture</th><th>Market</th><th>Odds (UK)</th><th>Odds Prob %</th><th>Model %</th><th>EV</th><th>Kelly £</th><th>Bookmaker</th><th>Place?</th></tr></thead><tbody>' + prospective_rows + '</tbody></table>' if prospective_rows else '<p class="no-bets">No upcoming value bets found. Run python run_weekly.py to refresh.</p>'}
  </section>

</div>

<!-- ── Data Reconciliation tab ───────────────────────────────────────── -->
<div id="tab-recon" class="tab-panel">
{recon_html}
</div>

<p class="footer">Football Value Bot &mdash; Poisson model with recency weighting &amp; Dixon-Coles correction</p>

<script>
// ── Tab switching ────────────────────────────────────────────────────────
function showTab(name) {{
  document.querySelectorAll('.tab-panel').forEach(p => p.classList.remove('active'));
  document.querySelectorAll('.tab-btn').forEach(b => b.classList.remove('active'));
  document.getElementById('tab-' + name).classList.add('active');
  event.target.classList.add('active');
}}

// ── P&L chart ────────────────────────────────────────────────────────────
const dateLabels   = {json.dumps(chart_date_labels)};
const dateData     = {json.dumps(chart_date_values)};
const cohortLabels = {json.dumps(chart_cohort_labels)};
const cohortData   = {json.dumps(chart_cohort_values)};

const ctx = document.getElementById('plChart').getContext('2d');
const chart = new Chart(ctx, {{
  type: 'line',
  data: {{
    labels: cohortLabels,
    datasets: [
      {{
        label: 'Bankroll (£)',
        data: cohortData,
        borderColor: '#60a5fa',
        backgroundColor: 'rgba(96,165,250,0.1)',
        borderWidth: 2,
        pointBackgroundColor: '#60a5fa',
        pointRadius: 4,
        tension: 0.3,
        fill: true,
      }},
      {{
        label: 'Starting Bankroll',
        data: Array(cohortLabels.length).fill({config.BANKROLL}),
        borderColor: '#ef4444',
        borderWidth: 1.5,
        borderDash: [6, 3],
        pointRadius: 0,
        fill: false,
        tension: 0,
      }},
    ]
  }},
  options: {{
    responsive: true,
    maintainAspectRatio: false,
    plugins: {{ legend: {{ display: false }} }},
    scales: {{
      x: {{ ticks: {{ color: '#94a3b8', maxRotation: 30 }}, grid: {{ color: '#1e293b' }} }},
      y: {{
        ticks: {{ color: '#94a3b8', callback: v => '£' + v.toFixed(2) }},
        grid: {{ color: '#334155' }},
        min: 0,
      }}
    }}
  }}
}});

function setAxis(mode) {{
  const isDate = mode === 'date';
  const labels = isDate ? dateLabels : cohortLabels;
  chart.data.labels = labels;
  chart.data.datasets[0].data = isDate ? dateData : cohortData;
  chart.data.datasets[1].data = Array(labels.length).fill({config.BANKROLL});
  chart.update();
  document.getElementById('btnDate').classList.toggle('active', isDate);
  document.getElementById('btnCohort').classList.toggle('active', !isDate);
}}

// ── Cohort bar chart ─────────────────────────────────────────────────────
const barCohorts     = {json.dumps(bar_cohort_labels)};
const barWinsCount   = {json.dumps(bar_wins_count)};
const barLossesCount = {json.dumps(bar_losses_count)};
const barWinsValue   = {json.dumps(bar_wins_value)};
const barLossesValue = {json.dumps(bar_losses_value)};

const barCtx = document.getElementById('barChart').getContext('2d');
const barChart = new Chart(barCtx, {{
  type: 'bar',
  data: {{
    labels: barCohorts,
    datasets: [
      {{
        label: 'Won',
        data: barWinsCount,
        backgroundColor: 'rgba(34,197,94,0.7)',
        borderColor: '#22c55e',
        borderWidth: 1,
      }},
      {{
        label: 'Lost',
        data: barLossesCount,
        backgroundColor: 'rgba(239,68,68,0.7)',
        borderColor: '#ef4444',
        borderWidth: 1,
      }},
    ]
  }},
  options: {{
    responsive: true,
    maintainAspectRatio: false,
    plugins: {{
      legend: {{ labels: {{ color: '#94a3b8', padding: 16 }} }},
    }},
    scales: {{
      x: {{ ticks: {{ color: '#94a3b8' }}, grid: {{ color: '#1e293b' }} }},
      y: {{
        ticks: {{ color: '#94a3b8' }},
        grid: {{ color: '#334155' }},
        beginAtZero: true,
      }},
    }},
  }},
}});

function setBarAxis(mode) {{
  const isVol = mode === 'volume';
  barChart.data.datasets[0].data = isVol ? barWinsCount   : barWinsValue;
  barChart.data.datasets[1].data = isVol ? barLossesCount : barLossesValue;
  barChart.options.scales.y.ticks.callback = isVol ? v => v : v => '£' + v.toFixed(2);
  barChart.update();
  document.getElementById('btnVol').classList.toggle('active', isVol);
  document.getElementById('btnVal').classList.toggle('active', !isVol);
}}

// ── Prospective bets ─────────────────────────────────────────────────────
const prospectiveBets = {prospective_js};
const selected = new Set();

function toggleBet(btn) {{
  const idx = parseInt(btn.dataset.idx);
  if (selected.has(idx)) {{
    selected.delete(idx);
    btn.textContent = 'No';
    btn.classList.remove('yes');
  }} else {{
    selected.add(idx);
    btn.textContent = 'Yes';
    btn.classList.add('yes');
  }}
  document.getElementById('logBtn').disabled = selected.size === 0;
}}

function copyLogCommand() {{
  const bets = [...selected].sort((a,b) => a-b).map(i => prospectiveBets[i]);
  const lines = bets.map(b =>
    `log_bet({{'date_placed': '${{b.date}}', 'home_team': '${{b.home_team}}', 'away_team': '${{b.away_team}}', 'market': '${{b.market}}', 'odds': ${{b.odds}}, 'stake_gbp': ${{b.kelly}}, 'model_prob': ${{b.model_prob}}, 'ev': ${{b.ev}}}})`
  );
  const stmts = ['from ledger.ledger import log_bet', ...lines].join('; ');
  const code = 'python -c "' + stmts + '"';
  navigator.clipboard.writeText(code).then(() => {{
    const el = document.getElementById('copyConfirm');
    el.style.display = 'inline';
    setTimeout(() => el.style.display = 'none', 3000);
  }});
}}
</script>
</body>
</html>"""

    config.REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    out_path = config.REPORTS_DIR / 'dashboard.html'
    out_path.write_text(html, encoding='utf-8')
    print(f"HTML dashboard saved → {out_path}")
    return out_path
