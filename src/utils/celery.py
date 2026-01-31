"""
Celery configuration for background tasks.
"""

import os
from celery import Celery
from kombu import Queue

from src.utils.config import settings

# Create Celery app
celery_app = Celery(
    "quantflow",
    broker=settings.rabbitmq_url,
    backend=settings.redis_url,
)

# Celery configuration
celery_app.conf.update(
    task_serializer=settings.celery_task_serializer,
    result_serializer=settings.celery_result_serializer,
    accept_content=settings.celery_accept_content,
    timezone=settings.celery_timezone,
    enable_utc=True,
    
    # Task execution settings
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    task_time_limit=3600,  # 1 hour max
    task_soft_time_limit=3000,  # 50 min soft limit
    
    # Retry settings
    task_default_retry_delay=60,
    task_max_retries=3,
    
    # Result settings
    result_expires=86400,  # 24 hours
    result_persistent=True,
    
    # Queue configuration
    task_queues=(
        Queue('data', routing_key='data.#'),
        Queue('backtest', routing_key='backtest.#'),
        Queue('training', routing_key='training.#'),
        Queue('default', routing_key='default.#'),
    ),
    task_routes={
        'tasks.data.*': {'queue': 'data'},
        'tasks.backtest.*': {'queue': 'backtest'},
        'tasks.training.*': {'queue': 'training'},
    },
    
    # Worker settings
    worker_prefetch_multiplier=1,
    worker_concurrency=4,
)


# =====================
# Task Definitions
# =====================

@celery_app.task(bind=True, name="tasks.fetch_ohlcv")
def fetch_ohlcv_task(
    self,
    symbol: str,
    timeframe: str,
    start_date: str,
    end_date: str,
    limit: int = 1000,
):
    """Fetch OHLCV data from Binance"""
    from src.data.ingestor import BinanceDataIngestor, Timeframe
    import asyncio
    import redis.asyncio as redis
    
    async def _fetch():
        r = redis.from_url(settings.redis_url)
        try:
            # Import here to avoid circular imports
            from src.utils.database import async_session_factory
            from sqlalchemy.ext.asyncio import AsyncSession
            
            async with async_session_factory() as session:
                ingestor = BinanceDataIngestor(redis_client=r, db_session=session)
                
                tf = Timeframe(timeframe)
                candles = await ingestor.backfill_historical_data(
                    symbol=symbol,
                    timeframe=tf,
                    start_date=start_date,
                    end_date=end_date,
                )
                
                # Save to database
                from src.utils.database import DataRepository
                repo = DataRepository(session)
                await repo.insert_candles(candles)
                
                return {"symbol": symbol, "count": len(candles)}
        finally:
            await r.close()
    
    return asyncio.run(_fetch())


@celery_app.task(bind=True, name="tasks.run_backtest")
def run_backtest_task(
    self,
    strategy_name: str,
    symbol: str,
    timeframe: str,
    start_date: str,
    end_date: str,
    initial_capital: float,
    parameters: dict,
):
    """Run backtest in background"""
    import pandas as pd
    import numpy as np
    from datetime import datetime
    from src.strategies.base import StrategyRegistry
    from src.backtest.runner import BacktestEngine
    
    # Create mock data for demonstration
    # In production, this would load from database
    dates = pd.date_range(start=start_date, end=end_date, freq='1h')
    n = len(dates)
    
    data = pd.DataFrame({
        'timestamp': dates,
        'open': np.cumsum(np.random.randn(n)) + 50000,
        'high': np.cumsum(np.random.randn(n)) + 50200,
        'low': np.cumsum(np.random.randn(n)) + 49800,
        'close': np.cumsum(np.random.randn(n)) + 50000,
        'volume': np.random.uniform(100, 1000, n),
    })
    data['high'] = data[['open', 'close']].max(axis=1) + np.abs(np.random.randn(n) * 100)
    data['low'] = data[['open', 'close']].min(axis=1) - np.abs(np.random.randn(n) * 100)
    
    # Get strategy and run backtest
    strategy_class = StrategyRegistry.get(strategy_name)
    if strategy_class is None:
        return {"error": f"Strategy {strategy_name} not found"}
    
    strategy = strategy_class(symbol=symbol, params=parameters, capital=initial_capital)
    engine = BacktestEngine(data=data, initial_capital=initial_capital)
    metrics, trades = engine.run_backtest(strategy, parameters)
    
    return {
        "metrics": metrics.to_dict(),
        "trades_count": len(trades),
        "equity_curve": metrics.equity_curve,
    }


@celery_app.task(bind=True, name="tasks.train_ml_model")
def train_ml_model_task(
    self,
    symbol: str,
    timeframe: str,
    model_type: str,
    epochs: int = 100,
):
    """Train ML model for signal generation"""
    # This would integrate with PyTorch pipeline
    return {"status": "training_started", "symbol": symbol, "model_type": model_type}


@celery_app.task(bind=True, name="tasks.backfill_data")
def backfill_data_task(
    self,
    symbols: list,
    timeframes: list,
    start_date: str,
    end_date: str,
):
    """Backfill historical data for multiple symbols"""
    from src.data.ingestor import BinanceDataIngestor, Timeframe
    import asyncio
    import redis.asyncio as redis
    
    async def _backfill():
        r = redis.from_url(settings.redis_url)
        results = []
        
        try:
            from src.utils.database import async_session_factory
            
            for symbol in symbols:
                for tf_str in timeframes:
                    try:
                        async with async_session_factory() as session:
                            ingestor = BinanceDataIngestor(redis_client=r, db_session=session)
                            tf = Timeframe(tf_str)
                            
                            candles = await ingestor.backfill_historical_data(
                                symbol=symbol,
                                timeframe=tf,
                                start_date=start_date,
                                end_date=end_date,
                            )
                            
                            from src.utils.database import DataRepository
                            repo = DataRepository(session)
                            count = await repo.insert_candles(candles)
                            
                            results.append({
                                "symbol": symbol,
                                "timeframe": tf_str,
                                "candles": count,
                            })
                    except Exception as e:
                        results.append({
                            "symbol": symbol,
                            "timeframe": tf_str,
                            "error": str(e),
                        })
        finally:
            await r.close()
        
        return results
    
    return asyncio.run(_backfill())


@celery_app.task(name="tasks.cleanup_expired_data")
def cleanup_expired_data_task(days: int = 90):
    """Clean up old data beyond retention period"""
    from src.utils.database import get_db_context
    from sqlalchemy import text
    
    async def _cleanup():
        async with get_db_context() as session:
            # Delete old candles (older than specified days)
            query = text("""
                DELETE FROM candles
                WHERE timestamp < NOW() - INTERVAL ':days days'
            """)
            result = await session.execute(query, {"days": days})
            
            await session.commit()
            return {"deleted_candles": result.rowcount}
    
    return asyncio.run(_cleanup())


# =====================
# Celery Beat Schedule
# =====================

celery_app.conf.beat_schedule = {
    'fetch-ohlcv-1m': {
        'task': 'tasks.fetch_ohlcv',
        'schedule': 60.0,  # Every minute
        'args': ('BTC/USDT', '1m'),
    },
    'fetch-ohlcv-1h': {
        'task': 'tasks.fetch_ohlcv',
        'schedule': 300.0,  # Every 5 minutes
        'args': ('BTC/USDT', '1h'),
    },
    'cleanup-data': {
        'task': 'tasks.cleanup_expired_data',
        'schedule': 86400.0,  # Daily
        'kwargs': {'days': 90},
    },
}
