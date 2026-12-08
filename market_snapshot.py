"""Keep timestamped display quotes separate from trading signals."""

import json
import math
from datetime import datetime


def position_value(cost, mark_return, marked_at, now):
    if mark_return is None or not math.isfinite(mark_return):
        return None, False
    value = max(0, cost * (1 + mark_return))
    try:
        age = (now - datetime.fromisoformat(marked_at)).total_seconds()
    except (TypeError, ValueError):
        return value, False
    return value, 0 <= age <= 120


def snapshot(result):
    for price_key, time_key in (('quote_last', 'quote_time'), ('last', 'bar_time')):
        price = result.get(price_key)
        if type(price) not in (int, float) or not math.isfinite(price) or price <= 0:
            continue
        try:
            stamp = datetime.fromisoformat(result[time_key])
        except (KeyError, TypeError, ValueError):
            continue
        if stamp.tzinfo is not None:
            return {'price': price, 'time': stamp.isoformat(), 'source': result.get('source')}
    return None


def previous_snapshot(db, symbol):
    rows = db.execute(
        'SELECT data FROM signals WHERE symbol=? AND json_valid(data) '
        "AND (json_extract(data, '$.last_market') IS NOT NULL "
        "OR json_extract(data, '$.last') IS NOT NULL) ORDER BY rowid DESC",
        (symbol,),
    )
    try:
        for (payload,) in rows:
            previous = json.loads(payload)
            saved = previous.get('last_market') or snapshot(previous)
            if saved:
                return saved
    finally:
        rows.close()
    return None


def preserve(db, cache, symbol, result):
    if symbol not in cache:
        cache[symbol] = previous_snapshot(db, symbol)
    previous = cache[symbol]
    current = snapshot(result)
    if current and (
        not previous or datetime.fromisoformat(current['time']) >= datetime.fromisoformat(previous['time'])
    ):
        cache[symbol] = current
    if cache[symbol]:
        result['last_market'] = cache[symbol]
        result['market_carried'] = current != cache[symbol]
