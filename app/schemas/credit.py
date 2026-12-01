from datetime import date, datetime
from typing import List, Literal, Optional
from pydantic import BaseModel, Field


class CreditPaymentCreate(BaseModel):
    amount: float = Field(..., gt=0)
    currency: Literal["USD", "VES"] = "USD"
    exchange_rate: float = Field(default=1.0, gt=0)
    payment_method: str = Field(default="Efectivo_USD", max_length=60)
    notes: Optional[str] = Field(default=None, max_length=250)


class CreditPaymentResponse(BaseModel):
    id: int
    credit_id: int
    amount_usd: float
    amount_bs: float
    exchange_rate: float
    currency: str
    payment_method: str
    notes: Optional[str] = None
    user_id: int
    created_at: datetime

    class Config:
        from_attributes = True


class CreditAccountResponse(BaseModel):
    id: int
    sale_id: int
    customer_id: int
    customer_name: str
    customer_phone: Optional[str] = None
    customer_cedula: Optional[str] = None
    total_amount_usd: float
    paid_amount_usd: float
    balance_usd: float
    status: str
    due_date: Optional[date] = None
    notes: Optional[str] = None
    created_at: datetime
    payments: List[CreditPaymentResponse] = []

    class Config:
        from_attributes = True


class CreditListResponse(BaseModel):
    items: List[CreditAccountResponse]
    total_count: int
    total_pending_usd: float
