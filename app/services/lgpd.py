from datetime import datetime, timezone

from app.models.entities import Cliente


def anonimizar_cliente(cliente: Cliente, motivo: str | None = None) -> Cliente:
    """
    Realiza anonimização referencial preservando histórico financeiro e operacional.
    """
    cliente.nome = "Cliente Deletado"
    cliente.cpf_cnpj = None
    cliente.telefone = None
    cliente.email = None
    cliente.consentimento_notificacao = False
    cliente.anonimizado_em = datetime.now(timezone.utc)
    cliente.motivo_anonimizacao = motivo
    return cliente

