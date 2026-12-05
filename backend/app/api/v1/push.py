"""Turn phone / desktop notifications on or off for the device being used."""
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import Principal, get_db, get_principal
from app.core.errors import BusinessRuleError
from app.models import PushSubscription
from app.services import push

router = APIRouter(prefix="/push", tags=["Phone notifications"])


class Keys(BaseModel):
    p256dh: str = Field(min_length=20, max_length=200)
    auth: str = Field(min_length=8, max_length=100)


class SubscriptionIn(BaseModel):
    endpoint: str = Field(min_length=20, max_length=2000, pattern=r"^https://")
    keys: Keys


class EndpointIn(BaseModel):
    endpoint: str = Field(min_length=20, max_length=2000)


@router.get("/key")
def key(p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    """The public key the browser needs to turn notifications on."""
    return {"public_key": push.public_key(db)}


@router.get("/status")
def status(p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    n = db.scalar(select(func.count()).select_from(PushSubscription).where(PushSubscription.user_id == p.id))
    return {"devices": n or 0}


@router.post("/subscribe", status_code=204)
def subscribe(data: SubscriptionIn, request: Request, p: Principal = Depends(get_principal),
              db: Session = Depends(get_db)):
    from app.core.request_ctx import describe_user_agent
    push.subscribe(db, p.id, data.endpoint, data.keys.p256dh, data.keys.auth,
                   describe_user_agent(request.headers.get("User-Agent")))
    db.commit()


@router.post("/unsubscribe", status_code=204)
def unsubscribe(data: EndpointIn, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    push.unsubscribe(db, p.id, data.endpoint)
    db.commit()


@router.post("/test")
def test(p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    """Send a test notification to all of my devices right now."""
    if not push.has_device(db, p.id):
        raise BusinessRuleError("Notifications are not turned on for any of your devices yet.")
    ok = push.send_to_user(db, p.id, {"title": "Notifications are working ✅",
                                      "body": "You'll get updates on your tickets and tasks here.",
                                      "url": "/#/notifications", "tag": "test"})
    db.commit()
    return {"delivered": ok}
