#!/usr/bin/env python3
"""
QuantFlow Main Dashboard - Data Analysis & Trading Platform

Features:
- Comprehensive data overview and ingestion controls
- Real-time market data analysis
- Mathematical pattern detection
- Projected return calculator for long/short positions
- Simple, user-friendly backtesting
"""

import streamlit as st
import pandas as pd
import plotly.graph_objects as go
import plotly.express as px
from plotly.subplots import make_subplots
from datetime import datetime, timedelta
import numpy as np
import sys
import os

# Add parent directory to path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.utils.config import settings
from src.strategies.base import calculate_rsi, calculate_sma, calculate_ema, calculate_bollinger_bands

# Page configuration
st.set_page_config(
    page_title="QuantFlow Trading Platform",
    page_icon="📊",
    layout="wide",
    initial_sidebar_state="expanded"
)

# Custom CSS
st.markdown("""
<style>
    .main-header {
        font-size: 2.5rem;
        font-weight: bold;
        color: #1f77b4;
        margin-bottom: 1rem;
    }
    .metric-card {
        background-color: #f0f2f6;
        border-radius: 10px;
        padding: 20px;
        margin: 10px 0;
    }
    .signal-buy {
        background-color: #d4edda;
        border-left: 5px solid #28a745;
        padding: 10px;
        margin: 5px 0;
    }
    .signal-sell {
        background-color: #f8d7da;
        border-left: 5px solid #dc3545;
        padding: 10px;
        margin: 5px 0;
    }
    .dataframe {
        font-size: 12px;
    }
    .stMetric {
        background-color: #f0f2f6;
        border-radius: 10px;
        padding: 15px;
    }
</style>
""", unsafe_allow_html=True)


# Database connection
@st.cache_resource
def get_db_connection():
    """Create database connection"""
    from sqlalchemy import create_engine
    db_url = settings.database_url.replace('postgresql+asyncpg', 'postgresql+psycopg2')
    return create_engine(db_url)


# Data access functions
def get_data_summary():
    """Get comprehensive data summary"""
    from sqlalchemy import text
    engine = get_db_connection()
    
    with engine.connect() as conn:
        # Candle summary
        candle_result = conn.execute(text("""
            SELECT 
                symbol,
                timeframe,
                COUNT(*) as count,
                MIN(timestamp) as earliest,
                MAX(timestamp) as latest,
                MIN(close_price) as min_price,
                MAX(close_price) as max_price
            FROM candles
            GROUP BY symbol, timeframe
            ORDER BY count DESC
        """))
        candles = pd.DataFrame(candle_result.fetchall(),
                              columns=['symbol', 'timeframe', 'count', 'earliest', 
                                      'latest', 'min_price', 'max_price'])
        
        # Funding rates summary
        funding_result = conn.execute(text("""
            SELECT 
                symbol,
                COUNT(*) as count,
                MIN(timestamp) as earliest,
                MAX(timestamp) as latest,
                AVG(rate_percentage) as avg_rate,
                MAX(rate_percentage) as max_rate,
                MIN(rate_percentage) as min_rate
            FROM funding_rates
            GROUP BY symbol
            ORDER BY count DESC
        """))
        funding = pd.DataFrame(funding_result.fetchall(),
                              columns=['symbol', 'count', 'earliest', 'latest',
                                      'avg_rate', 'max_rate', 'min_rate'])
        
        # Open interest summary
        oi_result = conn.execute(text("""
            SELECT 
                symbol,
                COUNT(*) as count,
                MIN(timestamp) as earliest,
                MAX(timestamp) as latest,
                AVG(open_interest) as avg_oi,
                MAX(open_interest) as max_oi
            FROM open_interest
            GROUP BY symbol
            ORDER BY count DESC
        """))
        oi = pd.DataFrame(oi_result.fetchall(),
                         columns=['symbol', 'count', 'earliest', 'latest',
                                 'avg_oi', 'max_oi'])
        
        return candles, funding, oi


def get_candles(symbol: str, timeframe: str = '1h', limit: int = 500):
    """Get candle data for a symbol"""
    from sqlalchemy import text
    engine = get_db_connection()
    
    with engine.connect() as conn:
        result = conn.execute(text(f"""
            SELECT timestamp, open_price, high_price, low_price, close_price, volume
            FROM candles
            WHERE symbol = '{symbol}' AND timeframe = '{timeframe}'
            ORDER BY timestamp DESC
            LIMIT {limit}
        """))
        df = pd.DataFrame(result.fetchall(),
                        columns=['timestamp', 'open', 'high', 'low', 'close', 'volume'])
        return df.iloc[::-1].reset_index(drop=True)


def get_available_symbols():
    """Get list of symbols with data"""
    from sqlalchemy import text
    engine = get_db_connection()
    
    with engine.connect() as conn:
        result = conn.execute(text("""
            SELECT DISTINCT symbol FROM candles ORDER BY symbol
        """))
        return [row[0] for row in result.fetchall()]


def get_funding_data(symbol: str, limit: int = 100):
    """Get funding rate data"""
    from sqlalchemy import text
    engine = get_db_connection()
    
    with engine.connect() as conn:
        result = conn.execute(text(f"""
            SELECT timestamp, rate_percentage
            FROM funding_rates
            WHERE symbol = '{symbol}'
            ORDER BY timestamp DESC
            LIMIT {limit}
        """))
        df = pd.DataFrame(result.fetchall(), columns=['timestamp', 'funding_rate'])
        return df.iloc[::-1].reset_index(drop=True)


def get_oi_data(symbol: str, limit: int = 100):
    """Get open interest data"""
    from sqlalchemy import text
    engine = get_db_connection()
    
    with engine.connect() as conn:
        result = conn.execute(text(f"""
            SELECT timestamp, open_interest
            FROM open_interest
            WHERE symbol = '{symbol}'
            ORDER BY timestamp DESC
            LIMIT {limit}
        """))
        df = pd.DataFrame(result.fetchall(), columns=['timestamp', 'open_interest'])
        return df.iloc[::-1].reset_index(drop=True)


def analyze_patterns(df: pd.DataFrame) -> dict:
    """Analyze price patterns and return statistics"""
    if df.empty or len(df) < 20:
        return {}
    
    # Calculate indicators
    df['rsi'] = calculate_rsi(df['close'], 14)
    df['sma_20'] = calculate_sma(df['close'], 20)
    df['sma_50'] = calculate_sma(df['close'], 50)
    df['returns'] = df['close'].pct_change()
    
    # Pattern detection
    latest = df.iloc[-1]
    
    # Trend analysis
    trend = 'up' if latest['close'] > latest['sma_20'] > latest['sma_50'] else \
            'down' if latest['close'] < latest['sma_20'] < latest['sma_50'] else 'sideways'
    
    # Volatility
    volatility = df['returns'].std() * np.sqrt(24 * 365) * 100  # Annualized
    
    # Support/Resistance (simple)
    support = df['low'].tail(20).min()
    resistance = df['high'].tail(20).max()
    
    # Recent performance
    change_1h = ((latest['close'] - df.iloc[-2]['close']) / df.iloc[-2]['close'] * 100) if len(df) > 1 else 0
    change_24h = ((latest['close'] - df.iloc[-25]['close']) / df.iloc[-25]['close'] * 100) if len(df) > 25 else 0
    
    return {
        'current_price': latest['close'],
        'trend': trend,
        'rsi': latest['rsi'],
        'volatility_annual': volatility,
        'support': support,
        'resistance': resistance,
        'change_1h': change_1h,
        'change_24h': change_24h,
        'volume_avg': df['volume'].tail(24).mean(),
        'volume_latest': latest['volume'],
    }


def calculate_projected_returns(current_price: float, patterns: dict, 
                                 position_type: str = 'long',
                                 hold_days: int = 1) -> dict:
    """Calculate projected returns based on patterns"""
    
    # Base expected move based on volatility
    daily_vol = patterns['volatility_annual'] / np.sqrt(365) / 100
    
    # Trend adjustment
    trend_mult = {'up': 1.2, 'down': 0.8, 'sideways': 1.0}[patterns['trend']]
    
    if position_type == 'long':
        # Long position projections
        base_return = daily_vol * trend_mult * 100  # As percentage
        
        # RSI adjustment (mean reversion if overbought)
        rsi = patterns['rsi']
        if rsi > 70:
            rsi_adj = -0.5  # Overbought, expect pullback
        elif rsi < 30:
            rsi_adj = 1.5   # Oversold, expect bounce
        else:
            rsi_adj = 0
        
        projected_return = base_return + rsi_adj
        
        # Price targets
        entry = current_price
        stop_loss = entry * (1 - 0.03)  # 3% stop
        take_profit = entry * (1 + projected_return / 100) if projected_return > 0 else entry * 1.02
        
    else:  # short
        # Short position projections
        base_return = daily_vol * (2 - trend_mult) * 100  # Inverse trend
        
        # RSI adjustment (short overbought)
        rsi = patterns['rsi']
        if rsi > 70:
            rsi_adj = 1.5   # Overbought, good for short
        elif rsi < 30:
            rsi_adj = -0.5  # Oversold, avoid short
        else:
            rsi_adj = 0
        
        projected_return = base_return + rsi_adj
        
        # Price targets
        entry = current_price
        stop_loss = entry * (1 + 0.03)  # 3% stop
        take_profit = entry * (1 - projected_return / 100) if projected_return > 0 else entry * 0.98
    
    # Risk/Reward
    risk = abs(entry - stop_loss)
    reward = abs(take_profit - entry)
    rr_ratio = reward / risk if risk > 0 else 0
    
    # Probability estimate (simplified)
    if position_type == 'long':
        prob = 0.5 + (patterns['trend'] == 'up') * 0.15 - (patterns['rsi'] > 70) * 0.2
    else:
        prob = 0.5 + (patterns['trend'] == 'down') * 0.15 + (patterns['rsi'] > 70) * 0.2
    
    return {
        'position_type': position_type,
        'projected_return_pct': round(projected_return, 2),
        'entry_price': round(entry, 4),
        'stop_loss': round(stop_loss, 4),
        'take_profit': round(take_profit, 4),
        'risk_reward_ratio': round(rr_ratio, 2),
        'probability_estimate': round(prob * 100, 1),
        'expected_value': round(projected_return * prob - 3 * (1 - prob), 2),
    }


def run_simple_backtest(df: pd.DataFrame, position_type: str = 'long', 
                       stop_loss_pct: float = 0.03, 
                       take_profit_pct: float = 0.06) -> dict:
    """Run a simple backtest on historical data"""
    if df.empty or len(df) < 50:
        return {'error': 'Insufficient data'}
    
    trades = []
    in_position = False
    entry_price = 0
    entry_time = None
    
    for i in range(20, len(df)):
        if not in_position:
            # Entry logic - simple RSI-based
            rsi = calculate_rsi(df['close'].iloc[:i], 14).iloc[-1]
            
            if position_type == 'long' and rsi < 40:
                in_position = True
                entry_price = df['close'].iloc[i]
                entry_time = df['timestamp'].iloc[i]
            elif position_type == 'short' and rsi > 60:
                in_position = True
                entry_price = df['close'].iloc[i]
                entry_time = df['timestamp'].iloc[i]
        else:
            current_price = df['close'].iloc[i]
            
            # Check exits
            if position_type == 'long':
                # Stop loss
                if current_price <= entry_price * (1 - stop_loss_pct):
                    pnl = (current_price - entry_price) / entry_price * 100
                    trades.append({'pnl': pnl, 'exit_reason': 'stop_loss'})
                    in_position = False
                # Take profit
                elif current_price >= entry_price * (1 + take_profit_pct):
                    pnl = (current_price - entry_price) / entry_price * 100
                    trades.append({'pnl': pnl, 'exit_reason': 'take_profit'})
                    in_position = False
            else:  # short
                # Stop loss
                if current_price >= entry_price * (1 + stop_loss_pct):
                    pnl = (entry_price - current_price) / entry_price * 100
                    trades.append({'pnl': pnl, 'exit_reason': 'stop_loss'})
                    in_position = False
                # Take profit
                elif current_price <= entry_price * (1 - take_profit_pct):
                    pnl = (entry_price - current_price) / entry_price * 100
                    trades.append({'pnl': pnl, 'exit_reason': 'take_profit'})
                    in_position = False
    
    if not trades:
        return {'error': 'No trades generated'}
    
    # Calculate statistics
    pnls = [t['pnl'] for t in trades]
    wins = sum(1 for p in pnls if p > 0)
    
    return {
        'total_trades': len(trades),
        'winning_trades': wins,
        'losing_trades': len(trades) - wins,
        'win_rate': round(wins / len(trades) * 100, 1),
        'avg_return': round(np.mean(pnls), 2),
        'total_return': round(sum(pnls), 2),
        'max_return': round(max(pnls), 2),
        'min_return': round(min(pnls), 2),
        'trades': trades,
    }


# Main app
st.markdown('<div class="main-header">📊 QuantFlow Trading Platform</div>', unsafe_allow_html=True)
st.markdown("Analyze perpetual futures data and identify trading opportunities")
st.markdown("---")

# Sidebar navigation
st.sidebar.title("Navigation")
page = st.sidebar.radio(
    "Select Page",
    ["📈 Overview & Data", "🔍 Analysis & Patterns", "💰 Return Calculator", "📊 Backtest"]
)

if page == "📈 Overview & Data":
    st.subheader("Data Overview & Ingestion Status")
    
    try:
        candles_df, funding_df, oi_df = get_data_summary()
        
        # Summary metrics
        col1, col2, col3, col4 = st.columns(4)
        with col1:
            st.metric("Total Symbols", candles_df['symbol'].nunique() if not candles_df.empty else 0)
        with col2:
            total_candles = candles_df['count'].sum() if not candles_df.empty else 0
            st.metric("Total Candles", f"{total_candles:,}")
        with col3:
            st.metric("Symbols with Funding", funding_df.shape[0] if not funding_df.empty else 0)
        with col4:
            st.metric("Symbols with OI", oi_df.shape[0] if not oi_df.empty else 0)
        
        # Data availability by timeframe
        st.markdown("### Data by Timeframe")
        if not candles_df.empty:
            timeframe_summary = candles_df.groupby('timeframe').agg({
                'symbol': 'nunique',
                'count': 'sum',
                'earliest': 'min',
                'latest': 'max'
            }).reset_index()
            timeframe_summary.columns = ['Timeframe', 'Symbols', 'Total Candles', 'Earliest', 'Latest']
            st.dataframe(timeframe_summary, use_container_width=True)
        
        # Top symbols by data volume
        st.markdown("### Top Symbols by Data Volume")
        if not candles_df.empty:
            top_symbols = candles_df.groupby('symbol')['count'].sum().sort_values(ascending=False).head(20)
            top_df = pd.DataFrame({'Symbol': top_symbols.index, 'Total Candles': top_symbols.values})
            st.dataframe(top_df, use_container_width=True)
        
        # Funding rates summary
        st.markdown("### Funding Rates Summary")
        if not funding_df.empty:
            st.dataframe(funding_df[['symbol', 'count', 'avg_rate', 'max_rate', 'min_rate']].head(20),
                        use_container_width=True)
        
    except Exception as e:
        st.error(f"Error loading data summary: {e}")
        st.info("Make sure TimescaleDB is running and data has been ingested")

elif page == "🔍 Analysis & Patterns":
    st.subheader("Market Analysis & Pattern Detection")
    
    symbols = get_available_symbols()
    
    if not symbols:
        st.warning("No data available. Please ingest data first.")
    else:
        col1, col2, col3 = st.columns(3)
        with col1:
            symbol = st.selectbox("Select Symbol", symbols)
        with col2:
            timeframe = st.selectbox("Timeframe", ['1h', '4h', '1d'], index=0)
        with col3:
            lookback = st.slider("Lookback Periods", 50, 500, 200)
        
        if symbol:
            df = get_candles(symbol, timeframe, lookback)
            
            if not df.empty:
                # Analyze patterns
                patterns = analyze_patterns(df)
                
                # Display metrics
                col1, col2, col3, col4 = st.columns(4)
                with col1:
                    st.metric("Current Price", f"${patterns.get('current_price', 0):,.4f}")
                with col2:
                    st.metric("Trend", patterns.get('trend', 'unknown').upper())
                with col3:
                    st.metric("RSI", f"{patterns.get('rsi', 0):.1f}")
                with col4:
                    st.metric("Volatility (Annual)", f"{patterns.get('volatility_annual', 0):.1f}%")
                
                # Price chart
                fig = make_subplots(rows=2, cols=1, shared_xaxes=True,
                                  vertical_spacing=0.03, row_heights=[0.7, 0.3])
                
                fig.add_trace(go.Candlestick(
                    x=df['timestamp'],
                    open=df['open'],
                    high=df['high'],
                    low=df['low'],
                    close=df['close'],
                    name='Price'
                ), row=1, col=1)
                
                # Volume
                colors = ['green' if df['close'].iloc[i] >= df['open'].iloc[i] else 'red'
                         for i in range(len(df))]
                fig.add_trace(go.Bar(
                    x=df['timestamp'],
                    y=df['volume'],
                    name='Volume',
                    marker_color=colors
                ), row=2, col=1)
                
                fig.update_layout(
                    title=f"{symbol} {timeframe} Chart",
                    xaxis_rangeslider_visible=False,
                    height=500
                )
                
                st.plotly_chart(fig, use_container_width=True)
                
                # Additional data
                col1, col2 = st.columns(2)
                with col1:
                    st.markdown("### Price Changes")
                    st.metric("1h Change", f"{patterns.get('change_1h', 0):+.2f}%")
                    st.metric("24h Change", f"{patterns.get('change_24h', 0):+.2f}%")
                    st.metric("Support", f"${patterns.get('support', 0):,.4f}")
                    st.metric("Resistance", f"${patterns.get('resistance', 0):,.4f}")
                
                with col2:
                    st.markdown("### Volume Analysis")
                    st.metric("Avg Volume (24)", f"{patterns.get('volume_avg', 0):,.0f}")
                    st.metric("Latest Volume", f"{patterns.get('volume_latest', 0):,.0f}")
                    
                    # Funding rate if available
                    funding_df = get_funding_data(symbol, 50)
                    if not funding_df.empty:
                        current_funding = funding_df['funding_rate'].iloc[-1]
                        st.metric("Current Funding", f"{current_funding:.4f}%")
                
                # Funding rate chart
                funding_df = get_funding_data(symbol, 100)
                if not funding_df.empty:
                    st.markdown("### Funding Rate History")
                    fig = go.Figure()
                    fig.add_trace(go.Scatter(
                        x=funding_df['timestamp'],
                        y=funding_df['funding_rate'],
                        mode='lines',
                        name='Funding Rate %'
                    ))
                    fig.add_hline(y=0, line_dash="dash", line_color="gray")
                    fig.update_layout(height=300, title="Funding Rate %")
                    st.plotly_chart(fig, use_container_width=True)

elif page == "💰 Return Calculator":
    st.subheader("Projected Return Calculator")
    
    symbols = get_available_symbols()
    
    if not symbols:
        st.warning("No data available. Please ingest data first.")
    else:
        col1, col2 = st.columns(2)
        with col1:
            symbol = st.selectbox("Select Symbol", symbols, key="calc_symbol")
        with col2:
            position_type = st.radio("Position Type", ['long', 'short'], horizontal=True)
        
        if symbol:
            df = get_candles(symbol, '1h', 100)
            
            if not df.empty:
                patterns = analyze_patterns(df)
                current_price = patterns.get('current_price', 0)
                
                # Calculate projections
                projections = calculate_projected_returns(
                    current_price, patterns, position_type, hold_days=1
                )
                
                st.markdown("### 📊 Projected Trade Outcome")
                
                col1, col2, col3 = st.columns(3)
                with col1:
                    st.metric("Entry Price", f"${projections['entry_price']:,.4f}")
                    st.metric("Projected Return", f"{projections['projected_return_pct']:+.2f}%")
                with col2:
                    st.metric("Stop Loss", f"${projections['stop_loss']:,.4f}")
                    st.metric("Take Profit", f"${projections['take_profit']:,.4f}")
                with col3:
                    st.metric("Risk:Reward", f"{projections['risk_reward_ratio']:.2f}")
                    st.metric("Probability", f"{projections['probability_estimate']:.1f}%")
                
                # Signal strength
                expected_value = projections['expected_value']
                if expected_value > 2:
                    st.success(f"🟢 Strong {position_type.upper()} Signal - Expected Value: {expected_value:+.2f}%")
                elif expected_value > 0:
                    st.info(f"🟡 Moderate {position_type.upper()} Signal - Expected Value: {expected_value:+.2f}%")
                else:
                    st.warning(f"🔴 Weak {position_type.upper()} Signal - Expected Value: {expected_value:+.2f}%")
                
                # Analysis breakdown
                st.markdown("### 📈 Analysis Breakdown")
                col1, col2 = st.columns(2)
                with col1:
                    st.markdown("**Market Conditions:**")
                    st.write(f"- Trend: {patterns.get('trend', 'unknown').upper()}")
                    st.write(f"- RSI: {patterns.get('rsi', 0):.1f}")
                    st.write(f"- Volatility: {patterns.get('volatility_annual', 0):.1f}% annual")
                    st.write(f"- 24h Change: {patterns.get('change_24h', 0):+.2f}%")
                with col2:
                    st.markdown("**Trade Parameters:**")
                    st.write(f"- Position: {position_type.upper()}")
                    st.write(f"- Stop Loss: 3%")
                    st.write(f"- Take Profit: Based on volatility + trend")
                    st.write(f"- Expected Value: {expected_value:+.2f}%")

elif page == "📊 Backtest":
    st.subheader("Simple Strategy Backtest")
    
    symbols = get_available_symbols()
    
    if not symbols:
        st.warning("No data available. Please ingest data first.")
    else:
        # Configuration
        st.markdown("### Backtest Configuration")
        
        col1, col2, col3 = st.columns(3)
        with col1:
            symbol = st.selectbox("Symbol", symbols, key="backtest_symbol")
        with col2:
            position_type = st.radio("Position", ['long', 'short'], horizontal=True, key="backtest_pos")
        with col3:
            timeframe = st.selectbox("Timeframe", ['1h', '4h', '1d'], key="backtest_tf")
        
        col1, col2 = st.columns(2)
        with col1:
            stop_loss = st.slider("Stop Loss %", 0.01, 0.10, 0.03, 0.01)
        with col2:
            take_profit = st.slider("Take Profit %", 0.01, 0.20, 0.06, 0.01)
        
        if st.button("🚀 Run Backtest", type="primary"):
            with st.spinner("Running backtest..."):
                df = get_candles(symbol, timeframe, 500)
                
                if not df.empty:
                    results = run_simple_backtest(df, position_type, stop_loss, take_profit)
                    
                    if 'error' in results:
                        st.error(results['error'])
                    else:
                        st.success("Backtest Complete!")
                        
                        # Results summary
                        col1, col2, col3, col4 = st.columns(4)
                        with col1:
                            st.metric("Total Trades", results['total_trades'])
                        with col2:
                            st.metric("Win Rate", f"{results['win_rate']:.1f}%")
                        with col3:
                            st.metric("Total Return", f"{results['total_return']:+.2f}%")
                        with col4:
                            st.metric("Avg Return", f"{results['avg_return']:+.2f}%")
                        
                        # Trade distribution
                        st.markdown("### Trade Results")
                        trades_df = pd.DataFrame(results['trades'])
                        
                        # Histogram of returns
                        fig = px.histogram(trades_df, x='pnl', nbins=20,
                                         title="Distribution of Trade Returns",
                                         labels={'pnl': 'Return %'})
                        fig.add_vline(x=0, line_dash="dash", line_color="red")
                        st.plotly_chart(fig, use_container_width=True)
                        
                        # Cumulative returns
                        trades_df['cumulative'] = trades_df['pnl'].cumsum()
                        fig2 = px.line(trades_df, y='cumulative',
                                      title="Cumulative Returns",
                                      labels={'cumulative': 'Total Return %', 'index': 'Trade Number'})
                        st.plotly_chart(fig2, use_container_width=True)
                        
                        # Trade list
                        st.markdown("### Trade History")
                        st.dataframe(trades_df, use_container_width=True, height=200)

# Footer
st.sidebar.markdown("---")
st.sidebar.markdown("**QuantFlow v2.0**")
st.sidebar.markdown("Data-driven perpetual futures analysis")
