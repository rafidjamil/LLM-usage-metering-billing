from fastapi import FastAPI, Depends, Query, HTTPException, status
from sqlalchemy.orm import Session
from pydantic import BaseModel
from database import get_db
from services import MeterService, CostCalculator

app = FastAPI(title="Metering & Billing Service")

class UsageIngestRequest(BaseModel):
    tenant_id: str
    type: str
    quantity: int
    idempotency_key: str

@app.post("/ingest", status_code=201)
def ingest_usage(payload: UsageIngestRequest, db: Session = Depends(get_db)):
    return MeterService.record_usage(
        db=db,
        tenant_id=payload.tenant_id,
        usage_type=payload.type,
        quantity=payload.quantity,
        idempotency_key=payload.idempotency_key
    )

@app.get("/usage")
def get_usage(tenant_id: str = Query(...), db: Session = Depends(get_db)):
    return CostCalculator.calculate_rollup(db=db, tenant_id=tenant_id)