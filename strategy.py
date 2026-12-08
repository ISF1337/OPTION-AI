"""Conservative close-price strategy for 5-minute bars.

Uses only close prices because the current external-data adapter supplies
close-only bars. Signals are watch signals, never trade instructions.
"""
from statistics import mean


def _ema_series(values, period):
    if not values:
        return []
    alpha = 2.0 / (period + 1.0)
    current = float(values[0])
    output = [current]
    for value in values[1:]:
        current += (float(value) - current) * alpha
        output.append(current)
    return output


def ema(values, period):
    """Return the latest EMA value (kept for compatibility)."""
    series = _ema_series(values, period)
    return series[-1] if series else 0.0


def _rsi_wilder(closes, period=14):
    changes = [b - a for a, b in zip(closes, closes[1:])]
    if len(changes) < period:
        return 50.0

    gains = [max(change, 0.0) for change in changes]
    losses = [max(-change, 0.0) for change in changes]
    avg_gain = mean(gains[:period])
    avg_loss = mean(losses[:period])

    for gain, loss in zip(gains[period:], losses[period:]):
        avg_gain = ((period - 1) * avg_gain + gain) / period
        avg_loss = ((period - 1) * avg_loss + loss) / period

    if avg_loss == 0:
        return 100.0 if avg_gain else 50.0
    relative_strength = avg_gain / avg_loss
    return 100.0 - 100.0 / (1.0 + relative_strength)


def analyze(bars):
    """Analyze bars and return CALL_WATCH, PUT_WATCH or WAIT.

    Confirmation requires aligned EMA trend, RSI momentum, MACD histogram
    direction and price position. Thresholds intentionally favor selectivity.
    """
    try:
        closes = [float(bar.close) for bar in bars]
    except (AttributeError, TypeError, ValueError):
        return {'signal': 'WAIT', 'reason': 'Invalid price data'}

    if len(closes) < 40:
        return {'signal': 'WAIT', 'reason': 'Insufficient data', 'bars': len(closes)}
    if any(not (price > 0 and price < float('inf')) for price in closes):
        return {'signal': 'WAIT', 'reason': 'Invalid price data'}

    fast_series = _ema_series(closes, 12)
    slow_series = _ema_series(closes, 26)
    macd_series = [fast - slow for fast, slow in zip(fast_series, slow_series)]
    macd_signal = _ema_series(macd_series, 9)
    histogram = [line - signal for line, signal in zip(macd_series, macd_signal)]

    fast = fast_series[-1]
    slow = slow_series[-1]
    rsi = _rsi_wilder(closes, 14)
    last = closes[-1]
    hist_now = histogram[-1]
    hist_prev = histogram[-2]
    trend_strength_pct = ((fast - slow) / last) * 100.0

    # Require the EMA trend to have held for the last three completed bars.
    bullish_trend = all(fast_series[-i] > slow_series[-i] for i in (1, 2, 3))
    bearish_trend = all(fast_series[-i] < slow_series[-i] for i in (1, 2, 3))

    call_ok = (
        bullish_trend
        and trend_strength_pct >= 0.015
        and 52.0 <= rsi <= 68.0
        and hist_now > 0
        and hist_now > hist_prev
        and last > fast
    )
    put_ok = (
        bearish_trend
        and trend_strength_pct <= -0.015
        and 32.0 <= rsi <= 48.0
        and hist_now < 0
        and hist_now < hist_prev
        and last < fast
    )

    if call_ok:
        signal = 'CALL_WATCH'
        reason = 'Confirmed bullish trend and momentum'
        confidence = 'HIGH'
    elif put_ok:
        signal = 'PUT_WATCH'
        reason = 'Confirmed bearish trend and momentum'
        confidence = 'HIGH'
    else:
        signal = 'WAIT'
        reason = 'Trend or momentum confirmation missing'
        confidence = 'LOW'

    return {
        'signal': signal,
        'reason': reason,
        'confidence': confidence,
        'rsi': round(rsi, 2),
        'ema12': round(fast, 4),
        'ema26': round(slow, 4),
        'macd': round(macd_series[-1], 6),
        'macd_histogram': round(hist_now, 6),
        'trend_strength_pct': round(trend_strength_pct, 4),
        'last': last,
        'bars': len(closes),
    }
