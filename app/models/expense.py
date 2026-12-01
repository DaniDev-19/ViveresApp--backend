from sqlalchemy import Column, Integer, String, Float, ForeignKey, DateTime, Date, Text
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from app.db.base_class import Base


class Expense(Base):
    __tablename__ = "expenses"

    id = Column(Integer, primary_key=True, index=True)
    description = Column(String, nullable=False)
    category = Column(String, nullable=False, index=True)  # Alquiler, Servicios, Nomina, Insumos, Mantenimiento, Otros
    amount_usd = Column(Float, nullable=False)
    amount_bs = Column(Float, default=0.0)
    exchange_rate = Column(Float, default=1.0)
    currency = Column(String, default="USD")  # USD | VES
    payment_method = Column(String, default="Efectivo_USD")
    expense_date = Column(Date, nullable=False, index=True)
    notes = Column(Text, nullable=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    user = relationship("User")
