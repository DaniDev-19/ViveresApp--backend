from typing import Any, Optional
from pydantic import BaseModel, Field
from datetime import datetime


class SettingBase(BaseModel):
    key: str
    value: Any

    class Config:
        from_attributes = True


class SettingResponse(SettingBase):
    updated_at: Optional[datetime] = None


class BusinessInfoConfig(BaseModel):
    name: str = Field(default="ViveresApp", max_length=150)
    description: str = Field(default="Gestión de inventario y ventas.", max_length=300)
    rif: str = Field(default="J-00000000-0", max_length=40)
    phone: str = Field(default="", max_length=40)
    address: str = Field(default="Venezuela", max_length=300)
    email: str = Field(default="", max_length=120)
    instagram: str = Field(default="", max_length=80)
    logo_url: str = Field(default="", max_length=500)
    maps_embed_url: str = Field(
        default="https://www.google.com/maps/embed?pb=!1m13!1m8!1m3!1d3922.0117771239097!2d-71.6229949!3d10.5782509!3m2!1i1024!2i768!4f13.1!3m2!1m1!2zMTDCsDM0JzQxLjciTiA3McKwMzcnMjIuOCJX!5e0!3m2!1ses!2sve!4v1766962895880!5m2!1ses!2sve",
        max_length=1000,
        description="URL del iframe embed de Google Maps para la pantalla de contacto pública.",
    )


class PagoMovilConfig(BaseModel):
    banco: str = Field(default="0102", max_length=20)
    telefono: str = Field(default="", max_length=40)
    rif_ci: str = Field(default="", max_length=40)
    nombre: str = Field(default="", max_length=120)
    info: str = Field(default="", max_length=160)
    extra: str = Field(default="", max_length=160)


class SimplePaymentConfig(BaseModel):
    info: str = Field(default="", max_length=160)
    extra: str = Field(default="", max_length=160)


class BinanceConfig(BaseModel):
    pay_id: str = Field(default="", max_length=80)
    info: str = Field(default="", max_length=160)
    extra: str = Field(default="", max_length=160)


class ZinliConfig(BaseModel):
    correo: str = Field(default="", max_length=120)
    info: str = Field(default="", max_length=160)
    extra: str = Field(default="", max_length=160)


class EmailPaymentConfig(BaseModel):
    correo: str = Field(default="", max_length=120)


class PaymentMethodsConfig(BaseModel):
    pago_movil: PagoMovilConfig = Field(default_factory=PagoMovilConfig)
    zelle: SimplePaymentConfig = Field(default_factory=SimplePaymentConfig)
    binance: BinanceConfig = Field(default_factory=BinanceConfig)
    zinli: ZinliConfig = Field(default_factory=ZinliConfig)
    paypal: EmailPaymentConfig = Field(default_factory=EmailPaymentConfig)
    airtm: EmailPaymentConfig = Field(default_factory=EmailPaymentConfig)


class DeliveryFeesConfig(BaseModel):
    std_fee: float = Field(default=2.0, ge=0)
    ext_fee: float = Field(default=5.0, ge=0)


class PublicConfigResponse(BaseModel):
    business_info: BusinessInfoConfig
    payment_methods: PaymentMethodsConfig
    delivery_fees: DeliveryFeesConfig


class BusinessConfigUpdate(BaseModel):
    business_info: BusinessInfoConfig
    payment_methods: PaymentMethodsConfig
    delivery_fees: DeliveryFeesConfig
