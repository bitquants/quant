"""
Strategy Base Classes and Interface

This module defines:
- BaseStrategy: Abstract base class for all strategies
- Signal types and position management
- Parameter schema definition
- Strategy registration and discovery
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Optional, Type, TypeVar, Callable
import json
import logging
import pandas as pd
import numpy as np

logger = logging.getLogger(__name__)


class SignalType(Enum):
    """Types of trading signals"""
    LONG = "long"
    SHORT = "short"
    CLOSE_LONG = "close_long"
    CLOSE_SHORT = "close_short"
    CLOSE_ALL = "close_all"
    NEUTRAL = "neutral"


class PositionSizeType(Enum):
    """Position sizing methods"""
    FIXED = "fixed"  # Fixed quantity
    PERCENT_CAPITAL = "percent_capital"  # % of capital
    VOLATILITY_ADJUSTED = "volatility_adjusted"  # Based on ATR/volatility
    KELLY = "kelly"  # Kelly criterion


class RiskMode(Enum):
    """Risk management modes"""
    CONSERVATIVE = "conservative"
    MODERATE = "moderate"
    AGGRESSIVE = "aggressive"


@dataclass
class Signal:
    """
    Trading signal from a strategy.
    
    Contains all information needed to execute a trade.
    """
    symbol: str
    signal_type: SignalType
    strength: float = 1.0  # 0-1 confidence level
    price: Optional[float] = None  # For limit orders
    stop_loss: Optional[float] = None
    take_profit: Optional[float] = None
    
    # Metadata
    strategy_name: str = ""
    timestamp: datetime = field(default_factory=datetime.utcnow)
    metadata: Dict[str, Any] = field(default_factory=dict)
    
    def to_dict(self) -> Dict:
        return {
            "symbol": self.symbol,
            "signal_type": self.signal_type.value,
            "strength": self.strength,
            "price": self.price,
            "stop_loss": self.stop_loss,
            "take_profit": self.take_profit,
            "strategy_name": self.strategy_name,
            "timestamp": self.timestamp.isoformat(),
            "metadata": self.metadata,
        }


@dataclass
class PositionInfo:
    """Current position information"""
    symbol: str
    position_side: str  # long/short
    size: float
    entry_price: float
    unrealized_pnl: float
    unrealized_pnl_pct: float
    entry_time: datetime


@dataclass
class StrategyParams:
    """
    Base parameters for strategies.
    Override in subclasses to add strategy-specific params.
    """
    # Position sizing
    position_size_type: PositionSizeType = PositionSizeType.PERCENT_CAPITAL
    position_size_pct: float = 0.1  # 10% of capital per position
    max_positions: int = 5
    
    # Risk management
    stop_loss_pct: Optional[float] = None  # % from entry
    take_profit_pct: Optional[float] = None  # % from entry
    trailing_stop_pct: Optional[float] = None
    
    # Trading
    leverage: int = 1
    margin_type: str = "cross"  # isolated/cross
    max_slippage_pct: float = 0.001  # 0.1%
    
    # Execution
    order_type: str = "market"  # market/limit
    limit_order_offset: float = 0.0005  # 0.05% below/above signal price
    
    # Time filters
    trading_hours_only: bool = False
    exclude_hour_start: int = 0  # Hour of day to exclude
    exclude_hour_end: int = 0
    
    def to_dict(self) -> Dict:
        return {k: v.value if isinstance(v, Enum) else v 
                for k, v in self.__dict__.items()}


class BaseStrategy(ABC):
    """
    Abstract base class for all trading strategies.
    
    All strategies must implement:
    - initialize(): Setup indicators, load state
    - generate_signals(): Generate signals based on market data
    - get_parameters(): Define strategy parameters schema
    
    Optional overrides:
    - on_tick(): Called on each new candle
    - on_order_update(): Called when orders fill
    - on_position_update(): Called when positions change
    """
    
    # Strategy metadata (override in subclasses)
    name: str = "base_strategy"
    description: str = ""
    version: str = "1.0.0"
    author: str = ""
    strategy_type: str = "generic"
    
    # Default parameters (override in subclasses)
    default_params: StrategyParams = StrategyParams()
    
    # Required timeframes
    required_timeframes: List[str] = ["1h"]
    
    # Required data
    required_indicators: List[str] = []
    
    def __init__(
        self,
        symbol: str,
        params: Optional[Dict[str, Any]] = None,
        capital: float = 10000.0,
        fees: Optional[Dict] = None,
    ):
        """
        Initialize strategy.
        
        Args:
            symbol: Trading pair (e.g., 'BTC/USDT')
            params: Strategy parameters (merged with defaults)
            capital: Initial capital for position sizing
            fees: Fee structure (taker/maker rates)
        """
        self.symbol = symbol
        self.capital = capital
        self.fees = fees or self._default_fees()
        
        # Merge parameters
        self.params = self._merge_params(params or {})
        
        # State
        self._data: Dict[str, pd.DataFrame] = {}
        self._indicators: Dict[str, pd.DataFrame] = {}
        self._signals: List[Signal] = []
        self._current_bar_idx: int = -1
        self._initialized: bool = False
        self._last_signal: Optional[Signal] = None
        
        logger.info(f"Initialized strategy {self.name} for {symbol}")
    
    def _default_fees(self) -> Dict:
        """Default fee structure (Binance tier 0)"""
        return {
            "taker": 0.0005,  # 0.05%
            "maker": 0.0002,  # 0.02%
            "funding": 0.0001,  # 0.01% (funding usually ~0.01% per 8h)
        }
    
    def _merge_params(self, params: Dict[str, Any]) -> StrategyParams:
        """Merge user params with defaults"""
        merged = self.default_params.to_dict()
        merged.update(params)
        
        # Convert back to dataclass
        param_obj = StrategyParams()
        for k, v in merged.items():
            if hasattr(param_obj, k):
                # Handle enum conversion
                if isinstance(v, str) and hasattr(PositionSizeType, v.upper()):
                    v = PositionSizeType[v.upper()]
                elif isinstance(v, str) and hasattr(RiskMode, v.upper()):
                    v = RiskMode[v.upper()]
                setattr(param_obj, k, v)
        return param_obj
    
    # =====================
    # Lifecycle Methods
    # =====================
    
    def initialize(self):
        """
        Initialize the strategy.
        Called before generating signals.
        Setup indicators, load cached data, etc.
        """
        self._setup_indicators()
        self._initialized = True
        logger.info(f"Strategy {self.name} initialized")
    
    def _setup_indicators(self):
        """
        Setup technical indicators.
        Override in subclasses.
        """
        pass
    
    def on_data(self, data: pd.DataFrame):
        """
        Called with new market data.
        
        Args:
            data: DataFrame with OHLCV columns (open, high, low, close, volume)
        """
        if not self._initialized:
            self.initialize()
        
        self._data[self.symbol] = data
        self._current_bar_idx = len(data) - 1
        
        # Call subclass hook
        self.on_tick(data)
        
    def on_tick(self, data: pd.DataFrame):
        """
        Called on each new candle/bar.
        Override in subclasses to generate signals.
        """
        pass
    
    def on_funding(self, funding_rate: float, funding_time: datetime):
        """
        Called on funding rate updates.
        Useful for funding rate strategies.
        """
        pass
    
    def on_order_fill(self, order_info: Dict):
        """Called when an order fills"""
        pass
    
    def on_position_update(self, position: PositionInfo):
        """Called when position changes"""
        pass
    
    # =====================
    # Signal Generation
    # =====================
    
    @abstractmethod
    def generate_signals(self, data: pd.DataFrame) -> List[Signal]:
        """
        Generate trading signals based on market data.
        
        Args:
            data: OHLCV DataFrame with indicators computed
            
        Returns:
            List of Signal objects
        """
        pass
    
    def get_latest_signal(self) -> Optional[Signal]:
        """Get the most recent signal"""
        return self._last_signal
    
    def get_all_signals(self) -> List[Signal]:
        """Get all generated signals"""
        return self._signals.copy()
    
    # =====================
    # Position Sizing
    # =====================
    
    def calculate_position_size(
        self,
        signal: Signal,
        current_price: float,
        stop_loss: Optional[float] = None,
    ) -> float:
        """
        Calculate position size based on risk parameters.
        
        Args:
            signal: The trading signal
            current_price: Current market price
            stop_loss: Optional stop loss price
            
        Returns:
            Position size in base currency
        """
        size_type = self.params.position_size_type
        
        if size_type == PositionSizeType.FIXED:
            return self.params.position_size_pct
        
        elif size_type == PositionSizeType.PERCENT_CAPITAL:
            # Calculate based on capital percentage
            position_value = self.capital * self.params.position_size_pct
            return position_value / current_price
        
        elif size_type == PositionSizeType.VOLATILITY_ADJUSTED:
            # Adjust size based on volatility (ATR)
            atr = self._get_atr(current_price)
            if atr is None:
                # Fallback to percent capital
                return self.calculate_position_size(signal, current_price)
            
            # Risk 1-2% of capital per trade
            risk_amount = self.capital * 0.02
            risk_per_unit = atr * current_price
            size = risk_amount / risk_per_unit
            
            # Apply max position limit
            max_size = (self.capital * self.params.position_size_pct) / current_price
            return min(size, max_size)
        
        else:
            return self.params.position_size_pct
    
    def _get_atr(self, current_price: float) -> Optional[float]:
        """Get ATR as percentage of price"""
        if self.symbol not in self._indicators:
            return None
        atr_col = "atr_pct"
        if atr_col not in self._indicators[self.symbol].columns:
            return None
        return self._indicators[self.symbol][atr_col].iloc[-1]
    
    # =====================
    # Risk Management
    # =====================
    
    def calculate_stop_loss(self, signal: Signal, entry_price: float) -> Optional[float]:
        """Calculate stop loss price"""
        if signal.signal_type in [SignalType.LONG, SignalType.CLOSE_SHORT]:
            direction = 1
        elif signal.signal_type in [SignalType.SHORT, SignalType.CLOSE_LONG]:
            direction = -1
        else:
            return None
        
        if self.params.stop_loss_pct:
            return entry_price * (1 - direction * self.params.stop_loss_pct)
        
        return None
    
    def calculate_take_profit(self, signal: Signal, entry_price: float) -> Optional[float]:
        """Calculate take profit price"""
        if signal.signal_type in [SignalType.LONG, SignalType.CLOSE_SHORT]:
            direction = 1
        elif signal.signal_type in [SignalType.SHORT, SignalType.CLOSE_LONG]:
            direction = -1
        else:
            return None
        
        if self.params.take_profit_pct:
            return entry_price * (1 + direction * self.params.take_profit_pct)
        
        return None
    
    def check_risk_limits(self, signal: Signal, position_size: float) -> bool:
        """
        Check if signal passes risk limits.
        
        Returns:
            True if passes, False if rejected
        """
        # Check max positions
        # (This would need access to current portfolio state)
        
        # Check max leverage
        if self.params.leverage > 20:  # Binance max is 125x
            logger.warning(f"Leverage {self.params.leverage}x exceeds limit")
            return False
        
        return True
    
    # =====================
    # Parameter Schema
    # =====================
    
    @classmethod
    def get_parameters_schema(cls) -> Dict[str, Any]:
        """
        Get JSON schema for strategy parameters.
        Used for UI validation and documentation.
        """
        return {
            "type": "object",
            "properties": {
                "position_size_type": {
                    "type": "string",
                    "enum": [e.value for e in PositionSizeType],
                    "default": PositionSizeType.PERCENT_CAPITAL.value,
                },
                "position_size_pct": {
                    "type": "number",
                    "minimum": 0.01,
                    "maximum": 1.0,
                    "default": 0.1,
                },
                "stop_loss_pct": {
                    "type": "number",
                    "minimum": 0.001,
                    "maximum": 0.5,
                    "default": 0.02,
                },
                "take_profit_pct": {
                    "type": "number",
                    "minimum": 0.001,
                    "maximum": 1.0,
                    "default": 0.06,
                },
                "leverage": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 125,
                    "default": 10,
                },
            },
        }
    
    def validate_parameters(self) -> List[str]:
        """
        Validate current parameters.
        
        Returns:
            List of error messages (empty if valid)
        """
        errors = []
        
        if self.params.position_size_pct <= 0:
            errors.append("position_size_pct must be positive")
        if self.params.position_size_pct > 1.0:
            errors.append("position_size_pct cannot exceed 1.0")
        if self.params.leverage < 1 or self.params.leverage > 125:
            errors.append("leverage must be between 1 and 125")
            
        return errors
    
    # =====================
    # Utility Methods
    # =====================
    
    def get_equity_curve(self) -> pd.Series:
        """Get equity curve from trades"""
        # This would need to be implemented based on trade history
        return pd.Series()
    
    def reset(self):
        """Reset strategy state"""
        self._data = {}
        self._indicators = {}
        self._signals = []
        self._current_bar_idx = -1
        self._initialized = False
        self._last_signal = None


# Strategy type for registration
StrategyType = TypeVar('StrategyType', bound=BaseStrategy)


class StrategyRegistry:
    """
    Registry for discovering and loading strategies.
    """
    
    _registry: Dict[str, Type[BaseStrategy]] = {}
    
    @classmethod
    def register(cls, name: str):
        """Decorator to register a strategy"""
        def decorator(strategy_class: Type[StrategyType]):
            cls._registry[name] = strategy_class
            return strategy_class
        return decorator
    
    @classmethod
    def get(cls, name: str) -> Optional[Type[BaseStrategy]]:
        """Get a strategy class by name"""
        return cls._registry.get(name)
    
    @classmethod
    def list_strategies(cls) -> List[str]:
        """List all registered strategy names"""
        return list(cls._registry.keys())
    
    @classmethod
    def create_instance(
        cls,
        name: str,
        symbol: str,
        params: Optional[Dict] = None,
        capital: float = 10000.0,
    ) -> Optional[BaseStrategy]:
        """
        Create a strategy instance by name.
        
        Args:
            name: Strategy name (registered name)
            symbol: Trading pair
            params: Strategy parameters
            capital: Initial capital
            
        Returns:
            Strategy instance or None if not found
        """
        strategy_class = cls.get(name)
        if strategy_class is None:
            logger.error(f"Strategy {name} not found in registry")
            return None
        
        return strategy_class(symbol=symbol, params=params, capital=capital)


# =====================
# Common Indicator Utils
# =====================

def calculate_sma(data: pd.Series, period: int) -> pd.Series:
    """Calculate Simple Moving Average"""
    return data.rolling(window=period).mean()


def calculate_ema(data: pd.Series, period: int) -> pd.Series:
    """Calculate Exponential Moving Average"""
    return data.ewm(span=period, adjust=False).mean()


def calculate_rsi(data: pd.Series, period: int = 14) -> pd.Series:
    """Calculate Relative Strength Index"""
    delta = data.diff()
    gain = (delta.where(delta > 0, 0)).rolling(window=period).mean()
    loss = (-delta.where(delta < 0, 0)).rolling(window=period).mean()
    
    rs = gain / loss
    rsi = 100 - (100 / (1 + rs))
    return rsi


def calculate_bollinger_bands(
    data: pd.Series, 
    period: int = 20, 
    std_dev: float = 2.0
) -> tuple:
    """Calculate Bollinger Bands"""
    sma = data.rolling(window=period).mean()
    std = data.rolling(window=period).std()
    
    upper = sma + (std_dev * std)
    lower = sma - (std_dev * std)
    
    return upper, sma, lower


def calculate_atr(
    high: pd.Series, 
    low: pd.Series, 
    close: pd.Series, 
    period: int = 14
) -> pd.Series:
    """Calculate Average True Range"""
    tr1 = high - low
    tr2 = abs(high - close.shift(1))
    tr3 = abs(low - close.shift(1))
    
    tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
    atr = tr.rolling(window=period).mean()
    
    return atr


def calculate_atr_pct(
    high: pd.Series, 
    low: pd.Series, 
    close: pd.Series, 
    period: int = 14
) -> pd.Series:
    """Calculate ATR as percentage of close price"""
    atr = calculate_atr(high, low, close, period)
    return atr / close


def calculate_roc(data: pd.Series, period: int) -> pd.Series:
    """Calculate Rate of Change"""
    return (data - data.shift(period)) / data.shift(period) * 100


def calculate_crossover(series1: pd.Series, series2: pd.Series) -> pd.Series:
    """Detect crossover signals"""
    return (series1 > series2) & (series1.shift(1) <= series2.shift(1))


def calculate_crossunder(series1: pd.Series, series2: pd.Series) -> pd.Series:
    """Detect crossunder signals"""
    return (series1 < series2) & (series1.shift(1) >= series2.shift(1))
