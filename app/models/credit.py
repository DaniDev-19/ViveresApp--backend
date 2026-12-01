from sqlalchemy import Column, Integer, String, Float, ForeignKey, DateTime, Date, Text
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from app.db.base_class import Base


class CreditAccount(Base):
    __tablename__ = "credit_accounts"

    id = Column(Integer, primary_key=True, index=True)
    sale_id = Column(Integer, ForeignKey("sales.id"), unique=True, nullable=False)
    customer_id = Column(Integer, ForeignKey("customers.id"), nullable=False, index=True)

    total_amount_usd = Column(Float, nullable=False)
    paid_amount_usd = Column(Float, default=0.0)
    balance_usd = Column(Float, nullable=False)
    status = Column(String, default="pending", index=True)  # pending | partial | paid

    due_date = Column(Date, nullable=True)
    notes = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now(), server_default=func.now())

    sale = relationship("Sale")
    customer = relationship("app.models.customer.Customer")
    payments = relationship("CreditPayment", back_populates="credit", cascade="all, delete-orphan")


class CreditPayment(Base):
    __tablename__ = "credit_payments"

    id = Column(Integer, primary_key=True, index=True)
    credit_id = Column(Integer, ForeignKey("credit_accounts.id"), nullable=False, index=True)
    amount_usd = Column(Float, nullable=False)
    amount_bs = Column(Float, default=0.0)
    exchange_rate = Column(Float, default=1.0)
    currency = Column(String, default="USD")
    payment_method = Column(String, default="Efectivo_USD")
    notes = Column(Text, nullable=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    credit = relationship("CreditAccount", back_populates="payments")
    user = relationship("User")
