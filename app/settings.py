import os

from decimal import Decimal

from dotenv import load_dotenv

load_dotenv()

JWT_SECRET_KEY: str = os.getenv("JWT_SECRET", "troque-em-producao-use-string-longa-segura")
JWT_ALGORITHM: str = "HS256"


def _jwt_expire_minutes() -> int:
    raw = (os.getenv("JWT_EXPIRE_MINUTES") or "720").strip()
    try:
        return int(raw)
    except ValueError as e:
        raise RuntimeError(
            "JWT_EXPIRE_MINUTES deve ser um numero inteiro (minutos), ex.: 720. "
            "No Render, confira se o segredo JWT nao foi colado em JWT_EXPIRE_MINUTES por engano."
        ) from e


JWT_EXPIRE_MINUTES: int = _jwt_expire_minutes()

PIX_TAXA_AGENDAMENTO_REAIS: Decimal = Decimal(os.getenv("PIX_TAXA_AGENDAMENTO", "10.00"))
