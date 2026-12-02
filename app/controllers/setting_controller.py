from typing import Any, Dict
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from app.models.settings import Setting
from app.core.config import settings as env_settings
from app.schemas.settings import (
    BusinessInfoConfig,
    PaymentMethodsConfig,
    PagoMovilConfig,
    SimplePaymentConfig,
    BinanceConfig,
    ZinliConfig,
    EmailPaymentConfig,
    DeliveryFeesConfig,
    PublicConfigResponse,
    BusinessConfigUpdate,
)

CONFIG_KEYS = ("business_info", "payment_methods", "delivery_fees")


class SettingController:
    @staticmethod
    async def get(db: AsyncSession, key: str):
        result = await db.execute(select(Setting).where(Setting.key == key))
        return result.scalars().first()

    @staticmethod
    async def get_all(db: AsyncSession):
        result = await db.execute(select(Setting))
        return result.scalars().all()

    @staticmethod
    async def update(db: AsyncSession, key: str, value: Any):
        result = await db.execute(select(Setting).where(Setting.key == key))
        setting = result.scalars().first()
        if not setting:
            setting = Setting(key=key, value=value)
            db.add(setting)
        else:
            setting.value = value
        await db.commit()
        await db.refresh(setting)
        return setting

    @staticmethod
    def _default_config() -> Dict[str, Any]:
        return {
            "business_info": {
                "name": env_settings.BUSINESS_NAME,
                "description": "Gestión de inventario, ventas y pedidos web.",
                "rif": env_settings.BUSINESS_RIF,
                "phone": env_settings.BUSINESS_PHONE,
                "address": env_settings.BUSINESS_ADDRESS,
                "email": env_settings.BUSINESS_EMAIL,
                "instagram": "",
                "logo_url": "",
                "maps_embed_url": "https://www.google.com/maps/embed?pb=!1m13!1m8!1m3!1d3922.0117771239097!2d-71.6229949!3d10.5782509!3m2!1i1024!2i768!4f13.1!3m2!1m1!2zMTDCsDM0JzQxLjciTiA3McKwMzcnMjIuOCJX!5e0!3m2!1ses!2sve!4v1766962895880!5m2!1ses!2sve",
            },
            "payment_methods": {
                "pago_movil": {
                    "banco": env_settings.PAGO_MOVIL_BANCO,
                    "telefono": env_settings.PAGO_MOVIL_TELEFONO,
                    "rif_ci": env_settings.PAGO_MOVIL_RIF_CI,
                    "nombre": env_settings.PAGO_MOVIL_NOMBRE,
                    "info": f"{env_settings.PAGO_MOVIL_TELEFONO} • Banco {env_settings.PAGO_MOVIL_BANCO}",
                    "extra": f"RIF/CI: {env_settings.PAGO_MOVIL_RIF_CI}",
                },
                "zelle": {
                    "info": "",
                    "extra": "",
                },
                "binance": {
                    "pay_id": env_settings.BINANCE_PAY_ID,
                    "info": f"ID: {env_settings.BINANCE_PAY_ID}" if env_settings.BINANCE_PAY_ID else "",
                    "extra": "",
                },
                "zinli": {
                    "correo": env_settings.ZINLI_CORREO,
                    "info": env_settings.ZINLI_CORREO,
                    "extra": "",
                },
                "paypal": {
                    "correo": env_settings.PAYPAL_CORREO,
                },
                "airtm": {
                    "correo": env_settings.AIRTM_CORREO,
                },
            },
            "delivery_fees": {
                "std_fee": 2.0,
                "ext_fee": 5.0,
            },
        }

    @staticmethod
    async def get_resolved_config(db: AsyncSession) -> PublicConfigResponse:
        result = await db.execute(select(Setting).where(Setting.key.in_(CONFIG_KEYS)))
        rows = {row.key: row.value for row in result.scalars().all() if isinstance(row.value, dict)}
        defaults = SettingController._default_config()

        biz_raw = {**defaults["business_info"], **rows.get("business_info", {})}
        pm_db = rows.get("payment_methods", {})
        pm_def = defaults["payment_methods"]
        pm_raw = {
            "pago_movil": {**pm_def["pago_movil"], **(pm_db.get("pago_movil") or {})},
            "zelle": {**pm_def["zelle"], **(pm_db.get("zelle") or {})},
            "binance": {**pm_def["binance"], **(pm_db.get("binance") or {})},
            "zinli": {**pm_def["zinli"], **(pm_db.get("zinli") or {})},
            "paypal": {**pm_def["paypal"], **(pm_db.get("paypal") or {})},
            "airtm": {**pm_def["airtm"], **(pm_db.get("airtm") or {})},
        }
        del_raw = {**defaults["delivery_fees"], **rows.get("delivery_fees", {})}

        return PublicConfigResponse(
            business_info=BusinessInfoConfig(**biz_raw),
            payment_methods=PaymentMethodsConfig(
                pago_movil=PagoMovilConfig(**pm_raw["pago_movil"]),
                zelle=SimplePaymentConfig(**pm_raw["zelle"]),
                binance=BinanceConfig(**pm_raw["binance"]),
                zinli=ZinliConfig(**pm_raw["zinli"]),
                paypal=EmailPaymentConfig(**pm_raw["paypal"]),
                airtm=EmailPaymentConfig(**pm_raw["airtm"]),
            ),
            delivery_fees=DeliveryFeesConfig(**del_raw),
        )

    @staticmethod
    async def update_business_config(db: AsyncSession, payload: BusinessConfigUpdate) -> PublicConfigResponse:
        updates = {
            "business_info": payload.business_info.model_dump(),
            "payment_methods": payload.payment_methods.model_dump(),
            "delivery_fees": payload.delivery_fees.model_dump(),
        }
        result = await db.execute(select(Setting).where(Setting.key.in_(CONFIG_KEYS)))
        existing = {row.key: row for row in result.scalars().all()}

        old_logo = ""
        if "business_info" in existing and isinstance(existing["business_info"].value, dict):
            old_logo = (existing["business_info"].value.get("logo_url") or "").strip()
        new_logo = (payload.business_info.logo_url or "").strip()

        for key, value in updates.items():
            if key in existing:
                existing[key].value = value
            else:
                db.add(Setting(key=key, value=value))

        await db.commit()
        if old_logo and old_logo != new_logo:
            from app.services.image_service import image_service
            image_service.delete_image(old_logo)
        return await SettingController.get_resolved_config(db)
