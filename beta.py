"""Read-only IBKR, internal experimental fills only. No broker order API."""
import math, time, sqlite3, logging
from contextlib import closing
from datetime import datetime, timezone, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
from ib_async import Contract
from option_scanner import get_fx
import pandas_market_calendars as mcal
import turbo
from entry_schedule import entry_block
from market_snapshot import position_value
ROOT=Path(__file__).resolve().parent
NY=ZoneInfo('America/New_York')
CAL=mcal.get_calendar('NYSE')
last_scan={}
TURBO_FEE_PER_ORDER_EUR = 1.0
LEGACY_TURBO_EXIT_FEE_EUR = 1.5
DEFAULT_MAX_ROUND_TRIP_COST_PCT = 10.0

def loss_streak(db):
    day=datetime.now(NY).date().isoformat()
    count=0
    for row in db.execute('SELECT pnl FROM trades WHERE exit_day=? AND closed IS NOT NULL ORDER BY closed DESC,id DESC',(day,)):
        if row[0] is None or row[0]>=0: break
        count+=1
    return count

def net_return(bid,fx,cost):
    return (max(0,bid*100-1.5)/fx-cost)/cost

def entry_quality(bid,ask):
    return ask>0 and 0<bid<=ask and (ask-bid)/ask<=.10 and 3/(ask*100)<=.15


def session():
    now=datetime.now(timezone.utc)
    day=now.astimezone(NY).date()
    s=CAL.schedule(start_date=day,end_date=day)
    if s.empty: return False,False,False
    a,b=s.iloc[0]['market_open'],s.iloc[0]['market_close']
    return a<=now<b, a+timedelta(minutes=10)<=now<b-timedelta(minutes=60), now>=b-timedelta(minutes=35)

def quote(ib,c):
    # Fresh subscription receipt is not an exchange timestamp. Only model fills.
    ib.reqMarketDataType(3)
    t=ib.reqMktData(c,'',False,False)
    try:
        ib.sleep(4)
        bid,ask=float(t.bid),float(t.ask)
        if t.marketDataType not in (1,3) or not all(math.isfinite(x) and x>0 for x in (bid,ask)) or ask<bid: return None
        if not t.time or not 0<=(datetime.now(timezone.utc)-t.time).total_seconds()<=10: return None
        return bid,ask,t.marketDataType
    finally:
        ib.cancelMktData(c); ib.reqMarketDataType(1)

def dbopen():
    db=sqlite3.connect(ROOT/'beta_trades.db',timeout=10)
    db.row_factory=sqlite3.Row
    db.execute('CREATE TABLE IF NOT EXISTS trades(id INTEGER PRIMARY KEY, day TEXT, symbol TEXT, conid INTEGER, contract TEXT, expiry TEXT, entry REAL, cost REAL, risk REAL, opened TEXT, closed TEXT, exit_day TEXT, pnl REAL, reason TEXT, data_type INTEGER)')
    columns = {row[1] for row in db.execute('PRAGMA table_info(trades)')}
    for name in ('exit_bid','exit_fx','entry_fx','entry_bid','peak_return','mark_return',
                 'turbo_quantity','turbo_leverage','turbo_fee_per_order'):
        if name not in columns:
            db.execute(f'ALTER TABLE trades ADD COLUMN {name} REAL')
    if 'marked_at' not in columns:
        db.execute('ALTER TABLE trades ADD COLUMN marked_at TEXT')
    db.execute('CREATE TABLE IF NOT EXISTS equity_samples (observed_at INTEGER PRIMARY KEY, equity REAL NOT NULL)')
    db.commit(); return db

def state(db,cfg):
    day=datetime.now(NY).date().isoformat()
    pnl=db.execute('SELECT COALESCE(SUM(pnl),0) FROM trades').fetchone()[0]
    loss=db.execute('SELECT COALESCE(SUM(MIN(pnl,0)),0) FROM trades WHERE exit_day=?',(day,)).fetchone()[0]
    n=db.execute('SELECT COUNT(*) FROM trades WHERE day=?',(day,)).fetchone()[0]
    p=db.execute('SELECT * FROM trades WHERE closed IS NULL').fetchone()
    return cfg['budget_eur']+pnl-(p['cost'] if p else 0),max(0,cfg['daily_loss_eur']+loss-(p['risk'] if p else 0)),n,p,pnl

def verified(ib,cfg):
    return ib.isConnected() and cfg['paper_account'].startswith('DU') and ib.managedAccounts()==[cfg['paper_account']]

def manage(ib,cfg):
    with closing(dbopen()) as db, db:
        cash,risk,n,p,pnl=state(db,cfg)
        logging.info('SIM ACCOUNT cash=%.2f realized=%.2f trades=%s open=%s',cash,pnl,n,bool(p))
        if not p: return
        if p['turbo_quantity'] is not None:
            manage_turbo(db, cfg, p)
            return
        if p['expiry'] < datetime.now(NY).strftime('%Y%m%d'):
            logging.warning('EXPIRED POSITION: manual settlement review required; entries blocked'); return
        opened,_,end=session()
        if not opened or not verified(ib,cfg): return
        fx=get_fx()
        if not fx:
            logging.warning('POSITION MONITOR: FX unavailable; exit pending')
            return
        c=Contract(conId=p['conid'],secType='OPT',exchange='SMART',currency='USD')
        if not ib.qualifyContracts(c): return
        q=quote(ib,c)
        if not q:
            logging.warning('POSITION MONITOR: quote unavailable; exit pending')
            return
        bid=q[0]; change=net_return(bid,fx,p['cost'])
        peak=max(p['peak_return'] if p['peak_return'] is not None else change,change)
        db.execute('UPDATE trades SET peak_return=?,mark_return=?,marked_at=? WHERE id=?',
                   (peak,change,datetime.now(timezone.utc).isoformat(),p['id']))
        logging.info('SIM MARK %s net=%.2f%% peak=%.2f%%',p['contract'],change*100,peak*100)
        reason='STOP_LOSS' if change<=-cfg['stop_loss_pct']/100 else 'TAKE_PROFIT' if change>=cfg['take_profit_pct']/100 else 'END_OF_DAY' if end else 'TRAILING_STOP' if peak>=.20 and change<=peak-.10 else 'BREAK_EVEN' if peak>=.15 and change<=0 else None
        if reason:
            pnl=max(0,bid*100-1.5)/fx-p['cost']
            db.execute('UPDATE trades SET closed=?,exit_day=?,pnl=?,reason=?,exit_bid=?,exit_fx=? WHERE id=? AND closed IS NULL',(datetime.now(timezone.utc).isoformat(),datetime.now(NY).date().isoformat(),pnl,reason,bid,fx,p['id']))
            logging.info('SIM CLOSED %s %s %.2f EUR',p['contract'],reason,pnl)


def manage_turbo(db, cfg, position):
    now = datetime.now(timezone.utc)
    data, price, _, trading = turbo.product(position['contract'], position['symbol'])
    if not data.get('isActive'):
        logging.warning('SIM TURBO %s inactive; settlement pending', position['contract'])
        return
    bid = price.get('bid')
    if not trading or not turbo.current_quote(price, now) or not turbo.positive(bid):
        return
    exit_fee = position['turbo_fee_per_order']
    if exit_fee is None:
        exit_fee = LEGACY_TURBO_EXIT_FEE_EUR
    proceeds = max(0, bid * position['turbo_quantity'] - exit_fee)
    pnl = proceeds - position['cost']
    change = pnl / position['cost']
    peak = max(position['peak_return'] if position['peak_return'] is not None else change, change)
    db.execute('UPDATE trades SET peak_return=?, mark_return=?, marked_at=? WHERE id=?',
               (peak, change, price['latestTimestamp'], position['id']))
    trailing_floor = max(peak - .10, peak / 2) if peak > 0 else None
    reason = (
        'STOP_LOSS' if change <= -cfg['stop_loss_pct'] / 100 else
        'TAKE_PROFIT' if change >= cfg['take_profit_pct'] / 100 else
        'TRAILING_STOP' if trailing_floor is not None and change <= trailing_floor else None
    )
    if reason:
        db.execute(
            'UPDATE trades SET closed=?, exit_day=?, pnl=?, reason=?, exit_bid=?, exit_fx=1 '
            'WHERE id=? AND closed IS NULL',
            (now.isoformat(), now.astimezone(NY).date().isoformat(),
             pnl, reason, bid, position['id']))
        logging.info('SIM TURBO CLOSED %s %s %.2f EUR', position['contract'], reason, pnl)

def entry_products(symbol, candidates):
    unconfirmed_gold = []
    for isin in candidates[:5]:
        try:
            data, price, leverage, trading = turbo.product(isin, symbol)
        except (OSError, KeyError, TypeError, ValueError):
            logging.warning('Turbo product details unavailable for %s', isin)
            continue
        product = (isin, data, price, leverage, trading)
        if data.get('isTradeRepublic') is True:
            yield product
        elif symbol == 'XAUUSD':
            unconfirmed_gold.append(product)
    yield from unconfirmed_gold


def enter(cfg, symbol, result):
    if symbol not in turbo.UNDERLYINGS:
        return 'MONITOR_ONLY'
    direction = turbo.DIRECTIONS.get(result.get('signal'))
    if direction is None:
        return 'WAIT'
    blocked = entry_block(ROOT)
    if blocked:
        return blocked
    if result.get('data_status') not in ('LIVE', 'EXTERNAL'):
        return 'DATA_BLOCK'
    if result.get('ai_status') != 'ALLOW' and not (
        result.get('analysis_mode') == 'TECHNICAL_ONLY' and cfg.get('technical_fallback')
    ):
        return 'AI_BLOCK'
    if time.monotonic() - last_scan.get(symbol, -1e9) < 60:
        return 'SCAN_COOLDOWN'
    last_scan[symbol] = time.monotonic()

    from simulation import get_positions
    from risk_manager import active_trades
    if get_positions() or active_trades():
        return 'LEGACY_POSITION_BLOCK'

    with closing(dbopen()) as db, db:
        cash, risk, count, position, _ = state(db, cfg)
        if position or count >= cfg['max_trades'] or loss_streak(db) >= 3:
            return 'RISK_BLOCK'
    fee = TURBO_FEE_PER_ORDER_EUR
    round_trip_fees = 2 * fee
    max_cost_pct = cfg.get('max_turbo_round_trip_cost_pct', DEFAULT_MAX_ROUND_TRIP_COST_PCT)
    budget = min(cash, risk, cfg['max_trade_eur'])
    if budget <= round_trip_fees:
        return 'RISK_BLOCK'

    try:
        candidates = turbo.candidates(symbol, direction, budget - round_trip_fees)
    except (OSError, KeyError, TypeError, ValueError):
        logging.warning('Turbo product list unavailable for %s', symbol)
        return 'TURBO_FEED_UNAVAILABLE'

    cost_blocked = False
    for isin, data, price, leverage, trading in entry_products(symbol, candidates):
        tr_confirmed = data.get('isTradeRepublic') is True
        bid, ask = price.get('bid'), price.get('ask')
        now = datetime.now(timezone.utc)
        quote_ready = (trading and turbo.current_quote(price, now) and turbo.positive(ask)
                       and turbo.positive(bid) and bid <= ask)
        checked = result.get('issuer_check')
        if not checked or quote_ready or trading and not checked['trading']:
            result['issuer_check'] = {
                'checked_at': now.isoformat(), 'trading': trading,
                'quote_ready': quote_ready, 'isin': isin, 'trade_republic_confirmed': tr_confirmed,
                **data.get('issuer_trading_hours', {}),
            }
        if (not trading or not data.get('isActive')
                or data.get('direction') != direction or not turbo.positive(data.get('knockOut'))
                or not turbo.positive(leverage) or leverage > turbo.MAX_LEVERAGE
                or not quote_ready or (ask - bid) / ask > .10):
            continue
        try:
            age = (now - datetime.fromisoformat(result['bar_time'])).total_seconds()
        except (KeyError, TypeError, ValueError):
            return 'STALE'
        if not 0 <= age <= 900:
            return 'STALE'

        day = now.astimezone(NY).date().isoformat()
        with closing(dbopen()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            cash, risk, count, position, _ = state(db, cfg)
            blocked = entry_block(ROOT)
            if blocked:
                return blocked
            if position or count >= cfg['max_trades'] or loss_streak(db) >= 3:
                return 'RECHECK_BLOCK'
            quantity = math.floor((min(cash, risk, cfg['max_trade_eur']) - round_trip_fees) / ask)
            if quantity < 1:
                continue
            notional = quantity * ask
            spread_cost = quantity * (ask - bid)
            total_cost = spread_cost + round_trip_fees
            cost_pct = 100 * total_cost / notional
            if cost_pct > max_cost_pct and not math.isclose(cost_pct, max_cost_pct, rel_tol=1e-12):
                cost_blocked = True
                logging.info('SIM TURBO COST BLOCK %s: %.2f EUR fees + %.2f EUR spread '
                             '= %.2f%% (limit %.2f%%)',
                             isin, round_trip_fees, spread_cost, cost_pct, max_cost_pct)
                continue
            cost = notional + fee
            exposure = notional + round_trip_fees
            mark_return = (max(0, quantity * bid - fee) - cost) / cost
            db.execute(
                'INSERT INTO trades(day,symbol,contract,entry,cost,risk,opened,entry_fx,entry_bid,'
                'turbo_quantity,turbo_leverage,turbo_fee_per_order,mark_return,marked_at) '
                'VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                (day, symbol, isin, ask, cost, exposure, now.isoformat(), 1, bid, quantity, leverage, fee,
                 mark_return, price['latestTimestamp']))
        result['turbo_isin'] = isin
        result['turbo_leverage'] = leverage
        result['turbo_direction'] = 'LONG' if direction == 1 else 'SHORT'
        result['trade_republic_confirmed'] = tr_confirmed
        logging.info('SIM TURBO OPEN %s %s %s %.2fx %s units for %.2f EUR '
                     '(round trip costs %.2f EUR / %.2f%%)',
                     symbol, result['turbo_direction'], isin, leverage, quantity, cost, total_cost, cost_pct)
        return 'SIM_TURBO_OPEN' if tr_confirmed else 'SIM_TURBO_OPEN_ISSUER_ONLY'
    return 'COST_BLOCK' if cost_blocked else 'NO_MATCHING_TURBO'


def record_equity(cfg):
    now = datetime.now(timezone.utc)
    with closing(dbopen()) as db, db:
        cash, _, _, position, _ = state(db, cfg)
        equity = cash
        if position:
            value, fresh = position_value(position['cost'], position['mark_return'], position['marked_at'], now)
            if not fresh:
                return
            equity += value
        db.execute('INSERT OR REPLACE INTO equity_samples VALUES (?, ?)', (int(now.timestamp()), equity))

