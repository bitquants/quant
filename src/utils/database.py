"""
Database utilities and connection management.
"""

from contextlib import asynccontextmanager
from typing import AsyncGenerator, Optional
import logging

from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine, async_sessionmaker
from sqlalchemy.pool import NullPool
from sqlalchemy import create_engine, text

from src.utils.config import settings

logger = logging.getLogger(__name__)

# Async engine for FastAPI
async_engine = create_async_engine(
    settings.database_url,
    pool_size=settings.database_pool_size,
    max_overflow=settings.database_max_overflow,
    echo=settings.debug,
)

# Async session factory
async_session_factory = async_sessionmaker(
    async_engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autocommit=False,
    autoflush=False,
)


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """
    Dependency for FastAPI to get database session.
    Ensures proper cleanup after request.
    """
    async with async_session_factory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()


@asynccontextmanager
async def get_db_context() -> AsyncGenerator[AsyncSession, None]:
    """
    Context manager for database sessions outside of FastAPI.
    """
    async with async_session_factory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()


async def init_db():
    """Initialize database tables"""
    from src.models.database import Base
    
    async with async_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    
    logger.info("Database initialized")


async def close_db():
    """Close database connections"""
    await async_engine.dispose()
    logger.info("Database connections closed")


class DatabaseHealthCheck:
    """Database health check utilities"""
    
    @staticmethod
    async def check_connection() -> bool:
        """Check if database is reachable"""
        try:
            async with async_session_factory() as session:
                await session.execute(text("SELECT 1"))
                return True
        except Exception as e:
            logger.error(f"Database connection failed: {e}")
            return False
    
    @staticmethod
    async def get_table_sizes() -> dict:
        """Get sizes of major tables"""
        query = """
        SELECT 
            relname AS table_name,
            pg_size_pretty(pg_relation_size(relid)) AS size
        FROM pg_stat_user_tables
        ORDER BY pg_relation_size(relid) DESC
        LIMIT 10
        """
        try:
            async with async_session_factory() as session:
                result = await session.execute(text(query))
                rows = result.fetchall()
                return {row[0]: row[1] for row in rows}
        except Exception as e:
            logger.error(f"Failed to get table sizes: {e}")
            return {}


class DataRepository:
    """Generic data repository for common database operations"""
    
    def __init__(self, session: AsyncSession):
        self.session = session
    
    async def get_candles(
        self,
        symbol: str,
        timeframe: str,
        start_date,
        end_date,
        limit: int = 1000,
    ) -> list:
        """Get OHLCV candles"""
        query = text("""
            SELECT 
                timestamp, open_price, high_price, low_price,
                close_price, volume, quote_volume, trades
            FROM candles
            WHERE symbol = :symbol 
                AND timeframe = :timeframe
                AND timestamp >= :start_date
                AND timestamp <= :end_date
            ORDER BY timestamp ASC
            LIMIT :limit
        """)
        
        result = await self.session.execute(
            query,
            {
                "symbol": symbol,
                "timeframe": timeframe,
                "start_date": start_date,
                "end_date": end_date,
                "limit": limit,
            }
        )
        return result.fetchall()
    
    async def get_latest_candle(
        self,
        symbol: str,
        timeframe: str,
    ) -> Optional[dict]:
        """Get the latest candle for a symbol"""
        query = text("""
            SELECT 
                timestamp, open_price, high_price, low_price,
                close_price, volume, quote_volume, trades
            FROM candles
            WHERE symbol = :symbol AND timeframe = :timeframe
            ORDER BY timestamp DESC
            LIMIT 1
        """)
        
        result = await self.session.execute(
            query, {"symbol": symbol, "timeframe": timeframe}
        )
        row = result.fetchone()
        
        if row:
            return {
                "timestamp": row[0],
                "open": row[1],
                "high": row[2],
                "low": row[3],
                "close": row[4],
                "volume": row[5],
                "quote_volume": row[6],
                "trades": row[7],
            }
        return None
    
    async def insert_candles(self, candles: list) -> int:
        """Bulk insert candles"""
        if not candles:
            return 0
        
        query = text("""
            INSERT INTO candles (
                symbol, timeframe, timestamp,
                open_price, high_price, low_price, close_price,
                volume, quote_volume, trades, is_complete
            ) VALUES (
                :symbol, :timeframe, :timestamp,
                :open_price, :high_price, :low_price, :close_price,
                :volume, :quote_volume, :trades, :is_complete
            )
            ON CONFLICT (symbol, timeframe, timestamp) DO NOTHING
        """)
        
        result = await self.session.execute(
            query,
            [
                {
                    "symbol": c.symbol,
                    "timeframe": c.timeframe,
                    "timestamp": c.timestamp,
                    "open_price": c.open,
                    "high_price": c.high,
                    "low_price": c.low,
                    "close_price": c.close,
                    "volume": c.volume,
                    "quote_volume": c.quote_volume,
                    "trades": c.trades,
                    "is_complete": c.is_complete,
                }
                for c in candles
            ]
        )
        
        await self.session.commit()
        return result.rowcount
    
    async def get_funding_rates(
        self,
        symbol: str,
        limit: int = 100,
    ) -> list:
        """Get funding rate history"""
        query = text("""
            SELECT symbol, timestamp, rate, rate_percentage, settle_time
            FROM funding_rates
            WHERE symbol = :symbol
            ORDER BY timestamp DESC
            LIMIT :limit
        """)
        
        result = await self.session.execute(
            query, {"symbol": symbol, "limit": limit}
        )
        return result.fetchall()
    
    async def save_backtest_result(
        self,
        backtest_id: str,
        metrics: dict,
        equity_curve: list,
    ) -> bool:
        """Save backtest results"""
        from sqlalchemy import text
        
        query = text("""
            UPDATE backtests SET
                metrics_json = :metrics_json,
                equity_curve_json = :equity_curve_json,
                status = 'completed',
                execution_time_seconds = :execution_time
            WHERE id = :backtest_id
        """)
        
        await self.session.execute(
            query,
            {
                "backtest_id": backtest_id,
                "metrics_json": str(metrics),
                "equity_curve_json": str(equity_curve),
                "execution_time": metrics.get("execution_time", 0),
            }
        )
        
        await self.session.commit()
        return True
