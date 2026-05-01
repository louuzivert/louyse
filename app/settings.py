import os
from datetime import date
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


def _optional_date_iso_env(name: str) -> str | None:
    """AAAA-MM-DD ou vazio. Usado para demo (ex.: dia fixo do kanban)."""
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return None
    parts = raw.split("-", 2)
    if len(parts) != 3:
        return None
    try:
        y, m, d = int(parts[0]), int(parts[1]), int(parts[2])
        date(y, m, d)  # valida
    except ValueError:
        return None
    return f"{y:04d}-{m:02d}-{d:02d}"


# Quando definido e a requisição não envia dia_iso, o kanban usa este dia (demo / gravação).
KANBAN_DEFAULT_DIA_ISO: str | None = _optional_date_iso_env("KANBAN_DEFAULT_DIA_ISO")
