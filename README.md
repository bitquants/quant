# QuantFlow - Professional Crypto Quant Trading Platform

A production-ready cryptocurrency quantitative trading platform optimized for Binance Futures, with extensible architecture for other exchanges.

## Quick Start

```bash
# Clone the repository
git clone <repository-url>
cd Quant

# Create virtual environment
python -m venv venv
source venv/bin/activate

# Install dependencies
pip install -r requirements.txt

# Configure environment
cp .env.example .env
# Edit .env with your settings

# Start services (Docker)
docker-compose up -d

# Run the API
.api.main:appuvicorn src --host 0.0.0.0 --port 8000 --reload
```

## Tech Stack Justification

### Backend: Python + FastAPI

**Why Python?**
- Dominant language in quantitative finance and data science
- Rich ecosystem: pandas, numpy, scikit-learn, PyTorch
- Large talent pool for quant teams

**Why FastAPI?**
- Native async support for high-concurrency WebSocket connections
- Automatic API documentation (OpenAPI)
- Type safety with Pydantic validation
- Excellent performance (comparable to Node.js, Go for I/O-bound tasks)

**Alternatives Considered:**
- **Django**: Too heavy, slower startup
- **Flask**: Less async support, manual documentation
- **Go/Node.js**: Harder to integrate with quant libraries

### Task Queue: Celery + RabbitMQ

**Why Celery?**
- Mature, battle-tested distributed task queue
- Task prioritization and retry policies
- Integrates well with Python ecosystem
- Good monitoring (Flower)

**Why RabbitMQ?**
- Reliable message delivery (AMQP)
- Flexible routing patterns
- Clustering and HA support

**Alternatives Considered:**
- **Redis Streams**: Simpler but less features
- **Kafka**: Overkill for this scale, higher complexity
- **RQ**: Less features, weaker monitoring

### Database: TimescaleDB

**Why TimescaleDB?**
- PostgreSQL with time-series optimization
- Automatic partitioning (hypertables)
- Excellent compression (10-15x)
- Full SQL support for complex queries
- Continuous aggregates for downsampling

**Why not other options?**
- **InfluxDB**: Limited SQL support, vendor lock-in
- **QuestDB**: Faster writes but smaller ecosystem
- **ClickHouse**: Excellent performance but harder to integrate
- **KDB+**: Expensive, proprietary

### C**Why Redis?**
- Sub-millisecond latency
- Pub/Sub for realaching: Redis

-time updates
- Rate limiting support
- Distributed caching

### Exchange Library: CCXT

**Why CCXT?**
- Unified API for 100+ exchanges
- Well-tested, production-ready
- Handles rate limits, authentication, etc.
- Supports both REST and WebSocket

**Alternatives:**
- **binance-connector-python**: Binance-specific, slightly faster
- **python-binance**: Older, less maintained

### Frontend: React + lightweight-charts

**Why lightweight-charts (TradingView)?**
- High-performance canvas rendering
- Professional-grade charting
- Small bundle size
- Easy to customize

**Alternatives:**
- **TradingView Advanced Charts**: Requires license
- **D3.js**: Too complex, slower
- **Chart.js**: Not optimized for financial data

### ML: PyTorch

**Why PyTorch?**
- Research-grade flexibility
- Dynamic computation graphs
- Large ecosystem
- Easy debugging

**Alternatives:**
- **TensorFlow**: More production tools, but steeper learning curve
- **scikit-learn**: Good for simpler models

## Potential Pitfalls and Mitigations

### 1. Overfitting

**Problem**: Strategies that look great on historical data fail in live trading.

**Mitigations:**
- Walk-forward optimization (out-of-sample testing)
- Regularization in ML models
- Robustness testing (Monte Carlo, sensitivity analysis)
- Use of hold-out periods
- Limit number of parameters (Occam's razor)

### 2. Survivorship Bias

**Problem**: Backtesting only on currently-trading assets ignores delisted/failed projects.

**Mitigations:**
- Include delisted pairs in backtest universe
- Regular universe rebalancing
- Use point-in-time data

### 3. Funding Rate Realism

**Problem**: Funding rates vary significantly over time and can be negative.

**Mitigations:**
- Use historical funding rate data in backtests
- Simulate actual funding times (every 8 hours)
- Account for funding in position sizing

### 4. Binance Rate Limits

**Problem**: Aggressive requests can lead to IP bans.

**Mitigations:**
- Implement exponential backoff
- Cache aggressively (Redis)
- Use WebSocket for real-time data
- Distribute requests across multiple API keys if needed
- Monitor rate limit headers

### 5. Latency

**Problem**: Millisecond delays can cost money in fast-moving markets.

**Mitigations:**
- Co-locate servers near exchange (AWS Tokyo/Singapore)
- Use async processing
- Connection pooling
- Optimize database queries
- Consider FPGA/low-latency solutions for HFT

### 6. Data Quality

**Problem**: Bad data leads to bad signals.

**Mitigations:**
- Cross-validate with multiple data sources
- Implement outlier detection
- Gap detection and handling
- Regular data quality audits

### 7. Execution Risk

**Problem**: Orders don't fill at expected prices.

**Mitigations:**
- Realistic slippage modeling
- Use maker orders when possible
- Order throttling
- Partial fill handling

### 8. Leverage Risk

**Problem**: High leverage amplifies losses.

**Mitigations:**
- Conservative leverage defaults (10x max)
- Position sizing limits
- Circuit breakers
- Daily drawdown limits

## MVP Features (Phase 1)

### Must-Have

1. **Data Pipeline**
   - [ ] Binance Futures OHLCV via REST
   - [ ] Real-time price via WebSocket
   - [ ] TimescaleDB storage
   - [ ] Redis caching

2. **Backtesting**
   - [ ] Vectorized backtest engine
   - [ ] Realistic fees (tiered Binance)
   - [ ] Basic metrics (PnL, Sharpe, max DD)
   - [ ] 2-3 simple strategies (SMA, RSI)

3. **Live Trading**
   - [ ] Market/limit order execution
   - [ ] Basic risk limits
   - [ ] Paper trading mode

4. **Dashboard**
   - [ ] Real-time price chart
   - [ ] Position overview
   - [ ] Simple backtest viewer

### Timeline: 6-8 weeks

## Phase 2: Production Hardening (Weeks 9-14)

- [ ] Advanced risk management
- [ ] Multi-symbol portfolio
- [ ] Complete metrics (Monte Carlo)
- [ ] Strategy versioning
- [ ] Alerting system

## Phase 3: Advanced Features (Weeks 15-22)

- [ ] ML pipeline
- [ ] Hyperparameter optimization (Optuna)
- [ ] Portfolio optimization (CVXPY)
- [ ] Jupyter integration

## Phase 4: Enterprise Features (Weeks 23-30)

- [ ] HashiCorp Vault integration
- [ ] Audit logging
- [ ] IP restrictions
- [ ] Multi-tenant support

## Project Structure

```
Quant/
├── src/
│   ├── api/           # FastAPI endpoints
│   ├── data/          # Data ingestion
│   ├── strategies/    # Strategy implementations
│   ├── backtest/      # Backtesting engine
│   ├── models/        # Database models
│   └── utils/         # Utilities (config, auth)
├── tests/             # Test suite
├── docs/              # Documentation
├── docker-compose.yml
├── Dockerfile
└── requirements.txt
```

## API Endpoints

### Data
- `GET /api/v1/data/ohlcv` - Get OHLCV candles
- `GET /api/v1/data/funding/{symbol}` - Get funding rates
- `GET /api/v1/data/open-interest/{symbol}` - Get OI history

### Strategies
- `GET /api/v1/strategies` - List strategies
- `POST /api/v1/strategies` - Create strategy
- `GET /api/v1/strategies/{name}` - Get strategy details

### Backtesting
- `POST /api/v1/backtest` - Run backtest
- `GET /api/v1/backtest/{id}` - Get backtest results

### Trading
- `GET /api/v1/positions` - Get positions
- `POST /api/v1/orders` - Place order
- `DELETE /api/v1/orders/{id}` - Cancel order

### WebSocket
- `WS /ws/market/{symbol}` - Real-time market data
- `WS /ws/positions` - Position updates

## License

MIT License - See LICENSE file for details.
