import math
import time
import json
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from ib_async import IB, Stock, Option
import yfinance as yf

NY = ZoneInfo("America/New_York")

FEE_USD = 1.50
MAX_SPREAD = 0.20
MAX_CONTRACTS = 24

_fx_cache = None
_chain_cache = {}


def valid(value):
    try:
        return math.isfinite(float(value)) and float(value) > 0
    except (TypeError, ValueError):
        return False


def get_fx():
    global _fx_cache

    now = time.monotonic()

    if _fx_cache is not None:
        if now - _fx_cache[0] < 300:
            return _fx_cache[1]

    try:
        data = yf.Ticker("EURUSD=X").history(
            period="5d",
            interval="5m",
            auto_adjust=False,
            timeout=10
        )

        prices = data["Close"].dropna()

        if prices.empty:
            return None

        price = float(prices.iloc[-1])
        stamp = prices.index[-1].to_pydatetime()

        if stamp.tzinfo is None:
            return None

        age = (
            datetime.now(timezone.utc) - stamp
        ).total_seconds()

        if not valid(price) or not 0 <= age <= 1800:
            return None

        _fx_cache = (now, price)

        return price

    except Exception:
        return None


def get_chain(ib, stock):
    key = stock.symbol
    now = time.monotonic()

    if key in _chain_cache:
        stamp, chain = _chain_cache[key]

        if now - stamp < 900:
            return chain

    chains = ib.reqSecDefOptParams(
        stock.symbol,
        "",
        stock.secType,
        stock.conId
    )

    for chain in chains:
        if (
            chain.exchange == "SMART"
            and chain.multiplier == "100"
            and chain.tradingClass == stock.symbol
        ):
            _chain_cache[key] = (now, chain)
            return chain

    return None


def get_quote(ib, contract, data_type=3):
    ib.reqMarketDataType(data_type)

    ticker = ib.reqMktData(
        contract, "", False, False
    )

    try:
        ib.sleep(3)

        if not valid(ticker.bid):
            return None

        if not valid(ticker.ask):
            return None

        bid = float(ticker.bid)
        ask = float(ticker.ask)

        if ask < bid:
            return None

        return {
            "bid": bid,
            "ask": ask,
            "data_type": ticker.marketDataType,
            "spread": (ask - bid) / ask,
            "received_at": datetime.now(
                timezone.utc
            ).isoformat(),
            "market_time": None,
            "execution_verified": False
        }

    finally:
        ib.cancelMktData(contract)


def scan(ib, cfg, symbol, signal, last, fx):

    if symbol not in ("SPY", "QQQ", "GLD"):
        return {
            "status": "MONITOR_ONLY",
            "candidates": []
        }

    if signal not in ("CALL_WATCH", "PUT_WATCH"):
        return {
            "status": "NO_SIGNAL",
            "candidates": []
        }

    if not valid(last) or not valid(fx):
        return {
            "status": "PRICE_OR_FX_UNAVAILABLE",
            "candidates": []
        }

    stock = Stock(symbol, "SMART", "USD")

    if not ib.qualifyContracts(stock):
        return {
            "status": "STOCK_UNAVAILABLE",
            "candidates": []
        }

    chain = get_chain(ib, stock)

    if chain is None:
        return {
            "status": "NO_OPTION_CHAIN",
            "candidates": []
        }

    today = datetime.now(NY).date()

    min_expiry = (
        today + timedelta(days=2)
    ).strftime("%Y%m%d")

    max_expiry = (
        today + timedelta(days=14)
    ).strftime("%Y%m%d")

    expirations = sorted(
        expiry for expiry in chain.expirations
        if min_expiry <= expiry <= max_expiry
    )[:3]

    right = "C" if signal == "CALL_WATCH" else "P"

    if right == "C":
        strikes = sorted(
            s for s in chain.strikes
            if last <= s <= last * 1.05
        )
    else:
        strikes = sorted(
            (
                s for s in chain.strikes
                if last * 0.95 <= s <= last
            ),
            reverse=True
        )

    candidates = []
    checked = 0

    cap = min(
        cfg["max_trade_eur"],
        cfg["daily_loss_eur"],
        cfg["budget_eur"]
    )

    try:
        for expiry in expirations:

            for strike in strikes[:8]:

                if checked >= MAX_CONTRACTS:
                    break

                checked += 1

                contract = Option(
                    symbol,
                    expiry,
                    strike,
                    right,
                    "SMART",
                    multiplier="100",
                    currency="USD",
                    tradingClass=chain.tradingClass
                )

                try:
                    if not ib.qualifyContracts(contract):
                        continue

                    quote = get_quote(ib, contract, 3)

                    if quote is None:
                        continue

                    if quote["data_type"] not in (1, 3):
                        continue

                    if quote["spread"] > MAX_SPREAD:
                        continue

                    cost = (
                        quote["ask"] * 100 + FEE_USD
                    ) / fx

                    risk = (
                        quote["ask"] * 100 + 2 * FEE_USD
                    ) / fx

                    if risk > cap:
                        continue

                    candidates.append({
                        "symbol": symbol,
                        "contract": contract.localSymbol,
                        "conid": contract.conId,
                        "expiry": expiry,
                        "strike": strike,
                        "direction": (
                            "CALL" if right == "C" else "PUT"
                        ),
                        "bid": quote["bid"],
                        "ask": quote["ask"],
                        "spread_pct": round(
                            quote["spread"] * 100, 2
                        ),
                        "cost_eur": round(cost, 2),
                        "risk_eur": round(risk, 2),
                        "data_type": quote["data_type"],
                        "quote": quote,
                        "status": "OBSERVATION_ONLY"
                    })

                except Exception as exc:
                    print(
                        "SCAN WARNING:",
                        symbol,
                        strike,
                        type(exc).__name__
                    )

            if checked >= MAX_CONTRACTS:
                break

    finally:
        ib.reqMarketDataType(1)

    candidates.sort(
        key=lambda item: (
            item["spread_pct"],
            item["cost_eur"]
        )
    )

    return {
        "status": (
            "CANDIDATES_FOUND"
            if candidates
            else "NO_AFFORDABLE_VALID_OPTIONS"
        ),
        "checked": checked,
        "candidates": candidates
    }


if __name__ == "__main__":

    with open("config.json") as f:
        cfg = json.load(f)

    print("OPTION AI - OPTION SCANNER")
    print("-----------------------------")

    ib = IB()

    try:
        ib.connect(
            "127.0.0.1",
            4002,
            clientId=42,
            readonly=True,
            timeout=15
        )

        if (
            not cfg["paper_account"].startswith("DU")
            or ib.managedAccounts() != [
                cfg["paper_account"]
            ]
        ):
            raise RuntimeError(
                "Paper account verification failed"
            )

        print("PAPER CONNECTION OK")

        stock = Stock("SPY", "SMART", "USD")

        ib.qualifyContracts(stock)

        chain = get_chain(ib, stock)

        if chain is not None:
            print("OPTION CHAIN OK")
            print("EXPIRATIONS:", len(chain.expirations))
            print("STRIKES:", len(chain.strikes))
        else:
            print("OPTION CHAIN UNAVAILABLE")

        fx = get_fx()

        print("CURRENT EUR/USD:", fx)

        print("-----------------------------")
        print("OPTION SCANNER READY")
        print("NO BROKER ORDERS")

    finally:
        ib.disconnect()