#!/usr/bin/env python3
"""
Enhanced Data Ingestion Script for QuantFlow
Fetches historical OHLCV, funding rates, and open interest from Binance
for ALL perpetual futures pairs with extensive historical data.
"""

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import List, Optional, Dict
import sys
import os
from dataclasses import dataclass
import argparse

# Add src to path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker
from sqlalchemy import text
import redis.asyncio as redis
import pandas as pd

from src.data.ingestor import BinanceDataIngestor, Timeframe, Candle
from src.utils.config import settings

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)


@dataclass
class IngestionConfig:
    """Configuration for data ingestion"""
    # Time ranges
    ohlcv_days_back: int = 365  # 1 year of OHLCV data
    funding_days_back: int = 365  # 1 year of funding rates
    oi_days_back: int = 90  # 3 months of open interest
    
    # Batch sizes
    symbols_per_batch: int = 10
    batch_delay_seconds: int = 5
    
    # Timeframes to ingest
    timeframes: List[Timeframe] = None
    
    def __post_init__(self):
        if self.timeframes is None:
            self.timeframes = [
                Timeframe.MINUTE_1,
                Timeframe.MINUTE_5,
                Timeframe.MINUTE_15,
                Timeframe.HOUR_1,
                Timeframe.HOUR_4,
                Timeframe.DAY_1,
            ]


class EnhancedDataIngestionManager:
    """Manages comprehensive data ingestion from Binance to TimescaleDB"""
    
    def __init__(self, config: IngestionConfig = None):
        self.config = config or IngestionConfig()
        self.engine = None
        self.async_session = None
        self.redis_client = None
        self.ingestor = None
        self.perp_symbols = []
        self.failed_symbols = []
        
    async def initialize(self):
        """Initialize database and exchange connections"""
        # Database connection - keep async driver for create_async_engine
        db_url = settings.database_url
        # Ensure we're using asyncpg driver
        if 'postgresql://' in db_url and '+asyncpg' not in db_url:
            db_url = db_url.replace('postgresql://', 'postgresql+asyncpg://')
        elif 'postgresql+psycopg2' in db_url:
            db_url = db_url.replace('postgresql+psycopg2', 'postgresql+asyncpg')
        self.engine = create_async_engine(db_url, echo=False)
        self.async_session = async_sessionmaker(self.engine, class_=AsyncSession, expire_on_commit=False)
        
        # Redis connection
        self.redis_client = redis.from_url(settings.redis_url)
        
        # Initialize ingestor
        session = self.async_session()
        self.ingestor = BinanceDataIngestor(
            redis_client=self.redis_client,
            db_session=session,
            symbols=[],  # Will be populated dynamically
            paper_trading=True,
        )
        
        # Load all perpetual futures symbols
        await self._load_perpetual_symbols()
        
    async def _load_perpetual_symbols(self):
        """Fetch all USDT perpetual futures symbols from Binance"""
        try:
            markets = await self.ingestor.exchange.load_markets()
            self.perp_symbols = [
                symbol for symbol, market in markets.items()
                if market.get('type') == 'swap' 
                and market.get('quote') == 'USDT'
                and market.get('active', False)
            ]
            logger.info(f"Found {len(self.perp_symbols)} perpetual futures pairs")
            # Update ingestor with all symbols
            self.ingestor.symbols = self.perp_symbols
        except Exception as e:
            logger.error(f"Error loading markets: {e}")
            # Fallback to major pairs
            self.perp_symbols = [
                "BTC/USDT", "ETH/USDT", "SOL/USDT", "XRP/USDT", "ADA/USDT",
                "DOGE/USDT", "DOT/USDT", "LINK/USDT", "MATIC/USDT", "AVAX/USDT",
                "UNI/USDT", "LTC/USDT", "BCH/USDT", "ETC/USDT", "XLM/USDT",
                "TRX/USDT", "TON/USDT", "NEAR/USDT", "APT/USDT", "ARB/USDT",
                "OP/USDT", "ATOM/USDT", "FIL/USDT", "ALGO/USDT", "VET/USDT",
                "ICP/USDT", "MANA/USDT", "SAND/USDT", "AXS/USDT", "THETA/USDT",
            ]
            self.ingestor.symbols = self.perp_symbols
            
    async def insert_candles(self, candles: List[Candle]):
        """Insert candles into TimescaleDB"""
        if not candles:
            return
            
        async with self.async_session() as session:
            try:
                # Build insert query
                values = []
                for c in candles:
                    values.append({
                        'symbol': c.symbol.replace('/', ''),
                        'timeframe': c.timeframe,
                        'timestamp': c.timestamp,
                        'open_price': c.open,
                        'high_price': c.high,
                        'low_price': c.low,
                        'close_price': c.close,
                        'volume': c.volume,
                        'quote_volume': c.quote_volume,
                        'trades': c.trades,
                        'is_complete': c.is_complete
                    })
                
                # Use bulk insert with ON CONFLICT DO NOTHING
                query = text("""
                    INSERT INTO candles 
                    (symbol, timeframe, timestamp, open_price, high_price, low_price, 
                     close_price, volume, quote_volume, trades, is_complete)
                    VALUES 
                    (:symbol, :timeframe, :timestamp, :open_price, :high_price, :low_price,
                     :close_price, :volume, :quote_volume, :trades, :is_complete)
                    ON CONFLICT (symbol, timeframe, timestamp) DO NOTHING
                """)
                
                await session.execute(query, values)
                await session.commit()
                logger.info(f"Inserted {len(candles)} candles into database")
                
            except Exception as e:
                await session.rollback()
                logger.error(f"Error inserting candles: {e}")
                raise
                
    async def insert_funding_rates(self, symbol: str, rates: List):
        """Insert funding rates into TimescaleDB"""
        if not rates:
            return
            
        async with self.async_session() as session:
            try:
                values = []
                for r in rates:
                    values.append({
                        'symbol': symbol.replace('/', ''),
                        'timestamp': r.timestamp,
                        'rate': r.rate,
                        'rate_percentage': r.rate * 100,
                        'settle_time': r.settle_time
                    })
                
                query = text("""
                    INSERT INTO funding_rates 
                    (symbol, timestamp, rate, rate_percentage, settle_time)
                    VALUES 
                    (:symbol, :timestamp, :rate, :rate_percentage, :settle_time)
                    ON CONFLICT (symbol, timestamp) DO NOTHING
                """)
                
                await session.execute(query, values)
                await session.commit()
                logger.info(f"Inserted {len(rates)} funding rates for {symbol}")
                
            except Exception as e:
                await session.rollback()
                logger.error(f"Error inserting funding rates: {e}")
                
    async def insert_open_interest(self, symbol: str, oi_data: pd.DataFrame):
        """Insert open interest data into TimescaleDB"""
        if oi_data.empty:
            return
            
        async with self.async_session() as session:
            try:
                values = []
                for _, row in oi_data.iterrows():
                    values.append({
                        'symbol': symbol.replace('/', ''),
                        'timestamp': row['timestamp'],
                        'open_interest': row['open_interest'],
                        'open_interest_value': row['open_interest'] * row.get('price', 0),
                        'volume_ratio': row.get('volume_ratio', 0)
                    })
                
                query = text("""
                    INSERT INTO open_interest 
                    (symbol, timestamp, open_interest, open_interest_value, volume_ratio)
                    VALUES 
                    (:symbol, :timestamp, :open_interest, :open_interest_value, :volume_ratio)
                    ON CONFLICT (symbol, timestamp) DO NOTHING
                """)
                
                await session.execute(query, values)
                await session.commit()
                logger.info(f"Inserted {len(values)} open interest records for {symbol}")
                
            except Exception as e:
                await session.rollback()
                logger.error(f"Error inserting open interest: {e}")
    
    async def ingest_ohlcv_for_symbol(
        self, 
        symbol: str, 
        timeframe: Timeframe,
        days_back: int = None
    ) -> int:
        """Ingest OHLCV data for a single symbol and timeframe"""
        days = days_back or self.config.ohlcv_days_back
        since = datetime.now(timezone.utc) - timedelta(days=days)
        
        total_candles = 0
        current_since = since
        
        # Fetch data in chunks to get full history
        while True:
            try:
                candles = await self.ingestor.fetch_ohlcv(
                    symbol=symbol,
                    timeframe=timeframe,
                    since=current_since,
                    limit=1000,
                )
                
                if not candles:
                    break
                
                await self.insert_candles(candles)
                total_candles += len(candles)
                
                # Update since to get next batch
                last_timestamp = candles[-1].timestamp
                if last_timestamp <= current_since:
                    break
                current_since = last_timestamp
                
                # Small delay to avoid rate limits
                await asyncio.sleep(0.2)
                
                # If we got less than 1000 candles, we've reached the end
                if len(candles) < 1000:
                    break
                    
            except Exception as e:
                logger.error(f"Error fetching OHLCV for {symbol} {timeframe.value}: {e}")
                self.failed_symbols.append((symbol, timeframe.value, 'ohlcv'))
                break
        
        return total_candles
                
    async def ingest_ohlcv_data(
        self, 
        symbols: Optional[List[str]] = None,
        timeframes: Optional[List[Timeframe]] = None,
        days_back: int = None
    ):
        """Ingest OHLCV data for specified symbols across multiple timeframes"""
        symbols = symbols or self.perp_symbols
        timeframes = timeframes or self.config.timeframes
        days = days_back or self.config.ohlcv_days_back
        
        logger.info(f"Ingesting OHLCV data for {len(symbols)} symbols across {len(timeframes)} timeframes")
        logger.info(f"Data range: {days} days back")
        
        total_candles = 0
        
        for timeframe in timeframes:
            logger.info(f"\n--- Processing timeframe: {timeframe.value} ---")
            
            for i, symbol in enumerate(symbols):
                try:
                    candles = await self.ingest_ohlcv_for_symbol(symbol, timeframe, days)
                    total_candles += candles
                    
                    if candles > 0:
                        logger.info(f"✓ {symbol} {timeframe.value}: {candles} candles")
                    
                    # Batch delay to avoid rate limits
                    if (i + 1) % self.config.symbols_per_batch == 0:
                        logger.info(f"Processed {i+1}/{len(symbols)} symbols. Pausing...")
                        await asyncio.sleep(self.config.batch_delay_seconds)
                    else:
                        await asyncio.sleep(0.1)
                        
                except Exception as e:
                    logger.error(f"✗ {symbol} {timeframe.value}: {e}")
                    self.failed_symbols.append((symbol, timeframe.value, 'ohlcv'))
        
        logger.info(f"\nTotal OHLCV candles ingested: {total_candles}")
        return total_candles
        
    async def ingest_funding_rates(
        self,
        symbols: Optional[List[str]] = None,
        days_back: int = None
    ):
        """Ingest funding rate data with extended history"""
        symbols = symbols or self.perp_symbols
        days = days_back or self.config.funding_days_back
        
        # Calculate limit based on days (funding happens every 8 hours = 3 times per day)
        limit = min(days * 3, 1000)  # Max 1000 records
        
        logger.info(f"Ingesting funding rates for {len(symbols)} symbols ({days} days)")
        
        total_rates = 0
        for i, symbol in enumerate(symbols):
            try:
                rates = await self.ingestor.fetch_funding_rate(symbol, limit=limit)
                if rates:
                    await self.insert_funding_rates(symbol, rates)
                    total_rates += len(rates)
                    logger.info(f"✓ {symbol}: {len(rates)} funding rates")
                
                # Batch delay
                if (i + 1) % self.config.symbols_per_batch == 0:
                    await asyncio.sleep(self.config.batch_delay_seconds)
                else:
                    await asyncio.sleep(0.1)
                    
            except Exception as e:
                logger.error(f"✗ {symbol}: {e}")
                self.failed_symbols.append((symbol, 'funding'))
                
        logger.info(f"Total funding rates ingested: {total_rates}")
        return total_rates
        
    async def ingest_open_interest(
        self,
        symbols: Optional[List[str]] = None,
        days_back: int = None
    ):
        """Ingest open interest data"""
        symbols = symbols or self.perp_symbols
        days = days_back or self.config.oi_days_back
        
        # OI data is typically available at lower frequency
        limit = min(days * 24, 500)  # Hourly data, max 500
        
        logger.info(f"Ingesting open interest for {len(symbols)} symbols ({days} days)")
        
        total_records = 0
        for i, symbol in enumerate(symbols):
            try:
                oi_data = await self.ingestor.fetch_open_interest(symbol, limit=limit)
                if not oi_data.empty:
                    await self.insert_open_interest(symbol, oi_data)
                    total_records += len(oi_data)
                    logger.info(f"✓ {symbol}: {len(oi_data)} OI records")
                
                # Batch delay
                if (i + 1) % self.config.symbols_per_batch == 0:
                    await asyncio.sleep(self.config.batch_delay_seconds)
                else:
                    await asyncio.sleep(0.1)
                    
            except Exception as e:
                logger.error(f"✗ {symbol}: {e}")
                self.failed_symbols.append((symbol, 'oi'))
                
        logger.info(f"Total open interest records ingested: {total_records}")
        return total_records
    
    async def get_data_summary(self) -> Dict:
        """Get comprehensive summary of ingested data"""
        async with self.async_session() as session:
            try:
                # Candle summary by symbol and timeframe
                candle_result = await session.execute(text("""
                    SELECT symbol, timeframe, COUNT(*) as count,
                           MIN(timestamp) as earliest,
                           MAX(timestamp) as latest
                    FROM candles 
                    GROUP BY symbol, timeframe 
                    ORDER BY count DESC
                """))
                candles = candle_result.fetchall()
                
                # Funding summary
                funding_result = await session.execute(text("""
                    SELECT symbol, COUNT(*) as count,
                           MIN(timestamp) as earliest,
                           MAX(timestamp) as latest
                    FROM funding_rates 
                    GROUP BY symbol 
                    ORDER BY count DESC
                """))
                funding = funding_result.fetchall()
                
                # Open interest summary
                oi_result = await session.execute(text("""
                    SELECT symbol, COUNT(*) as count,
                           MIN(timestamp) as earliest,
                           MAX(timestamp) as latest
                    FROM open_interest 
                    GROUP BY symbol 
                    ORDER BY count DESC
                """))
                oi = oi_result.fetchall()
                
                # Total counts
                total_candles = sum(c[2] for c in candles) if candles else 0
                total_funding = sum(f[1] for f in funding) if funding else 0
                total_oi = sum(o[1] for o in oi) if oi else 0
                
                return {
                    'candles': candles,
                    'funding': funding,
                    'open_interest': oi,
                    'total_candles': total_candles,
                    'total_funding': total_funding,
                    'total_oi': total_oi,
                    'unique_symbols_candles': len(set(c[0] for c in candles)) if candles else 0,
                    'unique_symbols_funding': len(funding) if funding else 0,
                    'unique_symbols_oi': len(oi) if oi else 0,
                }
                
            except Exception as e:
                logger.error(f"Error getting summary: {e}")
                return {}
    
    async def retry_failed(self):
        """Retry ingestion for failed symbols"""
        if not self.failed_symbols:
            return
        
        logger.info(f"Retrying {len(self.failed_symbols)} failed symbols...")
        
        # Clear the failed list and retry
        to_retry = self.failed_symbols.copy()
        self.failed_symbols = []
        
        for item in to_retry:
            symbol = item[0]
            data_type = item[-1]
            
            try:
                if data_type == 'ohlcv' and len(item) >= 2:
                    timeframe_str = item[1]
                    timeframe = Timeframe(timeframe_str)
                    await self.ingest_ohlcv_for_symbol(symbol, timeframe)
                elif data_type == 'funding':
                    rates = await self.ingestor.fetch_funding_rate(symbol, limit=500)
                    if rates:
                        await self.insert_funding_rates(symbol, rates)
                elif data_type == 'oi':
                    oi_data = await self.ingestor.fetch_open_interest(symbol, limit=500)
                    if not oi_data.empty:
                        await self.insert_open_interest(symbol, oi_data)
                        
                await asyncio.sleep(0.5)
                
            except Exception as e:
                logger.error(f"Retry failed for {symbol}: {e}")
                self.failed_symbols.append(item)
                
    async def close(self):
        """Close all connections"""
        if self.ingestor and self.ingestor.exchange:
            await self.ingestor.exchange.close()
        if self.redis_client:
            await self.redis_client.aclose()
        if self.engine:
            await self.engine.dispose()


async def main():
    """Main ingestion workflow with command line arguments"""
    parser = argparse.ArgumentParser(description='QuantFlow Data Ingestion')
    parser.add_argument('--ohlcv-days', type=int, default=365, help='Days of OHLCV data to fetch')
    parser.add_argument('--funding-days', type=int, default=365, help='Days of funding rate data')
    parser.add_argument('--oi-days', type=int, default=90, help='Days of open interest data')
    parser.add_argument('--symbols', type=int, default=None, help='Number of symbols to process (default: all)')
    parser.add_argument('--timeframes', nargs='+', default=['1h', '4h', '1d'], 
                       help='Timeframes to ingest')
    parser.add_argument('--skip-ohlcv', action='store_true', help='Skip OHLCV ingestion')
    parser.add_argument('--skip-funding', action='store_true', help='Skip funding rate ingestion')
    parser.add_argument('--skip-oi', action='store_true', help='Skip open interest ingestion')
    
    args = parser.parse_args()
    
    # Parse timeframes
    timeframe_map = {
        '1m': Timeframe.MINUTE_1,
        '5m': Timeframe.MINUTE_5,
        '15m': Timeframe.MINUTE_15,
        '1h': Timeframe.HOUR_1,
        '4h': Timeframe.HOUR_4,
        '1d': Timeframe.DAY_1,
    }
    timeframes = [timeframe_map[tf] for tf in args.timeframes if tf in timeframe_map]
    
    # Create config
    config = IngestionConfig(
        ohlcv_days_back=args.ohlcv_days,
        funding_days_back=args.funding_days,
        oi_days_back=args.oi_days,
        timeframes=timeframes
    )
    
    manager = EnhancedDataIngestionManager(config)
    
    try:
        logger.info("=" * 70)
        logger.info("QuantFlow Enhanced Data Ingestion")
        logger.info("=" * 70)
        
        # Initialize
        await manager.initialize()
        
        # Limit symbols if specified
        symbols = manager.perp_symbols[:args.symbols] if args.symbols else manager.perp_symbols
        logger.info(f"Processing {len(symbols)} symbols")
        
        # Ingest OHLCV data
        if not args.skip_ohlcv:
            logger.info("\n" + "=" * 70)
            logger.info("PHASE 1: OHLCV Data")
            logger.info("=" * 70)
            await manager.ingest_ohlcv_data(
                symbols=symbols,
                timeframes=timeframes,
                days_back=args.ohlcv_days
            )
        
        # Ingest funding rates
        if not args.skip_funding:
            logger.info("\n" + "=" * 70)
            logger.info("PHASE 2: Funding Rates")
            logger.info("=" * 70)
            await manager.ingest_funding_rates(
                symbols=symbols,
                days_back=args.funding_days
            )
        
        # Ingest open interest
        if not args.skip_oi:
            logger.info("\n" + "=" * 70)
            logger.info("PHASE 3: Open Interest")
            logger.info("=" * 70)
            await manager.ingest_open_interest(
                symbols=symbols,
                days_back=args.oi_days
            )
        
        # Retry failed symbols
        if manager.failed_symbols:
            logger.info("\n" + "=" * 70)
            logger.info("PHASE 4: Retrying Failed Symbols")
            logger.info("=" * 70)
            await manager.retry_failed()
        
        # Get summary
        logger.info("\n" + "=" * 70)
        logger.info("DATA SUMMARY")
        logger.info("=" * 70)
        summary = await manager.get_data_summary()
        
        if summary:
            logger.info(f"\nTotal candles ingested: {summary.get('total_candles', 0):,}")
            logger.info(f"Symbols with candles: {summary.get('unique_symbols_candles', 0)}")
            logger.info(f"Total funding rates: {summary.get('total_funding', 0):,}")
            logger.info(f"Symbols with funding: {summary.get('unique_symbols_funding', 0)}")
            logger.info(f"Total OI records: {summary.get('total_oi', 0):,}")
            logger.info(f"Symbols with OI: {summary.get('unique_symbols_oi', 0)}")
            
            if summary.get('candles'):
                logger.info("\nTop 10 symbols by candle count:")
                for row in summary['candles'][:10]:
                    logger.info(f"  {row[0]} {row[1]}: {row[2]:,} records ({row[3]} to {row[4]})")
        
        if manager.failed_symbols:
            logger.warning(f"\nFailed symbols ({len(manager.failed_symbols)}):")
            for item in manager.failed_symbols[:10]:
                logger.warning(f"  {item}")
        
        logger.info("\n" + "=" * 70)
        logger.info("Data ingestion complete!")
        logger.info("=" * 70)
        
    except Exception as e:
        logger.error(f"Fatal error: {e}", exc_info=True)
        raise
    finally:
        await manager.close()


if __name__ == "__main__":
    asyncio.run(main())
