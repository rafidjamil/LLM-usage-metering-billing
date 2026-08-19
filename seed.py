from database import SessionLocal, engine, Base
from models import Plan, Tenant

def seed():
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()

    # Clear existing plans/tenants if any
    db.query(Tenant).delete()
    db.query(Plan).delete()
    db.commit()

    # 1. Insert Plans
    free_plan = Plan(
        id="free",
        name="Free Plan",
        api_call_limit=1000,
        ai_token_limit=100000,
        price_cents=0
    )
    pro_plan = Plan(
        id="pro",
        name="Pro Plan",
        api_call_limit=10000,
        ai_token_limit=1000000,
        price_cents=2900 # $29.00
    )

    db.add(free_plan)
    db.add(pro_plan)

    # 2. Insert Sample Tenants
    tenant1 = Tenant(id="tenant_123", name="Acme Corp", plan_id="free")
    tenant2 = Tenant(id="tenant_456", name="Beta Tech", plan_id="pro")

    db.add(tenant1)
    db.add(tenant2)

    db.commit()
    db.close()
    print("Database seeded successfully!")

if __name__ == "__main__":
    seed()