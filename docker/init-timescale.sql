-- Initialize TimescaleDB for QuantFlow
-- This script runs on first startup

-- Enable TimescaleDB extension
CREATE EXTENSION IF NOT EXISTS timescaledb;

-- Create hypertable for candles
CREATE TABLE IF NOT EXISTS candles (
    id BIGINT,
    symbol VARCHAR(20) NOT NULL,
    timeframe VARCHAR(10) NOT NULL,
    timestamp TIMESTAMPTZ NOT NULL,
    open_price DOUBLE PRECISION NOT NULL,
    high_price DOUBLE PRECISION NOT NULL,
    low_price DOUBLE PRECISION NOT NULL,
    close_price DOUBLE PRECISION NOT NULL,
    volume DOUBLE PRECISION NOT NULL DEFAULT 0,
    quote_volume DOUBLE PRECISION NOT NULL DEFAULT 0,
    trades INTEGER NOT NULL DEFAULT 0,
    taker_buy_volume DOUBLE PRECISION DEFAULT 0,
    taker_buy_quote_volume DOUBLE PRECISION DEFAULT 0,
    is_complete BOOLEAN DEFAULT TRUE,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    PRIMARY KEY (symbol, timeframe, timestamp)
);

SELECT create_hypertable('candles', 'timestamp');

-- Create indexes
CREATE INDEX IF NOT EXISTS idx_candles_symbol ON candles(symbol);
CREATE INDEX IF NOT EXISTS idx_candles_timestamp ON candles(timestamp DESC);

-- Create hypertable for funding rates
CREATE TABLE IF NOT EXISTS funding_rates (
    id BIGINT,
    symbol VARCHAR(20) NOT NULL,
    timestamp TIMESTAMPTZ NOT NULL,
    rate DOUBLE PRECISION NOT NULL,
    rate_percentage DOUBLE PRECISION NOT NULL,
    settle_time TIMESTAMPTZ NOT NULL,
    mark_price DOUBLE PRECISION,
    index_price DOUBLE PRECISION,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    PRIMARY KEY (symbol, timestamp)
);

SELECT create_hypertable('funding_rates', 'timestamp');

CREATE INDEX IF NOT EXISTS idx_funding_symbol ON funding_rates(symbol);

-- Create hypertable for open interest
CREATE TABLE IF NOT EXISTS open_interest (
    id BIGINT,
    symbol VARCHAR(20) NOT NULL,
    timestamp TIMESTAMPTZ NOT NULL,
    open_interest DOUBLE PRECISION NOT NULL,
    open_interest_value DOUBLE PRECISION NOT NULL,
    volume DOUBLE PRECISION DEFAULT 0,
    volume_ratio DOUBLE PRECISION DEFAULT 0,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    PRIMARY KEY (symbol, timestamp)
);

SELECT create_hypertable('open_interest', 'timestamp');

-- Create hypertable for trades
CREATE TABLE IF NOT EXISTS trades (
    id BIGSERIAL PRIMARY KEY,
    trade_id VARCHAR(50) UNIQUE NOT NULL,
    strategy_id UUID,
    backtest_id UUID,
    symbol VARCHAR(20) NOT NULL,
    side VARCHAR(10) NOT NULL,
    position_side VARCHAR(10),
    order_type VARCHAR(20) NOT NULL,
    entry_price DOUBLE PRECISION NOT NULL,
    exit_price DOUBLE PRECISION,
    quantity DOUBLE PRECISION NOT NULL,
    quote_quantity DOUBLE PRECISION,
    commission DOUBLE PRECISION DEFAULT 0,
    commission_asset VARCHAR(10),
    realized_pnl DOUBLE PRECISION DEFAULT 0,
    realized_pnl_percent DOUBLE PRECISION DEFAULT 0,
    funding_pnl DOUBLE PRECISION DEFAULT 0,
    entry_time TIMESTAMPTZ NOT NULL,
    exit_time TIMESTAMPTZ,
    duration_seconds BIGINT,
    status VARCHAR(20) DEFAULT 'open',
    reason VARCHAR(100),
    created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_trades_strategy ON trades(strategy_id);
CREATE INDEX IF NOT EXISTS idx_trades_symbol ON trades(symbol);
CREATE INDEX IF NOT EXISTS idx_trades_entry_time ON trades(entry_time DESC);

-- Create strategies table
CREATE TABLE IF NOT EXISTS strategies (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name VARCHAR(100) NOT NULL,
    description TEXT,
    type VARCHAR(50) NOT NULL,
    module_path VARCHAR(200),
    class_name VARCHAR(100),
    git_commit VARCHAR(40),
    parameters_json TEXT,
    status VARCHAR(20) DEFAULT 'development',
    paper_trading BOOLEAN DEFAULT TRUE,
    max_position_pct DOUBLE PRECISION DEFAULT 0.1,
    max_drawdown_pct DOUBLE PRECISION DEFAULT 0.2,
    max_leverage DOUBLE PRECISION DEFAULT 10,
    owner_id UUID,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_strategies_type ON strategies(type);
CREATE INDEX IF NOT EXISTS idx_strategies_status ON strategies(status);

-- Create backtests table
CREATE TABLE IF NOT EXISTS backtests (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    strategy_id UUID REFERENCES strategies(id),
    symbol VARCHAR(20) NOT NULL,
    timeframe VARCHAR(10) NOT NULL,
    start_date TIMESTAMPTZ NOT NULL,
    end_date TIMESTAMPTZ NOT NULL,
    initial_capital DOUBLE PRECISION NOT NULL,
    parameters_json TEXT,
    equity_curve_json TEXT,
    trades_json TEXT,
    metrics_json TEXT,
    total_return_pct DOUBLE PRECISION,
    sharpe_ratio DOUBLE PRECISION,
    sortino_ratio DOUBLE PRECISION,
    max_drawdown_pct DOUBLE PRECISION,
    win_rate DOUBLE PRECISION,
    profit_factor DOUBLE PRECISION,
    expectancy DOUBLE PRECISION,
    total_trades INTEGER,
    status VARCHAR(20) DEFAULT 'running',
    error_message TEXT,
    execution_time_seconds DOUBLE PRECISION,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_backtests_strategy ON backtests(strategy_id);
CREATE INDEX IF NOT EXISTS idx_backtests_dates ON backtests(start_date, end_date);

-- Enable compression on old data (older than 7 days)
ALTER TABLE candles SET (
    timescaledb.compress,
    timescaledb.compress_segmentby = 'symbol'
);

SELECT add_compression_policy('candles', INTERVAL '7 days');

-- Create continuous aggregate for 1h candles from 1m data
CREATE MATERIALIZED VIEW candles_1h
WITH (timescaledb.continuous) AS
SELECT
    symbol,
    time_bucket('1h', timestamp) AS bucket,
    FIRST(open_price, timestamp) AS open,
    MAX(high_price) AS high,
    MIN(low_price) AS low,
    LAST(close_price, timestamp) AS close,
    SUM(volume) AS volume,
    SUM(quote_volume) AS quote_volume,
    SUM(trades) AS trades,
    COUNT(*) AS count
FROM candles
WHERE timeframe = '1m'
GROUP BY symbol, bucket;

-- Create continuous aggregate for 4h candles
CREATE MATERIALIZED VIEW candles_4h
WITH (timescaledb.continuous) AS
SELECT
    symbol,
    time_bucket('4h', timestamp) AS bucket,
    FIRST(open_price, timestamp) AS open,
    MAX(high_price) AS high,
    MIN(low_price) AS low,
    LAST(close_price, timestamp) AS close,
    SUM(volume) AS volume,
    SUM(quote_volume) AS quote_volume,
    SUM(trades) AS trades,
    COUNT(*) AS count
FROM candles
WHERE timeframe = '1m'
GROUP BY symbol, bucket;
