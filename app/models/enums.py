from enum import Enum


class UserRole(str, Enum):
    ADMIN = "admin"
    FUNCIONARIO = "funcionario"
    CLIENTE = "cliente"


class CategoriaVeiculo(str, Enum):
    HATCH = "hatch"
    SEDAN = "sedan"
    SUV = "suv"
    PICAPE = "picape"
    MOTO = "moto"
    VAN = "van"
    UTILITARIO = "utilitario"
    OUTRO = "outro"


class PagamentoTipo(str, Enum):
    TAXA_AGENDAMENTO = "taxa_agendamento"
    PAGAMENTO_FINAL = "pagamento_final"


class PagamentoStatus(str, Enum):
    PENDENTE = "pendente"
    CONFIRMADO = "confirmado"
    EXPIRADO = "expirado"
    CANCELADO = "cancelado"
    FALHA = "falha"


class AgendamentoStatus(str, Enum):
    AGUARDANDO_PAGAMENTO = "aguardando_pagamento"
    CONFIRMADO = "confirmado"
    EM_ANDAMENTO = "em_andamento"
    AGUARDANDO_PAGAMENTO_FINAL = "aguardando_pagamento_final"
    FINALIZADO = "finalizado"
    CANCELADO = "cancelado"

