"""Vontobel public product data for internal Turbo simulation."""

import json
import math
import re
from datetime import datetime, timezone
from urllib.parse import urlencode
from urllib.request import Request, urlopen

PRODUCTS = 'https://markets.vontobel.com/de-de/produkte/hebel/turbo-optionsscheine-open-end'
UNDERLYINGS = {
    'SPX': (70, 'S&P 500® Index'),
    'NDX': (65, 'Nasdaq-100 Index®'),
    'XAUUSD': (244, 'Gold (Troy Ounce)'),
    'ANT': (8008039004, 'Anthropic PBC'),
    'NVDA': (223, 'NVIDIA Corp.'),
    'AMD': (93, 'Advanced Micro Devices Inc.'),
}
DIRECTIONS = {'CALL_WATCH': 1, 'PUT_WATCH': 2}
MAX_LEVERAGE = 70
_NEXT_DATA = re.compile(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.S)
_ISIN = re.compile(r'[A-Z]{2}[A-Z0-9]{9}[0-9]')


def page_data(url):
    request = Request(url, headers={'User-Agent': 'OPTION AI local simulator'})
    with urlopen(request, timeout=8) as response:
        body = response.read(2_000_000).decode('utf-8')
    match = _NEXT_DATA.search(body)
    if not match:
        raise ValueError('Product data missing')
    return json.loads(match[1])['props']['pageProps']['additionalData']


def positive(value):
    return type(value) in (float, int) and math.isfinite(value) and value > 0


def current_quote(price, now):
    try:
        stamp = datetime.fromisoformat(price['latestTimestamp'])
        return (price.get('currency') == 'EUR' and not price.get('isPercentPrice')
                and 0 <= (now - stamp).total_seconds() <= 120)
    except (KeyError, TypeError, ValueError):
        return False


def candidates(symbol, direction, budget, min_leverage=None):
    identifier, name = UNDERLYINGS[symbol]
    query = urlencode({
        'u': identifier, 'direction': direction,
        'leverage': (f'min-{min_leverage}_max-{MAX_LEVERAGE}' if min_leverage is not None
                     else f'max-{MAX_LEVERAGE}'),
        'ask': f'max-{budget:.2f}',
    })
    rows = page_data(f'{PRODUCTS}?{query}')['productSearchData']['items']
    now = datetime.now(timezone.utc)
    matches = []
    for row in rows:
        price = row.get('price') or {}
        bid, ask = price.get('bid'), price.get('ask')
        leverage = row.get('leverage')
        isin = row.get('isin', '')
        if (row.get('productType') == 5 and row.get('direction') == direction
                and [item.get('name') for item in row.get('underlyings', [])] == [name]
                and _ISIN.fullmatch(isin) and positive(row.get('knockOut'))
                and positive(leverage) and leverage <= MAX_LEVERAGE
                and current_quote(price, now) and positive(bid) and positive(ask)
                and bid <= ask <= budget and (ask - bid) / ask <= 0.10):
            matches.append(((ask - bid) / ask, leverage, isin))
    if not matches and symbol == 'XAUUSD' and direction == 1 and min_leverage is None:
        # The default long results start at the lowest leverage and can all exceed the budget.
        return candidates(symbol, direction, budget, min_leverage=5)
    return [isin for _, _, isin in sorted(matches)]


def product(isin, symbol):
    if not _ISIN.fullmatch(isin):
        raise ValueError('Invalid Turbo ISIN')
    detail = page_data(f'{PRODUCTS}/{isin}')
    data = detail['data']
    if (data.get('isin') != isin or data.get('productType') != 5
            or data.get('name') != UNDERLYINGS[symbol][1]
            or not data.get('isVontobelIssued')):
        raise ValueError('Unexpected Turbo product')
    price = detail['price']
    leverage = next(
        (item['leverage'] for item in (detail.get('primaryFeatures') or [])
         if item.get('$type') == 'ProductFeatureLeverageDto'), None
    )
    if leverage is None:
        leverage = next((item['value']['ratio'] for item in detail['keyFigures']
                         if item.get('name') == 7), None)
    trading_hours = detail['tradingHours']
    data = {**data, 'issuer_trading_hours': {
        'start': trading_hours.get('tradingStartTime'),
        'end': trading_hours.get('tradingEndTime'),
    }}
    return data, price, leverage, trading_hours.get('isOpen', False)
