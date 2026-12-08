"""External observation feeds; never authorize orders."""

import os
import json
import urllib.request
import urllib.error
import time

from urllib.parse import urlencode
from datetime import datetime, timezone, timedelta
from types import SimpleNamespace
from strategy import analyze

import yfinance as yf

SYMBOLS = {
    'SPY': 'SPY',
    'QQQ': 'QQQ',
    'GLD': 'GLD',
    'XAUUSD': 'XAU/USD'
}
YAHOO_SYMBOLS = {
    'SPX': '^GSPC', 'NDX': '^NDX', 'VIX': '^VIX',
    'ANT': 'ANT', 'NVDA': 'NVDA', 'AMD': 'AMD',
}

_cache = {}
CACHE_SECONDS = 720
YAHOO_CACHE_SECONDS = 120


def fetch(symbol):
    t = time.monotonic()
    yahoo_symbol = YAHOO_SYMBOLS.get(symbol)
    cache_seconds = YAHOO_CACHE_SECONDS if yahoo_symbol else CACHE_SECONDS

    if symbol in _cache:
        if t - _cache[symbol][0] < cache_seconds:
            return dict(_cache[symbol][1])

    source = 'YAHOO_FINANCE' if yahoo_symbol else 'TWELVE_DATA'

    result = {
        'signal': 'WAIT',
        'data_status': 'UNAVAILABLE',
        'source': source
    }

    try:
        bars = []
        now = datetime.now(timezone.utc)

        if yahoo_symbol:

            data = yf.Ticker(yahoo_symbol).history(
                period='5d',
                interval='5m',
                auto_adjust=False,
                timeout=12
            )

            for stamp, row in data.iterrows():

                stamp = stamp.to_pydatetime()

                if stamp.tzinfo is None:
                    continue

                stamp = stamp.astimezone(timezone.utc)
                close = float(row['Close'])

                if close != close or close <= 0:
                    continue

                if stamp + timedelta(minutes=5) <= now:
                    bars.append(
                        SimpleNamespace(
                            date=stamp,
                            close=close
                        )
                    )

        # Other symbols: Twelve Data
        else:

            key = os.getenv('TWELVE_DATA_API_KEY')

            if not key:
                result['data_status'] = 'NO_KEY'
                return result

            url = (
                'https://api.twelvedata.com/time_series?'
                + urlencode({
                    'symbol': SYMBOLS[symbol],
                    'interval': '5min',
                    'outputsize': 100,
                    'timezone': 'UTC',
                    'apikey': key
                })
            )

            with urllib.request.urlopen(url, timeout=12) as r:
                payload = json.load(r)

            if payload.get('status') == 'error':
                result['reason'] = (
                    'Provider error: '
                    + str(payload.get('code', 'unknown'))
                )
            else:
                for row in payload['values']:

                    stamp = datetime.fromisoformat(
                        row['datetime']
                    )

                    if stamp.tzinfo is None:
                        stamp = stamp.replace(tzinfo=timezone.utc)
                    else:
                        stamp = stamp.astimezone(timezone.utc)

                    if stamp + timedelta(minutes=5) <= now:
                        bars.append(
                            SimpleNamespace(
                                date=stamp,
                                close=float(row['close'])
                            )
                        )

        # Technical analysis
        bars.sort(key=lambda b: b.date)
        bars = bars[-100:]

        if bars:
            result.update(analyze(bars))

            result['bar_time'] = bars[-1].date.isoformat()

            age = (
                datetime.now(timezone.utc) - bars[-1].date
            ).total_seconds()

            result['data_status'] = (
                'EXTERNAL' if 0 <= age <= 900 else 'STALE'
            )

        else:
            result.setdefault('reason', 'NO_VALID_BARS')

    except urllib.error.HTTPError as e:
        result['reason'] = f'HTTP_ERROR_{e.code}'

    except Exception as e:
        result['reason'] = type(e).__name__

    # External data must never authorize orders
    result['source'] = source
    result['ai_status'] = 'BLOCK'
    result['order_status'] = 'DISABLED'

    if symbol == 'VIX':
        result['signal'] = 'MONITOR_ONLY'

    _cache[symbol] = (t, dict(result))

    return result
