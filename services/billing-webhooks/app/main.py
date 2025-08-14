import os
from typing import Dict
from fastapi import FastAPI, Request, HTTPException
import stripe

app = FastAPI(title="Billing Webhooks", version="0.1.0")


@app.get("/healthz")
async def healthz() -> Dict[str, str]:
    return {"status": "ok"}


@app.post("/billing/stripe/webhook")
async def stripe_webhook(request: Request):
    payload = await request.body()
    sig_header = request.headers.get("stripe-signature")
    webhook_secret = os.getenv("STRIPE_WEBHOOK_SECRET")
    try:
        if webhook_secret and sig_header:
            event = stripe.Webhook.construct_event(payload=payload, sig_header=sig_header, secret=webhook_secret)
        else:
            event = await request.json()
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc))
    # TODO: handle event types (subscription updates, invoices, etc.)
    return {"received": True, "type": getattr(event, "type", None)}
