from datetime import datetime, timezone
from sqlalchemy import Column, String, Integer, DateTime, ForeignKey
from database import Base

class Plan(Base):
    __tablename__ = "plans"
    id = Column(String(50), primary_key=True)  # 'free', 'pro'
    name = Column(String(255), nullable=False)
    api_call_limit = Column(Integer, nullable=False)
    ai_token_limit = Column(Integer, nullable=False)
    price_cents = Column(Integer, nullable=False)

class Tenant(Base):
    __tablename__ = "tenants"
    id = Column(String(255), primary_key=True)
    name = Column(String(255), nullable=False)
    plan_id = Column(String(50), ForeignKey("plans.id"), nullable=False, default="free")
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

class UsageEvent(Base):
    __tablename__ = "usage_events"
    id = Column(String(255), primary_key=True)
    tenant_id = Column(String(255), ForeignKey("tenants.id"), nullable=False)
    type = Column(String(50), nullable=False)  # 'api_call', 'ai_tokens'
    quantity = Column(Integer, nullable=False)
    idempotency_key = Column(String(255), unique=True, nullable=False)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

class ProcessedWebhookEvent(Base):
    __tablename__ = "processed_webhook_events"
    id = Column(String(255), primary_key=True)
    stripe_event_id = Column(String(255), unique=True, nullable=False)
    processed_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))