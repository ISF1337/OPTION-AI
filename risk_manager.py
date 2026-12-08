import json
import math
import sqlite3
import uuid

from pathlib import Path
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")
BASE = Path(__file__).resolve().parent
DB_PATH = BASE / "risk_manager.db"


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
    db = sqlite3.connect(DB_PATH, timeout=15)
    db.row_factory = sqlite3.Row

    db.executescript("""
        CREATE TABLE IF NOT EXISTS risk_trades (
            id TEXT PRIMARY KEY,
            day TEXT NOT NULL,
            created_at TEXT NOT NULL,
            mode TEXT NOT NULL,
            symbol TEXT NOT NULL,
            contract TEXT NOT NULL,
            cost_eur REAL NOT NULL,
            risk_eur REAL NOT NULL,
            status TEXT NOT NULL,
            pnl_eur REAL,
            closed_at TEXT,
            closed_day TEXT
        );
    """)

    db.commit()
    return db


def calculate(db, cfg):
    realized = db.execute("""
        SELECT COALESCE(SUM(pnl_eur), 0)
        FROM risk_trades
        WHERE status = 'CLOSED'
    """).fetchone()[0]

    daily_pnl = db.execute("""
        SELECT COALESCE(SUM(pnl_eur), 0)
        FROM risk_trades
        WHERE status = 'CLOSED'
        AND closed_day = ?
    """, (today(),)).fetchone()[0]

    reserved = db.execute("""
        SELECT COALESCE(SUM(cost_eur), 0)
        FROM risk_trades
        WHERE status IN (
            'RESERVED', 'OPEN', 'UNKNOWN'
        )
    """).fetchone()[0]

    active_risk = db.execute("""
        SELECT COALESCE(SUM(risk_eur), 0)
        FROM risk_trades
        WHERE status IN (
            'RESERVED', 'OPEN', 'UNKNOWN'
        )
    """).fetchone()[0]

    active = db.execute("""
        SELECT COUNT(*)
        FROM risk_trades
        WHERE status IN (
            'RESERVED', 'OPEN', 'UNKNOWN'
        )
    """).fetchone()[0]

    trades = db.execute("""
        SELECT COUNT(*)
        FROM risk_trades
        WHERE day = ?
    """, (today(),)).fetchone()[0]

    cash = (
        cfg["budget_eur"]
        + realized
        - reserved
    )

    remaining_risk = max(
        0,
        cfg["daily_loss_eur"]
        + min(0, daily_pnl)
        - active_risk
    )

    return {
        "budget_eur": cfg["budget_eur"],
        "cash_eur": round(cash, 2),
        "reserved_eur": round(reserved, 2),
        "realized_pnl": round(realized, 2),
        "daily_pnl": round(daily_pnl, 2),
        "remaining_risk_eur": remaining_risk,
        "active_positions": active,
        "trades_today": trades
    }


def account(cfg):
    db = connect()

    try:
        return calculate(db, cfg)
    finally:
        db.close()


def check(cfg, state, cost, risk):
    if (BASE / "STOP").exists():
        return "STOP_REQUESTED"

    if not valid(cost) or not valid(risk):
        return "INVALID_COST"

    if risk < cost:
        return "INVALID_RISK"

    if state["active_positions"] >= 1:
        return "POSITION_LIMIT"

    if state["trades_today"] >= cfg["max_trades"]:
        return "DAILY_TRADE_LIMIT"

    if cost > cfg["max_trade_eur"]:
        return "MAX_TRADE_LIMIT"

    if cost > state["cash_eur"]:
        return "INSUFFICIENT_CAPITAL"

    if risk > state["remaining_risk_eur"]:
        return "DAILY_RISK_LIMIT"

    return "RISK_OK"


def reserve(cfg, mode, symbol, contract, cost, risk):
    if mode not in (
        "IBKR_PAPER",
        "INTERNAL_SIMULATION"
    ):
        return {
            "status": "INVALID_MODE"
        }

    if symbol not in ("SPY", "QQQ", "GLD"):
        return {
            "status": "INVALID_SYMBOL"
        }

    db = connect()

    try:
        db.execute("BEGIN IMMEDIATE")

        state = calculate(db, cfg)
        status = check(cfg, state, cost, risk)

        if status != "RISK_OK":
            return {
                "status": status
            }

        trade_id = uuid.uuid4().hex

        db.execute("""
            INSERT INTO risk_trades (
                id,
                day,
                created_at,
                mode,
                symbol,
                contract,
                cost_eur,
                risk_eur,
                status
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'RESERVED')
        """, (
            trade_id,
            today(),
            timestamp(),
            mode,
            symbol,
            contract,
            float(cost),
            float(risk)
        ))

        db.commit()

        return {
            "status": "RESERVED",
            "trade_id": trade_id
        }

    finally:
        db.close()


def change_status(trade_id, old_status, new_status):
    db = connect()

    try:
        cursor = db.execute("""
            UPDATE risk_trades
            SET status = ?
            WHERE id = ?
            AND status = ?
        """, (
            new_status,
            trade_id,
            old_status
        ))

        db.commit()

        return cursor.rowcount == 1

    finally:
        db.close()


def confirm_open(trade_id):
    return change_status(
        trade_id,
        "RESERVED",
        "OPEN"
    )


def cancel_reservation(trade_id):
    return change_status(
        trade_id,
        "RESERVED",
        "CANCELLED"
    )


def mark_unknown(trade_id):
    return change_status(
        trade_id,
        "RESERVED",
        "UNKNOWN"
    )


def close_trade(trade_id, pnl_eur):
    try:
        pnl_eur = float(pnl_eur)

        if not math.isfinite(pnl_eur):
            return False

    except (TypeError, ValueError):
        return False

    db = connect()

    try:
        cursor = db.execute("""
            UPDATE risk_trades
            SET status = 'CLOSED',
                pnl_eur = ?,
                closed_at = ?,
                closed_day = ?
            WHERE id = ?
            AND status = 'OPEN'
        """, (
            pnl_eur,
            timestamp(),
            today(),
            trade_id
        ))

        db.commit()

        return cursor.rowcount == 1

    finally:
        db.close()


def active_trades():
    db = connect()

    try:
        rows = db.execute("""
            SELECT *
            FROM risk_trades
            WHERE status IN (
                'RESERVED', 'OPEN', 'UNKNOWN'
            )
        """).fetchall()

        return [dict(row) for row in rows]

    finally:
        db.close()


if __name__ == "__main__":

    with open(BASE / "config.json") as f:
        cfg = json.load(f)

    state = account(cfg)

    print("OPTION AI - RISK MANAGER")
    print("--------------------------------")

    for key, value in state.items():
        print(f"{key}: {value}")

    print("--------------------------------")
    print("RISK MANAGER READY")
    print("NO BROKER ORDERS")