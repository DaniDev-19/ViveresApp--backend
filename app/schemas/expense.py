from datetime import date, datetime
from typing import Literal, Optional
from pydantic import BaseModel, Field

EXPENSE_CATEGORIES = (
    "Alquiler",
    "Servicios",
    "Nomina",
    "Insumos",
    "Mantenimiento",
    "Transporte",
    "Otros",
)


class ExpenseCreate(BaseModel):
    description: str = Field(..., min_length=2, max_length=200)
    category: str = Field(default="Otros", max_length=60)
    amount_usd: float = Field(..., gt=0)
    amount_bs: float = Field(default=0.0, ge=0)
    exchange_rate: float = Field(default=1.0, gt=0)
    currency: Literal["USD", "VES"] = "USD"
    payment_method: str = Field(default="Efectivo_USD", max_length=60)
    expense_date: date
    notes: Optional[str] = Field(default=None, max_length=300)


class ExpenseResponse(BaseModel):
    id: int
    description: str
    category: str
    amount_usd: float
    amount_bs: float
    exchange_rate: float
    currency: str
    payment_method: str
    expense_date: date
    notes: Optional[str] = None
    user_id: int
    created_at: datetime

    class Config:
        from_attributes = True
