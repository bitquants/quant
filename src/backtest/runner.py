"""
Vectorized Backtesting Engine

This module provides:
- Vectorized backtesting using Pandas/NumPy for performance
- Realistic simulation of fees, slippage, funding rates
- Comprehensive performance metrics calculation
- Monte Carlo analysis and walk-forward optimization
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import Enum
from typing import Any, Dict, List, Optional, Tuple, Callable
import logging
import json
import random
from pathlib import Path

import pandas as pd
import numpy as np

from src.strategies.base import (
    BaseStrategy, Signal, SignalType, PositionInfo, StrategyParams,
    calculate_sma, calculate_ema, calculate_rsi, calculate_roc
)

logger = logging.getLogger(__name__)


class BacktestMode(Enum):
    """Backtest execution mode"""
    VECTORIZED = "vectorized"  # Fast, uses pandas operations
    EVENT_DRIVEN = "event_driven"  # More realistic, processes events


@dataclass
class Trade:
    """Backtest trade record"""
    entry_time: datetime
    exit_time: datetime
    symbol: str
    side: str  # long/short
    entry_price: float
    exit_price: float
    quantity: float
    commission: float
    pnl: float
    pnl_pct: float
    hold_time_hours: float
    funding_cost: float = 0.0
    slippage_cost: float = 0.0


@dataclass
class BacktestMetrics:
    """Comprehensive backtest performance metrics"""
    
    # Basic metrics
    total_return_pct: float = 0.0
    total_trades: int = 0
    winning_trades: int = 0
    losing_trades: int = 0
    
    # PnL metrics
    gross_profit: float = 0.0
    gross_loss: float = 0.0
    average_win: float = 0.0
    average_loss: float = 0.0
    best_trade: float = 0.0
    worst_trade: float = 0.0
    
    # Win rate metrics
    win_rate: float = 0.0
    profit_factor: float = 0.0  # gross profit / gross loss
    expectancy: float = 0.0  # Expected PnL per trade
    
    # Risk metrics
    sharpe_ratio: float = 0.0
    sortino_ratio: float = 0.0
    calmar_ratio: float = 0.0
    max_drawdown_pct: float = 0.0
    max_drawdown_duration_hours: int = 0
    
    # Time-weighted metrics
    avg_hold_time_hours: float = 0.0
    avg_bars_held: float = 0.0
    
    # Fee and cost metrics
    total_commission: float = 0.0
    total_funding_cost: float = 0.0
    total_slippage: float = 0.0
    
    # Equity metrics
    equity_curve: List[Dict] = field(default_factory=list)
    equity_peak: float = 0.0
    equity_trough: float = 0.0
    
    # Monthly returns
    monthly_returns: Dict[str, float] = field(default_factory=dict)
    
    def to_dict(self) -> Dict:
        return {
            "total_return_pct": self.total_return_pct,
            "total_trades": self.total_trades,
            "winning_trades": self.winning_trades,
            "losing_trades": self.losing_trades,
            "win_rate": self.win_rate,
            "profit_factor": self.profit_factor,
            "expectancy": self.expectancy,
            "sharpe_ratio": self.sharpe_ratio,
            "sortino_ratio": self.sortino_ratio,
            "calmar_ratio": self.calmar_ratio,
            "max_drawdown_pct": self.max_drawdown_pct,
            "max_drawdown_duration_hours": self.max_drawdown_duration_hours,
            "total_commission": self.total_commission,
            "total_funding_cost": self.total_funding_cost,
            "total_slippage": self.total_slippage,
        }


class BacktestEngine:
    """
    Vectorized backtesting engine.
    
    Features:
    - Fast vectorized execution using pandas/numpy
    - Realistic simulation: fees, slippage, funding, leverage
    - Comprehensive metrics calculation
    - Monte Carlo simulation for robustness testing
    """
    
    # Binance fee tiers (approximate)
    FEE_TIERS = {
        (0, 100000): {"maker": 0.0002, "taker": 0.0005},
        (100000, 500000): {"maker": 0.00016, "taker": 0.0004},
        (500000, 1000000): {"maker": 0.00014, "taker": 0.00036},
        (1000000, 5000000): {"maker": 0.00012, "taker": 0.00032},
        (5000000, float('inf')): {"maker": 0.00010, "taker": 0.00030},
    }
    
    def __init__(
        self,
        data: pd.DataFrame,
        initial_capital: float = 10000.0,
        fee_rate: float = 0.0005,  # Taker fee
        slippage_pct: float = 0.0005,  # 0.05%
        funding_rate: float = 0.0001,  # ~0.01% per 8h
        risk_free_rate: float = 0.02,  # 2% annual
        leverage: int = 1,
    ):
        """
        Initialize backtest engine.
        
        Args:
            data: OHLCV DataFrame with columns [timestamp, open, high, low, close, volume]
            initial_capital: Starting capital
            fee_rate: Taker fee as decimal (0.0005 = 0.05%)
            slippage_pct: Slippage as decimal
            funding_rate: Average funding rate as decimal
            risk_free_rate: Annual risk-free rate for Sharpe calculation
            leverage: Leverage multiplier
        """
        self.data = data.copy()
        self.initial_capital = initial_capital
        self.fee_rate = fee_rate
        self.slippage_pct = slippage_pct
        self.funding_rate = funding_rate
        self.risk_free_rate = risk_free_rate
        self.leverage = leverage
        
        # Ensure required columns
        required_cols = ['open', 'high', 'low', 'close', 'volume']
        for col in required_cols:
            if col not in self.data.columns:
                raise ValueError(f"Missing required column: {col}")
        
        # Sort by timestamp
        self.data = self.data.sort_values('timestamp').reset_index(drop=True)
        
        # State
        self.equity = initial_capital
        self.position = 0  # Positive = long, negative = short
        self.position_side = None  # 'long' or 'short'
        self.entry_price = 0.0
        self.entry_time = None
        self.trades: List[Trade] = []
        self.equity_curve: List[Dict] = []
        
    def run_backtest(
        self,
        strategy: BaseStrategy,
        params: Optional[Dict] = None,
    ) -> Tuple[BacktestMetrics, List[Trade]]:
        """
        Run vectorized backtest.
        
        Args:
            strategy: Strategy instance
            params: Optional parameter overrides
            
        Returns:
            Tuple of (metrics, trades)
        """
        # Initialize strategy
        strategy.params = strategy._merge_params(params or {})
        strategy.initialize()
        
        # Generate signals for all data at once
        signals = self._generate_vectorized_signals(strategy)
        
        # Simulate trading
        self._simulate_trading(signals)
        
        # Calculate metrics
        metrics = self._calculate_metrics()
        
        return metrics, self.trades
    
    def _generate_vectorized_signals(
        self, 
        strategy: BaseStrategy
    ) -> pd.DataFrame:
        """
        Generate signals for all bars using vectorized approach.
        """
        data = self.data.copy()
        
        # Run strategy's signal generation
        # This calls the strategy's generate_signals method
        # which can use vectorized indicator calculations
        strategy.on_data(data)
        signals = strategy.generate_signals(data)
        
        # Convert signals to DataFrame
        if not signals:
            # No signals, return neutral
            return pd.DataFrame({
                'timestamp': data['timestamp'],
                'signal': SignalType.NEUTRAL.value,
                'strength': 0.0,
            })
        
        signal_df = pd.DataFrame([s.to_dict() for s in signals])
        if 'timestamp' not in signal_df.columns:
            signal_df['timestamp'] = data['timestamp'].iloc[-1]
            
        return signal_df
    
    def _simulate_trading(self, signals: pd.DataFrame):
        """Simulate trading based on signals"""
        data = self.data.copy()
        
        # Add signal column to data
        data['signal'] = SignalType.NEUTRAL.value
        data['strength'] = 0.0
        
        # Merge signals
        if not signals.empty:
            signals = signals.drop_duplicates('timestamp', keep='last')
            data = data.merge(signals[['timestamp', 'signal', 'strength']], 
                            on='timestamp', how='left', suffixes=('', '_sig'))
            data['signal'] = data['signal_sig'].fillna(SignalType.NEUTRAL.value)
            data['strength'] = data['strength_sig'].fillna(0.0)
        
        # Iterate through bars (simplified for clarity)
        for idx, row in data.iterrows():
            timestamp = row['timestamp']
            close = row['close']
            
            # Calculate current equity
            if self.position != 0:
                if self.position_side == 'long':
                    unrealized_pnl = (close - self.entry_price) * self.position
                else:  # short
                    unrealized_pnl = (self.entry_price - close) * abs(self.position)
            else:
                unrealized_pnl = 0
            
            self.equity = self.initial_capital + sum(t.pnl for t in self.trades) + unrealized_pnl
            
            # Record equity
            self.equity_curve.append({
                'timestamp': timestamp,
                'equity': self.equity,
            })
            
            # Process signal
            signal = row['signal']
            
            if signal == SignalType.LONG.value and self.position_side != 'long':
                # Close existing short position
                if self.position < 0:
                    self._close_position(timestamp, close, "long_signal")
                
                # Open long position
                self._open_position(timestamp, close, 'long')
                
            elif signal == SignalType.SHORT.value and self.position_side != 'short':
                # Close existing long position
                if self.position > 0:
                    self._close_position(timestamp, close, "short_signal")
                
                # Open short position
                self._open_position(timestamp, close, 'short')
                
            elif signal in [SignalType.CLOSE_LONG.value, SignalType.CLOSE_ALL.value]:
                if self.position > 0:
                    self._close_position(timestamp, close, signal)
                    
            elif signal == SignalType.CLOSE_SHORT.value:
                if self.position < 0:
                    self._close_position(timestamp, close, signal)
    
    def _open_position(self, timestamp: datetime, price: float, side: str):
        """Open a position with realistic execution"""
        # Apply slippage
        if side == 'long':
            execution_price = price * (1 + self.slippage_pct)
        else:
            execution_price = price * (1 - self.slippage_pct)
        
        # Calculate position size
        position_value = self.equity * strategy.params.position_size_pct * self.leverage
        quantity = position_value / execution_price
        
        # Calculate fee
        fee = position_value * self.fee_rate
        
        # Update state
        self.position = quantity if side == 'long' else -quantity
        self.position_side = side
        self.entry_price = execution_price
        self.entry_time = timestamp
        
        logger.debug(f"Opened {side} position: {quantity} @ {execution_price}")
    
    def _close_position(
        self, 
        timestamp: datetime, 
        price: float, 
        reason: str
    ):
        """Close position with realistic execution"""
        if self.position == 0:
            return
        
        # Apply slippage
        if self.position_side == 'long':
            execution_price = price * (1 - self.slippage_pct)
        else:
            execution_price = price * (1 + self.slippage_pct)
        
        # Calculate PnL
        if self.position > 0:  # Long
            raw_pnl = (execution_price - self.entry_price) * self.position
        else:  # Short
            raw_pnl = (self.entry_price - execution_price) * abs(self.position)
        
        # Apply leverage
        raw_pnl *= self.leverage
        
        # Fee
        position_value = abs(self.position) * self.entry_price
        fee = position_value * self.fee_rate
        
        # Funding cost (approximate)
        hold_hours = (timestamp - self.entry_time).total_seconds() / 3600
        funding_periods = max(1, int(hold_hours / 8))
        funding_cost = position_value * self.funding_rate * funding_periods
        
        # Adjust PnL for fees and funding
        if self.position > 0:
            pnl = raw_pnl - fee - funding_cost
        else:
            pnl = raw_pnl - fee - funding_cost
        
        pnl_pct = pnl / position_value * 100
        
        # Create trade record
        trade = Trade(
            entry_time=self.entry_time,
            exit_time=timestamp,
            symbol="",  # Would be passed in
            side=self.position_side,
            entry_price=self.entry_price,
            exit_price=execution_price,
            quantity=abs(self.position),
            commission=fee,
            pnl=pnl,
            pnl_pct=pnl_pct,
            hold_time_hours=hold_hours,
            funding_cost=funding_cost,
            slippage_cost=position_value * self.slippage_pct,
        )
        
        self.trades.append(trade)
        
        # Reset position
        self.position = 0
        self.position_side = None
        self.entry_price = 0.0
        self.entry_time = None
        
        logger.debug(f"Closed position: PnL={pnl:.2f} ({pnl_pct:.2f}%)")
    
    def _calculate_metrics(self) -> BacktestMetrics:
        """Calculate comprehensive performance metrics"""
        metrics = BacktestMetrics()
        
        if not self.trades:
            return metrics
        
        # Basic counts
        pnl_values = [t.pnl for t in self.trades]
        metrics.total_trades = len(self.trades)
        metrics.winning_trades = sum(1 for p in pnl_values if p > 0)
        metrics.losing_trades = sum(1 for p in pnl_values if p <= 0)
        
        # PnL sums
        gross_profits = [t.pnl for t in self.trades if t.pnl > 0]
        gross_losses = [t.pnl for t in self.trades if t.pnl <= 0]
        
        metrics.gross_profit = sum(gross_profits) if gross_profits else 0
        metrics.gross_loss = sum(gross_losses) if gross_losses else 0
        metrics.total_return_pct = (self.equity - self.initial_capital) / self.initial_capital * 100
        
        # Average wins/losses
        metrics.average_win = np.mean(gross_profits) if gross_profits else 0
        metrics.average_loss = np.mean(gross_losses) if gross_losses else 0
        metrics.best_trade = max(pnl_values) if pnl_values else 0
        metrics.worst_trade = min(pnl_values) if pnl_values else 0
        
        # Win rate and profit factor
        metrics.win_rate = metrics.winning_trades / metrics.total_trades if metrics.total_trades > 0 else 0
        metrics.profit_factor = (
            metrics.gross_profit / abs(metrics.gross_loss) 
            if metrics.gross_loss != 0 else float('inf')
        )
        metrics.expectancy = (
            (metrics.win_rate * metrics.average_win) - 
            ((1 - metrics.win_rate) * abs(metrics.average_loss))
        )
        
        # Equity curve analysis
        equity_values = [e['equity'] for e in self.equity_curve]
        metrics.equity_peak = max(equity_values) if equity_values else self.initial_capital
        metrics.equity_trough = min(equity_values) if equity_values else self.initial_capital
        
        # Calculate drawdown
        equity_series = pd.Series(equity_values)
        rolling_max = equity_series.cummax()
        drawdown = (equity_series - rolling_max) / rolling_max * 100
        metrics.max_drawdown_pct = abs(drawdown.min())
        
        # Calculate drawdown duration
        in_drawdown = equity_series < rolling_max
        drawdown_starts = in_drawdown & ~in_drawdown.shift(1, fill_value=False)
        if drawdown_starts.any():
            first_drawdown_start = drawdown_starts.idxmax()
            metrics.max_drawdown_duration_hours = (
                len(equity_values) - first_drawdown_start
            )
        
        # Risk-adjusted returns (Sharpe, Sortino, Calmar)
        if len(equity_values) > 1:
            returns = pd.Series(equity_values).pct_change().dropna()
            
            # Annualize (assuming hourly data for 1h timeframe)
            hourly_to_annual = np.sqrt(24 * 365)
            
            # Sharpe Ratio
            excess_returns = returns - (self.risk_free_rate / (24 * 365))
            if returns.std() > 0:
                metrics.sharpe_ratio = (
                    excess_returns.mean() / returns.std() * hourly_to_annual
                )
            
            # Sortino Ratio (downside deviation)
            downside_returns = returns[returns < 0]
            if len(downside_returns) > 0 and downside_returns.std() > 0:
                metrics.sortino_ratio = (
                    excess_returns.mean() / downside_returns.std() * hourly_to_annual
                )
            
            # Calmar Ratio (annualized return / max drawdown)
            annualized_return = metrics.total_return_pct * 365 / len(equity_values)
            if metrics.max_drawdown_pct > 0:
                metrics.calmar_ratio = annualized_return / metrics.max_drawdown_pct
        
        # Fee and cost totals
        metrics.total_commission = sum(t.commission for t in self.trades)
        metrics.total_funding_cost = sum(t.funding_cost for t in self.trades)
        metrics.total_slippage = sum(t.slippage_cost for t in self.trades)
        
        # Time metrics
        hold_times = [t.hold_time_hours for t in self.trades]
        metrics.avg_hold_time_hours = np.mean(hold_times) if hold_times else 0
        
        # Monthly returns
        if self.equity_curve:
            equity_df = pd.DataFrame(self.equity_curve)
            equity_df['month'] = equity_df['timestamp'].dt.to_period('M')
            monthly_equity = equity_df.groupby('month')['equity'].last()
            for i in range(1, len(monthly_equity)):
                month = str(monthly_equity.index[i])
                prev_equity = monthly_equity.iloc[i-1]
                curr_equity = monthly_equity.iloc[i]
                metrics.monthly_returns[month] = (
                    (curr_equity - prev_equity) / prev_equity * 100
                )
        
        # Store equity curve
        metrics.equity_curve = self.equity_curve
        
        return metrics
    
    def run_monte_carlo(
        self,
        strategy: BaseStrategy,
        n_simulations: int = 1000,
        params: Optional[Dict] = None,
    ) -> Dict[str, Any]:
        """
        Run Monte Carlo simulation by resampling trades.
        
        Returns distribution of metrics for robustness testing.
        """
        if not self.trades:
            return {}
        
        # Get trade returns
        trade_returns = np.array([t.pnl_pct for t in self.trades])
        
        results = {
            'sharpe_distribution': [],
            'max_drawdown_distribution': [],
            'win_rate_distribution': [],
            'total_return_distribution': [],
        }
        
        for _ in range(n_simulations):
            # Resample trades with replacement
            sampled_returns = np.random.choice(
                trade_returns, 
                size=len(trade_returns), 
                replace=True
            )
            
            # Calculate metrics from resampled returns
            # (Simplified - would need full equity curve)
            sharpe = np.mean(sampled_returns) / np.std(sampled_returns) * np.sqrt(252)
            max_dd = abs(np.minimum.accumulate(sampled_returns.cumsum()).min())
            win_rate = np.mean(sampled_returns > 0)
            total_return = np.sum(sampled_returns)
            
            results['sharpe_distribution'].append(sharpe)
            results['max_drawdown_distribution'].append(max_dd)
            results['win_rate_distribution'].append(win_rate)
            results['total_return_distribution'].append(total_return)
        
        # Calculate statistics
        return {
            'sharpe_mean': np.mean(results['sharpe_distribution']),
            'sharpe_std': np.std(results['sharpe_distribution']),
            'sharpe_percentiles': {
                '5': np.percentile(results['sharpe_distribution'], 5),
                '50': np.percentile(results['sharpe_distribution'], 50),
                '95': np.percentile(results['sharpe_distribution'], 95),
            },
            'max_dd_mean': np.mean(results['max_drawdown_distribution']),
            'max_dd_std': np.std(results['max_drawdown_distribution']),
            'win_rate_mean': np.mean(results['win_rate_distribution']),
            'win_rate_percentiles': {
                '5': np.percentile(results['win_rate_distribution'], 5),
                '50': np.percentile(results['win_rate_distribution'], 50),
                '95': np.percentile(results['win_rate_distribution'], 95),
            },
        }


class WalkForwardOptimizer:
    """
    Walk-forward optimization for robust parameter selection.
    
    Splits data into in-sample and out-of-sample periods,
    optimizes parameters on IS, validates on OOS.
    """
    
    def __init__(
        self,
        data: pd.DataFrame,
        is_window: int = 252,  # In-sample bars (e.g., 1 year of daily data)
        oos_window: int = 63,  # Out-of-sample bars (e.g., 3 months)
        step: int = 21,  # Step size between windows
    ):
        self.data = data
        self.is_window = is_window
        self.oos_window = oos_window
        self.step = step
    
    def optimize(
        self,
        strategy_class: type,
        param_grid: Dict[str, List],
        metric: str = 'sharpe_ratio',
    ) -> Dict[str, Any]:
        """
        Run walk-forward optimization.
        
        Returns best parameters and out-of-sample performance.
        """
        best_params = None
        best_oos_metric = -float('inf')
        walk_forward_results = []
        
        # Generate walk-forward windows
        windows = self._generate_windows()
        
        for is_start, is_end, oos_start, oos_end in windows:
            # Get in-sample and out-of-sample data
            is_data = self.data.iloc[is_start:is_end]
            oos_data = self.data.iloc[oos_start:oos_end]
            
            # Run optimization on IS data
            is_results = self._grid_search(
                strategy_class, is_data, param_grid
            )
            
            # Get best params from IS
            best_is_params = is_results['best_params']
            
            # Test on OOS data
            engine = BacktestEngine(oos_data)
            strategy = strategy_class(symbol="")
            oos_metrics, _ = engine.run_backtest(strategy, best_is_params)
            
            oos_metric_value = getattr(oos_metrics, metric, 0)
            
            walk_forward_results.append({
                'is_period': (is_start, is_end),
                'oos_period': (oos_start, oos_end),
                'is_metric': is_results['best_metric'],
                'oos_metric': oos_metric_value,
                'params': best_is_params,
            })
            
            # Track best overall
            if oos_metric_value > best_oos_metric:
                best_oos_metric = oos_metric_value
                best_params = best_is_params
        
        return {
            'best_params': best_params,
            'best_oos_metric': best_oos_metric,
            'walk_forward_results': walk_forward_results,
            'avg_is_metric': np.mean([r['is_metric'] for r in walk_forward_results]),
            'avg_oos_metric': np.mean([r['oos_metric'] for r in walk_forward_results]),
            'decay_ratio': (
                np.mean([r['oos_metric'] for r in walk_forward_results]) /
                np.mean([r['is_metric'] for r in walk_forward_results])
                if np.mean([r['is_metric'] for r in walk_forward_results]) > 0 else 0
            ),
        }
    
    def _generate_windows(self) -> List[Tuple]:
        """Generate walk-forward window boundaries"""
        windows = []
        total_bars = len(self.data)
        
        start = 0
        while start + self.is_window + self.oos_window <= total_bars:
            is_start = start
            is_end = start + self.is_window
            oos_start = is_end
            oos_end = min(start + self.is_window + self.oos_window, total_bars)
            
            windows.append((is_start, is_end, oos_start, oos_end))
            start += self.step
            
        return windows
    
    def _grid_search(
        self,
        strategy_class: type,
        data: pd.DataFrame,
        param_grid: Dict[str, List],
    ) -> Dict:
        """Simple grid search for parameter optimization"""
        # This would use Optuna or similar in production
        best_metric = -float('inf')
        best_params = None
        
        # Generate parameter combinations (simplified)
        param_combinations = [dict(zip(param_grid.keys(), v)) 
                             for v in product(*param_grid.values())]
        
        for params in param_combinations:
            engine = BacktestEngine(data)
            strategy = strategy_class(symbol="")
            metrics, _ = engine.run_backtest(strategy, params)
            
            metric_value = getattr(metrics, 'sharpe_ratio', 0)
            if metric_value > best_metric:
                best_metric = metric_value
                best_params = params
        
        return {
            'best_params': best_params,
            'best_metric': best_metric,
        }
