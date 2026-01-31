"""
Sample Strategy Implementations

This module provides example strategies:
- SMACrossover: Simple moving average crossover
- RSI: RSI mean reversion strategy
- Momentum: Rate of change momentum strategy
"""

import logging
from typing import List, Dict, Any, Optional
from dataclasses import dataclass
from datetime import datetime

import pandas as pd
import numpy as np

from src.strategies.base import (
    BaseStrategy, Signal, SignalType, StrategyParams,
    StrategyRegistry, calculate_sma, calculate_ema, 
    calculate_rsi, calculate_roc, calculate_crossover, calculate_crossunder
)

logger = logging.getLogger(__name__)


@StrategyRegistry.register("sma_crossover")
class SMACrossoverStrategy(BaseStrategy):
    """
    Simple Moving Average Crossover Strategy.
    
    Buy when fast SMA crosses above slow SMA.
    Sell when fast SMA crosses below slow SMA.
    
    Parameters:
        - fast_period: Fast SMA period (default: 10)
        - slow_period: Slow SMA period (default: 30)
    """
    
    name = "SMA Crossover"
    description = "Simple Moving Average Crossover Strategy"
    version = "1.0.0"
    strategy_type = "momentum"
    
    default_params = StrategyParams(
        position_size_pct=0.1,
        stop_loss_pct=0.02,
        take_profit_pct=0.06,
    )
    
    def __init__(
        self,
        symbol: str,
        params: Optional[Dict[str, Any]] = None,
        capital: float = 10000.0,
        fees: Optional[Dict] = None,
        fast_period: int = 10,
        slow_period: int = 30,
    ):
        super().__init__(symbol, params, capital, fees)
        self.fast_period = fast_period
        self.slow_period = slow_period
    
    def _setup_indicators(self):
        """Setup SMA indicators"""
        # Indicators are computed in generate_signals for simplicity
        pass
    
    def generate_signals(self, data: pd.DataFrame) -> List[Signal]:
        """Generate SMA crossover signals"""
        if len(data) < self.slow_period:
            return []
        
        # Calculate SMAs
        data = data.copy()
        data['fast_sma'] = calculate_sma(data['close'], self.fast_period)
        data['slow_sma'] = calculate_sma(data['close'], self.slow_period)
        
        # Get latest values
        latest = data.iloc[-1]
        prev = data.iloc[-2] if len(data) > 1 else latest
        
        signals = []
        
        # Detect crossover
        if prev['fast_sma'] <= prev['slow_sma'] and latest['fast_sma'] > latest['slow_sma']:
            # Golden cross - BUY
            signal = Signal(
                symbol=self.symbol,
                signal_type=SignalType.LONG,
                strength=1.0,
                price=latest['close'],
                stop_loss=self.calculate_stop_loss(SignalType.LONG, latest['close']),
                take_profit=self.calculate_take_profit(SignalType.LONG, latest['close']),
                strategy_name=self.name,
                timestamp=latest['timestamp'] if 'timestamp' in latest else datetime.utcnow(),
            )
            signals.append(signal)
            self._last_signal = signal
            
        elif prev['fast_sma'] >= prev['slow_sma'] and latest['fast_sma'] < latest['slow_sma']:
            # Death cross - SELL
            signal = Signal(
                symbol=self.symbol,
                signal_type=SignalType.SHORT,
                strength=1.0,
                price=latest['close'],
                stop_loss=self.calculate_stop_loss(SignalType.SHORT, latest['close']),
                take_profit=self.calculate_take_profit(SignalType.SHORT, latest['close']),
                strategy_name=self.name,
                timestamp=latest['timestamp'] if 'timestamp' in latest else datetime.utcnow(),
            )
            signals.append(signal)
            self._last_signal = signal
        
        return signals
    
    @classmethod
    def get_parameters_schema(cls) -> Dict[str, Any]:
        schema = super().get_parameters_schema()
        schema['properties'].update({
            'fast_period': {
                'type': 'integer',
                'minimum': 2,
                'maximum': 200,
                'default': 10,
            },
            'slow_period': {
                'type': 'integer',
                'minimum': 5,
                'maximum': 500,
                'default': 30,
            },
        })
        return schema


@StrategyRegistry.register("ema_crossover")
class EMACrossoverStrategy(BaseStrategy):
    """
    Exponential Moving Average Crossover Strategy.
    
    Similar to SMA but more responsive to recent price changes.
    """
    
    name = "EMA Crossover"
    description = "Exponential Moving Average Crossover Strategy"
    version = "1.0.0"
    strategy_type = "momentum"
    
    default_params = StrategyParams(
        position_size_pct=0.1,
        stop_loss_pct=0.02,
        take_profit_pct=0.06,
    )
    
    def __init__(
        self,
        symbol: str,
        params: Optional[Dict[str, Any]] = None,
        capital: float = 10000.0,
        fees: Optional[Dict] = None,
        fast_period: int = 12,
        slow_period: int = 26,
    ):
        super().__init__(symbol, params, capital, fees)
        self.fast_period = fast_period
        self.slow_period = slow_period
    
    def generate_signals(self, data: pd.DataFrame) -> List[Signal]:
        if len(data) < self.slow_period:
            return []
        
        data = data.copy()
        data['fast_ema'] = calculate_ema(data['close'], self.fast_period)
        data['slow_ema'] = calculate_ema(data['close'], self.slow_period)
        
        latest = data.iloc[-1]
        prev = data.iloc[-2] if len(data) > 1 else latest
        
        signals = []
        
        # Golden cross
        if prev['fast_ema'] <= prev['slow_ema'] and latest['fast_ema'] > latest['slow_ema']:
            signals.append(Signal(
                symbol=self.symbol,
                signal_type=SignalType.LONG,
                strength=1.0,
                price=latest['close'],
                stop_loss=self.calculate_stop_loss(SignalType.LONG, latest['close']),
                take_profit=self.calculate_take_profit(SignalType.LONG, latest['close']),
                strategy_name=self.name,
                timestamp=latest.get('timestamp', datetime.utcnow()),
            ))
            
        # Death cross
        elif prev['fast_ema'] >= prev['slow_ema'] and latest['fast_ema'] < latest['slow_ema']:
            signals.append(Signal(
                symbol=self.symbol,
                signal_type=SignalType.SHORT,
                strength=1.0,
                price=latest['close'],
                stop_loss=self.calculate_stop_loss(SignalType.SHORT, latest['close']),
                take_profit=self.calculate_take_profit(SignalType.SHORT, latest['close']),
                strategy_name=self.name,
                timestamp=latest.get('timestamp', datetime.utcnow()),
            ))
        
        return signals


@StrategyRegistry.register("rsi")
class RSIStrategy(BaseStrategy):
    """
    RSI Mean Reversion Strategy.
    
    Buy when RSI is oversold (< 30).
    Sell when RSI is overbought (> 70).
    
    Parameters:
        - period: RSI period (default: 14)
        - oversold: Oversold threshold (default: 30)
        - overbought: Overbought threshold (default: 70)
    """
    
    name = "RSI Strategy"
    description = "RSI Mean Reversion Strategy"
    version = "1.0.0"
    strategy_type = "mean_reversion"
    
    default_params = StrategyParams(
        position_size_pct=0.1,
        stop_loss_pct=0.03,
        take_profit_pct=0.08,
    )
    
    def __init__(
        self,
        symbol: str,
        params: Optional[Dict[str, Any]] = None,
        capital: float = 10000.0,
        fees: Optional[Dict] = None,
        period: int = 14,
        oversold: float = 30.0,
        overbought: float = 70.0,
    ):
        super().__init__(symbol, params, capital, fees)
        self.period = period
        self.oversold = oversold
        self.overbought = overbought
    
    def generate_signals(self, data: pd.DataFrame) -> List[Signal]:
        if len(data) < self.period:
            return []
        
        data = data.copy()
        data['rsi'] = calculate_rsi(data['close'], self.period)
        
        latest = data.iloc[-1]
        prev_rsi = data['rsi'].iloc[-2] if len(data) > 1 else latest['rsi']
        
        signals = []
        current_rsi = latest['rsi']
        prev_val = prev_rsi
        
        # Buy when RSI crosses above oversold
        if prev_val <= self.oversold and current_rsi > self.oversold:
            signals.append(Signal(
                symbol=self.symbol,
                signal_type=SignalType.LONG,
                strength=(current_rsi - self.oversold) / (100 - self.oversold),
                price=latest['close'],
                stop_loss=self.calculate_stop_loss(SignalType.LONG, latest['close']),
                take_profit=self.calculate_take_profit(SignalType.LONG, latest['close']),
                strategy_name=self.name,
                timestamp=latest.get('timestamp', datetime.utcnow()),
                metadata={'rsi': current_rsi},
            ))
            self._last_signal = signals[-1]
            
        # Sell when RSI crosses below overbought
        elif prev_val >= self.overbought and current_rsi < self.overbought:
            signals.append(Signal(
                symbol=self.symbol,
                signal_type=SignalType.SHORT,
                strength=(self.overbought - current_rsi) / self.overbought,
                price=latest['close'],
                stop_loss=self.calculate_stop_loss(SignalType.SHORT, latest['close']),
                take_profit=self.calculate_take_profit(SignalType.SHORT, latest['close']),
                strategy_name=self.name,
                timestamp=latest.get('timestamp', datetime.utcnow()),
                metadata={'rsi': current_rsi},
            ))
            self._last_signal = signals[-1]
        
        return signals
    
    @classmethod
    def get_parameters_schema(cls) -> Dict[str, Any]:
        schema = super().get_parameters_schema()
        schema['properties'].update({
            'period': {
                'type': 'integer',
                'minimum': 2,
                'maximum': 100,
                'default': 14,
            },
            'oversold': {
                'type': 'number',
                'minimum': 10,
                'maximum': 50,
                'default': 30.0,
            },
            'overbought': {
                'type': 'number',
                'minimum': 50,
                'maximum': 90,
                'default': 70.0,
            },
        })
        return schema


@StrategyRegistry.register("momentum")
class MomentumStrategy(BaseStrategy):
    """
    Rate of Change Momentum Strategy.
    
    Buy when ROC is positive and rising.
    Sell when ROC is negative and falling.
    
    Parameters:
        - period: ROC period (default: 10)
        - threshold: Entry threshold (default: 2%)
    """
    
    name = "Momentum Strategy"
    description = "Rate of Change Momentum Strategy"
    version = "1.0.0"
    strategy_type = "momentum"
    
    default_params = StrategyParams(
        position_size_pct=0.1,
        stop_loss_pct=0.04,
        take_profit_pct=0.10,
    )
    
    def __init__(
        self,
        symbol: str,
        params: Optional[Dict[str, Any]] = None,
        capital: float = 10000.0,
        fees: Optional[Dict] = None,
        period: int = 10,
        threshold: float = 2.0,
    ):
        super().__init__(symbol, params, capital, fees)
        self.period = period
        self.threshold = threshold
    
    def generate_signals(self, data: pd.DataFrame) -> List[Signal]:
        if len(data) < self.period:
            return []
        
        data = data.copy()
        data['roc'] = calculate_roc(data['close'], self.period)
        data['roc_ma'] = calculate_sma(data['roc'], 5)
        
        latest = data.iloc[-1]
        prev_roc = data['roc'].iloc[-2] if len(data) > 1 else latest['roc']
        
        signals = []
        current_roc = latest['roc']
        current_roc_ma = latest['roc_ma']
        
        # Strong momentum up
        if current_roc > self.threshold and current_roc > current_roc_ma:
            signals.append(Signal(
                symbol=self.symbol,
                signal_type=SignalType.LONG,
                strength=min(1.0, current_roc / 10),
                price=latest['close'],
                stop_loss=self.calculate_stop_loss(SignalType.LONG, latest['close']),
                take_profit=self.calculate_take_profit(SignalType.LONG, latest['close']),
                strategy_name=self.name,
                timestamp=latest.get('timestamp', datetime.utcnow()),
                metadata={'roc': current_roc},
            ))
            self._last_signal = signals[-1]
            
        # Strong momentum down
        elif current_roc < -self.threshold and current_roc < current_roc_ma:
            signals.append(Signal(
                symbol=self.symbol,
                signal_type=SignalType.SHORT,
                strength=min(1.0, abs(current_roc) / 10),
                price=latest['close'],
                stop_loss=self.calculate_stop_loss(SignalType.SHORT, latest['close']),
                take_profit=self.calculate_take_profit(SignalType.SHORT, latest['close']),
                strategy_name=self.name,
                timestamp=latest.get('timestamp', datetime.utcnow()),
                metadata={'roc': current_roc},
            ))
            self._last_signal = signals[-1]
        
        return signals


@StrategyRegistry.register("bollinger")
class BollingerStrategy(BaseStrategy):
    """
    Bollinger Band Mean Reversion Strategy.
    
    Buy when price touches lower band.
    Sell when price touches upper band.
    
    Parameters:
        - period: BB period (default: 20)
        - std_dev: Standard deviations (default: 2.0)
    """
    
    name = "Bollinger Strategy"
    description = "Bollinger Band Mean Reversion Strategy"
    version = "1.0.0"
    strategy_type = "mean_reversion"
    
    def __init__(
        self,
        symbol: str,
        params: Optional[Dict[str, Any]] = None,
        capital: float = 10000.0,
        fees: Optional[Dict] = None,
        period: int = 20,
        std_dev: float = 2.0,
    ):
        super().__init__(symbol, params, capital, fees)
        self.period = period
        self.std_dev = std_dev
    
    def generate_signals(self, data: pd.DataFrame) -> List[Signal]:
        if len(data) < self.period:
            return []
        
        data = data.copy()
        upper, middle, lower = calculate_bollinger_bands(
            data['close'], self.period, self.std_dev
        )
        data['bb_upper'] = upper
        data['bb_middle'] = middle
        data['bb_lower'] = lower
        
        latest = data.iloc[-1]
        
        signals = []
        close = latest['close']
        
        # Touched lower band - potential bounce
        if close <= latest['bb_lower']:
            signals.append(Signal(
                symbol=self.symbol,
                signal_type=SignalType.LONG,
                strength=(latest['bb_lower'] - close) / latest['bb_lower'] + 0.5,
                price=close,
                stop_loss=latest['bb_lower'] * 0.99,
                take_profit=latest['bb_middle'],
                strategy_name=self.name,
                timestamp=latest.get('timestamp', datetime.utcnow()),
            ))
            self._last_signal = signals[-1]
            
        # Touched upper band - potential reversal
        elif close >= latest['bb_upper']:
            signals.append(Signal(
                symbol=self.symbol,
                signal_type=SignalType.SHORT,
                strength=(close - latest['bb_upper']) / latest['bb_upper'] + 0.5,
                price=close,
                stop_loss=latest['bb_upper'] * 1.01,
                take_profit=latest['bb_middle'],
                strategy_name=self.name,
                timestamp=latest.get('timestamp', datetime.utcnow()),
            ))
            self._last_signal = signals[-1]
        
        return signals
