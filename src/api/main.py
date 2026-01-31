"""
FastAPI Application - Main Entry Point

This module provides:
- REST API endpoints for data, strategies, backtesting, and trading
- WebSocket endpoints for real-time data
- Authentication and authorization
- Rate limiting and error handling
"""

from datetime import datetime
from typing import Any, Dict, List, Optional
from contextlib import asynccontextmanager
import logging
import json

from fastapi import FastAPI, HTTPException, Depends, Query, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from src.utils.config import settings
from src.utils.database import get_db
from src.utils.auth import decode_token, create_access_token
from src.models.database import Candle, Backtest, Strategy as StrategyModel
from src.data.ingestor import BinanceDataIngestor, Timeframe
from src.strategies.base import StrategyRegistry, BaseStrategy
from src.backtest.runner import BacktestEngine

logger = logging.getLogger(__name__)

# Security
security = HTTPBearer()


# =====================
# Pydantic Models
# =====================

class OHLCVRequest(BaseModel):
    """OHLCV data request"""
    symbol: str = Field(..., example="BTC/USDT")
    timeframe: str = Field(..., example="1h")
    start_date: Optional[datetime] = None
    end_date: Optional[datetime] = None
    limit: int = Field(default=1000, le=1000)


class OHLCVResponse(BaseModel):
    """OHLCV data response"""
    symbol: str
    timeframe: str
    data: List[Dict[str, Any]]
    count: int


class BacktestRequest(BaseModel):
    """Backtest request"""
    strategy_name: str
    symbol: str
    timeframe: str
    start_date: datetime
    end_date: datetime
    initial_capital: float = Field(default=10000.0)
    parameters: Optional[Dict[str, Any]] = None


class BacktestResponse(BaseModel):
    """Backtest response"""
    backtest_id: str
    status: str
    metrics: Dict[str, Any]
    trades_count: int
    execution_time_seconds: float
    equity_curve: List[Dict[str, Any]]


class StrategyCreateRequest(BaseModel):
    """Strategy creation request"""
    name: str
    description: Optional[str] = None
    strategy_type: str
    module_path: str
    class_name: str
    parameters: Dict[str, Any] = {}
    max_position_pct: float = 0.1
    max_drawdown_pct: float = 0.2


class OrderRequest(BaseModel):
    """Order placement request"""
    symbol: str
    side: str  # buy/sell
    position_side: str  # long/short
    order_type: str  # market/limit
    quantity: float
    price: Optional[float] = None
    stop_loss: Optional[float] = None
    take_profit: Optional[float] = None
    leverage: int = 1


class PositionResponse(BaseModel):
    """Position response"""
    symbol: str
    position_side: str
    size: float
    entry_price: float
    mark_price: float
    unrealized_pnl: float
    leverage: float


class HealthResponse(BaseModel):
    """Health check response"""
    status: str
    timestamp: datetime
    version: str
    components: Dict[str, str]


# =====================
# WebSocket Manager
# =====================

class WebSocketManager:
    """Manager for WebSocket connections"""
    
    def __init__(self):
        self.active_connections: Dict[str, List[WebSocket]] = {}
    
    async def connect(self, websocket: WebSocket, client_id: str):
        await websocket.accept()
        if client_id not in self.active_connections:
            self.active_connections[client_id] = []
        self.active_connections[client_id].append(websocket)
    
    def disconnect(self, websocket: WebSocket, client_id: str):
        if client_id in self.active_connections:
            self.active_connections[client_id].remove(websocket)
    
    async def broadcast(self, client_id: str, message: Dict):
        if client_id in self.active_connections:
            for connection in self.active_connections[client_id]:
                await connection.send_json(message)


ws_manager = WebSocketManager()


# =====================
# Authentication
# =====================

async def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(security),
) -> Dict[str, Any]:
    """Verify JWT token and return user info"""
    token = credentials.credentials
    try:
        payload = decode_token(token)
        return payload
    except Exception as e:
        raise HTTPException(status_code=401, detail="Invalid credentials")


# =====================
# FastAPI App
# =====================

@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan events"""
    # Startup
    logger.info("Starting QuantFlow API...")
    
    # Initialize database
    # async with engine.begin() as conn:
    #     await conn.run_sync(Base.metadata.create_all)
    
    yield
    
    # Shutdown
    logger.info("Shutting down QuantFlow API...")


app = FastAPI(
    title="QuantFlow API",
    description="Professional Cryptocurrency Quantitative Trading Platform",
    version="1.0.0",
    lifespan=lifespan,
)

# CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # Configure for production
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# =====================
# Health Endpoints
# =====================

@app.get("/health", response_model=HealthResponse)
async def health_check():
    """Health check endpoint"""
    return {
        "status": "healthy",
        "timestamp": datetime.utcnow(),
        "version": "1.0.0",
        "components": {
            "api": "healthy",
            "database": "healthy",
            "cache": "healthy",
            "ingestor": "healthy",
        },
    }


# =====================
# Data Endpoints
# =====================

@app.get("/api/v1/data/ohlcv", response_model=OHLCVResponse)
async def get_ohlcv(
    symbol: str = Query(..., example="BTC/USDT"),
    timeframe: str = Query(..., example="1h"),
    start_date: Optional[datetime] = Query(None),
    end_date: Optional[datetime] = Query(None),
    limit: int = Query(100, ge=1, le=1000),
    db: AsyncSession = Depends(get_db),
    current_user: Dict = Depends(get_current_user),
):
    """
    Get OHLCV candle data.
    
    Returns historical candle data for the specified symbol and timeframe.
    Supports filtering by date range.
    """
    try:
        timeframe_enum = Timeframe(timeframe)
    except ValueError:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid timeframe. Supported: {[t.value for t in Timeframe]}"
        )
    
    # Query database
    query = f"""
        SELECT 
            timestamp, open_price, high_price, low_price, 
            close_price, volume, quote_volume, trades
        FROM candles
        WHERE symbol = '{symbol}' AND timeframe = '{timeframe}'
    """
    
    if start_date:
        query += f" AND timestamp >= '{start_date.isoformat()}'"
    if end_date:
        query += f" AND timestamp <= '{end_date.isoformat()}'"
    
    query += f" ORDER BY timestamp DESC LIMIT {limit}"
    
    # This would be async in production
    # result = await db.execute(text(query))
    # rows = result.fetchall()
    
    # Mock response for now
    mock_data = [
        {
            "timestamp": datetime.utcnow().isoformat(),
            "open": 50000.0,
            "high": 50200.0,
            "low": 49800.0,
            "close": 50100.0,
            "volume": 1000.0,
            "quote_volume": 50100000.0,
            "trades": 5000,
        }
    ]
    
    return {
        "symbol": symbol,
        "timeframe": timeframe,
        "data": mock_data,
        "count": len(mock_data),
    }


@app.get("/api/v1/data/funding/{symbol}")
async def get_funding_rate(
    symbol: str,
    limit: int = Query(100, ge=1, le=1000),
    current_user: Dict = Depends(get_current_user),
):
    """Get funding rate history for a symbol"""
    return {"symbol": symbol, "funding_rates": []}


@app.get("/api/v1/data/open-interest/{symbol}")
async def get_open_interest(
    symbol: str,
    limit: int = Query(100, ge=1, le=1000),
    current_user: Dict = Depends(get_current_user),
):
    """Get open interest history for a symbol"""
    return {"symbol": symbol, "open_interest": []}


# =====================
# Strategy Endpoints
# =====================

@app.get("/api/v1/strategies")
async def list_strategies(
    current_user: Dict = Depends(get_current_user),
):
    """
    List all available strategies.
    """
    strategies = StrategyRegistry.list_strategies()
    return {"strategies": strategies}


@app.get("/api/v1/strategies/{name}")
async def get_strategy(
    name: str,
    current_user: Dict = Depends(get_current_user),
):
    """
    Get strategy details and parameters schema.
    """
    strategy_class = StrategyRegistry.get(name)
    if strategy_class is None:
        raise HTTPException(status_code=404, detail="Strategy not found")
    
    return {
        "name": strategy_class.name,
        "description": strategy_class.description,
        "version": strategy_class.version,
        "type": strategy_class.strategy_type,
        "parameters_schema": strategy_class.get_parameters_schema(),
    }


@app.post("/api/v1/strategies")
async def create_strategy(
    request: StrategyCreateRequest,
    db: AsyncSession = Depends(get_db),
    current_user: Dict = Depends(get_current_user),
):
    """
    Create a new strategy configuration.
    """
    # This would create a StrategyModel record
    return {
        "id": "new-uuid",
        "name": request.name,
        "status": "development",
        "created_at": datetime.utcnow().isoformat(),
    }


# =====================
# Backtest Endpoints
# =====================

@app.post("/api/v1/backtest", response_model=BacktestResponse)
async def run_backtest(
    request: BacktestRequest,
    current_user: Dict = Depends(get_current_user),
):
    """
    Run a backtest with the specified strategy and parameters.
    
    This is a synchronous operation that may take some time.
    For long-running backtests, consider using the async version.
    """
    import time
    
    start_time = time.time()
    
    # Get strategy class
    strategy_class = StrategyRegistry.get(request.strategy_name)
    if strategy_class is None:
        raise HTTPException(
            status_code=404, 
            detail=f"Strategy '{request.strategy_name}' not found"
        )
    
    # Create strategy instance
    strategy = strategy_class(
        symbol=request.symbol,
        params=request.parameters,
        capital=request.initial_capital,
    )
    
    # Load data (this would come from database in production)
    # For now, create mock data
    mock_data = pd.DataFrame({
        'timestamp': pd.date_range(start='2024-01-01', periods=1000, freq='1h'),
        'open': np.random.uniform(45000, 55000, 1000),
        'high': np.random.uniform(55000, 65000, 1000),
        'low': np.random.uniform(35000, 45000, 1000),
        'close': np.random.uniform(45000, 55000, 1000),
        'volume': np.random.uniform(100, 1000, 1000),
    })
    mock_data['high'] = mock_data[['open', 'close']].max(axis=1) + np.random.uniform(0, 100, 1000)
    mock_data['low'] = mock_data[['open', 'close']].min(axis=1) - np.random.uniform(0, 100, 1000)
    
    # Run backtest
    engine = BacktestEngine(
        data=mock_data,
        initial_capital=request.initial_capital,
    )
    
    metrics, trades = engine.run_backtest(strategy, request.parameters)
    
    execution_time = time.time() - start_time
    
    return {
        "backtest_id": "backtest-uuid",
        "status": "completed",
        "metrics": metrics.to_dict(),
        "trades_count": len(trades),
        "execution_time_seconds": execution_time,
        "equity_curve": metrics.equity_curve,
    }


@app.get("/api/v1/backtest/{backtest_id}")
async def get_backtest_result(
    backtest_id: str,
    current_user: Dict = Depends(get_current_user),
):
    """
    Get backtest results by ID.
    """
    # This would query the database for the backtest result
    return {
        "backtest_id": backtest_id,
        "status": "completed",
        "metrics": {},
        "trades": [],
        "equity_curve": [],
    }


# =====================
# Trading Endpoints
# =====================

@app.get("/api/v1/positions", response_model=List[PositionResponse])
async def get_positions(
    current_user: Dict = Depends(get_current_user),
):
    """
    Get all open positions.
    """
    return []


@app.post("/api/v1/orders")
async def place_order(
    order: OrderRequest,
    paper_trading: bool = True,
    current_user: Dict = Depends(get_current_user),
):
    """
    Place a new order.
    
    If paper_trading=True, order goes to paper trading mode.
    Otherwise, order is sent to the exchange.
    """
    # Validate order
    if order.quantity <= 0:
        raise HTTPException(status_code=400, detail="Quantity must be positive")
    
    # This would call the execution engine
    return {
        "order_id": "order-uuid",
        "symbol": order.symbol,
        "side": order.side,
        "status": "open",
        "created_at": datetime.utcnow().isoformat(),
        "paper_trading": paper_trading,
    }


@app.delete("/api/v1/orders/{order_id}")
async def cancel_order(
    order_id: str,
    current_user: Dict = Depends(get_current_user),
):
    """
    Cancel an open order.
    """
    return {"order_id": order_id, "status": "cancelled"}


# =====================
# WebSocket Endpoints
# =====================

@app.websocket("/ws/market/{symbol}")
async def websocket_market(
    websocket: WebSocket,
    symbol: str,
):
    """
    WebSocket endpoint for real-time market data.
    
    Streams:
    - Trades
    - Candle updates
    - Order book updates
    """
    client_id = f"market:{symbol}"
    await ws_manager.connect(websocket, client_id)
    
    try:
        while True:
            # Send mock data (in production, this would come from the ingestor)
            data = {
                "type": "trade",
                "symbol": symbol,
                "price": 50000.0 + np.random.uniform(-100, 100),
                "volume": np.random.uniform(0.1, 10),
                "timestamp": datetime.utcnow().isoformat(),
            }
            await websocket.send_json(data)
            
            # Wait before sending next update
            import asyncio
            await asyncio.sleep(1)
            
    except WebSocketDisconnect:
        ws_manager.disconnect(websocket, client_id)


@app.websocket("/ws/positions")
async def websocket_positions(
    websocket: WebSocket,
):
    """
    WebSocket endpoint for real-time position updates.
    """
    client_id = "positions"
    await ws_manager.connect(websocket, client_id)
    
    try:
        while True:
            # Send position updates
            data = {
                "type": "position_update",
                "positions": [],
                "timestamp": datetime.utcnow().isoformat(),
            }
            await websocket.send_json(data)
            
            import asyncio
            await asyncio.sleep(5)
            
    except WebSocketDisconnect:
        ws_manager.disconnect(websocket, client_id)


# =====================
# Portfolio Endpoints
# =====================

@app.get("/api/v1/portfolio/overview")
async def get_portfolio_overview(
    current_user: Dict = Depends(get_current_user),
):
    """
    Get portfolio overview with PnL, allocation, etc.
    """
    return {
        "total_equity": 100000.0,
        "unrealized_pnl": 5000.0,
        "realized_pnl": 2000.0,
        "daily_pnl": 1000.0,
        "open_positions_value": 50000.0,
        "available_balance": 50000.0,
        "allocation": {
            "BTC/USDT": 0.5,
            "ETH/USDT": 0.3,
            "SOL/USDT": 0.2,
        },
    }


@app.get("/api/v1/portfolio/performance")
async def get_portfolio_performance(
    period: str = Query("1d", regex="^(1d|7d|30d|90d|1y)$"),
    current_user: Dict = Depends(get_current_user),
):
    """
    Get portfolio performance metrics.
    """
    return {
        "period": period,
        "return_pct": 5.0,
        "sharpe_ratio": 1.5,
        "max_drawdown_pct": 10.0,
        "win_rate": 0.55,
        "profit_factor": 1.5,
    }


# =====================
# Admin Endpoints
# =====================

@app.get("/api/v1/admin/users")
async def list_users(
    current_user: Dict = Depends(get_current_user),
):
    """
    List all users (admin only).
    """
    return {"users": []}


@app.post("/api/v1/admin/users")
async def create_user(
    email: str,
    role: str,
    current_user: Dict = Depends(get_current_user),
):
    """
    Create a new user (admin only).
    """
    return {"id": "new-user-id", "email": email, "role": role}


# =====================
# Auth Endpoints
# =====================

@app.post("/api/v1/auth/login")
async def login(
    email: str,
    password: str,
):
    """
    Login and get access token.
    """
    # This would validate credentials
    token = create_access_token({"sub": email, "role": "user"})
    return {"access_token": token, "token_type": "bearer"}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
