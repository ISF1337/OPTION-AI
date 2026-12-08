import json
import logging
import sqlite3
import time

from pathlib import Path
from datetime import datetime, timedelta, timezone

from ib_async import IB, Commodity, Stock
from strategy import analyze
from internet_data import fetch
from intelligence import assess
from market_snapshot import preserve
from option_scanner import valid
import beta

ROOT = Path(__file__).resolve().parent
gold_contract_details = None
gold_details_refresh = 0.0

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s %(levelname)s %(message)s'
)


def connect(ib, cfg):

    if ib.isConnected():
        return True

    try:
        ib.connect(
            cfg['host'],
            cfg['port'],
            clientId=cfg['client_id'],
            readonly=True,
            timeout=15
        )

        accounts = ib.managedAccounts()

        if accounts != [cfg['paper_account']]:
            ib.disconnect()
            logging.error('Paper account verification failed')
            return False

        ib.reqMarketDataType(1)

        logging.info('IBKR PAPER connected')

        return True

    except Exception as e:
        logging.warning('IBKR unavailable: %s', e)
        ib.disconnect()
        return False


def broker_data(ib, symbol):

    global gold_contract_details, gold_details_refresh
    spot_gold = symbol == 'XAUUSD'
    if spot_gold:
        contract = Commodity('XAUUSD', 'SMART', 'USD')
        if time.monotonic() >= gold_details_refresh:
            matches = ib.reqContractDetails(contract)
            if matches and len(matches) == 1 and matches[0].contract:
                gold_contract_details = matches[0]
                gold_details_refresh = time.monotonic() + 1800
        if gold_contract_details is None:
            return {}
        contract = gold_contract_details.contract
    else:
        contract = Stock(symbol, 'SMART', 'USD')

    if not spot_gold and not ib.qualifyContracts(contract):
        return {}

    bars = ib.reqHistoricalData(
        contract,
        endDateTime='',
        durationStr='2 D',
        barSizeSetting='5 mins',
        whatToShow='MIDPOINT' if spot_gold else 'TRADES',
        useRTH=not spot_gold,
        formatDate=2,
        timeout=20
    )

    if spot_gold:
        now = datetime.now(timezone.utc)
        closed_bars = [bar for bar in bars if bar.date + timedelta(minutes=5) <= now]
    else:
        closed_bars = bars[:-1]
    if len(closed_bars) < 35:
        return {}

    result = analyze(closed_bars)

    result.update(
        source='IBKR',
        data_status='STALE',
        bar_time=str(closed_bars[-1].date)
    )
    if spot_gold:
        result['gold_trading_sessions'] = [
            [start.isoformat(), end.isoformat()]
            for start, end in gold_contract_details.tradingSessions()
        ]

    ticker = ib.reqMktData(contract, '', False, False)

    try:
        ib.sleep(3)

        stamp = ticker.time

        fresh = (
            stamp is not None
            and 0 <= (
                datetime.now(timezone.utc) - stamp
            ).total_seconds() <= 15
        )

        bar_age = (
            datetime.now(timezone.utc) - closed_bars[-1].date
        ).total_seconds()
        quote_price = ticker.last
        if spot_gold:
            quote_price = (
                (ticker.bid + ticker.ask) / 2
                if valid(ticker.bid) and valid(ticker.ask) and ticker.bid <= ticker.ask
                else None
            )

        if ticker.marketDataType in (3, 4):
            result['data_status'] = 'DELAYED'

        elif (
            ticker.marketDataType == 1
            and fresh
            and valid(quote_price)
            and 0 <= bar_age <= 900
        ):
            result['data_status'] = 'LIVE'
            result['quote_last'] = float(quote_price)
            result['quote_time'] = stamp.isoformat()

    finally:
        ib.cancelMktData(contract)

    return result


def check_age(result, cfg):

    try:
        stamp = datetime.fromisoformat(
            result['bar_time']
        )

        age = (
            datetime.now(timezone.utc) - stamp
        ).total_seconds()

        result['age_seconds'] = round(age)

        if not 0 <= age <= cfg.get(
            'max_external_age_seconds', 900
        ):
            result['data_status'] = 'STALE'

    except Exception:
        result['data_status'] = 'UNAVAILABLE'

    return result


def market_data(ib, symbol, cfg):

    if symbol in ('SPX', 'NDX', 'VIX'):
        return check_age(fetch(symbol), cfg)

    broker = {}

    if ib.isConnected():

        try:
            broker = broker_data(ib, symbol)

            if broker.get('data_status') == 'LIVE':
                return broker

        except Exception as e:
            logging.warning(
                '%s IBKR error: %s', symbol, e
            )

    external = check_age(fetch(symbol), cfg)

    if external.get('data_status') == 'EXTERNAL':
        return external

    if broker.get('last') is not None:
        return broker

    return external


def main():

    cfg = json.loads(
        (ROOT / 'config.json').read_text()
    )

    if (
        cfg['host'] != '127.0.0.1'
        or cfg['port'] != 4002
        or not cfg['paper_account'].startswith('DU')
        or cfg['mode'] != 'observe'
    ):
        raise RuntimeError(
            'Only verified paper observation allowed'
        )

    ib = IB()

    db = sqlite3.connect(ROOT / 'signals.db')

    db.execute(
        'CREATE TABLE IF NOT EXISTS signals '
        '(time TEXT, symbol TEXT, data TEXT)'
    )

    db.commit()

    next_reconnect = 0
    last_market = {}

    logging.info('OPTION AI 0.9.1 - Internal simulation beta')
    logging.info('Internal model fills only - broker orders disabled')

    try:

        while not (ROOT / 'STOP').exists():

            if (
                not ib.isConnected()
                and time.monotonic() >= next_reconnect
            ):

                connect(ib, cfg)

                next_reconnect = (
                    time.monotonic()
                    + cfg.get('reconnect_seconds', 30)
                )

            try:
                beta.manage(ib, cfg)
            except Exception:
                logging.exception('Position monitor error')

            try:
                beta.record_equity(cfg)
            except sqlite3.Error:
                logging.exception('Portfolio snapshot error')

            for symbol in cfg['symbols']:

                if (ROOT / 'STOP').exists():
                    break

                try:

                    result = market_data(
                        ib, symbol, cfg
                    )

                    result.update(
                        assess(symbol, result)
                    )

                    result['order_status'] = beta.enter(cfg, symbol, result)
                    preserve(db, last_market, symbol, result)

                    logging.info(
                        '%s %s', symbol, result
                    )

                    db.execute(
                        'INSERT INTO signals VALUES (?,?,?)',
                        (
                            datetime.now(
                                timezone.utc
                            ).isoformat(),
                            symbol,
                            json.dumps(result, default=str)
                        )
                    )

                    db.commit()

                except Exception as e:
                    logging.error(
                        '%s analysis error: %s',
                        symbol, e
                    )

            for _ in range(30):

                if (ROOT / 'STOP').exists():
                    break

                if ib.isConnected():
                    ib.sleep(1)
                else:
                    time.sleep(1)

    except KeyboardInterrupt:
        logging.info('Stopped')

    finally:
        ib.disconnect()
        db.close()

if __name__ == '__main__':
    # OS releases lock even after a crash. Windows only.
    import msvcrt
    with open(ROOT/'agent.lock','a+b') as guard:
        guard.seek(0,2)
        if guard.tell()==0: guard.write(b'0'); guard.flush()
        guard.seek(0)
        try: msvcrt.locking(guard.fileno(),msvcrt.LK_NBLCK,1)
        except OSError: raise SystemExit('Agent already running')
        main()
