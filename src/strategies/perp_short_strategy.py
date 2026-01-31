"""
Perpetual Futures Short Strategy

A comprehensive shorting strategy for perpetual futures across multiple exchanges.
Designed to identify overextended longs and profit from corrections.

Supported Exchanges: Binance, MEXC, Gate.io, Bitget

Entry Conditions (configurable):
- Price momentum: Top gainers in 1h, 6h, or 24h
- RSI overbought levels
- Extreme positive funding rates (longs paying shorts)
- Buy/Sell ratio skew (aggressive buying detected)
- Combined multi-factor scoring

Exit Conditions:
- Stop loss: Fixed percentage
- Take profit: Fixed percentage or trailing stop
- Time-based exit
- RSI/momentum reversal
"""

import logging
from typing import List, Dict, Any, Optional, Tuple
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import Enum
import pandas as pd
import numpy as np

from src.strategies.base import (
    BaseStrategy, Signal, SignalType, StrategyParams,
    calculate_rsi, calculate_roc
)

logger = logging.getLogger(__name__)


class ExchangeType(Enum):
    """Supported exchanges for perpetual futures"""
    BINANCE = "binance"
    MEXC = "mexc"
    GATE = "gate"
    BITGET = "bitget"


class TimeWindow(Enum):
    """Time windows for price movement analysis"""
    HOUR_1 = "1h"
    HOURS_6 = "6h"
    HOURS_24 = "24h"


@dataclass
class ShortCondition:
    """Individual short condition configuration"""
    enabled: bool = True
    threshold: float = 0.0
    weight: float = 1.0  # Weight in combined score


@dataclass
class PerpShortParams(StrategyParams):
    """Parameters specific to perpetual futures short strategy"""
    
    # Exchange settings
    exchanges: List[ExchangeType] = field(default_factory=lambda: [ExchangeType.BINANCE])
    
    # Position settings (standardized)
    initial_capital: float = 10000.0
    position_size_usd: float = 1000.0  # Fixed USD position size
    max_positions: int = 5
    leverage: int = 3
    
    # Risk management (standardized)
    stop_loss_pct: float = 0.03  # 3% stop loss
    take_profit_pct: float = 0.09  # 9% take profit (3:1 ratio)
    trailing_stop_pct: Optional[float] = None
    time_exit_hours: Optional[int] = 24  # Exit after 24 hours
    
    # Entry conditions
    price_momentum: ShortCondition = field(default_factory=lambda: ShortCondition(
        enabled=True, threshold=5.0, weight=2.0  # 5% gain in time window
    ))
    rsi_overbought: ShortCondition = field(default_factory=lambda: ShortCondition(
        enabled=True, threshold=70.0, weight=1.5  # RSI > 70
    ))
    funding_rate_extreme: ShortCondition = field(default_factory=lambda: ShortCondition(
        enabled=True, threshold=0.01, weight=2.0  # >0.01% funding (0.01% per 8h = ~11% annual)
    ))
    buy_sell_skew: ShortCondition = field(default_factory=lambda: ShortCondition(
        enabled=True, threshold=2.0, weight=1.0  # Buy/Sell ratio > 2:1
    ))
    
    # Combined score threshold
    min_combined_score: float = 3.0  # Minimum score to trigger short
    
    # Time window for price momentum
    momentum_window: TimeWindow = TimeWindow.HOURS_6
    
    # Minimum data requirements
    min_candles_for_rsi: int = 20
    min_volume_usd: float = 1000000.0  # $1M minimum 24h volume
    
    def to_dict(self) -> Dict:
        """Convert to dictionary, handling nested dataclasses"""
        result = {}
        for k, v in self.__dict__.items():
            if isinstance(v, Enum):
                result[k] = v.value
            elif isinstance(v, ShortCondition):
                result[k] = {
                    'enabled': v.enabled,
                    'threshold': v.threshold,
                    'weight': v.weight
                }
            elif isinstance(v, list) and len(v) > 0 and isinstance(v[0], Enum):
                result[k] = [item.value for item in v]
            else:
                result[k] = v
        return result


@dataclass
class MarketData:
    """Comprehensive market data for a symbol"""
    symbol: str
    exchange: ExchangeType
    timestamp: datetime
    
    # Price data
    current_price: float
    price_change_1h: float = 0.0
    price_change_6h: float = 0.0
    price_change_24h: float = 0.0
    
    # Volume data
    volume_24h: float = 0.0
    buy_volume_24h: float = 0.0
    sell_volume_24h: float = 0.0
    buy_sell_ratio: float = 1.0
    
    # Funding rate
    funding_rate: float = 0.0
    funding_rate_annual: float = 0.0
    next_funding_time: Optional[datetime] = None
    
    # Technical indicators
    rsi_14: Optional[float] = None
    rsi_6: Optional[float] = None
    momentum_10: Optional[float] = None
    
    # Open interest
    open_interest: Optional[float] = None
    oi_change_24h: Optional[float] = None
    
    # Liquidation data (if available)
    long_liquidations_24h: float = 0.0
    short_liquidations_24h: float = 0.0


@dataclass
class ShortOpportunity:
    """Identified short opportunity with scoring"""
    market_data: MarketData
    combined_score: float
    individual_scores: Dict[str, float]
    entry_price: float
    stop_loss: float
    take_profit: float
    position_size: float
    expected_return: float
    risk_reward_ratio: float
    confidence: str  # 'high', 'medium', 'low'


class PerpShortStrategy(BaseStrategy):
    """
    Perpetual Futures Short Strategy
    
    Identifies overextended long positions across multiple exchanges
    and generates short signals based on configurable conditions.
    """
    
    name = "Perpetual Futures Short"
    description = "Short overextended perpetual futures based on momentum, RSI, funding, and order flow"
    version = "2.0.0"
    strategy_type = "mean_reversion"
    
    default_params = PerpShortParams()
    
    def __init__(
        self,
        symbol: str = "",  # Empty for multi-symbol scanning
        params: Optional[Dict[str, Any]] = None,
        capital: float = 10000.0,
        fees: Optional[Dict] = None,
    ):
        # Initialize with proper params handling
        if params is None:
            params = PerpShortParams().to_dict()
        super().__init__(symbol, params, capital, fees)
        self.market_data_cache: Dict[str, MarketData] = {}
        self.opportunities: List[ShortOpportunity] = []
        
    def calculate_price_momentum_score(self, data: MarketData) -> float:
        """Calculate score based on price momentum (higher = better short opportunity)"""
        params = self.params
        
        # Get the condition from params
        mom_condition = getattr(params, 'price_momentum', None)
        if mom_condition is None or isinstance(mom_condition, dict):
            if isinstance(mom_condition, dict):
                if not mom_condition.get('enabled', True):
                    return 0.0
                threshold = mom_condition.get('threshold', 5.0)
                weight = mom_condition.get('weight', 2.0)
            else:
                return 0.0
        else:
            if not mom_condition.enabled:
                return 0.0
            threshold = mom_condition.threshold
            weight = mom_condition.weight
        
        # Get price change based on selected window
        momentum_window = getattr(params, 'momentum_window', TimeWindow.HOURS_6)
        if isinstance(momentum_window, str):
            momentum_window = TimeWindow(momentum_window)
            
        if momentum_window == TimeWindow.HOUR_1:
            price_change = data.price_change_1h
        elif momentum_window == TimeWindow.HOURS_6:
            price_change = data.price_change_6h
        else:  # HOURS_24
            price_change = data.price_change_24h
        
        # Only consider positive price changes (gainers) for shorting
        if price_change < 0:
            return 0.0
        
        # Score increases with larger gains
        if price_change >= threshold:
            # Normalize: 5% gain = 1.0 score, 10% gain = 2.0 score, etc.
            score = price_change / threshold
            return min(score, 3.0) * weight
        
        return 0.0
    
    def calculate_rsi_score(self, data: MarketData) -> float:
        """Calculate score based on RSI overbought condition"""
        params = self.params
        
        rsi_condition = getattr(params, 'rsi_overbought', None)
        if rsi_condition is None or isinstance(rsi_condition, dict):
            if isinstance(rsi_condition, dict):
                if not rsi_condition.get('enabled', True):
                    return 0.0
                threshold = rsi_condition.get('threshold', 70.0)
                weight = rsi_condition.get('weight', 1.5)
            else:
                return 0.0
        else:
            if not rsi_condition.enabled:
                return 0.0
            threshold = rsi_condition.threshold
            weight = rsi_condition.weight
        
        if data.rsi_14 is None:
            return 0.0
        
        rsi = data.rsi_14
        
        if rsi >= threshold:
            # Score increases with higher RSI
            # RSI 70 = 1.0, RSI 80 = 2.0, RSI 90 = 3.0
            score = (rsi - threshold) / 10 + 1
            return min(score, 3.0) * weight
        
        return 0.0
    
    def calculate_funding_score(self, data: MarketData) -> float:
        """Calculate score based on extreme funding rates"""
        params = self.params
        
        funding_condition = getattr(params, 'funding_rate_extreme', None)
        if funding_condition is None or isinstance(funding_condition, dict):
            if isinstance(funding_condition, dict):
                if not funding_condition.get('enabled', True):
                    return 0.0
                threshold = funding_condition.get('threshold', 0.01)
                weight = funding_condition.get('weight', 2.0)
            else:
                return 0.0
        else:
            if not funding_condition.enabled:
                return 0.0
            threshold = funding_condition.threshold
            weight = funding_condition.weight
        
        funding = data.funding_rate
        
        # Positive funding means longs pay shorts (good for shorting)
        if funding >= threshold:
            # Normalize: 0.01% = 1.0, 0.02% = 2.0, etc.
            score = funding / threshold
            return min(score, 3.0) * weight
        
        return 0.0
    
    def calculate_skew_score(self, data: MarketData) -> float:
        """Calculate score based on buy/sell ratio skew"""
        params = self.params
        
        skew_condition = getattr(params, 'buy_sell_skew', None)
        if skew_condition is None or isinstance(skew_condition, dict):
            if isinstance(skew_condition, dict):
                if not skew_condition.get('enabled', True):
                    return 0.0
                threshold = skew_condition.get('threshold', 2.0)
                weight = skew_condition.get('weight', 1.0)
            else:
                return 0.0
        else:
            if not skew_condition.enabled:
                return 0.0
            threshold = skew_condition.threshold
            weight = skew_condition.weight
        
        ratio = data.buy_sell_ratio
        
        if ratio >= threshold:
            # More aggressive buying = better short opportunity
            # 2:1 ratio = 1.0, 3:1 = 1.5, 4:1 = 2.0
            score = ratio / threshold
            return min(score, 2.5) * weight
        
        return 0.0
    
    def calculate_combined_score(self, data: MarketData) -> Tuple[float, Dict[str, float]]:
        """Calculate combined score from all enabled conditions"""
        scores = {
            'price_momentum': self.calculate_price_momentum_score(data),
            'rsi_overbought': self.calculate_rsi_score(data),
            'funding_extreme': self.calculate_funding_score(data),
            'buy_sell_skew': self.calculate_skew_score(data),
        }
        
        total_score = sum(scores.values())
        return total_score, scores
    
    def evaluate_short_opportunity(self, data: MarketData) -> Optional[ShortOpportunity]:
        """Evaluate if a symbol presents a good short opportunity"""
        # Check minimum volume
        min_volume = getattr(self.params, 'min_volume_usd', 1000000.0)
        if data.volume_24h < min_volume:
            return None
        
        # Calculate combined score
        combined_score, individual_scores = self.calculate_combined_score(data)
        
        # Check if meets minimum threshold
        min_score = getattr(self.params, 'min_combined_score', 3.0)
        if combined_score < min_score:
            return None
        
        # Calculate position parameters
        entry_price = data.current_price
        stop_loss_pct = getattr(self.params, 'stop_loss_pct', 0.03)
        take_profit_pct = getattr(self.params, 'take_profit_pct', 0.09)
        
        stop_loss = entry_price * (1 + stop_loss_pct)
        take_profit = entry_price * (1 - take_profit_pct)
        
        # Calculate position size (fixed USD amount)
        position_size_usd = getattr(self.params, 'position_size_usd', 1000.0)
        position_size = position_size_usd / entry_price
        
        # Calculate risk/reward
        risk = stop_loss - entry_price
        reward = entry_price - take_profit
        risk_reward = reward / risk if risk > 0 else 0
        
        # Determine confidence level
        if combined_score >= 6:
            confidence = 'high'
        elif combined_score >= 4:
            confidence = 'medium'
        else:
            confidence = 'low'
        
        # Calculate expected return (simplified)
        expected_return = take_profit_pct * 100
        
        return ShortOpportunity(
            market_data=data,
            combined_score=combined_score,
            individual_scores=individual_scores,
            entry_price=entry_price,
            stop_loss=stop_loss,
            take_profit=take_profit,
            position_size=position_size,
            expected_return=expected_return,
            risk_reward_ratio=risk_reward,
            confidence=confidence
        )
    
    def scan_for_opportunities(
        self,
        market_data_list: List[MarketData]
    ) -> List[ShortOpportunity]:
        """Scan multiple markets for short opportunities"""
        opportunities = []
        
        for data in market_data_list:
            opp = self.evaluate_short_opportunity(data)
            if opp:
                opportunities.append(opp)
        
        # Sort by combined score (highest first)
        opportunities.sort(key=lambda x: x.combined_score, reverse=True)
        
        # Limit to max positions
        max_pos = getattr(self.params, 'max_positions', 5)
        self.opportunities = opportunities[:max_pos]
        
        return self.opportunities
    
    def generate_signals(self, data: pd.DataFrame) -> List[Signal]:
        """
        Generate short signals for a single symbol.
        For multi-symbol scanning, use scan_for_opportunities() instead.
        """
        signals = []
        
        min_candles = getattr(self.params, 'min_candles_for_rsi', 20)
        if len(data) < min_candles:
            return signals
        
        # Calculate indicators
        data = data.copy()
        data['rsi'] = calculate_rsi(data['close'], 14)
        data['momentum'] = calculate_roc(data['close'], 10)
        
        latest = data.iloc[-1]
        
        # Create MarketData object from DataFrame
        market_data = MarketData(
            symbol=self.symbol,
            exchange=ExchangeType.BINANCE,
            timestamp=latest.get('timestamp', datetime.utcnow()),
            current_price=latest['close'],
            rsi_14=latest.get('rsi'),
            momentum_10=latest.get('momentum'),
        )
        
        # Evaluate opportunity
        opp = self.evaluate_short_opportunity(market_data)
        
        if opp:
            signal = Signal(
                symbol=self.symbol,
                signal_type=SignalType.SHORT,
                strength=min(opp.combined_score / 10, 1.0),
                price=opp.entry_price,
                stop_loss=opp.stop_loss,
                take_profit=opp.take_profit,
                strategy_name=self.name,
                timestamp=datetime.utcnow(),
                metadata={
                    'combined_score': opp.combined_score,
                    'individual_scores': opp.individual_scores,
                    'confidence': opp.confidence,
                    'risk_reward': opp.risk_reward_ratio,
                }
            )
            signals.append(signal)
            self._last_signal = signal
        
        return signals
    
    def get_opportunities_dataframe(self) -> pd.DataFrame:
        """Convert opportunities to DataFrame for display"""
        if not self.opportunities:
            return pd.DataFrame()
        
        rows = []
        for opp in self.opportunities:
            data = opp.market_data
            rows.append({
                'Symbol': data.symbol,
                'Exchange': data.exchange.value,
                'Price': data.current_price,
                'Score': round(opp.combined_score, 2),
                'Confidence': opp.confidence,
                '1h Change %': round(data.price_change_1h, 2),
                '6h Change %': round(data.price_change_6h, 2),
                '24h Change %': round(data.price_change_24h, 2),
                'RSI': round(data.rsi_14, 1) if data.rsi_14 else None,
                'Funding %': round(data.funding_rate * 100, 4),
                'Buy/Sell Ratio': round(data.buy_sell_ratio, 2),
                'Entry Price': opp.entry_price,
                'Stop Loss': opp.stop_loss,
                'Take Profit': opp.take_profit,
                'R:R Ratio': round(opp.risk_reward_ratio, 2),
                'Momentum Score': round(opp.individual_scores.get('price_momentum', 0), 2),
                'RSI Score': round(opp.individual_scores.get('rsi_overbought', 0), 2),
                'Funding Score': round(opp.individual_scores.get('funding_extreme', 0), 2),
                'Skew Score': round(opp.individual_scores.get('buy_sell_skew', 0), 2),
            })
        
        return pd.DataFrame(rows)


class MultiExchangeScanner:
    """
    Scanner that aggregates data from multiple exchanges
    to find the best short opportunities.
    """
    
    def __init__(self, exchanges: List[ExchangeType] = None):
        self.exchanges = exchanges or [ExchangeType.BINANCE]
        self.strategy = PerpShortStrategy()
        
    async def fetch_all_market_data(self) -> List[MarketData]:
        """Fetch market data from all configured exchanges"""
        all_data = []
        
        for exchange in self.exchanges:
            try:
                data = await self._fetch_exchange_data(exchange)
                all_data.extend(data)
            except Exception as e:
                logger.error(f"Error fetching data from {exchange.value}: {e}")
        
        return all_data
    
    async def _fetch_exchange_data(self, exchange: ExchangeType) -> List[MarketData]:
        """Fetch market data from a specific exchange"""
        # This would be implemented with actual exchange APIs
        # For now, return empty list - actual implementation would use
        # CCXT or exchange-specific APIs
        logger.info(f"Fetching data from {exchange.value}...")
        return []
    
    def scan(self, market_data: List[MarketData]) -> List[ShortOpportunity]:
        """Run the strategy scanner on all market data"""
        return self.strategy.scan_for_opportunities(market_data)
