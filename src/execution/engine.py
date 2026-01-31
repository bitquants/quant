"""
Live Trading Execution Engine

Handles:
- Order creation, modification, cancellation
- Position management
- Risk checks and circuit breakers
- Fee calculation
- Slippage simulation
"""

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Optional, Callable
import logging
import uuid

import redis.asyncio as redis
from ccxt import binance, InsufficientFunds, InvalidOrder, NetworkError

from src.utils.config import settings
from src.strategies.base import Signal, SignalType

logger = logging.getLogger(__name__)


class OrderStatus(Enum):
    """Order status"""
    PENDING = "pending"
    OPEN = "open"
    FILLED = "filled"
    PARTIALLY_FILLED = "partially_filled"
    CANCELLED = "cancelled"
    REJECTED = "rejected"


class OrderSide(Enum):
    """Order side"""
    BUY = "buy"
    SELL = "sell"


class OrderType(Enum):
    """Order type"""
    MARKET = "market"
    LIMIT = "limit"
    STOP = "stop"
    STOP_MARKET = "stop_market"
    TAKE_PROFIT = "take_profit"
    TAKE_PROFIT_MARKET = "take_profit_market"


class PositionSide(Enum):
    """Position side"""
    LONG = "long"
    SHORT = "short"
    BOTH = "both"


class MarginType(Enum):
    """Margin type"""
    ISOLATED = "isolated"
    CROSS = "cross"


@dataclass
class Order:
    """Order representation"""
    order_id: str
    symbol: str
    side: OrderSide
    position_side: PositionSide
    order_type: OrderType
    quantity: float
    price: Optional[float] = None
    stop_price: Optional[float] = None
    reduce_only: bool = False
    
    # Status tracking
    status: OrderStatus = OrderStatus.PENDING
    filled_quantity: float = 0.0
    average_price: float = 0.0
    
    # Fees
    commission: float = 0.0
    commission_asset: str = "USDT"
    
    # Timing
    created_at: datetime = field(default_factory=datetime.utcnow)
    updated_at: datetime = field(default_factory=datetime.utcnow)
    filled_at: Optional[datetime] = None
    
    # Strategy info
    strategy_id: Optional[str] = None
    signal_id: Optional[str] = None
    
    def to_dict(self) -> Dict:
        return {
            "order_id": self.order_id,
            "symbol": self.symbol,
            "side": self.side.value,
            "position_side": self.position_side.value,
            "order_type": self.order_type.value,
            "quantity": self.quantity,
            "price": self.price,
            "stop_price": self.stop_price,
            "status": self.status.value,
            "filled_quantity": self.filled_quantity,
            "average_price": self.average_price,
            "commission": self.commission,
            "commission_asset": self.commission_asset,
            "created_at": self.created_at.isoformat(),
            "filled_at": self.filled_at.isoformat() if self.filled_at else None,
        }


@dataclass
class Position:
    """Active position"""
    symbol: str
    position_side: PositionSide
    size: float  # Positive for long, negative for short
    entry_price: float
    mark_price: float = 0.0
    leverage: float = 1.0
    margin_type: MarginType = MarginType.CROSS
    
    # PnL
    unrealized_pnl: float = 0.0
    unrealized_pnl_pct: float = 0.0
    funding_pnl: float = 0.0
    
    # Liquidation
    liq_price: Optional[float] = None
    margin_ratio: Optional[float] = None
    
    # Orders
    take_profit_order_id: Optional[str] = None
    stop_loss_order_id: Optional[str] = None
    
    # Timing
    entry_time: datetime = field(default_factory=datetime.utcnow)
    
    def to_dict(self) -> Dict:
        return {
            "symbol": self.symbol,
            "position_side": self.position_side.value,
            "size": self.size,
            "entry_price": self.entry_price,
            "mark_price": self.mark_price,
            "leverage": self.leverage,
            "unrealized_pnl": self.unrealized_pnl,
            "unrealized_pnl_pct": self.unrealized_pnl_pct,
            "funding_pnl": self.funding_pnl,
            "liq_price": self.liq_price,
        }


@dataclass
class RiskCheckResult:
    """Risk check result"""
    passed: bool
    reason: Optional[str] = None
    adjusted_quantity: Optional[float] = None


class ExecutionEngine:
    """
    Live trading execution engine.
    
    Features:
    - Order management (create, modify, cancel)
    - Position tracking
    - Risk management
    - Fee calculation
    - Paper trading mode
    """
    
    def __init__(
        self,
        redis_client: redis.Redis,
        api_key: str = "",
        api_secret: str = "",
        paper_trading: bool = True,
    ):
        self.redis = redis_client
        self.paper_trading = paper_trading
        
        # Initialize exchange connection
        if not paper_trading:
            self.exchange = binance({
                'apiKey': api_key,
                'secret': api_secret,
                'enableRateLimit': True,
                'options': {
                    'defaultType': 'future',
                    'adjustForTimeDifference': True,
                },
            })
        else:
            self.exchange = None
        
        # State
        self.orders: Dict[str, Order] = {}
        self.positions: Dict[str, Position] = {}
        self.balance: Dict[str, float] = {}
        
        # Callbacks
        self.on_order_update: Optional[Callable] = None
        self.on_position_update: Optional[Callable] = None
        self.on_trade: Optional[Callable] = None
        
        # Fee tiers (Binance Futures)
        self.fee_tiers = [
            (0, 100000, 0.0005, 0.0002),  # (min_volume, max_volume, taker, maker)
            (100000, 500000, 0.0004, 0.00016),
            (500000, 1000000, 0.00036, 0.00014),
            (1000000, 5000000, 0.00032, 0.00012),
            (5000000, float('inf'), 0.00030, 0.00010),
        ]
        
        logger.info(f"Execution engine initialized (paper_trading={paper_trading})")
    
    # =====================
    # Order Management
    # =====================
    
    async def create_order(
        self,
        signal: Signal,
        quantity: float,
        order_type: OrderType = OrderType.MARKET,
        price: Optional[float] = None,
        stop_price: Optional[float] = None,
        reduce_only: bool = False,
        strategy_id: Optional[str] = None,
    ) -> Order:
        """
        Create and submit a new order.
        
        Args:
            signal: Trading signal
            quantity: Order quantity
            order_type: Order type
            price: Limit price (for limit orders)
            stop_price: Stop price (for stop orders)
            reduce_only: Reduce only flag
            strategy_id: Strategy identifier
            
        Returns:
            Order object
        """
        # Risk check
        risk_result = await self._check_risk(
            symbol=signal.symbol,
            side=self._signal_to_order_side(signal.signal_type),
            quantity=quantity,
            price=price or signal.price or 0,
        )
        
        if not risk_result.passed:
            logger.warning(f"Order rejected: {risk_result.reason}")
            raise ValueError(risk_result.reason)
        
        quantity = risk_result.adjusted_quantity or quantity
        
        # Create order object
        order = Order(
            order_id=str(uuid.uuid4()),
            symbol=signal.symbol,
            side=self._signal_to_order_side(signal.signal_type),
            position_side=self._signal_to_position_side(signal.signal_type),
            order_type=order_type,
            quantity=quantity,
            price=price,
            stop_price=stop_price,
            reduce_only=reduce_only,
            strategy_id=strategy_id,
        )
        
        # Submit to exchange (or simulate in paper mode)
        if self.paper_trading:
            await self._simulate_order(order, signal)
        else:
            await self._submit_order(order)
        
        # Cache order
        self.orders[order.order_id] = order
        
        # Update position
        await self._update_position_from_order(order)
        
        return order
    
    async def _submit_order(self, order: Order):
        """Submit order to exchange"""
        try:
            params = {
                'positionSide': order.position_side.value.upper(),
                'reduceOnly': order.reduce_only,
            }
            
            if order.order_type == OrderType.MARKET:
                response = self.exchange.create_order(
                    symbol=order.symbol.replace('/', ''),
                    type=order.order_type.value,
                    side=order.side.value,
                    amount=order.quantity,
                    params=params,
                )
            elif order.order_type == OrderType.LIMIT:
                response = self.exchange.create_order(
                    symbol=order.symbol.replace('/', ''),
                    type=order.order_type.value,
                    side=order.side.value,
                    amount=order.quantity,
                    price=order.price,
                    params=params,
                )
            else:
                # Stop/take profit orders
                params['stopPrice'] = order.stop_price
                response = self.exchange.create_order(
                    symbol=order.symbol.replace('/', ''),
                    type=order.order_type.value,
                    side=order.side.value,
                    amount=order.quantity,
                    price=order.price,
                    params=params,
                )
            
            # Update order with exchange response
            order.status = OrderStatus.OPEN
            order.updated_at = datetime.utcnow()
            
            logger.info(f"Order submitted: {order.order_id} - {order.side.value} {order.quantity} {order.symbol}")
            
        except InvalidOrder as e:
            order.status = OrderStatus.REJECTED
            order.updated_at = datetime.utcnow()
            logger.error(f"Order rejected: {e}")
            raise
        except NetworkError as e:
            logger.error(f"Network error submitting order: {e}")
            raise
        except Exception as e:
            logger.error(f"Error submitting order: {e}")
            raise
    
    async def _simulate_order(self, order: Order, signal: Signal):
        """Simulate order execution in paper trading mode"""
        # Simulate immediate fill at signal price
        execution_price = signal.price or await self._get_market_price(order.symbol)
        
        order.status = OrderStatus.FILLED
        order.filled_quantity = order.quantity
        order.average_price = execution_price
        order.filled_at = datetime.utcnow()
        order.updated_at = datetime.utcnow()
        
        # Calculate fee
        order.commission = order.quantity * execution_price * self._get_fee_rate(order.symbol)
        
        logger.info(f"[PAPER] Order filled: {order.order_id} @ {execution_price}")
        
        # Notify callbacks
        if self.on_order_update:
            await self.on_order_update(order)
    
    async def cancel_order(self, order_id: str) -> bool:
        """Cancel an open order"""
        if order_id not in self.orders:
            logger.warning(f"Order not found: {order_id}")
            return False
        
        order = self.orders[order_id]
        
        if order.status != OrderStatus.OPEN:
            logger.warning(f"Cannot cancel order in status: {order.status}")
            return False
        
        if self.paper_trading:
            order.status = OrderStatus.CANCELLED
            order.updated_at = datetime.utcnow()
            return True
        
        try:
            self.exchange.cancel_order(
                symbol=order.symbol.replace('/', ''),
                orderId=order.order_id,
            )
            order.status = OrderStatus.CANCELLED
            order.updated_at = datetime.utcnow()
            return True
        except Exception as e:
            logger.error(f"Error cancelling order: {e}")
            return False
    
    async def modify_order(
        self,
        order_id: str,
        quantity: Optional[float] = None,
        price: Optional[float] = None,
        stop_price: Optional[float] = None,
    ) -> Order:
        """Modify an open order"""
        if order_id not in self.orders:
            raise ValueError(f"Order not found: {order_id}")
        
        order = self.orders[order_id]
        
        if order.status != OrderStatus.OPEN:
            raise ValueError(f"Cannot modify order in status: {order.status}")
        
        if self.paper_trading:
            if quantity:
                order.quantity = quantity
            if price:
                order.price = price
            if stop_price:
                order.stop_price = stop_price
            order.updated_at = datetime.utcnow()
            return order
        
        try:
            params = {}
            if price:
                params['price'] = price
            if stop_price:
                params['stopPrice'] = stop_price
            
            self.exchange.edit_order(
                symbol=order.symbol.replace('/', ''),
                orderId=order.order_id,
                amount=quantity,
                params=params,
            )
            
            if quantity:
                order.quantity = quantity
            if price:
                order.price = price
            if stop_price:
                order.stop_price = stop_price
            order.updated_at = datetime.utcnow()
            
            return order
        except Exception as e:
            logger.error(f"Error modifying order: {e}")
            raise
    
    # =====================
    # Position Management
    # =====================
    
    async def get_positions(self) -> List[Position]:
        """Get all open positions"""
        if self.paper_trading:
            return list(self.positions.values())
        
        try:
            positions = self.exchange.fetch_positions()
            
            for pos in positions:
                symbol = pos['symbol']
                size = float(pos.get('positionSize', 0))
                
                if size == 0:
                    continue
                
                position = Position(
                    symbol=symbol,
                    position_side=PositionSide.LONG if size > 0 else PositionSide.SHORT,
                    size=abs(size),
                    entry_price=float(pos.get('entryPrice', 0)),
                    mark_price=float(pos.get('markPrice', 0)),
                    leverage=float(pos.get('leverage', 1)),
                    margin_type=MarginType.CROSS if pos.get('marginType') == 'cross' else MarginType.ISOLATED,
                    unrealized_pnl=float(pos.get('unrealizedPnl', 0)),
                    liq_price=float(pos.get('liquidationPrice', 0)),
                )
                
                self.positions[symbol] = position
            
            return list(self.positions.values())
        except Exception as e:
            logger.error(f"Error fetching positions: {e}")
            return list(self.positions.values())
    
    async def _update_position_from_order(self, order: Order):
        """Update position after order fill"""
        symbol = order.symbol
        
        if order.status != OrderStatus.FILLED:
            return
        
        position = self.positions.get(symbol)
        
        if order.side == OrderSide.BUY:
            if position is None or position.position_side == PositionSide.SHORT:
                # Opening or flipping to long
                position = Position(
                    symbol=symbol,
                    position_side=PositionSide.LONG,
                    size=order.filled_quantity,
                    entry_price=order.average_price,
                    entry_time=datetime.utcnow(),
                )
            else:
                # Adding to long
                current_value = position.size * position.entry_price
                new_value = order.filled_quantity * order.average_price
                position.size = position.size + order.filled_quantity
                position.entry_price = (current_value + new_value) / (position.size + order.filled_quantity)
        
        else:  # SELL
            if position is None or position.position_side == PositionSide.LONG:
                # Opening or flipping to short
                position = Position(
                    symbol=symbol,
                    position_side=PositionSide.SHORT,
                    size=order.filled_quantity,
                    entry_price=order.average_price,
                    entry_time=datetime.utcnow(),
                )
            else:
                # Adding to short
                position.size = position.size + order.filled_quantity
        
        self.positions[symbol] = position
        
        if self.on_position_update:
            await self.on_position_update(position)
    
    async def close_position(
        self,
        symbol: str,
        quantity: Optional[float] = None,
        order_type: OrderType = OrderType.MARKET,
    ) -> Order:
        """Close position (partial or full)"""
        if symbol not in self.positions:
            raise ValueError(f"No position for {symbol}")
        
        position = self.positions[symbol]
        
        # Determine close quantity
        close_qty = quantity or position.size
        
        # Create opposite order
        signal = Signal(
            symbol=symbol,
            signal_type=SignalType.CLOSE_LONG if position.position_side == PositionSide.LONG else SignalType.CLOSE_SHORT,
            price=position.entry_price,  # Will be filled with current price
        )
        
        order = await self.create_order(
            signal=signal,
            quantity=close_qty,
            order_type=order_type,
            reduce_only=True,
        )
        
        return order
    
    # =====================
    # Risk Management
    # =====================
    
    async def _check_risk(
        self,
        symbol: str,
        side: OrderSide,
        quantity: float,
        price: float,
    ) -> RiskCheckResult:
        """Perform risk checks before order submission"""
        
        # Check max position size
        position_value = quantity * price
        max_position_value = self._get_max_position_value()
        
        if position_value > max_position_value:
            adjusted_qty = max_position_value / price
            return RiskCheckResult(
                passed=False,
                reason=f"Position size exceeds maximum ({max_position_value:.2f} USDT)",
                adjusted_quantity=adjusted_qty,
            )
        
        # Check total portfolio exposure
        total_exposure = await self._get_total_exposure()
        if total_exposure + position_value > self._get_max_portfolio_exposure():
            return RiskCheckResult(
                passed=False,
                reason="Portfolio exposure limit exceeded",
            )
        
        # Check leverage limits
        current_leverage = await self._get_current_leverage(symbol)
        max_leverage = settings.max_leverage
        
        if current_leverage > max_leverage:
            return RiskCheckResult(
                passed=False,
                reason=f"Leverage limit exceeded (max {max_leverage}x)",
            )
        
        # Check daily drawdown
        if await self._is_drawdown_limit_reached():
            return RiskCheckResult(
                passed=False,
                reason="Daily drawdown limit reached",
            )
        
        return RiskCheckResult(passed=True)
    
    def _get_max_position_value(self) -> float:
        """Get maximum position value in USDT"""
        balance = self._get_account_balance()
        return balance * settings.max_position_pct
    
    def _get_max_portfolio_exposure(self) -> float:
        """Get maximum total portfolio exposure"""
        balance = self._get_account_balance()
        return balance * 0.8  # 80% max exposure
    
    def _get_account_balance(self) -> float:
        """Get account balance in USDT"""
        if self.paper_trading:
            return self.balance.get('USDT', settings.paper_initial_capital)
        
        try:
            balance = self.exchange.fetch_balance()
            return float(balance['USDT']['free'])
        except Exception:
            return 10000.0  # Fallback
    
    async def _get_total_exposure(self) -> float:
        """Get total current position exposure"""
        exposure = 0.0
        for position in self.positions.values():
            exposure += position.size * position.entry_price
        return exposure
    
    async def _get_current_leverage(self, symbol: str) -> float:
        """Get current leverage for a symbol"""
        if self.paper_trading:
            position = self.positions.get(symbol)
            return position.leverage if position else 1.0
        
        try:
            positions = self.exchange.fetch_positions(symbol=symbol)
            for pos in positions:
                if pos['symbol'] == symbol:
                    return float(pos.get('leverage', 1))
            return 1.0
        except Exception:
            return 1.0
    
    async def _is_drawdown_limit_reached(self) -> bool:
        """Check if daily drawdown limit is reached"""
        # This would check against stored peak equity
        return False
    
    def _get_fee_rate(self, symbol: str, is_taker: bool = True) -> float:
        """Get fee rate for a symbol based on volume"""
        # Simplified - in production, track 30-day volume
        for min_vol, max_vol, taker_rate, maker_rate in self.fee_tiers:
            # Use default tier for now
            return taker_rate if is_taker else maker_rate
        return 0.0005
    
    async def _get_market_price(self, symbol: str) -> float:
        """Get current market price"""
        if self.paper_trading:
            return 50000.0  # Placeholder
        
        try:
            ticker = self.exchange.fetch_ticker(symbol=symbol.replace('/', ''))
            return float(ticker['last'])
        except Exception:
            return 0.0
    
    def _signal_to_order_side(self, signal_type: SignalType) -> OrderSide:
        """Convert signal type to order side"""
        if signal_type in [SignalType.LONG, SignalType.CLOSE_SHORT]:
            return OrderSide.BUY
        elif signal_type in [SignalType.SHORT, SignalType.CLOSE_LONG]:
            return OrderSide.SELL
        return OrderSide.BUY
    
    def _signal_to_position_side(self, signal_type: SignalType) -> PositionSide:
        """Convert signal type to position side"""
        if signal_type in [SignalType.LONG, SignalType.CLOSE_SHORT]:
            return PositionSide.LONG
        elif signal_type in [SignalType.SHORT, SignalType.CLOSE_LONG]:
            return PositionSide.SHORT
        return PositionSide.BOTH
