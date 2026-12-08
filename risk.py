def check(cost_eur, daily_pnl, trades, positions, config):
    return (0 < cost_eur <= min(config['budget_eur'],config['max_trade_eur']) and daily_pnl > -config['daily_loss_eur'] and trades < config['max_trades'] and positions == 0)
