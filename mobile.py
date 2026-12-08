"""OPTION AI mobile read/control dashboard. Localhost only; no broker orders."""
import hmac
import json
import sqlite3
from pathlib import Path
from flask import Flask, abort, jsonify, request, send_from_directory
from entry_schedule import entry_block

ROOT = Path(__file__).resolve().parent
TOKEN_FILE = ROOT / ".mobile_token"
if not TOKEN_FILE.exists():
    raise RuntimeError(".mobile_token fehlt. Bitte Mobile_Start.ps1 verwenden.")
TOKEN = TOKEN_FILE.read_text(encoding="ascii").strip()
if len(TOKEN) < 32:
    raise RuntimeError(".mobile_token muss mindestens 32 Zeichen enthalten.")

app = Flask(__name__)

@app.before_request
def authenticate_api():
    if request.path.startswith("/api/"):
        supplied = request.headers.get("Authorization", "")
        if not hmac.compare_digest(supplied, "Bearer " + TOKEN):
            abort(401)

@app.after_request
def no_cache(response):
    if request.path.startswith("/api/") or request.path == "/":
        response.headers["Cache-Control"] = "no-store"
    return response

def read_rows(filename, sql):
    path = ROOT / filename
    if not path.exists():
        return []
    with sqlite3.connect(path, timeout=3) as db:
        db.row_factory = sqlite3.Row
        try:
            return [dict(row) for row in db.execute(sql)]
        except sqlite3.OperationalError as exc:
            if "no such table" in str(exc).lower():
                return []
            raise

@app.get("/")
def home():
    return send_from_directory(ROOT, "index.html")

@app.get("/manifest.webmanifest")
def manifest():
    return send_from_directory(ROOT, "manifest.webmanifest", mimetype="application/manifest+json")

@app.get("/sw.js")
def service_worker():
    return send_from_directory(ROOT, "sw.js", mimetype="application/javascript")

@app.get("/icons/<name>")
def icons(name):
    return send_from_directory(ROOT / "icons", name)

@app.get("/api/state")
def state():
    cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    trades = read_rows("beta_trades.db", "SELECT * FROM trades ORDER BY id DESC")
    realized = sum((trade.get("pnl") or 0) for trade in trades)
    open_trades = [trade for trade in trades if not trade.get("closed")]
    cash = cfg["budget_eur"] + realized - sum((trade.get("cost") or 0) for trade in open_trades)
    signals = read_rows(
        "signals.db",
        "SELECT time,symbol,data FROM signals WHERE rowid IN "
        "(SELECT MAX(rowid) FROM signals GROUP BY symbol) ORDER BY symbol"
    )
    parsed_signals = []
    for item in signals:
        if item['symbol'] not in cfg['symbols']:
            continue
        try:
            parsed_signals.append({"time": item["time"], "symbol": item["symbol"], **json.loads(item["data"])})
        except (TypeError, ValueError):
            continue
    keys = ("budget_eur", "daily_loss_eur", "max_trade_eur", "max_trades", "stop_loss_pct", "take_profit_pct")
    return jsonify(
        running=None,  # Agentprozess wird bewusst nicht vom Mobilserver gestartet/verwaltet.
        paused=entry_block(ROOT) is not None,
        cash=round(cash, 2), pnl=round(realized, 2), trades=trades[:100],
        signals=parsed_signals, limits={key: cfg[key] for key in keys if key in cfg},
        broker_orders_enabled=False, simulation_only=True,
    )

@app.post("/api/control")
def control():
    body = request.get_json(silent=True) or {}
    action = body.get("action")
    pause_file = ROOT / "PAUSE_ENTRIES"
    if action == "pause":
        pause_file.touch(exist_ok=True)
    elif action == "start":
        # Removes only the entry pause marker; does not start or restart the agent.
        pause_file.unlink(missing_ok=True)
    else:
        abort(400)
    return jsonify(ok=True, paused=entry_block(ROOT) is not None,
                   simulation_only=True, broker_orders_enabled=False)

if __name__ == "__main__":
    app.run(host="127.0.0.1", port=8766, debug=False, threaded=True)
