import uuid
from datetime import datetime, timezone
from sqlalchemy.orm import Session
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from fastapi import HTTPException, status
from models import UsageEvent, Tenant, Plan

class MeterService:
    @staticmethod
    def record_usage(db: Session, tenant_id: str, usage_type: str, quantity: int, idempotency_key: str) -> dict:
        existing_event = db.query(UsageEvent).filter_by(idempotency_key=idempotency_key).first()
        if existing_event:
            return {
                "status": "duplicate_ignored",
                "id": existing_event.id,
                "tenant_id": existing_event.tenant_id,
                "type": existing_event.type,
                "quantity": existing_event.quantity,
                "idempotency_key": existing_event.idempotency_key,
                "created_at": existing_event.created_at.isoformat()
            }

        tenant = db.query(Tenant).filter_by(id=tenant_id).first()
        if not tenant:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tenant not found")

        plan = db.query(Plan).filter_by(id=tenant.plan_id).first()
        if not plan:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Plan not found")

        limit = plan.api_call_limit if usage_type == "api_call" else plan.ai_token_limit

        start_of_month = datetime.now(timezone.utc).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        current_usage = db.query(func.coalesce(func.sum(UsageEvent.quantity), 0)).filter(
            UsageEvent.tenant_id == tenant_id,
            UsageEvent.type == usage_type,
            UsageEvent.created_at >= start_of_month
        ).scalar()

        if current_usage + quantity > limit:
            if plan.id == "free":
                raise HTTPException(
                    status_code=status.HTTP_402_PAYMENT_REQUIRED,
                    detail=f"Plan limit exceeded ({current_usage}/{limit}). Upgrade to Pro to continue."
                )
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Usage quota exceeded ({current_usage}/{limit}) for current billing period."
            )

        new_event = UsageEvent(
            id=str(uuid.uuid4()),
            tenant_id=tenant_id,
            type=usage_type,
            quantity=quantity,
            idempotency_key=idempotency_key
        )

        try:
            db.add(new_event)
            db.commit()
            db.refresh(new_event)
        except IntegrityError:
            db.rollback()
            existing_event = db.query(UsageEvent).filter_by(idempotency_key=idempotency_key).first()
            return {
                "status": "duplicate_ignored",
                "id": existing_event.id,
                "tenant_id": existing_event.tenant_id,
                "type": existing_event.type,
                "quantity": existing_event.quantity,
                "idempotency_key": existing_event.idempotency_key,
                "created_at": existing_event.created_at.isoformat()
            }

        return {
            "status": "recorded",
            "id": new_event.id,
            "tenant_id": new_event.tenant_id,
            "type": new_event.type,
            "quantity": new_event.quantity,
            "idempotency_key": new_event.idempotency_key,
            "created_at": new_event.created_at.isoformat()
        }

class CostCalculator:
    API_CALL_COST_PER_UNIT = 0.1  # 0.1 cents

    INPUT_TOKEN_RATE = 25  # $0.25 / 1M tokens
    CACHED_INPUT_TOKEN_RATE = 10  # $0.10 / 1M tokens
    OUTPUT_TOKEN_RATE = 100  # $1.00 / 1M tokens

    @classmethod
    def calculate_token_cost(cls, input_tokens: int, cached_tokens: int, output_tokens: int, reasoning_tokens: int) -> int:
        total_output = output_tokens + reasoning_tokens
        
        cost_input = (input_tokens * cls.INPUT_TOKEN_RATE) / 1000000
        cost_cached = (cached_tokens * cls.CACHED_INPUT_TOKEN_RATE) / 1000000
        cost_output = (total_output * cls.OUTPUT_TOKEN_RATE) / 1000000
        
        return int(cost_input + cost_cached + cost_output)

    @classmethod
    def calculate_rollup(cls, db: Session, tenant_id: str):
        start_of_month = datetime.now(timezone.utc).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        
        tenant = db.query(Tenant).filter_by(id=tenant_id).first()
        if not tenant:
            raise HTTPException(status_code=404, detail="Tenant not found")
            
        plan = db.query(Plan).filter_by(id=tenant.plan_id).first()

        api_usage = db.query(func.coalesce(func.sum(UsageEvent.quantity), 0)).filter(
            UsageEvent.tenant_id == tenant_id,
            UsageEvent.type == "api_call",
            UsageEvent.created_at >= start_of_month
        ).scalar()

        token_usage = db.query(func.coalesce(func.sum(UsageEvent.quantity), 0)).filter(
            UsageEvent.tenant_id == tenant_id,
            UsageEvent.type == "ai_tokens",
            UsageEvent.created_at >= start_of_month
        ).scalar()

        return {
            "tenant_id": tenant_id,
            "plan_id": plan.id,
            "api_calls": {
                "used": api_usage,
                "limit": plan.api_call_limit
            },
            "ai_tokens": {
                "used": token_usage,
                "limit": plan.ai_token_limit
            },
            "estimated_cost_cents": int(api_usage * cls.API_CALL_COST_PER_UNIT)
        }