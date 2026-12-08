import json
import queue
import sqlite3
import subprocess
import sys
import threading
import tkinter as tk
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from tkinter import messagebox, ttk

from market_snapshot import position_value, snapshot
from dashboard_reports import BERLIN, berlin_day_bounds, blocker_counts, market_hours, trade_summary
from portfolio_chart import PortfolioChart
from entry_schedule import ENTRY_LABELS, entry_block
from turbo import MAX_LEVERAGE

ROOT = Path(__file__).resolve().parent
CONFIG = ROOT / 'config.json'
PAUSE = ROOT / 'PAUSE_ENTRIES'
STOP = ROOT / 'STOP'
MARKETS = {
    'SPX': 'S&P 500', 'NDX': 'Nasdaq-100', 'XAUUSD': 'Gold',
    'ANT': 'Anthropic', 'NVDA': 'Nvidia', 'AMD': 'AMD', 'VIX': 'VIX',
}
DIRECTIONS = {'CALL_WATCH': 'Long', 'PUT_WATCH': 'Short', 'WAIT': 'Warten',
              'MONITOR_ONLY': 'Beobachten'}
BG, PANEL, TEXT, MUTED, ACCENT = '#080f1c', '#101c2d', '#eff6ff', '#9db0c8', '#55e6f4'
RAIL, BORDER, SELECTED = '#0b1524', '#21354b', '#16334c'

root = tk.Tk()
root.title('OPTION AI | Turbo-Simulation')
width = min(1440, int(root.winfo_screenwidth() * .94))
height = min(900, int(root.winfo_screenheight() * .88))
root.geometry(f'{width}x{height}')
root.minsize(min(1000, width), min(620, height))
if sys.platform == 'win32':
    root.state('zoomed')
root.configure(bg=BG)
style = ttk.Style(root)
style.theme_use('clam')
style.configure('TButton', background='#172a40', foreground=TEXT, padding=(12, 8),
                borderwidth=0, font=('Segoe UI', 10))
style.map('TButton', background=[('active', '#25435b')])
style.configure('Primary.TButton', background=ACCENT, foreground=BG)
style.map('Primary.TButton', background=[('active', '#a8f5fb')])
style.configure('TEntry', fieldbackground=PANEL, foreground=TEXT, insertcolor=TEXT, padding=6)
style.configure('Treeview', background=PANEL, fieldbackground=PANEL, foreground=TEXT,
                rowheight=42, borderwidth=0, font=('Segoe UI', 10))
style.configure('Treeview.Heading', background='#14253a', foreground='#b9ccdf', padding=(8, 11),
                relief='flat', font=('Segoe UI Semibold', 10))
style.map('Treeview', background=[('selected', SELECTED)], foreground=[('selected', TEXT)])
style.configure('Workspace.TNotebook', background=BG, borderwidth=0, tabmargins=0)
style.layout('Workspace.TNotebook.Tab', [])
style.configure('TScrollbar', background='#29425b', troughcolor=BG,
                borderwidth=0, arrowcolor=MUTED)


def label(parent, text='', *, background=BG, foreground=TEXT, size=10, bold=False, variable=None):
    return tk.Label(parent, text=text, textvariable=variable, bg=background, fg=foreground,
                    font=('Segoe UI Semibold' if bold else 'Segoe UI', size), anchor='w')


sidebar = tk.Frame(root, bg=RAIL, width=172, padx=15, pady=22)
sidebar.pack(side='left', fill='y')
sidebar.pack_propagate(False)
label(sidebar, 'OPTION AI', background=RAIL, foreground=ACCENT, size=17, bold=True).pack(anchor='w')
label(sidebar, 'Turbo-Simulation', background=RAIL, foreground=MUTED).pack(anchor='w', pady=(3, 20))
navigation = tk.Frame(sidebar, bg=RAIL)
navigation.pack(fill='x')
label(sidebar, f'Vontobel · max. {MAX_LEVERAGE}×', background=RAIL, foreground=MUTED,
      size=9).pack(side='bottom', anchor='w')
tk.Frame(root, bg=BORDER, width=1).pack(side='left', fill='y')
frame = tk.Frame(root, bg=BG, padx=23, pady=17)
frame.pack(side='left', fill='both', expand=True)
header = tk.Frame(frame, bg=BG)
header.pack(fill='x')
header_left = tk.Frame(header, bg=BG)
header_left.pack(side='left')
view_title = tk.StringVar(value='Marktsignale')
label(header_left, variable=view_title, size=23, bold=True).pack(anchor='w')
header_right = tk.Frame(header, bg=BG)
header_right.pack(side='right', anchor='n', pady=8)
berlin_clock = tk.StringVar()
label(header_right, variable=berlin_clock, foreground=MUTED).pack(side='right')

controls = tk.Frame(frame, bg=BG)
controls.pack(fill='x', pady=(12, 12))
account = tk.StringVar(value=json.loads(CONFIG.read_text()).get('paper_account', ''))
status = tk.StringVar(value='Bereit')
messages = queue.Queue()
process = None


def start():
    global process
    if process and process.poll() is None:
        return
    cfg = json.loads(CONFIG.read_text())
    paper_account = account.get().strip()
    if not paper_account.startswith('DU'):
        messagebox.showerror('Paper-Konto', 'Bitte die Kennung des IBKR-Paper-Kontos eingeben.')
        return
    if cfg.get('paper_account') != paper_account or cfg.get('mode') != 'observe':
        cfg.update(paper_account=paper_account, mode='observe')
        CONFIG.write_text(json.dumps(cfg, indent=2) + '\n')
    STOP.unlink(missing_ok=True)
    process = subprocess.Popen(
        [sys.executable, '-u', 'main.py'], cwd=ROOT, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, text=True, encoding='utf-8', errors='replace'
    )

    def read_output(stream):
        with stream:
            for line in stream:
                messages.put(line)
    threading.Thread(target=read_output, args=(process.stdout,), daemon=True).start()
    status.set('Agent gestartet')


def stop():
    STOP.touch()
    status.set('Stopp angefordert')


label(controls, 'IBKR Paper', foreground=MUTED).pack(side='left', padx=(0, 7))
ttk.Entry(controls, textvariable=account, width=13, show='•').pack(side='left', padx=(0, 10))
ttk.Button(controls, text='Start', style='Primary.TButton', command=start).pack(side='left', padx=4)
ttk.Button(controls, text='Stopp', command=stop).pack(side='left', padx=4)
ttk.Button(controls, text='Einstiege pausieren', command=PAUSE.touch).pack(side='left', padx=4)
ttk.Button(controls, text='Einstiege freigeben',
           command=lambda: PAUSE.unlink(missing_ok=True)).pack(side='left', padx=4)
label(header_right, '●', foreground=ACCENT).pack(side='left', padx=(0, 5))
label(header_right, variable=status, foreground=TEXT, bold=True).pack(side='left', padx=(0, 16))

cards = tk.Frame(frame, bg=BG)
cards.pack(fill='x', pady=(0, 16))
metrics = {}
for column, title in enumerate(('Verfügbar', 'Ergebnis', 'Trades / offen', 'Tageslimit', 'Einstiege')):
    variable = metrics[title] = tk.StringVar(value='–')
    cards.columnconfigure(column, weight=1, uniform='metric')
    card = tk.Frame(cards, bg=PANEL, highlightbackground=BORDER, highlightthickness=1)
    card.grid(row=0, column=column, sticky='nsew', padx=(0, 8))
    tk.Frame(card, bg=ACCENT if column == 0 else BORDER, height=2).pack(fill='x')
    label(card, title, background=PANEL, foreground=MUTED).pack(anchor='w', padx=12, pady=(8, 0))
    label(card, variable=variable, background=PANEL, size=16, bold=True,
          foreground=ACCENT if column == 0 else TEXT).pack(anchor='w', padx=12, pady=(1, 8))

views = ttk.Notebook(frame, style='Workspace.TNotebook')
views.pack(fill='both', expand=True)
overview = tk.Frame(views, bg=BG, pady=10)
hours_page = tk.Frame(views, bg=BG, pady=10)
report_page = tk.Frame(views, bg=BG, pady=10)
portfolio_page = tk.Frame(views, bg=BG, pady=10)
log_page = tk.Frame(views, bg=BG, pady=10)
nav_buttons = {}
for page, title in (
    (overview, 'Marktsignale'), (portfolio_page, 'Portfolio'), (hours_page, 'Handelszeiten'),
    (report_page, 'Tagesbericht'), (log_page, 'Protokoll'),
):
    views.add(page, text=title)
    button = tk.Button(navigation, text=title, command=lambda target=page: views.select(target),
                       bg=RAIL, fg=MUTED, activebackground=SELECTED, activeforeground=TEXT,
                       relief='flat', bd=0, anchor='w', cursor='hand2', padx=10, pady=9,
                       font=('Segoe UI Semibold', 10))
    button.pack(fill='x', pady=(0, 4))
    nav_buttons[title] = button


def select_view(event=None):
    selected = views.tab(views.select(), 'text')
    view_title.set(selected)
    for title, button in nav_buttons.items():
        button.configure(bg=SELECTED if title == selected else RAIL,
                         fg=ACCENT if title == selected else MUTED)


views.bind('<<NotebookTabChanged>>', select_view)
select_view()
portfolio = PortfolioChart(portfolio_page, ROOT / 'beta_trades.db')
portfolio.pack(fill='both', expand=True)
columns = (
    ('Markt', 90), ('Richtung', 71), ('Stand', 80), ('Kurszeit', 79), ('Daten', 91),
    ('Quelle', 89), ('KI', 52), ('Turbo / Hebel', 119), ('Simulation', 131), ('Offen', 230),
)
tree = ttk.Treeview(overview, columns=tuple(name for name, _ in columns), show='headings', height=len(MARKETS))
for name, width in columns:
    tree.heading(name, text=name, anchor='w')
    tree.column(name, width=width, minwidth=min(width, 60), anchor='w')
tree.tag_configure('Long', foreground='#8bedcb')
tree.tag_configure('Short', foreground='#ffa8a3')
tree.tag_configure('stripe', background='#0e1929')
tree.pack(fill='x')
market_scroll = ttk.Scrollbar(overview, orient='horizontal', command=tree.xview)
tree.configure(xscrollcommand=market_scroll.set)
market_scroll.pack(fill='x')
striped_markets = set(tuple(MARKETS)[1::2])
for symbol, name in MARKETS.items():
    tree.insert('', 'end', iid=symbol, values=(name,) + ('–',) * (len(columns) - 1),
                tags=('stripe',) if symbol in striped_markets else ())
label(overview, 'Offen: geschätzter Verkaufserlös nach Gebühr. * Letzter verfügbarer Wert.',
      foreground=MUTED).pack(anchor='w', pady=(5, 0))

label(log_page, 'Aktivitätsprotokoll', size=14, bold=True).pack(anchor='w', pady=(0, 8))
log_panel = tk.Frame(log_page, bg=BG)
log_panel.pack(fill='both', expand=True)
log = tk.Text(log_panel, bg='#0d1929', fg='#c5d5ec', relief='flat', font=('Consolas', 12),
              padx=14, pady=10, wrap='word', state='disabled')
log_scroll = ttk.Scrollbar(log_panel, orient='vertical', command=log.yview)
log.configure(yscrollcommand=log_scroll.set)
log_scroll.pack(side='right', fill='y')
log.pack(fill='both', expand=True)

label(hours_page, 'Basiswerte und geprüfte Emittentenkurse · Zeiten in Berlin', size=12, bold=True).pack(anchor='w')
hours_columns = ('Basiswert / Referenz', 'Marktstatus', 'Heutiges Marktfenster', 'Letzte Kursprüfung bei Vontobel')
hours = ttk.Treeview(hours_page, columns=hours_columns, show='headings', height=len(MARKETS) - 1)
for heading, width in zip(hours_columns, (245, 145, 210, 405)):
    hours.heading(heading, text=heading, anchor='w')
    hours.column(heading, width=width, anchor='w')
hours.pack(fill='x', pady=(12, 8))
market_references = {
    'SPX': 'S&P 500 · NYSE', 'NDX': 'Nasdaq-100 · Nasdaq', 'XAUUSD': 'Spotgold · IBKR',
    'ANT': 'Anthropic · Nasdaq', 'NVDA': 'Nvidia · Nasdaq', 'AMD': 'AMD · Nasdaq',
}
for symbol, title in market_references.items():
    hours.insert('', 'end', iid=symbol, values=(title, '–', '–', '–'))
label(hours_page, 'Vontobel nennt regulär 08:00–22:00 Uhr. Für den Einstieg zählt das einzelne Produkt.',
      foreground=MUTED).pack(anchor='w')

report_title = tk.StringVar(value='Heute · Berlin')
label(report_page, variable=report_title, size=14, bold=True).pack(anchor='w')
report_metrics = {}
report_cards = tk.Frame(report_page, bg=BG)
report_cards.pack(fill='x', pady=12)
for title in ('Käufe', 'Verkäufe', 'Simulierte Gebühren', 'Realisiertes Nettoergebnis'):
    variable = report_metrics[title] = tk.StringVar(value='–')
    card = tk.Frame(report_cards, bg=PANEL, padx=13, pady=8)
    card.pack(side='left', fill='both', expand=True, padx=(0, 7))
    label(card, title, background=PANEL, foreground=MUTED).pack(anchor='w')
    label(card, variable=variable, background=PANEL, size=15, bold=True).pack(anchor='w')
fee_note = tk.StringVar()
label(report_page, variable=fee_note, foreground=MUTED).pack(anchor='w')
label(report_page, 'Häufigste Einstiegsblocker', size=12, bold=True).pack(anchor='w', pady=(14, 4))
blockers = ttk.Treeview(report_page, columns=('Grund', 'Prüfungen'), show='headings', height=4)
blockers.heading('Grund', text='Grund')
blockers.heading('Prüfungen', text='Prüfungen')
blockers.column('Grund', width=480, anchor='w')
blockers.column('Prüfungen', width=100, anchor='center')
blockers.pack(fill='x')


def refresh_reports():
    portfolio.refresh()
    now = datetime.now(timezone.utc)
    bounds = berlin_day_bounds(now)
    report_title.set(now.astimezone(BERLIN).strftime('Tagesbericht · %d.%m.%Y'))
    try:
        with closing(sqlite3.connect(ROOT / 'beta_trades.db', timeout=.1)) as db:
            buys, sells, fees, pnl, unknown = trade_summary(db, bounds)
        report_metrics['Käufe'].set(str(buys))
        report_metrics['Verkäufe'].set(str(sells))
        report_metrics['Simulierte Gebühren'].set(f'{fees:.2f} €')
        report_metrics['Realisiertes Nettoergebnis'].set(f'{pnl:+.2f} €')
        fee_note.set(f'{unknown} ältere Ausführung(en) ohne rekonstruierbare Gebühren.' if unknown else '')
    except sqlite3.Error:
        pass
    gold_sessions, issuer_checks = None, {}
    try:
        with closing(sqlite3.connect(ROOT / 'signals.db', timeout=.1)) as db:
            counts = blocker_counts(db, bounds, MARKETS)
            for symbol, payload in db.execute(
                """SELECT symbol,data FROM signals WHERE rowid IN
                   (SELECT MAX(rowid) FROM signals WHERE json_valid(data)
                    AND json_extract(data, '$.issuer_check') IS NOT NULL GROUP BY symbol)"""
            ):
                issuer_checks[symbol] = json.loads(payload)['issuer_check']
            gold = db.execute(
                """SELECT json_extract(data, '$.gold_trading_sessions') FROM signals
                   WHERE symbol='XAUUSD' AND json_valid(data) AND time >= ?
                     AND json_extract(data, '$.gold_trading_sessions') IS NOT NULL
                   ORDER BY rowid DESC LIMIT 1""", (bounds[0],),
            ).fetchone()
            if gold:
                gold_sessions = json.loads(gold[0])
        blockers.delete(*blockers.get_children())
        for reason, count in counts or [('Heute keine Blocker protokolliert', 0)]:
            blockers.insert('', 'end', values=(reason, count))
    except (sqlite3.Error, ValueError):
        pass
    for symbol, name in market_references.items():
        state, window = market_hours(symbol, now, gold_sessions)
        issuer = 'Kein Produkt geprüft'
        if symbol in issuer_checks:
            check = issuer_checks[symbol]
            stamp = datetime.fromisoformat(check['checked_at'])
            if (now - stamp).total_seconds() > 120:
                issuer = 'Keine aktuelle Bestätigung'
            elif not check['trading']:
                issuer = 'Produkt geschlossen'
            else:
                issuer = 'Kaufkurs verfügbar' if check['quote_ready'] else 'Kein aktueller Kaufkurs'
            issuer += f" · {check['isin']} · geprüft {stamp.astimezone(BERLIN):%d.%m. %H:%M}"
            if check.get('start') and check.get('end'):
                start = datetime.fromisoformat(check['start']).astimezone(BERLIN)
                end = datetime.fromisoformat(check['end']).astimezone(BERLIN)
                issuer += f' · {start:%H:%M}–{end:%H:%M}'
        hours.item(symbol, values=(name, state, window, issuer))
    root.after(10000, refresh_reports)


def tick():
    berlin_clock.set(datetime.now(BERLIN).strftime('%d.%m.  %H:%M:%S · Berlin'))
    metrics['Einstiege'].set(ENTRY_LABELS.get(entry_block(ROOT), 'Freigegeben'))
    try:
        cfg = json.loads(CONFIG.read_text())
        with closing(sqlite3.connect(ROOT / 'beta_trades.db', timeout=.1)) as db:
            pnl, count, opened, cost = db.execute(
                'SELECT COALESCE(SUM(pnl),0), COUNT(*), COALESCE(SUM(closed IS NULL),0),'
                ' COALESCE(SUM(CASE WHEN closed IS NULL THEN cost ELSE 0 END),0) FROM trades'
            ).fetchone()
            positions = db.execute(
                'SELECT symbol, contract, turbo_quantity, cost, mark_return, marked_at '
                'FROM trades WHERE closed IS NULL ORDER BY id'
            ).fetchall()
        open_by_market = {}
        now = datetime.now(timezone.utc)
        for symbol, contract, quantity, entry_cost, mark_return, marked_at in positions:
            description = f'{contract} · {quantity:g} Stk.' if quantity is not None else contract
            value, fresh = position_value(entry_cost, mark_return, marked_at, now)
            if value is None:
                description += ' · Kurs fehlt'
            else:
                amount = f'{value:.2f}'.replace('.', ',')
                description += f" · {amount} €{'' if fresh else '*'}"
            open_by_market.setdefault(symbol, []).append(description)
        for symbol in MARKETS:
            tree.set(symbol, 'Offen', ', '.join(open_by_market.get(symbol, ())) or '–')
        metrics['Verfügbar'].set(f"{cfg['budget_eur'] + pnl - cost:,.2f} €")
        metrics['Ergebnis'].set(f'{pnl:+,.2f} €')
        metrics['Trades / offen'].set(f'{count} / {opened}')
        metrics['Tageslimit'].set(f"{cfg['daily_loss_eur']:,.2f} €")
    except (sqlite3.Error, OSError, ValueError):
        pass
    if process and process.poll() is not None:
        status.set('Agent gestoppt')
    if not messages.empty():
        follow_tail = log.yview()[1] >= .999
        log.configure(state='normal')
        for _ in range(250):
            try:
                log.insert('end', messages.get_nowait())
            except queue.Empty:
                break
        if int(log.index('end-1c').split('.')[0]) > 1200:
            log.delete('1.0', '201.0')
        log.configure(state='disabled')
        if follow_tail:
            log.see('end')
    try:
        with closing(sqlite3.connect(ROOT / 'signals.db', timeout=.1)) as db:
            rows = db.execute(
                'SELECT symbol,data FROM signals WHERE rowid IN '
                '(SELECT MAX(rowid) FROM signals GROUP BY symbol)'
            ).fetchall()
        for symbol, payload in rows:
            if symbol not in MARKETS:
                continue
            data = json.loads(payload)
            direction = DIRECTIONS.get(data.get('signal'), '–')
            market = data.get('last_market') or snapshot(data)
            last = f"{market['price']:,.2f}" if market else '–'
            stamp = datetime.fromisoformat(market['time']).astimezone().strftime('%d.%m. %H:%M') if market else '–'
            status_text = data.get('data_status', '–')
            if market and (data.get('market_carried') or status_text == 'STALE'):
                status_text = 'Letzter Stand'
            source = (market.get('source') if market else data.get('source')) or '–'
            product = (f"{data['turbo_isin']}  ·  {data['turbo_leverage']:.2f}×"
                       if data.get('turbo_isin') else '–')
            order_status = data.get('order_status', '–')
            order_status = ENTRY_LABELS.get(order_status, order_status)
            if order_status == 'COST_BLOCK':
                order_status = 'Kosten zu hoch'
            elif order_status == 'SIM_TURBO_OPEN_ISSUER_ONLY':
                order_status = 'Sim. · Vontobel-Kurs'
            tags = ('stripe', direction) if symbol in striped_markets else (direction,)
            tree.item(symbol, values=(MARKETS[symbol], direction, last, stamp, status_text,
                                      source, data.get('ai_status', '–'),
                                      product, order_status, tree.set(symbol, 'Offen')), tags=tags)
    except (sqlite3.Error, ValueError):
        pass
    root.after(1000, tick)


def close():
    if process and process.poll() is None:
        stop()
        messagebox.showinfo('Agent', 'Stopp angefordert. Das Fenster kann nach dem Stopp geschlossen werden.')
        return
    root.destroy()


root.protocol('WM_DELETE_WINDOW', close)
tick()
refresh_reports()
if '--portfolio' in sys.argv:
    views.select(portfolio_page)
if '--start' in sys.argv:
    root.after_idle(start)
root.mainloop()
