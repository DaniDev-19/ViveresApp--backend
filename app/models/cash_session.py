from sqlalchemy import Column, Integer, String, Float, ForeignKey, DateTime, Text
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from app.db.base_class import Base


class CashSession(Base):
    __tablename__ = "cash_sessions"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    opened_at = Column(DateTime(timezone=True), server_default=func.now())
    closed_at = Column(DateTime(timezone=True), nullable=True)
    status = Column(String, default="open", index=True)  # "open" | "closed"

    opening_usd = Column(Float, default=0.0)
    opening_bs = Column(Float, default=0.0)

    expected_usd = Column(Float, default=0.0)
    expected_bs = Column(Float, default=0.0)

    counted_usd = Column(Float, nullable=True)
    counted_bs = Column(Float, nullable=True)

    difference_usd = Column(Float, default=0.0)
    difference_bs = Column(Float, default=0.0)

    notes = Column(Text, nullable=True)

    user = relationship("User")
    movements = relationship("CashMovement", back_populates="session", cascade="all, delete-orphan")


class CashMovement(Base):
    __tablename__ = "cash_movements"

    id = Column(Integer, primary_key=True, index=True)
    session_id = Column(Integer, ForeignKey("cash_sessions.id"), nullable=False)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    movement_type = Column(String, nullable=False)  # "in" | "out"
    currency = Column(String, nullable=False)  # "USD" | "VES"
    amount = Column(Float, nullable=False)
    reason = Column(String, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    session = relationship("CashSession", back_populates="movements")
    user = relationship("User")
