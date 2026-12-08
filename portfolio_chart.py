"""Portfolio OHLC candles built from timestamped simulation snapshots."""

import sqlite3
import tkinter as tk
from contextlib import closing
from datetime import datetime
from tkinter import ttk

from dashboard_reports import BERLIN

PERIODS = {'1 Min': 60, '5 Min': 300, '15 Min': 900, '1 Std': 3600}
MAX_CANDLES = 64


def read_candles(database, period):
    with closing(sqlite3.connect(database, timeout=.1)) as db:
        latest = db.execute('SELECT MAX(observed_at) FROM equity_samples').fetchone()[0]
        if latest is None:
            return None, []
        cutoff = (latest // period - MAX_CANDLES + 1) * period
        candles = {}
        for observed, equity in db.execute(
            'SELECT observed_at,equity FROM equity_samples WHERE observed_at>=? ORDER BY observed_at',
            (cutoff,),
        ):
            start = observed // period * period
            candle = candles.setdefault(start, [equity, equity, equity, equity])
            candle[1] = max(candle[1], equity)
            candle[2] = min(candle[2], equity)
            candle[3] = equity
    return latest, list(candles.items())


class PortfolioChart(ttk.Frame):
    def __init__(self, parent, database):
        super().__init__(parent)
        self.configure(style='Portfolio.TFrame')
        ttk.Style(self).configure('Portfolio.TFrame', background='#080f1c')
        self.database = database
        self.period = tk.StringVar(value='5 Min')
        self.last = tk.StringVar(value='Warte auf den ersten Portfoliowert')
        self.details = tk.StringVar(value='')
        self.mapped_candles = []
        self.chart_bounds = None
        self.rendered = None
        toolbar = tk.Frame(self, bg='#080f1c')
        toolbar.pack(fill='x', pady=(0, 7))
        tk.Label(toolbar, text='Portfoliowert · Simulation', font=('Segoe UI Semibold', 14),
                 bg='#080f1c', fg='#eff6ff').pack(side='left')
        selector = ttk.Combobox(toolbar, textvariable=self.period, values=tuple(PERIODS),
                                state='readonly', width=8)
        selector.pack(side='right')
        selector.bind('<<ComboboxSelected>>', self.refresh)
        tk.Label(toolbar, textvariable=self.last, font=('Segoe UI Semibold', 11),
                 bg='#080f1c', fg='#55e6f4').pack(side='right', padx=12)
        tk.Label(self, textvariable=self.details, anchor='w', font=('Segoe UI', 10),
                 bg='#080f1c', fg='#9db0c8').pack(fill='x', pady=(0, 5))
        self.canvas = tk.Canvas(self, bg='#0d1929', highlightthickness=1,
                                highlightbackground='#21354b', bd=0)
        self.canvas.pack(fill='both', expand=True)
        self.canvas.bind('<Configure>', self.refresh)
        self.canvas.bind('<Motion>', self.inspect)
        self.canvas.bind('<Leave>', self.clear_cursor)
        self.bind('<Map>', self.refresh)

    def refresh(self, event=None):
        if not self.winfo_ismapped():
            return
        period = PERIODS[self.period.get()]
        try:
            latest, candles = read_candles(self.database, period)
        except sqlite3.Error:
            return
        width, height = self.canvas.winfo_width(), self.canvas.winfo_height()
        if width < 180 or height < 110:
            return
        layout = (period, latest, candles, width, height)
        if layout == self.rendered:
            return
        self.rendered = layout
        self.canvas.delete('all')
        self.mapped_candles = []
        self.chart_bounds = None
        if not candles:
            self.canvas.create_text(width / 2, height / 2, text='Noch keine Portfoliowerte aufgezeichnet',
                                    fill='#9cacc2', font=('Segoe UI', 12))
            return
        value = candles[-1][1][3]
        timestamp = datetime.fromtimestamp(latest, BERLIN)
        self.last.set(f'{value:.2f} €  ·  {timestamp:%d.%m. %H:%M:%S}')
        self.clear_cursor()
        maximum = max(values[1] for _, values in candles)
        minimum = min(values[2] for _, values in candles)
        padding = max(.25, (maximum - minimum) * .12)
        maximum += padding
        minimum -= padding
        left, right, top, bottom = 16, width - 84, 15, height - 33
        self.chart_bounds = left, right, top, bottom
        end_bucket = candles[-1][0] // period
        first_bucket = min(candles[0][0] // period, end_bucket - 9)
        spacing = (right - left) / (end_bucket - first_bucket + 2)

        def y(price):
            return top + (bottom - top) * (maximum - price) / (maximum - minimum)

        for step in range(6):
            price = maximum - step * (maximum - minimum) / 5
            axis_y = y(price)
            self.canvas.create_line(left, axis_y, right, axis_y, fill='#283548')
            self.canvas.create_text(right + 8, axis_y, text=f'{price:.2f} €', anchor='w', fill='#9cacc2')
        axis_step = max(1, (end_bucket - first_bucket + 5) // 6)
        for bucket in range(first_bucket, end_bucket + 1, axis_step):
            x = left + (bucket - first_bucket + .5) * spacing
            when = datetime.fromtimestamp(bucket * period, BERLIN)
            self.canvas.create_line(x, top, x, bottom, fill='#283548')
            self.canvas.create_text(x, bottom + 16, text=f'{when:%d.%m. %H:%M}', fill='#9cacc2')

        self.canvas.create_line(left, y(value), right, y(value), fill='#465f77', dash=(3, 4))
        half_body = max(2, min(9, spacing * .29))
        for start, (opened, high, low, closed) in candles:
            x = left + (start // period - first_bucket + .5) * spacing
            color = '#65e2bd' if closed > opened else '#f58787' if closed < opened else '#a7b9cd'
            self.canvas.create_line(x, y(high), x, y(low), fill=color)
            upper, lower = sorted((y(opened), y(closed)))
            self.canvas.create_rectangle(x - half_body, upper, x + half_body, max(upper + 2, lower),
                                         fill=color, outline='')
            self.mapped_candles.append((x, start, (opened, high, low, closed)))

    def clear_cursor(self, event=None):
        self.canvas.delete('crosshair')
        self.details.set('Eröffnung · Hoch · Tief · Schluss')

    def inspect(self, event):
        if not self.chart_bounds or not self.mapped_candles:
            return
        left, right, top, bottom = self.chart_bounds
        if not (left <= event.x <= right and top <= event.y <= bottom):
            self.clear_cursor()
            return
        x, start, (opened, high, low, closed) = min(
            self.mapped_candles, key=lambda candle: abs(candle[0] - event.x),
        )
        self.canvas.delete('crosshair')
        self.canvas.create_line(x, top, x, bottom, fill='#849bb5', dash=(3, 3), tags='crosshair')
        self.canvas.create_line(left, event.y, right, event.y, fill='#849bb5', dash=(3, 3), tags='crosshair')
        when = datetime.fromtimestamp(start, BERLIN)
        self.details.set(f'{when:%d.%m. %H:%M}  ·  Eröffnung {opened:.2f}  ·  Hoch {high:.2f}'
                         f'  ·  Tief {low:.2f}  ·  Schluss {closed:.2f} €')
