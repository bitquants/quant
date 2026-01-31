"""
Configuration Management

Environment-based configuration for the QuantFlow platform.
Supports .env files and environment variables.
"""

from pydantic import BaseModel, Field
from typing import Optional, Dict, Any
from enum import Enum
import os


class LogLevel(str, Enum):
    DEBUG = "DEBUG"
    INFO = "INFO"
    WARNING = "WARNING"
    ERROR = "ERROR"


class Settings(BaseModel):
    """Application settings"""
    
    # Application
    app_name: str = "QuantFlow"
    app_version: str = "1.0.0"
    debug: bool = False
    log_level: LogLevel = LogLevel.INFO
    
    # Database
    database_url: str = "postgresql+asyncpg://postgres:postgres@localhost:5432/quantflow"
    database_pool_size: int = 10
    database_max_overflow: int = 20
    
    # Redis
    redis_url: str = "redis://localhost:6379/0"
    redis_cache_ttl: int = 300  # 5 minutes
    
    # Binance API
    binance_api_key: str = ""
    binance_api_secret: str = ""
    binance_testnet: bool = True  # Use testnet by default
    
    # RabbitMQ (Celery)
    rabbitmq_url: str = "amqp://guest:guest@localhost:5672/"
    celery_task_serializer: str = "json"
    celery_result_serializer: str = "json"
    celery_accept_content: list = ["json"]
    celery_timezone: str = "UTC"
    
    # Security
    secret_key: str = "your-secret-key-change-in-production"
    algorithm: str = "HS256"
    access_token_expire_minutes: int = 30
    
    # Vault (optional)
    vault_enabled: bool = False
    vault_addr: str = "http://localhost:8200"
    vault_token: str = ""
    
    # Paper Trading
    paper_trading: bool = True
    paper_initial_capital: float = 10000.0
    
    # Risk Limits
    max_position_pct: float = 0.1  # 10% of capital per position
    max_drawdown_pct: float = 0.2  # 20% max drawdown
    max_leverage: int = 10
    
    # Monitoring
    prometheus_enabled: bool = False
    prometheus_port: int = 9090
    
    # CORS
    cors_origins: list = ["http://localhost:3000", "http://localhost:8000"]
    
    def load_from_env(self):
        """Load settings from environment variables"""
        env_mappings = {
            "DATABASE_URL": ("database_url", str),
            "REDIS_URL": ("redis_url", str),
            "BINANCE_API_KEY": ("binance_api_key", str),
            "BINANCE_API_SECRET": ("binance_api_secret", str),
            "BINANCE_TESTNET": ("binance_testnet", lambda x: x.lower() == "true"),
            "SECRET_KEY": ("secret_key", str),
            "DEBUG": ("debug", lambda x: x.lower() == "true"),
            "LOG_LEVEL": ("log_level", LogLevel),
            "PAPER_TRADING": ("paper_trading", lambda x: x.lower() == "true"),
            "VAULT_ENABLED": ("vault_enabled", lambda x: x.lower() == "true"),
            "VAULT_ADDR": ("vault_addr", str),
            "VAULT_TOKEN": ("vault_token", str),
        }
        
        for env_var, (field, transform) in env_mappings.items():
            value = os.getenv(env_var)
            if value is not None:
                try:
                    setattr(self, field, transform(value))
                except (ValueError, TypeError) as e:
                    raise ValueError(f"Invalid value for {env_var}: {value}") from e
        
        return self


# Global settings instance
settings = Settings().load_from_env()
