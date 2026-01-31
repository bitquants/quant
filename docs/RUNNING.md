# Running QuantFlow - Short Strategy Edition

This guide explains how to run the QuantFlow perpetual futures shorting platform.

## Overview

The platform now focuses on **shorting overextended perpetual futures** across multiple exchanges:
- **Binance** (primary)
- **MEXC**
- **Gate.io**
- **Bitget**

## Prerequisites

```bash
docker --version
docker-compose --version
python3 --version  # 3.8+
```

## Step 1: Start Infrastructure

```bash
docker-compose up -d
```

This starts:
- TimescaleDB (port 5432)
- Redis (port 6379)

## Step 2: Ingest Data

### Quick Start (Recommended)
```bash
# Ingest top 50 pairs with 1h, 4h, 1d timeframes
python3 ingest_data.py --symbols 50 --timeframes 1h 4h 1d
```

### Full Historical Data
```bash
# All perpetual futures pairs, 1 year of data
python3 ingest_data.py --ohlcv-days 365 --funding-days 365
```

### Custom Configuration
```bash
# 2 years OHLCV, 30 symbols, skip OI
python3 ingest_data.py --ohlcv-days 730 --symbols 30 --skip-oi
```

## Step 3: Launch Dashboard

```bash
streamlit run dashboard/app.py
```

Open `http://localhost:8501` in your browser.

---

## Using the Short Scanner

### 1. Configure Strategy Conditions

Click **"⚙️ Strategy Configuration"** to set:

**Price Momentum:**
- Enable/Disable
- Minimum gain % (default: 5%)
- Time window: 1h, 6h, or 24h

**RSI Overbought:**
- Enable/Disable
- RSI threshold (default: 70)

**Funding Rate:**
- Enable/Disable
- Minimum funding % (default: 0.01%)

**Combined Score:**
- Minimum score to trigger (default: 3.0)
- Max positions to display (default: 5)

### 2. Standardized Parameters (Fixed)

All backtests use identical parameters:
- **Position Size:** $1,000 USD
- **Stop Loss:** 3%
- **Take Profit:** 9% (3:1 ratio)
- **Leverage:** 3x

This ensures consistent comparison across all pairs.

### 3. Run Scan

Click **"🚀 Scan for Shorts"** to:
1. Analyze all available symbols
2. Calculate momentum, RSI, funding scores
3. Rank by combined score
4. Display top opportunities

### 4. Review Results

The results table shows:
- **Symbol:** Trading pair
- **Score:** Combined opportunity score (higher = better)
- **Confidence:** High/Medium/Low
- **Price Changes:** 1h, 6h, 24h
- **RSI:** Current 14-period RSI
- **Funding %:** Current funding rate
- **R:R Ratio:** Risk to reward ratio

### 5. Detailed Analysis

Select any symbol to see:
- Entry/Stop Loss/Take Profit prices
- Position size ($1,000 fixed)
- Score breakdown by factor
- **Backtest** button for individual testing

### 6. Batch Backtest

Click **"🚀 Run Batch Backtest"** to:
- Backtest ALL scanned opportunities
- Uses standardized parameters
- Results appear in "Backtest Results" page

---

## Backtest Results Page

View all backtests in a standardized table:
- **Symbol:** Trading pair
- **Total Return:** % profit/loss
- **Sharpe:** Risk-adjusted return
- **Max DD:** Maximum drawdown
- **Win Rate:** % of winning trades
- **Trades:** Total number of trades
- **Profit Factor:** Gross profit / gross loss
- **Score:** Original opportunity score

**Summary Statistics:**
- Average return across all pairs
- Average Sharpe ratio
- Average win rate
- Profitable pairs count

---

## Strategy Logic

### Entry Conditions (All must be enabled and met)

1. **Price Momentum:**
   - Symbol has gained X% in selected time window
   - Higher gains = higher score
   - Only considers positive momentum (gainers)

2. **RSI Overbought:**
   - RSI above threshold (default 70)
   - Higher RSI = higher score
   - Classic mean reversion signal

3. **Funding Rate:**
   - Positive funding (longs pay shorts)
   - Above threshold (default 0.01%)
   - Indicates crowded long positions

4. **Buy/Sell Skew:**
   - Buy volume significantly exceeds sell volume
   - Indicates aggressive buying (potential reversal)

### Combined Scoring

Each condition contributes to a weighted score:
- Price Momentum: weight 2.0
- RSI: weight 1.5
- Funding: weight 2.0
- Skew: weight 1.0

**Minimum score** (default 3.0) filters weak opportunities.

### Exit Conditions (Standardized)

- **Stop Loss:** 3% above entry
- **Take Profit:** 9% below entry
- **Time Exit:** 24 hours (optional)

---

## Quick Commands

```bash
# Start everything
docker-compose up -d && python3 ingest_data.py --symbols 50 && streamlit run dashboard/app.py

# Check database
psql postgresql://postgres:postgres@localhost:5432/quantflow -c "SELECT COUNT(*) FROM candles;"

# View logs
docker-compose logs -f timescale

# Stop everything
docker-compose down
```

---

## Example Workflow

1. **Morning Scan:**
   ```
   - Set momentum window to 6h
   - Min gain: 5%
   - Min RSI: 70
   - Run scan
   ```

2. **Review Top 5:**
   ```
   - Check confidence levels
   - Review score breakdown
   - Note funding rates
   ```

3. **Batch Backtest:**
   ```
   - Run backtests on all 5
   - Check "Backtest Results" page
   - Identify best performers
   ```

4. **Select Trades:**
   ```
   - Choose top 2-3 by backtest results
   - Position size: $1,000 each
   - Set stops at 3%
   ```

---

## Troubleshooting

### No Shorts Found
- Lower the minimum score threshold
- Disable some conditions
- Check that data is ingested

### Charts Not Loading
- Verify data ingestion completed
- Check database connection
- Refresh the page

### Rate Limits During Ingestion
- Reduce `--symbols` count
- Use longer timeframes (1h instead of 1m)
- Increase batch delays in config

### Empty Backtest Results
- Run scan first
- Click "Run Batch Backtest"
- Check that candles exist for scanned symbols

---

## Advanced Configuration

### Adding New Exchanges

Edit `src/data/multi_exchange_ingestor.py`:

```python
# Add to ExchangeType enum
class ExchangeType(Enum):
    BINANCE = "binance"
    MEXC = "mexc"
    GATE = "gate"
    BITGET = "bitget"
    NEW_EXCHANGE = "newexchange"  # Add here

# Add initialization in initialize()
self.exchanges[ExchangeType.NEW_EXCHANGE] = ccxt.newexchange({
    'enableRateLimit': True,
    'options': {'defaultType': 'swap'}
})
```

### Custom Scoring Weights

Edit `src/strategies/perp_short_strategy.py`:

```python
# Modify weights in PerpShortParams
price_momentum=ShortCondition(enabled=True, threshold=5.0, weight=3.0),  # Increase weight
rsi_overbought=ShortCondition(enabled=True, threshold=70.0, weight=1.0),  # Decrease weight
```

### Changing Standardized Parameters

Edit `PerpShortParams` in `src/strategies/perp_short_strategy.py`:

```python
position_size_usd: float = 2000.0  # Change from $1,000 to $2,000
stop_loss_pct: float = 0.05  # Change from 3% to 5%
take_profit_pct: float = 0.15  # Change from 9% to 15%
```

---

## Architecture

```
┌─────────────────┐     ┌─────────────────┐     ┌─────────────────┐
│   Dashboard     │────▶│   Short Strategy│◄────│   Multi-Exchange│
│   (Streamlit)   │     │   (Scoring)     │     │   Ingestor      │
└─────────────────┘     └─────────────────┘     └─────────────────┘
         │                       │                       │
         ▼                       ▼                       ▼
┌─────────────────┐     ┌─────────────────┐     ┌─────────────────┐
│   TimescaleDB   │     │   Backtest      │     │   Binance       │
│   (OHLCV,       │     │   Engine        │     │   MEXC          │
│   Funding)      │     │                 │     │   Gate.io       │
└─────────────────┘     └─────────────────┘     │   Bitget        │
                                                └─────────────────┘
```

---

## Next Steps

After setup:
1. Run daily scans during high volatility periods
2. Build watchlist of consistently profitable pairs
3. Track live performance vs backtests
4. Refine thresholds based on results
5. Consider adding more exchanges for arbitrage
