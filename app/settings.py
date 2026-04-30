import os

from decimal import Decimal

from dotenv import load_dotenv

load_dotenv()

JWT_SECRET_KEY: str = os.getenv("JWT_SECRET", "troque-em-producao-use-string-longa-segura")
JWT_ALGORITHM: str = "HS256"
JWT_EXPIRE_MINUTES: int = int(os.getenv("JWT_EXPIRE_MINUTES", "720"))

PIX_TAXA_AGENDAMENTO_REAIS: Decimal = Decimal(os.getenv("PIX_TAXA_AGENDAMENTO", "10.00"))
