import uuid
import pytest
from fastapi.testclient import TestClient
from main import app

client = TestClient(app)

def test_get_usage_success():
    response = client.get("/usage?tenant_id=tenant_123")
    assert response.status_code == 200
    data = response.json()
    assert data["tenant_id"] == "tenant_123"
    assert "api_calls" in data
    assert "ai_tokens" in data
    assert "estimated_cost_cents" in data

def test_get_usage_missing_tenant_param():
    response = client.get("/usage")
    assert response.status_code == 422

def test_ingest_usage_and_idempotency():
    idempotency_key = f"test-key-{uuid.uuid4()}"
    payload = {
        "tenant_id": "tenant_123",
        "type": "api_call",
        "quantity": 10,
        "idempotency_key": idempotency_key
    }
    
    # 1. First record attempt
    response = client.post("/ingest", json=payload)
    assert response.status_code in [200, 201]
    
    # 2. Duplicate record attempt (Idempotency check)
    dup_response = client.post("/ingest", json=payload)
    assert dup_response.status_code in [200, 201]
    assert dup_response.json().get("status") == "duplicate_ignored"