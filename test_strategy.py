import random
import unittest
from types import SimpleNamespace

from strategy import analyze, ema
from risk import check


class StrategyTests(unittest.TestCase):
    @staticmethod
    def bars(closes):
        return [SimpleNamespace(close=value) for value in closes]

    @staticmethod
    def trend_bars(direction, seed):
        random.seed(seed)
        price = 100.0
        closes = []
        for _ in range(80):
            price *= 1 + direction * 0.00015 + random.gauss(0, 0.0008)
            closes.append(price)
        return StrategyTests.bars(closes)

    def test_short_history_waits(self):
        self.assertEqual(analyze([])['signal'], 'WAIT')
        self.assertEqual(analyze(self.bars([100] * 39))['signal'], 'WAIT')

    def test_flat_market_waits(self):
        result = analyze(self.bars([100] * 60))
        self.assertEqual(result['signal'], 'WAIT')
        self.assertEqual(result['confidence'], 'LOW')

    def test_invalid_data_waits(self):
        self.assertEqual(analyze([SimpleNamespace(close='bad')] * 45)['signal'], 'WAIT')

    def test_ema_compatibility(self):
        self.assertAlmostEqual(ema([10, 11, 12], 2), 11.5555555556)

    def test_bullish_confirmation(self):
        result = analyze(self.trend_bars(1, 14))
        self.assertEqual(result['signal'], 'CALL_WATCH')
        self.assertEqual(result['confidence'], 'HIGH')

    def test_bearish_confirmation(self):
        result = analyze(self.trend_bars(-1, 29))
        self.assertEqual(result['signal'], 'PUT_WATCH')
        self.assertEqual(result['confidence'], 'HIGH')

    def test_diagnostics_are_returned(self):
        result = analyze(self.trend_bars(1, 14))
        for field in ('rsi', 'macd_histogram', 'trend_strength_pct', 'ema12', 'ema26'):
            self.assertIn(field, result)

    def test_existing_risk_limits_unchanged(self):
        config = dict(budget_eur=500, max_trade_eur=50, daily_loss_eur=15, max_trades=3)
        self.assertTrue(check(50, 0, 0, 0, config))
        self.assertFalse(check(51, 0, 0, 0, config))
        self.assertFalse(check(10, -15, 0, 0, config))
        self.assertFalse(check(10, 0, 3, 0, config))


if __name__ == '__main__':
    unittest.main()
