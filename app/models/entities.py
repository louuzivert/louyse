from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from typing import Any
from uuid import uuid4

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.sql import func as sql_func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin
from app.models.enums import (
    AgendamentoStatus,
    CategoriaVeiculo,
    PagamentoStatus,
    PagamentoTipo,
    UserRole,
)

user_role_enum = Enum(UserRole, name="user_role", values_callable=lambda enum: [item.value for item in enum])
categoria_veiculo_enum = Enum(
    CategoriaVeiculo,
    name="categoria_veiculo",
    values_callable=lambda enum: [item.value for item in enum],
)
agendamento_status_enum = Enum(
    AgendamentoStatus,
    name="agendamento_status",
    values_callable=lambda enum: [item.value for item in enum],
)
pagamento_tipo_enum = Enum(
    PagamentoTipo,
    name="pagamento_tipo",
    values_callable=lambda enum: [item.value for item in enum],
)
pagamento_status_enum = Enum(
    PagamentoStatus,
    name="pagamento_status",
    values_callable=lambda enum: [item.value for item in enum],
)


class User(TimestampMixin, Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    senha_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[UserRole] = mapped_column(user_role_enum, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    supervisor_admin_id: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)

    cliente: Mapped["Cliente | None"] = relationship(back_populates="user", uselist=False)
    notificacoes: Mapped[list["Notificacao"]] = relationship(back_populates="user_ref")
    supervisor_admin: Mapped["User | None"] = relationship(
        foreign_keys=lambda: User.supervisor_admin_id,
        remote_side=lambda: User.id,
        back_populates="funcionarios_subordinados",
    )
    funcionarios_subordinados: Mapped[list["User"]] = relationship(
        back_populates="supervisor_admin",
        foreign_keys=lambda: User.supervisor_admin_id,
    )


class Cliente(TimestampMixin, Base):
    __tablename__ = "clientes"
    __table_args__ = (
        CheckConstraint(
            "(anonimizado_em IS NULL) OR (nome = 'Cliente Deletado')",
            name="ck_clientes_nome_anonimizado",
        ),
        CheckConstraint(
            "(consentimento_termos = false) OR (consentimento_termos_em IS NOT NULL)",
            name="ck_clientes_termos_timestamp",
        ),
        CheckConstraint(
            "(consentimento_notificacao = false) OR (consentimento_notificacao_em IS NOT NULL)",
            name="ck_clientes_notificacao_timestamp",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    nome: Mapped[str] = mapped_column(String(200), nullable=False)
    cpf_cnpj: Mapped[str | None] = mapped_column(String(32), unique=True)
    telefone: Mapped[str | None] = mapped_column(String(32))
    email: Mapped[str | None] = mapped_column(String(255), index=True)

    consentimento_termos: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    consentimento_termos_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    versao_termos: Mapped[str | None] = mapped_column(String(32))

    consentimento_notificacao: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    consentimento_notificacao_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    anonimizado_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    motivo_anonimizacao: Mapped[str | None] = mapped_column(String(255))

    user: Mapped["User | None"] = relationship(back_populates="cliente")
    veiculos: Mapped[list["Veiculo"]] = relationship(back_populates="cliente", cascade="all, delete-orphan")
    agendamentos: Mapped[list["Agendamento"]] = relationship(back_populates="cliente")

    def anonimizar(self, motivo: str | None = None) -> None:
        now = datetime.now(timezone.utc)
        self.nome = "Cliente Deletado"
        self.cpf_cnpj = None
        self.telefone = None
        self.email = None
        self.consentimento_notificacao = False
        self.anonimizado_em = now
        self.motivo_anonimizacao = motivo


class Veiculo(TimestampMixin, Base):
    __tablename__ = "veiculos"
    __table_args__ = (
        UniqueConstraint("cliente_id", "placa", name="uq_veiculos_cliente_placa"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    cliente_id: Mapped[str] = mapped_column(ForeignKey("clientes.id", ondelete="CASCADE"), nullable=False)
    placa: Mapped[str | None] = mapped_column(String(16))
    modelo: Mapped[str] = mapped_column(String(120), nullable=False)
    marca: Mapped[str | None] = mapped_column(String(80))
    categoria: Mapped[CategoriaVeiculo] = mapped_column(
        categoria_veiculo_enum,
        nullable=False,
    )
    subcategoria: Mapped[str | None] = mapped_column(String(80))
    ano: Mapped[int | None] = mapped_column(Integer)
    ativo: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    cliente: Mapped["Cliente"] = relationship(back_populates="veiculos")
    agendamentos: Mapped[list["Agendamento"]] = relationship(back_populates="veiculo")


class TipoLavagem(TimestampMixin, Base):
    __tablename__ = "tipos_lavagem"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    nome: Mapped[str] = mapped_column(String(120), unique=True, nullable=False)
    descricao: Mapped[str | None] = mapped_column(Text)
    preco_base: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    ativo: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    matriz_tempo: Mapped[list["MatrizTempoServico"]] = relationship(back_populates="tipo_lavagem")
    agendamentos: Mapped[list["Agendamento"]] = relationship(back_populates="tipo_lavagem")


class MatrizTempoServico(TimestampMixin, Base):
    __tablename__ = "matriz_tempo_servico"
    __table_args__ = (
        UniqueConstraint(
            "categoria_veiculo",
            "subcategoria",
            "tipo_lavagem_id",
            name="uq_matriz_tempo_dimensao_servico",
        ),
        CheckConstraint("duracao_minutos > 0", name="ck_matriz_duracao_positiva"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    categoria_veiculo: Mapped[CategoriaVeiculo] = mapped_column(
        categoria_veiculo_enum,
        nullable=False,
    )
    subcategoria: Mapped[str | None] = mapped_column(String(80))
    tipo_lavagem_id: Mapped[str] = mapped_column(
        ForeignKey("tipos_lavagem.id", ondelete="CASCADE"),
        nullable=False,
    )
    duracao_minutos: Mapped[int] = mapped_column(Integer, nullable=False)

    tipo_lavagem: Mapped["TipoLavagem"] = relationship(back_populates="matriz_tempo")


class Agendamento(TimestampMixin, Base):
    __tablename__ = "agendamentos"
    __table_args__ = (
        CheckConstraint("fim_at > inicio_at", name="ck_agendamentos_janela_valida"),
        Index("ix_agendamentos_janela_horario", "inicio_at", "fim_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    cliente_id: Mapped[str] = mapped_column(ForeignKey("clientes.id"), nullable=False, index=True)
    veiculo_id: Mapped[str] = mapped_column(ForeignKey("veiculos.id"), nullable=False)
    tipo_lavagem_id: Mapped[str] = mapped_column(ForeignKey("tipos_lavagem.id"), nullable=False)
    baia_id: Mapped[str | None] = mapped_column(ForeignKey("baias.id", ondelete="SET NULL"))
    funcionario_atribuido_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"),
        index=True,
    )
    inicio_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    fim_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[AgendamentoStatus] = mapped_column(
        agendamento_status_enum,
        nullable=False,
        default=AgendamentoStatus.AGUARDANDO_PAGAMENTO,
    )
    observacoes: Mapped[str | None] = mapped_column(Text)

    cliente: Mapped["Cliente"] = relationship(back_populates="agendamentos")
    veiculo: Mapped["Veiculo"] = relationship(back_populates="agendamentos")
    tipo_lavagem: Mapped["TipoLavagem"] = relationship(back_populates="agendamentos")
    baia: Mapped["Baia | None"] = relationship(back_populates="agendamentos")
    funcionario_atribuido: Mapped["User | None"] = relationship(
        foreign_keys=[funcionario_atribuido_id],
        viewonly=False,
    )
    pagamentos: Mapped[list["Pagamento"]] = relationship(back_populates="agendamento")


class ConfigOperacionalLoja(Base):
    __tablename__ = "config_operacional_loja"

    admin_user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    horizonte_agenda_dias: Mapped[int] = mapped_column(Integer, nullable=False, default=14)
    intervalo_slot_minutos: Mapped[int] = mapped_column(Integer, nullable=False, default=15)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_func.now())


class Baia(TimestampMixin, Base):
    __tablename__ = "baias"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    nome: Mapped[str] = mapped_column(String(120), nullable=False)
    ativo: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    agendamentos: Mapped[list["Agendamento"]] = relationship(back_populates="baia")


class AgendaBloqueio(Base):
    __tablename__ = "agenda_bloqueios"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    funcionario_user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    baia_id: Mapped[str | None] = mapped_column(ForeignKey("baias.id", ondelete="SET NULL"))
    inicio_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    fim_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    observacao: Mapped[str | None] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_func.now())


class Notificacao(Base):
    __tablename__ = "notificacoes"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    titulo: Mapped[str] = mapped_column(String(160), nullable=False)
    mensagem: Mapped[str | None] = mapped_column(Text)
    lida: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    criado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_func.now())

    user_ref: Mapped["User"] = relationship(back_populates="notificacoes")


class Pagamento(TimestampMixin, Base):
    __tablename__ = "pagamentos"
    __table_args__ = (
        CheckConstraint("valor > 0", name="ck_pagamentos_valor_positivo"),
        Index("ix_pagamentos_status_tipo", "status", "tipo"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    agendamento_id: Mapped[str] = mapped_column(ForeignKey("agendamentos.id"), nullable=False, index=True)
    tipo: Mapped[PagamentoTipo] = mapped_column(pagamento_tipo_enum, nullable=False)
    valor: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    status: Mapped[PagamentoStatus] = mapped_column(
        pagamento_status_enum,
        nullable=False,
        default=PagamentoStatus.PENDENTE,
    )
    transacao_externa_id: Mapped[str | None] = mapped_column(String(120), index=True)
    qr_code: Mapped[str | None] = mapped_column(Text)
    copia_cola: Mapped[str | None] = mapped_column(Text)
    confirmado_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    payload_gateway: Mapped[dict[str, Any] | None] = mapped_column(JSON)

    agendamento: Mapped["Agendamento"] = relationship(back_populates="pagamentos")


class AuditoriaEvento(Base):
    __tablename__ = "auditoria_eventos"
    __table_args__ = (
        Index("ix_auditoria_eventos_recurso", "recurso_tipo", "recurso_id"),
        Index("ix_auditoria_eventos_criado_em", "criado_em"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    recurso_tipo: Mapped[str] = mapped_column(String(120), nullable=False)
    recurso_id: Mapped[str] = mapped_column(String(36), nullable=False)
    acao: Mapped[str] = mapped_column(String(120), nullable=False)
    ator_user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    ip: Mapped[str | None] = mapped_column(String(64))
    payload: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    criado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

