from pydantic import BaseModel, Field

class SessionCreate(BaseModel): source: str = Field(default="web", max_length=24)
class CartAdd(BaseModel): product_id: str; quantity: int = Field(default=1, ge=1, le=50); source: str = "manual"
class PaymentOrderRequest(BaseModel): payment_method: str = Field(pattern="^(upi|card|wallet)$")
class PaymentVerify(BaseModel):
    razorpay_order_id: str = Field(min_length=8, max_length=64)
    razorpay_payment_id: str = Field(min_length=8, max_length=64)
    razorpay_signature: str = Field(min_length=32, max_length=128)
class EventCreate(BaseModel): event_type: str; payload: dict = Field(default_factory=dict)
class CartRemove(BaseModel): quantity: int | None = Field(default=None, ge=1, le=50)
class PairRequest(BaseModel): pairing_token: str = Field(min_length=20, max_length=128)
