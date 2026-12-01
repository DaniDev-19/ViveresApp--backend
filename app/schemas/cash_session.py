from datetime import datetime
from typing import Dict, List, Literal, Optional
from pydantic import BaseModel, Field


class CashSessionOpen(BaseModel):
    opening_usd: float = Field(default=0.0, ge=0)
    opening_bs: float = Field(default=0.0, ge=0)
    notes: Optional[str] = Field(default=None, max_length=300)


class CashMovementCreate(BaseModel):
    movement_type: Literal["in", "out"]
    currency: Literal["USD", "VES"]
    amount: float = Field(..., gt=0)
    reason: str = Field(..., min_length=2, max_length=200)


class CashSessionClose(BaseModel):
    counted_usd: float = Field(..., ge=0)
    counted_bs: float = Field(..., ge=0)
    notes: Optional[str] = Field(default=None, max_length=400)


class CashMovementResponse(BaseModel):
    id: int
    session_id: int
    user_id: int
    movement_type: str
    currency: str
    amount: float
    reason: str
    created_at: datetime

    class Config:
        from_attributes = True


class CashSessionSummary(BaseModel):
    session_id: int
    status: str
    opened_at: datetime
    closed_at: Optional[datetime] = None
    username: str
    opening_usd: float
    opening_bs: float
    sales_cash_usd: float
    sales_cash_bs: float
    movements_in_usd: float
    movements_out_usd: float
    movements_in_bs: float
    movements_out_bs: float
    expected_usd: float
    expected_bs: float
    counted_usd: Optional[float] = None
    counted_bs: Optional[float] = None
    difference_usd: float = 0.0
    difference_bs: float = 0.0
    digital_totals: Dict[str, float] = {}
    sales_count: int = 0
    notes: Optional[str] = None
    movements: List[CashMovementResponse] = []
