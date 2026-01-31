"""
SQLAlchemy models for QuantFlow (TimescaleDB).
"""

from datetime import datetime
from typing import List
import uuid

from sqlalchemy import Column, String, Text, Float, Integer, Boolean, DateTime, BigInteger, Index
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import declarative_base
from sqlalchemy.sql.schema import ForeignKey

import pandas as pd

Base = declarative_base()


class User(Base):
    """
    User account (minimal for strategy ownership).
    """
    __tablename__ = "users"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    email = Column(String(255), unique=True, nullable=True)
    created_at = Column(DateTime(True), default=datetime.utcnow)

    __table_args__ = {'schema': 'public'}


class Candle(Base):
    """
    OHLCV candle data (hypertable).
    """
    __tablename__ = "candles"

    id = Column(BigInteger)
    symbol = Column(String(20), primary_key=True, nullable=False)
    timeframe = Column(String(10), primary_key=True, nullable=False)
    timestamp = Column(DateTime(True), primary_key=True, nullable=False)
    open_price = Column(Float, nullable=False)
    high_price = Column(Float, nullable=False)
    low_price = Column(Float, nullable=False)
    close_price = Column(Float, nullable=False)
    volume = Column(Float, default=0)
    quote_volume = Column(Float, default=0)
    trades = Column(Integer, default=0)
    taker_buy_volume = Column(Float, default=0)
    taker_buy_quote_volume = Column(Float, default=0)
    is_complete = Column(Boolean, default=True)
    created_at = Column(DateTime(True), default=datetime.utcnow)

    __table_args__ = (
        Index('idx_candles_symbol', 'symbol'),
        Index('idx_candles_timestamp', 'timestamp'),
        {'schema': 'public'},
    )


class Strategy(Base):
    """
    Trading strategy definition.
    """
    __tablename__ = "strategies"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)

    # Strategy info
    name = Column(String(100), nullable=False)
    description = Column(Text)
    type = Column(String(50), nullable=False)  # momentum, mean_reversion, etc.
    
    # Code reference
    module_path = Column(String(200))  # Python module path for strategy class
    class_name = Column(String(100))
    git_commit = Column(String(40))  # Version control
    
    # Parameters (stored as JSON)
    parameters_json = Column(Text)  # JSON schema for parameters
    
    # Status
    status = Column(String(20), default='development')  # development/active/paused/archived
    paper_trading = Column(Boolean, default=True)
    
    # Risk settings
    max_position_pct = Column(Float, default=0.1)  # Max % of capital per position
    max_drawdown_pct = Column(Float, default=0.2)  # Max allowed drawdown
    max_leverage = Column(Float, default=10)
    
    # Owner
    owner_id = Column(UUID(as_uuid=True), ForeignKey('users.id'))
    
    # Timing
    created_at = Column(DateTime(True), default=datetime.utcnow)
    updated_at = Column(DateTime(True), default=datetime.utcnow, onupdate=datetime.utcnow)
    
    __table_args__ = (
        Index('idx_strategies_type', 'type'),
        Index('idx_strategies_status', 'status'),
        {'schema': 'public'},
    )


class Backtest(Base):
    """
    Backtest run results.
    """
    __tablename__ = "backtests"
    
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    
    # Strategy reference
    strategy_id = Column(UUID(as_uuid=True), ForeignKey('strategies.id'))
    
    # Backtest configuration
    symbol = Column(String(20), nullable=False)
    timeframe = Column(String(10), nullable=False)
    
    # Date range
    start_date = Column(DateTime(True), nullable=False)
    end_date = Column(DateTime(True), nullable=False)
    
    # Initial capital
    initial_capital = Column(Float, nullable=False)
    
    # Parameters used
    parameters_json = Column(Text)
    
    # Results (JSON for complex structures)
    equity_curve_json = Column(Text)  # Array of {timestamp, equity}
    trades_json = Column(Text)  # Array of trade details
    metrics_json = Column(Text)  # Performance metrics
    
    # Summary metrics
    total_return_pct = Column(Float)
    sharpe_ratio = Column(Float)
    sortino_ratio = Column(Float)
    max_drawdown_pct = Column(Float)
    win_rate = Column(Float)
    profit_factor = Column(Float)
    expectancy = Column(Float)
    total_trades = Column(Integer)
    
    # Status
    status = Column(String(20), default='running')  # running/completed/failed
    error_message = Column(Text)
    
    # Timing
    execution_time_seconds = Column(Float)
    created_at = Column(DateTime(True), default=datetime.utcnow)
    
    __table_args__ = (
        Index('idx_backtests_strategy', 'strategy_id'),
        Index('idx_backtests_dates', 'start_date', 'end_date'),
        {'schema': 'public'},
    )


class Indicator(Base):
    """
    Pre-computed indicators for efficiency.
    """
    __tablename__ = "indicators"
    
    id = Column(BigInteger, primary_key=True)
    
    # Reference
    symbol = Column(String(20), nullable=False, index=True)
    timeframe = Column(String(10), nullable=False)
    timestamp = Column(DateTime(True), nullable=False)
    
    # Indicator name
    name = Column(String(50), nullable=False)
    
    # Value (JSON for array indicators like Bollinger Bands)
    value_json = Column(Text)
    
    created_at = Column(DateTime(True), default=datetime.utcnow)
    
    __table_args__ = (
        Index('idx_indicators_symbol_timeframe_name', 'symbol', 'timeframe', 'name', 'timestamp'),
        {'schema': 'public'},
    )


# =====================
# Database Utilities
# =====================

class DatabaseManager:
    """Database utilities for TimescaleDB operations"""
    
    def __init__(self, engine):
        self.engine = engine
    
    def create_hypertable(self, table_name: str, time_column: str):
        """Convert a regular table to a hypertable"""
        from sqlalchemy import text
        
        with self.engine.connect() as conn:
            conn.execute(text(f"""
                SELECT create_hypertable('{table_name}', '{time_column}');
            """))
            conn.commit()
    
    def create_continuous_aggregate(
        self,
        name: str,
        table_name: str,
        time_column: str,
        group_interval: str,
        columns: List[str],
    ):
        """Create a continuous aggregate for downsampling"""
        from sqlalchemy import text
        
        cols = ', '.join(columns)
        
        with self.engine.connect() as conn:
            conn.execute(text(f"""
                CREATE MATERIALIZED VIEW {name}
                WITH (timescaledb.continuous) AS
                SELECT 
                    symbol,
                    time_bucket('{group_interval}', {time_column}) AS bucket,
                    {cols},
                    COUNT(*) AS count
                FROM {table_name}
                GROUP BY symbol, bucket;
            """))
            conn.commit()
    
    def add_compression(self, table_name: str):
        """Enable compression on old partitions"""
        from sqlalchemy import text
        
        with self.engine.connect() as conn:
            conn.execute(text(f"""
                ALTER TABLE {table_name} SET (
                    timescaledb.compress,
                    timescaledb.compress_segmentby = 'symbol'
                );
            """))
            conn.commit()
    
    def get_latest_candles(
        self,
        symbol: str,
        timeframe: str,
        limit: int = 100,
    ) -> pd.DataFrame:
        """Get latest candles for a symbol"""
        with self.engine.connect() as conn:
            df = pd.read_sql(f"""
                SELECT * FROM candles
                WHERE symbol = '{symbol}' AND timeframe = '{timeframe}'
                ORDER BY timestamp DESC
                LIMIT {limit}
            """, conn)
            return df.iloc[::-1]  # Reverse to chronological order
    
    def get_ohlcv_for_backtest(
        self,
        symbol: str,
        timeframe: str,
        start_date: datetime,
        end_date: datetime,
    ) -> pd.DataFrame:
        """Get OHLCV data for backtesting"""
        with self.engine.connect() as conn:
            df = pd.read_sql(f"""
                SELECT 
                    timestamp,
                    open_price AS open,
                    high_price AS high,
                    low_price AS low,
                    close_price AS close,
                    volume,
                    quote_volume AS quote_volume,
                    trades
                FROM candles
                WHERE 
                    symbol = '{symbol}' 
                    AND timeframe = '{timeframe}'
                    AND timestamp >= '{start_date.isoformat()}'
                    AND timestamp <= '{end_date.isoformat()}'
                ORDER BY timestamp ASC
            """, conn)
            return df
