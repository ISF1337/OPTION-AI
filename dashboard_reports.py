from collections import Counter
from datetime import datetime, time, timedelta, timezone
from functools import lru_cache
import sqlite3
from zoneinfo import ZoneInfo

import pandas_market_calendars as calendars

BERLIN = ZoneInfo('Europe/Berlin')
MARKET_CALENDARS = {'SPX': 'NYSE', 'NDX': 'NASDAQ', 'ANT': 'NASDAQ', 'NVDA': 'NASDAQ', 'AMD': 'NASDAQ'}
BLOCKERS = {
    'DATA_BLOCK': 'Marktdaten fehlen oder sind veraltet',
    'AI_BLOCK': 'Keine KI-Freigabe',
    'PAUSED': 'Einstiege pausiert',
    'BEFORE_ENTRY_WINDOW': 'Vor 08:00 Uhr Berliner Zeit',
    'LEGACY_POSITION_BLOCK': 'Offene Altposition',
    'RISK_BLOCK': 'Risikolimit oder offene Position',
    'TURBO_FEED_UNAVAILABLE': 'Emittentendaten nicht verfügbar',
    'STALE': 'Signal veraltet',
    'RECHECK_BLOCK': 'Einstieg bei Nachprüfung gesperrt',
    'COST_BLOCK': 'Kosten zu hoch',
    'NO_MATCHING_TURBO': 'Kein passender Turbo',
}


@lru_cache(maxsize=12)
def exchange_sessions(exchange, day):
    schedule = calendars.get_calendar(exchange).schedule(start_date=day, end_date=day)
    return [(row.market_open.to_pydatetime(), row.market_close.to_pydatetime())
            for row in schedule.itertuples()]


def describe_sessions(sessions, now):
    if sessions is None:
        return 'Nicht verfügbar', '–'
    if not sessions:
        return 'Geschlossen', '–'
    state = 'Offen' if any(start <= now < end for start, end in sessions) else 'Geschlossen'
    times = ' / '.join(
        f'{start.astimezone(BERLIN):%H:%M}–{end.astimezone(BERLIN):%H:%M}'
        for start, end in sessions
    )
    return state, times


def market_hours(symbol, now, gold_sessions):
    day = now.astimezone(BERLIN).date()
    if symbol in MARKET_CALENDARS:
        return describe_sessions(exchange_sessions(MARKET_CALENDARS[symbol], day), now)
    if gold_sessions is None:
        return describe_sessions(None, now)
    start_of_day = datetime.combine(day, time.min, BERLIN)
    end_of_day = datetime.combine(day + timedelta(days=1), time.min, BERLIN)
    sessions = []
    for start, end in gold_sessions:
        start, end = datetime.fromisoformat(start), datetime.fromisoformat(end)
        if start < end_of_day and end > start_of_day:
            sessions.append((max(start, start_of_day), min(end, end_of_day)))
    return describe_sessions(sessions, now) if sessions else ('Nicht verfügbar', '–')


def berlin_day_bounds(now):
    day = now.astimezone(BERLIN).date()
    lower = datetime.combine(day, time.min, BERLIN).astimezone(timezone.utc)
    upper = datetime.combine(day + timedelta(days=1), time.min, BERLIN).astimezone(timezone.utc)
    return lower.isoformat(), upper.isoformat()


def trade_summary(db, bounds):
    columns = {row[1] for row in db.execute('PRAGMA table_info(trades)')}
    fees = {
        'quantity': 'turbo_quantity' if 'turbo_quantity' in columns else 'NULL',
        'fee': 'turbo_fee_per_order' if 'turbo_fee_per_order' in columns else 'NULL',
        'entry_fx': 'entry_fx' if 'entry_fx' in columns else 'NULL',
        'exit_fx': 'exit_fx' if 'exit_fx' in columns else 'NULL',
    }
    db.row_factory = sqlite3.Row
    trades = db.execute(
        f'''SELECT opened, closed, pnl, {fees['quantity']} AS quantity,
            {fees['fee']} AS fee, {fees['entry_fx']} AS entry_fx, {fees['exit_fx']} AS exit_fx,
            julianday(opened) >= julianday(?) AND julianday(opened) < julianday(?) AS bought_today,
            julianday(closed) >= julianday(?) AND julianday(closed) < julianday(?) AS sold_today
            FROM trades WHERE bought_today OR sold_today''', bounds * 2,
    )
    buys = sells = unknown_fees = 0
    known_fees = realized = 0.0
    for row in trades:
        buys += bool(row['bought_today'])
        sells += bool(row['sold_today'])
        if row['sold_today']:
            realized += row['pnl'] or 0
        for field, fx_field in (('bought_today', 'entry_fx'), ('sold_today', 'exit_fx')):
            if not row[field]:
                continue
            if row['quantity'] is not None:
                known_fees += row['fee'] if row['fee'] is not None else 1.5
            elif row[fx_field] and row[fx_field] > 0:
                known_fees += 1.5 / row[fx_field]
            else:
                unknown_fees += 1
    return buys, sells, known_fees, realized, unknown_fees


def blocker_counts(db, bounds, symbols):
    placeholders = ','.join('?' for _ in symbols)
    rows = db.execute(
        f"""SELECT json_extract(data, '$.order_status') AS status, COUNT(*)
            FROM signals WHERE time >= ? AND time < ? AND json_valid(data)
              AND symbol IN ({placeholders}) GROUP BY status""",
        (*bounds, *symbols),
    )
    counts = Counter({BLOCKERS[status]: count for status, count in rows if status in BLOCKERS})
    return counts.most_common(4)
