import sqlite3
import math
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from pathlib import Path

NY = ZoneInfo("America/New_York")
DB_PATH = Path(__file__).with_name("simulation.db")
FEE_USD = 1.50


def today():
    return datetime.now(NY).date().isoformat()


def timestamp():
    return datetime.now(timezone.utc).isoformat()


def valid(value):
    try:
        return math.isfinite(float(value)) and float(value) > 0
    except (TypeError, ValueError):
        return False


def connect():
    db = sqlite3.connect(DB_PATH, timeout=10)
    db.row_factory = sqlite3.Row

    db.executescript("""
        CREATE TABLE IF NOT EXISTS sim_trades (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            symbol TEXT NOT NULL,
            contract TEXT NOT NULL,
            direction TEXT NOT NULL,
            entry_time TEXT NOT NULL,
            entry_day TEXT NOT NULL,
            entry_price REAL NOT NULL,
            entry_fx REAL NOT NULL,
            cost_eur REAL NOT NULL,
            exit_time TEXT,
            exit_day TEXT,
            exit_price REAL,
            pnl_eur REAL,
            exit_reason TEXT,
            status TEXT NOT NULL
        );
    """)

    db.commit()
    return db


def quote_valid(quote):
    if quote.get("data_type") not in (1, 3):
        return False

    bid = quote.get("bid")
    ask = quote.get("ask")

    if not valid(bid) or not valid(ask):
        return False

    if ask < bid:
        return False

    try:
        stamp = datetime.fromisoformat(quote["market_time"])

        if stamp.tzinfo is None:
            return False

        age = (
            datetime.now(timezone.utc) - stamp
        ).total_seconds()

        limit = 60 if quote["data_type"] == 1 else 1200

        return 0 <= age <= limit

    except (KeyError, ValueError, TypeError):
        return False


def account(cfg):
    db = connect()

    try:
        realized = db.execute("""
            SELECT COALESCE(SUM(pnl_eur), 0)
            FROM sim_trades
            WHERE status = 'CLOSED'
        """).fetchone()[0]

        invested = db.execute("""
            SELECT COALESCE(SUM(cost_eur), 0)
            FROM sim_trades
            WHERE status = 'OPEN'
        """).fetchone()[0]

        daily_pnl = db.execute("""
            SELECT COALESCE(SUM(pnl_eur), 0)
            FROM sim_trades
            WHERE exit_day = ?
        """, (today(),)).fetchone()[0]

        trades = db.execute("""
            SELECT COUNT(*)
            FROM sim_trades
            WHERE entry_day = ?
        """, (today(),)).fetchone()[0]

        positions = db.execute("""
            SELECT COUNT(*)
            FROM sim_trades
            WHERE status = 'OPEN'
        """).fetchone()[0]

        return {
            "mode": "INTERNAL_SIMULATION",
            "start_budget": cfg["budget_eur"],
            "cash_eur": round(
                cfg["budget_eur"] + realized - invested, 2
            ),
            "invested_eur": round(invested, 2),
            "realized_pnl": round(realized, 2),
            "daily_pnl": round(daily_pnl, 2),
            "trades_today": trades,
            "open_positions": positions
        }

    finally:
        db.close()


def open_position(cfg, symbol, contract, direction, quote, fx):
    if not cfg.get("internal_simulation", False):
        return "SIM_DISABLED"

    if direction not in ("CALL", "PUT"):
        return "INVALID_DIRECTION"

    if not quote_valid(quote):
        return "INVALID_OR_STALE_QUOTE"

    if quote["data_type"] == 3:
        if not cfg.get("allow_delayed_simulation", False):
            return "DELAYED_DATA_BLOCK"

    if not valid(fx):
        return "FX_UNAVAILABLE"

    now = datetime.now(NY)

    if now.weekday() >= 5:
        return "MARKET_CLOSED"

    if not (9, 40) <= (now.hour, now.minute) < (15, 15):
        return "OUTSIDE_ENTRY_WINDOW"

    if Path(__file__).with_name("STOP").exists():
        return "STOP_REQUESTED"

    ask = float(quote["ask"])
    bid = float(quote["bid"])

    spread = (ask - bid) / ask

    if spread > 0.20:
        return "SPREAD_TOO_HIGH"

    cost = (ask * 100 + FEE_USD) / fx
    risk = (ask * 100 + 2 * FEE_USD) / fx

    db = connect()

    try:
        db.execute("BEGIN IMMEDIATE")

        realized = db.execute("""
            SELECT COALESCE(SUM(pnl_eur), 0)
            FROM sim_trades
            WHERE status = 'CLOSED'
        """).fetchone()[0]

        daily_pnl = db.execute("""
            SELECT COALESCE(SUM(pnl_eur), 0)
            FROM sim_trades
            WHERE exit_day = ?
        """, (today(),)).fetchone()[0]

        trades = db.execute("""
            SELECT COUNT(*)
            FROM sim_trades
            WHERE entry_day = ?
        """, (today(),)).fetchone()[0]

        positions = db.execute("""
            SELECT COUNT(*)
            FROM sim_trades
            WHERE status = 'OPEN'
        """).fetchone()[0]

        if positions > 0:
            return "POSITION_LIMIT"

        if trades >= cfg["max_trades"]:
            return "DAILY_TRADE_LIMIT"

        if cost > cfg["budget_eur"] + realized:
            return "INSUFFICIENT_CAPITAL"

        if cost > cfg["max_trade_eur"]:
            return "TRADE_TOO_EXPENSIVE"

        remaining_risk = (
            cfg["daily_loss_eur"] + min(0, daily_pnl)
        )

        if risk > remaining_risk:
            return "DAILY_RISK_LIMIT"

        db.execute("""
            INSERT INTO sim_trades (
                symbol, contract, direction,
                entry_time, entry_day,
                entry_price, entry_fx,
                cost_eur, status
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'OPEN')
        """, (
            symbol,
            contract,
            direction,
            timestamp(),
            today(),
            ask,
            fx,
            cost
        ))

        db.commit()

        return "SIM_POSITION_OPENED"

    finally:
        db.close()


def get_positions():
    db = connect()

    try:
        rows = db.execute("""
            SELECT *
            FROM sim_trades
            WHERE status = 'OPEN'
        """).fetchall()

        return [dict(row) for row in rows]

    finally:
        db.close()


def manage_position(cfg, position_id, quote, fx):
    if not quote_valid(quote):
        return "EXIT_QUOTE_UNAVAILABLE"

    if not valid(fx):
        return "FX_UNAVAILABLE"

    db = connect()

    try:
        db.execute("BEGIN IMMEDIATE")

        pos = db.execute("""
            SELECT *
            FROM sim_trades
            WHERE id = ? AND status = 'OPEN'
        """, (position_id,)).fetchone()

        if not pos:
            return "POSITION_NOT_FOUND"

        bid = float(quote["bid"])

        change = (
            bid / pos["entry_price"] - 1
        ) * 100

        now = datetime.now(NY)

        if now.weekday() >= 5:
            return "MARKET_CLOSED"

        if not (9, 30) <= (now.hour, now.minute) < (16, 0):
            return "MARKET_CLOSED"

        reason = None

        if change <= -cfg.get("stop_loss_pct", 25):
            reason = "STOP_LOSS"

        elif change >= cfg.get("take_profit_pct", 30):
            reason = "TAKE_PROFIT"

        elif (now.hour, now.minute) >= (15, 40):
            reason = "END_OF_DAY"

        if reason is None:
            return "SIM_POSITION_MONITOR"

        proceeds = (bid * 100 - FEE_USD) / fx
        pnl = proceeds - pos["cost_eur"]

        db.execute("""
            UPDATE sim_trades
            SET exit_time = ?,
                exit_day = ?,
                exit_price = ?,
                pnl_eur = ?,
                exit_reason = ?,
                status = 'CLOSED'
            WHERE id = ?
        """, (
            timestamp(),
            today(),
            bid,
            pnl,
            reason,
            position_id
        ))

        db.commit()

        return f"SIM_CLOSED_{reason}: {pnl:.2f} EUR"

    finally:
        db.close()


if __name__ == "__main__":
    import json

    with open("config.json") as f:
        cfg = json.load(f)

    print("OPTION AI - SIMULATION ENGINE")
    print("-----------------------------")

    for key, value in account(cfg).items():
        print(f"{key}: {value}")

    print("-----------------------------")
    print("SIMULATION ENGINE READY")
    print("NO BROKER ORDERS")