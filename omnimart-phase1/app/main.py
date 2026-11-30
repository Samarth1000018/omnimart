import os
import hashlib
import hmac
import json
import secrets
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from uuid import uuid4
from dotenv import load_dotenv
import httpx
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from jose import jwt
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

load_dotenv(Path(__file__).resolve().parents[1] / ".env", override=False)

from .database import Base, engine, get_db
from .models import CartItem, CustomerSession, DetectionEvent, PairingCode, PaymentAttempt, Product
from .schemas import CartAdd, CartRemove, EventCreate, PairRequest, PaymentVerify, SessionCreate

app = FastAPI(title="OmniMart AI API", version="1.0.0", description="Retail checkout prototype with server-verified Razorpay payments.")
app.add_middleware(CORSMiddleware, allow_origins=[x.strip() for x in os.getenv("OMNIMART_CORS_ORIGINS", "*").split(",")], allow_credentials=False, allow_methods=["*"], allow_headers=["*"])
PROJECT_ROOT = Path(__file__).resolve().parents[2]
app.mount("/smart-checkout", StaticFiles(directory=PROJECT_ROOT / "smart-checkout", html=True), name="checkout-site")
SECRET = os.getenv("OMNIMART_JWT_SECRET", "local-demo-secret-change-me")
ALGORITHM = "HS256"
PAYMENT_MODE = os.getenv("OMNIMART_PAYMENT_MODE", "unconfigured").strip().lower()
RAZORPAY_KEY_ID = os.getenv("RAZORPAY_KEY_ID", "").strip()
RAZORPAY_KEY_SECRET = os.getenv("RAZORPAY_KEY_SECRET", "").strip()
RAZORPAY_WEBHOOK_SECRET = os.getenv("RAZORPAY_WEBHOOK_SECRET", "").strip()
RAZORPAY_API = "https://api.razorpay.com/v1"
PRODUCTS = [
 ("p1","Bananas","Fresh produce",49, ["banana"],"🍌"),("p2","Red Apple","Fresh produce",35,["apple"],"🍎"),("p3","Orange Juice","Drinks",120,["bottle"],"🧃"),("p4","Milk 1L","Dairy",68,["bottle"],"🥛"),("p5","Bread Loaf","Bakery",45,["bread"],"🍞"),("p6","Potato Chips","Snacks",30,["chips"],"🥔"),("p7","Water Bottle","Drinks",20,["bottle"],"💧"),("p8","Cereal Box","Pantry",185,["book"],"🥣"),("p9","Chocolate Bar","Snacks",40,["chocolate"],"🍫"),("p10","Coffee","Pantry",220,["cup"],"☕"),("p11","Yogurt Cup","Dairy",55,["cup"],"🥛"),("p12","Eggs (6 pack)","Dairy",72,["eggs"],"🥚"),("p13","Tomatoes","Fresh produce",42,["tomato"],"🍅"),("p14","Soap Bar","Household",38,["soap"],"🧼"),("p15","Smartphone","Electronics",14999,["cell phone"],"📱")]

@app.get("/", include_in_schema=False)
async def home():
    return RedirectResponse(url="/smart-checkout/")

@app.get("/cctv_analyser.html", include_in_schema=False)
async def cctv_page():
    return FileResponse(PROJECT_ROOT / "cctv_analyser.html")

@app.get("/store-monitor.html", include_in_schema=False)
async def store_monitor_page():
    return FileResponse(PROJECT_ROOT / "store-monitor.html")

@app.get("/store-monitor.js", include_in_schema=False)
async def store_monitor_script():
    return FileResponse(PROJECT_ROOT / "store-monitor.js", media_type="application/javascript")

@app.get("/store-monitor.css", include_in_schema=False)
async def store_monitor_styles():
    return FileResponse(PROJECT_ROOT / "store-monitor.css", media_type="text/css")

@app.on_event("startup")
async def startup():
    if os.getenv("RENDER") and (not os.getenv("OMNIMART_JWT_SECRET") or SECRET == "local-demo-secret-change-me"):
        raise RuntimeError("Set a strong OMNIMART_JWT_SECRET in the hosting environment before deployment.")
    async with engine.begin() as conn: await conn.run_sync(Base.metadata.create_all)
    async with engine.begin() as conn:
        from sqlalchemy import insert
        for pid,name,category,price,labels,emoji in PRODUCTS:
            await conn.execute(insert(Product).prefix_with("OR IGNORE").values(id=pid,name=name,category=category,price=price,stock=100,labels=labels,emoji=emoji,active=True))

@app.get("/api/health")
async def health():
    expected_prefix="rzp_test_" if PAYMENT_MODE=="razorpay_test" else "rzp_live_" if PAYMENT_MODE=="razorpay_live" else ""
    key_matches=bool(expected_prefix and RAZORPAY_KEY_ID.startswith(expected_prefix))
    return {"status":"ok","service":"OmniMart AI","payment_mode":PAYMENT_MODE,
            "payment_configured":bool(key_matches and RAZORPAY_KEY_SECRET),
            "payment_key_id_loaded":bool(RAZORPAY_KEY_ID),
            "payment_secret_loaded":bool(RAZORPAY_KEY_SECRET),
            "payment_key_matches_mode":key_matches}

@app.get("/api/products")
async def products(db: AsyncSession = Depends(get_db)):
    rows=(await db.scalars(select(Product).where(Product.active.is_(True)).order_by(Product.name))).all()
    return [{"id":p.id,"name":p.name,"category":p.category,"price":p.price,"stock":p.stock,"labels":p.labels,"emoji":p.emoji} for p in rows]

@app.post("/api/sessions",status_code=201)
async def create_session(body:SessionCreate,db:AsyncSession=Depends(get_db)):
    s=CustomerSession(id=str(uuid4()),source=body.source);token=secrets.token_urlsafe(32)
    db.add(s);db.add(PairingCode(token_hash=hashlib.sha256(token.encode()).hexdigest(),session_id=s.id,expires_at=int(time.time())+4*60*60));await db.commit()
    return {"id":s.id,"status":s.status,"created_at":s.created_at,"pairing_token":token}

@app.get("/api/sessions")
async def list_sessions(limit:int=100,db:AsyncSession=Depends(get_db)):
    rows=(await db.scalars(select(CustomerSession).options(selectinload(CustomerSession.items)).order_by(CustomerSession.created_at.desc()).limit(min(limit,500)))).unique().all()
    return [{"id":s.id,"status":s.status,"source":s.source,"total":s.total,"created_at":s.created_at,"item_count":sum(i.quantity for i in s.items)} for s in rows]

@app.post("/api/store/pair")
async def pair_store_camera(body:PairRequest,db:AsyncSession=Depends(get_db)):
    token_hash=hashlib.sha256(body.pairing_token.encode()).hexdigest()
    code=await db.get(PairingCode,token_hash)
    if not code or code.expires_at<int(time.time()):raise HTTPException(401,"Pairing QR is invalid or expired")
    session=await _session(db,code.session_id)
    if session.status!="active":raise HTTPException(409,"This shopping visit is no longer active")
    db.add(DetectionEvent(session_id=session.id,event_type="store_camera_paired",payload={"source":"usb_webcam"}));await db.commit()
    return {"session_id":session.id,"status":session.status,"paired_at":datetime.now(timezone.utc)}

@app.get("/api/sessions/{session_id}/cart")
async def get_cart(session_id:str,db:AsyncSession=Depends(get_db)):
    session=await _session(db,session_id,with_items=True)
    result=_serialize_session(session)
    result["payment_locked"]=await _has_open_payment(db,session_id)
    return result

@app.post("/api/sessions/{session_id}/cart")
async def add_cart(session_id:str,body:CartAdd,db:AsyncSession=Depends(get_db)):
    s=await _session(db,session_id)
    if s.status!="active": raise HTTPException(409,"Session is not active")
    if await _has_open_payment(db,session_id):raise HTTPException(409,"A payment is in progress. Finish or cancel checkout before changing the basket.")
    p=await db.get(Product,body.product_id)
    if not p or not p.active: raise HTTPException(404,"Product not found")
    item=await db.scalar(select(CartItem).where(CartItem.session_id==session_id,CartItem.product_id==p.id))
    if item: item.quantity+=body.quantity;item.source=body.source
    else: db.add(CartItem(session_id=session_id,product_id=p.id,quantity=body.quantity,unit_price=p.price,source=body.source))
    db.add(DetectionEvent(session_id=session_id,event_type="cart_add",payload={"product_id":p.id,"quantity":body.quantity,"source":body.source}))
    await db.commit();return await _cart_response(db,session_id)

@app.delete("/api/sessions/{session_id}/cart/{product_id}")
async def remove_cart(session_id:str,product_id:str,body:CartRemove|None=None,db:AsyncSession=Depends(get_db)):
    session=await _session(db,session_id)
    if session.status!="active":raise HTTPException(409,"Session is not active")
    item=await db.scalar(select(CartItem).where(CartItem.session_id==session_id,CartItem.product_id==product_id))
    if await _has_open_payment(db,session_id):raise HTTPException(409,"A payment is in progress. Finish or cancel checkout before changing the basket.")
    if not item: raise HTTPException(404,"Cart item not found")
    if body and body.quantity and body.quantity<item.quantity:item.quantity-=body.quantity
    else:await db.delete(item)
    await db.commit();return await _cart_response(db,session_id)

@app.post("/api/sessions/{session_id}/events",status_code=201)
async def event(session_id:str,body:EventCreate,db:AsyncSession=Depends(get_db)):
    await _session(db,session_id);e=DetectionEvent(session_id=session_id,event_type=body.event_type,payload=body.payload);db.add(e);await db.commit()
    return {"id":e.id,"event_type":e.event_type,"created_at":e.created_at}

@app.post("/api/sessions/{session_id}/payment/order")
async def create_payment_order(session_id:str,db:AsyncSession=Depends(get_db)):
    _require_razorpay()
    s=await _session(db,session_id,with_items=True)
    if s.status!="active":raise HTTPException(409,"Session is not active")
    if not s.items:raise HTTPException(400,"Cart is empty")
    amount_paise=_session_total_paise(s)
    if amount_paise<100:raise HTTPException(400,"Payment amount must be at least ₹1.00")

    # Reuse an open provider order for the same unchanged basket.
    attempt=await db.scalar(select(PaymentAttempt).where(
        PaymentAttempt.session_id==session_id,
        PaymentAttempt.status=="created",
        PaymentAttempt.amount_paise==amount_paise,
    ).order_by(desc(PaymentAttempt.created_at)))
    if attempt:
        return _order_payload(attempt)

    payload={"amount":amount_paise,"currency":"INR","receipt":session_id[:40],
             "notes":{"omnimart_session_id":session_id}}
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            response=await client.post(f"{RAZORPAY_API}/orders",auth=(RAZORPAY_KEY_ID,RAZORPAY_KEY_SECRET),json=payload)
        response.raise_for_status(); provider_order=response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(502,"Payment provider could not create an order. Check the test credentials and try again.") from exc
    if provider_order.get("amount")!=amount_paise or provider_order.get("currency")!="INR" or not provider_order.get("id"):
        raise HTTPException(502,"Payment provider returned an unexpected order response.")
    attempt=PaymentAttempt(id=str(uuid4()),session_id=session_id,provider_order_id=provider_order["id"],
                           amount_paise=amount_paise,currency="INR",status="created")
    db.add(attempt);await db.commit()
    return _order_payload(attempt)

@app.post("/api/sessions/{session_id}/payment/verify")
async def verify_payment(session_id:str,body:PaymentVerify,db:AsyncSession=Depends(get_db)):
    _require_razorpay()
    attempt=await db.scalar(select(PaymentAttempt).where(
        PaymentAttempt.provider_order_id==body.razorpay_order_id,
        PaymentAttempt.session_id==session_id,
    ))
    if not attempt:raise HTTPException(404,"Payment order was not found for this shopping visit")
    if attempt.status=="captured":
        s=await _session(db,session_id)
        return _paid_response(s,attempt)
    s=await _session(db,session_id,with_items=True)
    if _session_total_paise(s)!=attempt.amount_paise:
        raise HTTPException(409,"The basket changed after this payment order was created. Contact the store if you already paid.")
    message=f"{body.razorpay_order_id}|{body.razorpay_payment_id}".encode()
    expected=hmac.new(RAZORPAY_KEY_SECRET.encode(),message,hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected,body.razorpay_signature):
        raise HTTPException(400,"Payment signature verification failed")
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            response=await client.get(f"{RAZORPAY_API}/payments/{body.razorpay_payment_id}",auth=(RAZORPAY_KEY_ID,RAZORPAY_KEY_SECRET))
        response.raise_for_status();payment=response.json()
        if payment.get("order_id")!=attempt.provider_order_id or payment.get("amount")!=attempt.amount_paise or payment.get("currency")!=attempt.currency:
            raise HTTPException(400,"Payment details do not match the server order")
        if payment.get("status")=="authorized":
            async with httpx.AsyncClient(timeout=15) as client:
                response=await client.post(f"{RAZORPAY_API}/payments/{body.razorpay_payment_id}/capture",
                    auth=(RAZORPAY_KEY_ID,RAZORPAY_KEY_SECRET),json={"amount":attempt.amount_paise,"currency":attempt.currency})
            response.raise_for_status();payment=response.json()
    except HTTPException:
        raise
    except (httpx.HTTPError,ValueError) as exc:
        raise HTTPException(502,"Payment status could not be confirmed. Do not retry payment until its status is checked.") from exc
    if payment.get("status")!="captured":
        raise HTTPException(409,"Payment is not captured yet. The basket has not been marked paid.")
    return await _mark_paid(db,attempt,body.razorpay_payment_id,payment.get("method","unknown"))

@app.post("/api/payments/razorpay/webhook")
async def razorpay_webhook(request:Request,db:AsyncSession=Depends(get_db)):
    if not RAZORPAY_WEBHOOK_SECRET:
        raise HTTPException(503,"Razorpay webhook secret is not configured")
    raw=await request.body();signature=request.headers.get("x-razorpay-signature","")
    expected=hmac.new(RAZORPAY_WEBHOOK_SECRET.encode(),raw,hashlib.sha256).hexdigest()
    if not signature or not hmac.compare_digest(expected,signature):
        raise HTTPException(400,"Invalid webhook signature")
    try:event=json.loads(raw)
    except json.JSONDecodeError as exc:raise HTTPException(400,"Invalid webhook JSON") from exc
    event_type=event.get("event");entity=event.get("payload",{}).get("payment",{}).get("entity",{})
    if event_type not in {"payment.captured","payment.failed"} or not entity:
        return {"received":True,"processed":False}
    attempt=await db.scalar(select(PaymentAttempt).where(PaymentAttempt.provider_order_id==entity.get("order_id")))
    if not attempt:return {"received":True,"processed":False}
    if entity.get("amount")!=attempt.amount_paise or entity.get("currency")!=attempt.currency:
        raise HTTPException(400,"Webhook payment amount does not match the order")
    if event_type=="payment.failed":
        if attempt.status=="created":attempt.status="failed";await db.commit()
        return {"received":True,"processed":True}
    await _mark_paid(db,attempt,entity.get("id"),entity.get("method","unknown"))
    return {"received":True,"processed":True}

@app.post("/api/sessions/{session_id}/checkout")
async def checkout_disabled(session_id:str):
    raise HTTPException(410,"Simulated checkout is disabled. Start a verified Razorpay order instead.")

@app.post("/api/exit/verify")
async def verify_exit(token:str,db:AsyncSession=Depends(get_db)):
    try:claims=jwt.decode(token,SECRET,algorithms=[ALGORITHM]);sid=claims["sub"]
    except Exception:raise HTTPException(401,"Invalid or expired exit pass")
    s=await db.get(CustomerSession,sid)
    if not s or s.status!="paid" or s.exit_token!=token:raise HTTPException(401,"Exit pass is not valid for an active paid session")
    return {"valid":True,"session_id":sid,"total":s.total,"payment_method":s.payment_method}

def _require_razorpay():
    if PAYMENT_MODE not in {"razorpay_test","razorpay_live"}:
        raise HTTPException(503,"Razorpay payment mode is missing. Set OMNIMART_PAYMENT_MODE=razorpay_test in omnimart-phase1/.env and restart FastAPI.")
    if not RAZORPAY_KEY_ID or not RAZORPAY_KEY_SECRET:
        raise HTTPException(503,"Razorpay credentials are missing. Set RAZORPAY_KEY_ID and RAZORPAY_KEY_SECRET in omnimart-phase1/.env and restart FastAPI.")
    expected_prefix="rzp_test_" if PAYMENT_MODE=="razorpay_test" else "rzp_live_"
    if not RAZORPAY_KEY_ID.startswith(expected_prefix):
        raise HTTPException(503,f"Payment key does not match OMNIMART_PAYMENT_MODE={PAYMENT_MODE}.")

def _session_total_paise(session:CustomerSession)->int:
    total=sum((Decimal(str(item.unit_price))*item.quantity for item in session.items),Decimal("0"))
    return int((total*100).quantize(Decimal("1"),rounding=ROUND_HALF_UP))

def _order_payload(attempt:PaymentAttempt)->dict:
    return {"provider":"razorpay","mode":PAYMENT_MODE,"key_id":RAZORPAY_KEY_ID,
            "order_id":attempt.provider_order_id,"amount":attempt.amount_paise,"currency":attempt.currency}

def _paid_response(session:CustomerSession,attempt:PaymentAttempt)->dict:
    return {"status":"paid","session_id":session.id,"total":session.total,
            "payment_method":session.payment_method,"payment_id":attempt.provider_payment_id,
            "exit_token":session.exit_token}

async def _mark_paid(db:AsyncSession,attempt:PaymentAttempt,payment_id:str|None,method:str)->dict:
    if not payment_id:raise HTTPException(400,"Payment provider did not return a payment ID")
    session=await _session(db,attempt.session_id,with_items=True)
    if attempt.status=="captured" and attempt.provider_payment_id==payment_id:
        return _paid_response(session,attempt)
    if session.status!="active":
        attempt.status="duplicate_captured";attempt.provider_payment_id=payment_id
        db.add(DetectionEvent(session_id=session.id,event_type="duplicate_payment_review",payload={"provider":"razorpay","order_id":attempt.provider_order_id,"payment_id":payment_id}))
        await db.commit()
        raise HTTPException(409,"This visit is already paid. A second captured payment needs merchant review.")
    if _session_total_paise(session)!=attempt.amount_paise:
        attempt.status="captured_review";attempt.provider_payment_id=payment_id;attempt.payment_method=method
        db.add(DetectionEvent(session_id=session.id,event_type="payment_amount_review",payload={"provider":"razorpay","order_id":attempt.provider_order_id,"payment_id":payment_id,"amount_paise":attempt.amount_paise}))
        await db.commit()
        raise HTTPException(409,"Payment captured but the basket changed. Store review or refund is required before issuing an exit pass.")
    session.status="paid";session.total=attempt.amount_paise/100
    session.payment_method=method;session.completed_at=datetime.now(timezone.utc)
    attempt.status="captured";attempt.provider_payment_id=payment_id;attempt.payment_method=method
    now=datetime.now(timezone.utc)
    session.exit_token=jwt.encode({"sub":session.id,"total":session.total,"payment_method":method,
        "provider":"razorpay","payment_id":payment_id,"iat":now,"exp":now+timedelta(minutes=20)},SECRET,algorithm=ALGORITHM)
    db.add(DetectionEvent(session_id=session.id,event_type="payment_captured",payload={"provider":"razorpay","order_id":attempt.provider_order_id,"payment_id":payment_id,"method":method,"amount_paise":attempt.amount_paise}))
    await db.commit()
    return _paid_response(session,attempt)

async def _session(db,sid,with_items=False):
    q=select(CustomerSession).where(CustomerSession.id==sid)
    if with_items:q=q.options(selectinload(CustomerSession.items).selectinload(CartItem.product))
    s=await db.scalar(q)
    if not s:raise HTTPException(404,"Session not found")
    return s
async def _has_open_payment(db:AsyncSession,session_id:str)->bool:
    attempt=await db.scalar(select(PaymentAttempt.id).where(PaymentAttempt.session_id==session_id,
        PaymentAttempt.status=="created").limit(1))
    return attempt is not None
async def _cart_response(db,sid):
    s=await _session(db,sid,True);result=_serialize_session(s)
    result["payment_locked"]=await _has_open_payment(db,sid)
    return result
def _serialize_session(s):
    items=[{"product_id":i.product_id,"name":i.product.name,"price":i.unit_price,"quantity":i.quantity,"source":i.source} for i in s.items]
    return {"id":s.id,"status":s.status,"source":s.source,"total":round(sum(x["price"]*x["quantity"] for x in items),2),"items":items,"created_at":s.created_at}
