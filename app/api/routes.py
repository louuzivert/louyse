from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Annotated, Any
from uuid import uuid4
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator
from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session, aliased

from app.api.deps import (
    cliente_id_escopo,
    get_current_user,
    get_db,
    require_cliente_escopo,
    require_roles,
)
from app.models.entities import (
    AgendaBloqueio,
    Agendamento,
    Baia,
    Cliente,
    ConfigOperacionalLoja,
    MatrizTempoServico,
    Notificacao,
    Pagamento,
    TipoLavagem,
    User,
    Veiculo,
)
from app.models.enums import (
    AgendamentoStatus,
    CategoriaVeiculo,
    PagamentoStatus,
    PagamentoTipo,
    UserRole,
)
from app.security import create_access_token, hash_password, verify_password
from app.settings import JWT_EXPIRE_MINUTES, KANBAN_DEFAULT_DIA_ISO, PIX_TAXA_AGENDAMENTO_REAIS

router = APIRouter()
AGENDA_TZ = ZoneInfo("America/Sao_Paulo")

_PLACA_ANTIGA = re.compile(r"^[A-Z]{3}[0-9]{4}$")
_PLACA_MERCOSUL = re.compile(r"^[A-Z]{3}[0-9][A-Z0-9][0-9]{2}$")


def _normalizar_validar_placa_br(val: str | None) -> str | None:
    if val is None:
        return None
    s = re.sub(r"[\s\-]", "", val.strip().upper())
    if not s:
        return None
    if not (_PLACA_ANTIGA.match(s) or _PLACA_MERCOSUL.match(s)):
        raise ValueError(
            "Placa invalida: use formato antigo ABC1234 ou Mercosul ABC1D23 (hifen opcional)."
        )
    return s


def _funcionario_label_sessao(db: Session, user_id: str, email: str | None) -> str:
    nome = db.scalar(select(Cliente.nome).where(Cliente.user_id == user_id).limit(1))
    if nome:
        return nome
    if email and "@" in email:
        return email.split("@", 1)[0].replace(".", " ").title()
    return email or user_id


def _bounds_intervalo_dashboard(
    *,
    intervalo: str,
    custom_ini: date | None,
    custom_fim: date | None,
) -> tuple[datetime, datetime]:
    """Retorna [start_utc, end_utc) para filtro em agendamento.inicio_at / confirmacoes."""
    hoje_sp = datetime.now(AGENDA_TZ).date()
    if intervalo == "personalizado":
        if custom_ini is None or custom_fim is None:
            raise HTTPException(
                status_code=400,
                detail="intervalo=personalizado exige custom_ini e custom_fim (AAAA-MM-DD).",
            )
        if custom_fim < custom_ini:
            raise HTTPException(status_code=400, detail="custom_fim deve ser >= custom_ini.")
        start_local = custom_ini
        end_local_excl = custom_fim + timedelta(days=1)
    elif intervalo == "hoje":
        start_local = hoje_sp
        end_local_excl = hoje_sp + timedelta(days=1)
    elif intervalo == "7d":
        start_local = hoje_sp - timedelta(days=6)
        end_local_excl = hoje_sp + timedelta(days=1)
    elif intervalo == "30d":
        start_local = hoje_sp - timedelta(days=29)
        end_local_excl = hoje_sp + timedelta(days=1)
    else:
        raise HTTPException(status_code=400, detail="intervalo invalido: use hoje, 7d, 30d ou personalizado.")

    ts0 = datetime.combine(start_local, time.min, tzinfo=AGENDA_TZ).astimezone(timezone.utc)
    ts1 = datetime.combine(end_local_excl, time.min, tzinfo=AGENDA_TZ).astimezone(timezone.utc)
    return ts0, ts1

StaffUser = Annotated[User, Depends(require_roles(UserRole.ADMIN, UserRole.FUNCIONARIO))]
AdminUser = Annotated[User, Depends(require_roles(UserRole.ADMIN))]
AuthUser = Annotated[User, Depends(get_current_user)]
DbSession = Annotated[Session, Depends(get_db)]


def cliente_scope_dep(user: AuthUser, db: DbSession) -> str:
    return cliente_id_escopo(user, db)


ClienteScope = Annotated[str, Depends(cliente_scope_dep)]


def _dia_bounds_sp(day_local: date) -> tuple[datetime, datetime]:
    start_local = datetime.combine(day_local, time.min, tzinfo=AGENDA_TZ)
    start = start_local.astimezone(timezone.utc)
    return start, start + timedelta(days=1)


def _pick_funcionario_menos_carregado_hoje(db: Session, *, admin_user_id: str, day_local: date) -> str | None:
    funcionarios = db.scalars(
        select(User.id).where(
            User.supervisor_admin_id == admin_user_id,
            User.role == UserRole.FUNCIONARIO,
            User.is_active.is_(True),
        )
    ).all()
    ids = list(funcionarios)
    if not ids:
        return None
    ts0, ts1 = _dia_bounds_sp(day_local)
    ranked: list[tuple[int, str]] = []
    for fid in ids:
        cnt = (
            db.scalar(
                select(func.count()).where(
                    Agendamento.funcionario_atribuido_id == fid,
                    Agendamento.inicio_at >= ts0,
                    Agendamento.inicio_at < ts1,
                    Agendamento.status != AgendamentoStatus.CANCELADO,
                )
            )
            or 0
        )
        ranked.append((int(cnt), str(fid)))
    ranked.sort(key=lambda x: x[0])
    return ranked[0][1]


def _usuario_mesmo_time_que_ag(user: User, ag: Agendamento) -> bool:
    """Admin global; funcionário só quando designado ao agendamento."""
    if user.role == UserRole.ADMIN:
        return True
    if user.role != UserRole.FUNCIONARIO:
        return False
    return ag.funcionario_atribuido_id == user.id


def _resolver_config_loja_admin(db: Session, admin_user_id: str) -> ConfigOperacionalLoja | None:
    return db.get(ConfigOperacionalLoja, admin_user_id)


def _valor_restante_pagamento_final(db: Session, ag: Agendamento) -> Decimal:
    tipo = db.get(TipoLavagem, ag.tipo_lavagem_id)
    if not tipo:
        raise HTTPException(status_code=400, detail="Tipo de lavagem inconsistente.")
    taxa_confirmada = (
        db.scalar(
            select(func.coalesce(func.sum(Pagamento.valor), 0)).where(
                Pagamento.agendamento_id == ag.id,
                Pagamento.tipo == PagamentoTipo.TAXA_AGENDAMENTO,
                Pagamento.status == PagamentoStatus.CONFIRMADO,
            )
        )
        or Decimal("0")
    )
    restante = Decimal(tipo.preco_base) - Decimal(taxa_confirmada)
    if restante < Decimal("0"):
        return Decimal("0")
    return restante


def _validar_transicao_status(atual: AgendamentoStatus, novo: AgendamentoStatus) -> None:
    if atual == novo:
        return
    permitidas: dict[AgendamentoStatus, set[AgendamentoStatus]] = {
        AgendamentoStatus.AGUARDANDO_PAGAMENTO: {AgendamentoStatus.CONFIRMADO, AgendamentoStatus.CANCELADO},
        AgendamentoStatus.CONFIRMADO: {AgendamentoStatus.EM_ANDAMENTO, AgendamentoStatus.CANCELADO},
        AgendamentoStatus.EM_ANDAMENTO: {AgendamentoStatus.AGUARDANDO_PAGAMENTO_FINAL},
        AgendamentoStatus.AGUARDANDO_PAGAMENTO_FINAL: {AgendamentoStatus.FINALIZADO},
        AgendamentoStatus.FINALIZADO: set(),
        AgendamentoStatus.CANCELADO: set(),
    }
    if novo not in permitidas.get(atual, set()):
        raise HTTPException(
            status_code=400,
            detail=f"Transicao invalida: {atual.value} -> {novo.value}. Pedido nao pode voltar etapa.",
        )


class LoginIn(BaseModel):
    email: str
    senha: str


class LoginOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user_id: str
    role: str
    cliente_id: str | None = None
    expira_em_minutos: int


class CadastroClienteIn(BaseModel):
    nome: str = Field(..., min_length=1, max_length=200)
    email: EmailStr
    senha: str = Field(..., min_length=4, max_length=72)
    cpf_cnpj: str | None = Field(None, max_length=32)
    telefone: str | None = Field(None, max_length=32)
    consentimento_termos: bool = True
    consentimento_notificacao: bool = True
    versao_termos: str | None = "v1.0"


class ClienteOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    user_id: str | None = None
    nome: str
    email: str | None
    telefone: str | None


class ClienteCreate(BaseModel):
    nome: str
    cpf_cnpj: str | None = None
    telefone: str | None = None
    email: EmailStr | None = None
    consentimento_termos: bool = True
    consentimento_termos_em: datetime | None = None
    versao_termos: str | None = "v1.0"
    consentimento_notificacao: bool = True
    consentimento_notificacao_em: datetime | None = None


class VeiculoIn(BaseModel):
    cliente_id: str
    placa: str | None = None
    modelo: str
    marca: str | None = None
    categoria: CategoriaVeiculo
    subcategoria: str | None = None
    ano: int | None = None
    ativo: bool = True

    @field_validator("placa", mode="before")
    @classmethod
    def _vv_placa(cls, v: Any) -> Any:
        if v is None or isinstance(v, str) and not str(v).strip():
            return None
        return _normalizar_validar_placa_br(str(v))


class VeiculoOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    cliente_id: str
    placa: str | None
    modelo: str
    categoria: CategoriaVeiculo


class TipoLavagemIn(BaseModel):
    nome: str
    descricao: str | None = None
    preco_base: Decimal = Field(gt=Decimal("0"))
    ativo: bool = True


class TipoLavagemOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    nome: str
    descricao: str | None
    preco_base: Decimal
    ativo: bool


class TipoLavagemUpdate(BaseModel):
    nome: str | None = None
    descricao: str | None = None
    preco_base: Decimal | None = Field(default=None, gt=Decimal("0"))
    ativo: bool | None = None


class AgendamentoCreate(BaseModel):
    cliente_id: str
    veiculo_id: str
    tipo_lavagem_id: str
    inicio_at: datetime
    fim_at: datetime
    baia_id: str | None = None
    status: AgendamentoStatus = AgendamentoStatus.AGUARDANDO_PAGAMENTO
    observacoes: str | None = None


class AgendamentoOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    cliente_id: str
    veiculo_id: str
    tipo_lavagem_id: str
    baia_id: str | None
    funcionario_atribuido_id: str | None = None
    inicio_at: datetime
    fim_at: datetime
    status: AgendamentoStatus


class PagamentoCreate(BaseModel):
    agendamento_id: str
    tipo: PagamentoTipo
    valor: Decimal | None = Field(default=None, gt=Decimal("0"))
    status: PagamentoStatus = PagamentoStatus.PENDENTE
    qr_code: str | None = None
    copia_cola: str | None = None
    transacao_externa_id: str | None = None
    payload_gateway: dict | None = None


class PagamentoOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    agendamento_id: str
    tipo: PagamentoTipo
    valor: Decimal
    status: PagamentoStatus


class StatusPatch(BaseModel):
    status: AgendamentoStatus
    auto_atribuir_funcionario: bool = True


class AgendamentoAtribuicaoIn(BaseModel):
    funcionario_user_id: str | None = None
    automatico: bool = False


class ConfigLojaPatch(BaseModel):
    horizonte_agenda_dias: int | None = Field(default=None, ge=1, le=90)
    intervalo_slot_minutos: int | None = Field(default=None, ge=5, le=180)


class SlotOut(BaseModel):
    inicio_at: datetime
    fim_at: datetime
    duracao_minutos: int
    baia_id: str | None = None
    baia_nome: str | None = None


class HorariosDisponiveisOut(BaseModel):
    tipo_lavagem_id: str
    categoria: CategoriaVeiculo
    subcategoria: str | None
    dias: int
    intervalo_entre_horarios_min: int
    duracao_estimada_minutos: int
    fonte_duracao: str
    slots: list[SlotOut]
    total_slots: int


class BaiaOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    nome: str
    ativo: bool


class BaiaCreate(BaseModel):
    nome: str = Field(..., min_length=1, max_length=120)


class BaiaUpdate(BaseModel):
    nome: str | None = Field(default=None, min_length=1, max_length=120)
    ativo: bool | None = None


class AgendaBloqueioIn(BaseModel):
    funcionario_user_id: str | None = None
    baia_id: str | None = None
    inicio_at: datetime
    fim_at: datetime
    observacao: str | None = Field(None, max_length=255)


class AgendaBloqueioOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    funcionario_user_id: str
    baia_id: str | None
    inicio_at: datetime
    fim_at: datetime
    observacao: str | None


class NotificacaoOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    titulo: str
    mensagem: str | None
    lida: bool
    criado_em: datetime


def _cliente_id_por_user(db: Session, user_id: str) -> str | None:
    cid = db.scalar(select(Cliente.id).where(Cliente.user_id == user_id))
    return str(cid) if cid else None


def _emit_token_response(db: Session, user: User) -> LoginOut:
    token = create_access_token(subject=user.id, claims={"role": user.role.value, "email": user.email})
    return LoginOut(
        access_token=token,
        user_id=user.id,
        role=user.role.value,
        cliente_id=_cliente_id_por_user(db, user.id),
        expira_em_minutos=int(JWT_EXPIRE_MINUTES),
    )


def _overlap(t0: datetime, t1: datetime, s: datetime, e: datetime) -> bool:
    return t0 < e and s < t1


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def obter_duracao_matriz(
    db: Session,
    *,
    tipo_lavagem_id: str,
    categoria: CategoriaVeiculo,
    subcategoria: str | None,
) -> tuple[int, str]:
    # 1) Match exato: tipo + categoria + subcategoria.
    if subcategoria:
        m = db.scalar(
            select(MatrizTempoServico).where(
                MatrizTempoServico.tipo_lavagem_id == tipo_lavagem_id,
                MatrizTempoServico.categoria_veiculo == categoria,
                MatrizTempoServico.subcategoria == subcategoria.strip(),
            )
        )
        if m:
            return m.duracao_minutos, f"matriz ({categoria.value}, sub:{subcategoria})"
    # 2) Match por categoria com subcategoria padrão (NULL).
    m2 = db.scalar(
        select(MatrizTempoServico).where(
            MatrizTempoServico.tipo_lavagem_id == tipo_lavagem_id,
            MatrizTempoServico.categoria_veiculo == categoria,
            MatrizTempoServico.subcategoria.is_(None),
        )
    )
    if m2:
        return m2.duracao_minutos, f"matriz ({categoria.value}, padrao)"
    # 3) Fallback do tipo: qualquer categoria com subcategoria padrão.
    m3 = db.scalar(
        select(MatrizTempoServico)
        .where(
            MatrizTempoServico.tipo_lavagem_id == tipo_lavagem_id,
            MatrizTempoServico.subcategoria.is_(None),
        )
        .order_by(MatrizTempoServico.duracao_minutos.asc())
    )
    if m3:
        cat_ref = m3.categoria_veiculo.value if isinstance(m3.categoria_veiculo, CategoriaVeiculo) else str(m3.categoria_veiculo)
        return m3.duracao_minutos, f"fallback tipo ({cat_ref}, padrao)"
    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail="Nao ha duracao na matriz para esta combinacao de servico/categoria/subcategoria.",
    )


def _segmentos_agendamentos_e_bloqueios(db: Session) -> list[tuple[datetime, datetime, str | None]]:
    segs: list[tuple[datetime, datetime, str | None]] = []
    aq = db.execute(
        select(Agendamento.inicio_at, Agendamento.fim_at, Agendamento.baia_id).where(
            Agendamento.status != AgendamentoStatus.CANCELADO
        )
    ).all()
    for row in aq:
        segs.append((row[0], row[1], row[2]))
    bq = db.execute(select(AgendaBloqueio.inicio_at, AgendaBloqueio.fim_at, AgendaBloqueio.baia_id)).all()
    for row in bq:
        segs.append((row[0], row[1], row[2]))
    return segs


def _conflito_na_baia(
    u0: datetime,
    u1: datetime,
    baia_id: str,
    segs: list[tuple[datetime, datetime, str | None]],
) -> bool:
    for s, e, bid in segs:
        if not _overlap(u0, u1, s, e):
            continue
        if bid is None:
            return True
        if bid == baia_id:
            return True
    return False


def _conflito_global(u0: datetime, u1: datetime, segs: list[tuple[datetime, datetime, str | None]]) -> bool:
    return any(_overlap(u0, u1, s, e) for s, e, _ in segs)


def _start_minutos_do_dia(interval_min: int, duracao_minutos: int) -> list[int]:
    out: list[int] = []
    ms = 8 * 60
    while ms + duracao_minutos <= 18 * 60:
        out.append(ms)
        ms += interval_min
    return out


def _minutos_para_local_na_data(day_local: date, minutos_do_dia: int) -> datetime:
    hh, mm = divmod(minutos_do_dia, 60)
    return datetime.combine(day_local, time(hh, mm), tzinfo=AGENDA_TZ)


def _primeira_baia_livre(
    u0: datetime, u1: datetime, baias: list[Baia], segs: list[tuple[datetime, datetime, str | None]]
) -> Baia | None:
    for b in baias:
        if _conflito_na_baia(u0, u1, b.id, segs):
            continue
        return b
    return None


def _staff_users(db: Session) -> list[User]:
    rows = db.scalars(select(User).where(User.is_active.is_(True), User.role.in_([UserRole.ADMIN, UserRole.FUNCIONARIO]))).all()
    return list(rows)


def _notificar_staff_novo_agendamento(db: Session, ag_id: str) -> None:
    titulo = "Novo agendamento"
    msg = f"Agendamento {ag_id[:8]} aguardando triagem ou pagamento."
    for u in _staff_users(db):
        db.add(Notificacao(user_id=u.id, titulo=titulo, mensagem=msg))


@router.post("/auth/login", response_model=LoginOut)
def login(payload: LoginIn, db: DbSession) -> LoginOut:
    email_norm = payload.email.strip().lower()
    user = db.scalar(select(User).where(func.lower(User.email) == email_norm))
    if user is None or not user.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Credenciais invalidas.")
    if not verify_password(payload.senha, user.senha_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Credenciais invalidas.")
    return _emit_token_response(db, user)


@router.post("/auth/cadastro", response_model=LoginOut, status_code=status.HTTP_201_CREATED)
def cadastro_cliente(payload: CadastroClienteIn, db: DbSession) -> LoginOut:
    email_norm = str(payload.email).strip().lower()
    if db.scalar(select(User).where(func.lower(User.email) == email_norm)):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Email ja cadastrado.")

    now = datetime.now(timezone.utc)
    user = User(
        email=email_norm,
        senha_hash=hash_password(payload.senha),
        role=UserRole.CLIENTE,
        is_active=True,
    )
    db.add(user)
    db.flush()

    cliente = Cliente(
        user_id=user.id,
        nome=payload.nome.strip(),
        cpf_cnpj=payload.cpf_cnpj,
        telefone=payload.telefone,
        email=email_norm,
        consentimento_termos=payload.consentimento_termos,
        consentimento_termos_em=now if payload.consentimento_termos else None,
        versao_termos=payload.versao_termos,
        consentimento_notificacao=payload.consentimento_notificacao,
        consentimento_notificacao_em=now if payload.consentimento_notificacao else None,
    )
    db.add(cliente)
    db.commit()
    db.refresh(user)

    user = db.scalar(select(User).where(User.id == user.id))
    assert user is not None
    return _emit_token_response(db, user)


@router.post("/clientes", response_model=ClienteOut, status_code=status.HTTP_201_CREATED)
def criar_cliente(payload: ClienteCreate, _: StaffUser, db: DbSession) -> ClienteOut:
    now = datetime.now(timezone.utc)
    termos_em = payload.consentimento_termos_em or (now if payload.consentimento_termos else None)
    not_em = payload.consentimento_notificacao_em or (now if payload.consentimento_notificacao else None)
    c = Cliente(
        nome=payload.nome,
        cpf_cnpj=payload.cpf_cnpj,
        telefone=payload.telefone,
        email=str(payload.email) if payload.email else None,
        consentimento_termos=payload.consentimento_termos,
        consentimento_termos_em=termos_em,
        versao_termos=payload.versao_termos,
        consentimento_notificacao=payload.consentimento_notificacao,
        consentimento_notificacao_em=not_em,
    )
    db.add(c)
    db.commit()
    db.refresh(c)
    return ClienteOut.model_validate(c)


@router.get("/clientes", response_model=list[ClienteOut])
def listar_clientes(_: StaffUser, db: DbSession) -> list[ClienteOut]:
    rows = db.scalars(select(Cliente).where(Cliente.anonimizado_em.is_(None)).order_by(Cliente.nome)).all()
    return [ClienteOut.model_validate(r) for r in rows]


@router.get("/clientes/me", response_model=ClienteOut)
def meu_cliente(user: AuthUser, db: DbSession, cid: ClienteScope) -> ClienteOut:
    c = db.get(Cliente, cid)
    if not c:
        raise HTTPException(status_code=404, detail="Cliente nao encontrado.")
    return ClienteOut.model_validate(c)


@router.post("/veiculos", response_model=VeiculoOut, status_code=status.HTTP_201_CREATED)
def criar_veiculo(payload: VeiculoIn, user: AuthUser, db: DbSession) -> VeiculoOut:
    if user.role == UserRole.CLIENTE:
        require_cliente_escopo(payload.cliente_id, user, db)
    elif user.role not in (UserRole.ADMIN, UserRole.FUNCIONARIO):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Sem permissao.")
    existe = db.get(Cliente, payload.cliente_id)
    if not existe:
        raise HTTPException(status_code=404, detail="Cliente invalido.")

    ve = Veiculo(
        cliente_id=payload.cliente_id,
        placa=payload.placa,
        modelo=payload.modelo.strip(),
        marca=payload.marca,
        categoria=payload.categoria,
        subcategoria=payload.subcategoria.strip() if payload.subcategoria else None,
        ano=payload.ano,
        ativo=payload.ativo,
    )
    db.add(ve)
    db.commit()
    db.refresh(ve)
    return VeiculoOut.model_validate(ve)


@router.get("/veiculos", response_model=list[VeiculoOut])
def listar_veiculos(
    user: AuthUser,
    db: DbSession,
    cliente_id: str | None = None,
) -> list[VeiculoOut]:
    if user.role == UserRole.CLIENTE:
        cid = cliente_id_escopo(user, db)
        stmt = select(Veiculo).where(Veiculo.cliente_id == cid, Veiculo.ativo.is_(True))
        rows = db.scalars(stmt).all()
        return [VeiculoOut.model_validate(r) for r in rows]

    target = cliente_id
    stmt = select(Veiculo)
    if target:
        stmt = stmt.where(Veiculo.cliente_id == target)
    rows = db.scalars(stmt).all()
    return [VeiculoOut.model_validate(r) for r in rows]


def _tipo_ativo_para_leitura(t: TipoLavagem) -> bool:
    return bool(t.ativo)


@router.get("/tipos-lavagem", response_model=list[TipoLavagemOut])
def tipos_leitura(
    user: AuthUser,
    db: DbSession,
    incluir_inativos: Annotated[bool, Query()] = False,
) -> list[TipoLavagemOut]:
    if incluir_inativos and user.role != UserRole.ADMIN:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Somente admin pode listar tipos inativos.")
    stmt = select(TipoLavagem).order_by(TipoLavagem.nome)
    if user.role == UserRole.CLIENTE or not incluir_inativos:
        stmt = stmt.where(TipoLavagem.ativo.is_(True))
    rows = db.scalars(stmt).all()
    return [TipoLavagemOut.model_validate(r) for r in rows]


@router.post("/tipos-lavagem", response_model=TipoLavagemOut, status_code=status.HTTP_201_CREATED)
def criar_tipo(payload: TipoLavagemIn, _: AdminUser, db: DbSession) -> TipoLavagemOut:
    t = TipoLavagem(
        nome=payload.nome.strip(),
        descricao=payload.descricao,
        preco_base=payload.preco_base,
        ativo=payload.ativo,
    )
    db.add(t)
    db.commit()
    db.refresh(t)
    return TipoLavagemOut.model_validate(t)


@router.patch("/tipos-lavagem/{tipo_id}", response_model=TipoLavagemOut)
def atualizar_tipo(
    tipo_id: str,
    payload: TipoLavagemUpdate,
    _: AdminUser,
    db: DbSession,
) -> TipoLavagemOut:
    t = db.get(TipoLavagem, tipo_id)
    if not t:
        raise HTTPException(status_code=404, detail="Tipo nao encontrado.")
    data = payload.model_dump(exclude_unset=True)
    for k, v in data.items():
        setattr(t, k, v)
    db.commit()
    db.refresh(t)
    return TipoLavagemOut.model_validate(t)


@router.get("/baias", response_model=list[BaiaOut])
def listar_baias(_: StaffUser, db: DbSession) -> list[BaiaOut]:
    rows = db.scalars(select(Baia).order_by(Baia.nome)).all()
    return [BaiaOut.model_validate(r) for r in rows]


@router.post("/baias", response_model=BaiaOut, status_code=status.HTTP_201_CREATED)
def criar_baia(payload: BaiaCreate, _: AdminUser, db: DbSession) -> BaiaOut:
    b = Baia(nome=payload.nome.strip(), ativo=True)
    db.add(b)
    db.commit()
    db.refresh(b)
    return BaiaOut.model_validate(b)


@router.patch("/baias/{baia_id}", response_model=BaiaOut)
def atualizar_baia(baia_id: str, payload: BaiaUpdate, _: AdminUser, db: DbSession) -> BaiaOut:
    b = db.get(Baia, baia_id)
    if not b:
        raise HTTPException(status_code=404, detail="Baia nao encontrada.")
    data = payload.model_dump(exclude_unset=True)
    for k, v in data.items():
        if k == "nome" and isinstance(v, str):
            setattr(b, k, v.strip())
        else:
            setattr(b, k, v)
    db.commit()
    db.refresh(b)
    return BaiaOut.model_validate(b)


@router.get("/agenda/bloqueios", response_model=list[AgendaBloqueioOut])
def listar_bloqueios(_: StaffUser, db: DbSession) -> list[AgendaBloqueioOut]:
    rows = db.scalars(select(AgendaBloqueio).order_by(AgendaBloqueio.inicio_at.desc())).all()
    return [AgendaBloqueioOut.model_validate(r) for r in rows]


@router.post("/agenda/bloqueios", response_model=AgendaBloqueioOut, status_code=status.HTTP_201_CREATED)
def criar_bloqueio(payload: AgendaBloqueioIn, user: StaffUser, db: DbSession) -> AgendaBloqueioOut:
    fid = payload.funcionario_user_id or user.id
    if user.role == UserRole.FUNCIONARIO and fid != user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Somente pode bloquear em seu usuario.")
    alvo = db.get(User, fid)
    if not alvo or not alvo.is_active:
        raise HTTPException(status_code=400, detail="Funcionario invalido.")

    blk = AgendaBloqueio(
        id=str(uuid4()),
        funcionario_user_id=fid,
        baia_id=payload.baia_id,
        inicio_at=payload.inicio_at,
        fim_at=payload.fim_at,
        observacao=payload.observacao,
    )
    db.add(blk)
    db.commit()
    db.refresh(blk)
    return AgendaBloqueioOut.model_validate(blk)


@router.get("/notificacoes", response_model=list[NotificacaoOut])
def minhas_notificacoes(user: AuthUser, db: DbSession) -> list[NotificacaoOut]:
    stmt = (
        select(Notificacao).where(Notificacao.user_id == user.id).order_by(Notificacao.criado_em.desc()).limit(80)
    )
    rows = db.scalars(stmt).all()
    return [NotificacaoOut.model_validate(r) for r in rows]


@router.patch("/notificacoes/{notif_id}", response_model=NotificacaoOut)
def marcar_notificacao_lida(notif_id: str, user: AuthUser, db: DbSession, lida: bool = True) -> NotificacaoOut:
    n = db.scalar(select(Notificacao).where(Notificacao.id == notif_id, Notificacao.user_id == user.id))
    if not n:
        raise HTTPException(status_code=404, detail="Notificacao nao encontrada.")
    n.lida = lida
    db.commit()
    db.refresh(n)
    return NotificacaoOut.model_validate(n)


@router.get("/relatorios/servicos")
def relatorio_servicos_mes(_: StaffUser, db: DbSession, mes: Annotated[str, Query(description="AAAA-MM")]) -> dict[str, Any]:
    # mes YYYY-MM
    try:
        y, mo = mes.split("-", 1)
        start = datetime(int(y), int(mo), 1, tzinfo=timezone.utc)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Use mes=YYYY-MM") from exc
    if mo == "12":
        end = datetime(int(y) + 1, 1, 1, tzinfo=timezone.utc)
    else:
        end = datetime(int(y), int(mo) + 1, 1, tzinfo=timezone.utc)

    rows = db.execute(
        select(TipoLavagem.nome, func.count()).join(Agendamento, Agendamento.tipo_lavagem_id == TipoLavagem.id).where(
            Agendamento.inicio_at >= start, Agendamento.inicio_at < end
        ).group_by(TipoLavagem.nome)
    ).all()

    return {"mes_ref": mes, "por_servico_nome": {nome: cnt for nome, cnt in rows}}


@router.get("/caixa/fila", response_model=list[dict[str, Any]])
def fila_caixa(_: StaffUser, db: DbSession) -> list[dict[str, Any]]:
    stmt = (
        select(Agendamento, Cliente.nome.label("nome_cliente"), TipoLavagem.nome.label("tipo_nome"))
        .join(Cliente, Cliente.id == Agendamento.cliente_id)
        .join(TipoLavagem, TipoLavagem.id == Agendamento.tipo_lavagem_id)
        .where(
            Agendamento.status.in_(
                (
                    AgendamentoStatus.AGUARDANDO_PAGAMENTO_FINAL,
                    AgendamentoStatus.CONFIRMADO,
                    AgendamentoStatus.EM_ANDAMENTO,
                )
            )
        )
        .order_by(Agendamento.inicio_at)
    )
    out: list[dict[str, Any]] = []
    for ag, cliente_nome, tipo_nome in db.execute(stmt).all():
        pg = db.scalar(
            select(Pagamento).where(
                Pagamento.agendamento_id == ag.id,
                Pagamento.tipo == PagamentoTipo.PAGAMENTO_FINAL,
                Pagamento.status == PagamentoStatus.PENDENTE,
            )
        )
        pendente_pix = pg is not None or ag.status == AgendamentoStatus.AGUARDANDO_PAGAMENTO_FINAL
        out.append(
            {
                "agendamento_id": ag.id,
                "status": ag.status.value,
                "inicio_at": ag.inicio_at.isoformat(),
                "cliente": cliente_nome,
                "servico": tipo_nome,
                "pendencia_pagamento_final": pendente_pix,
            }
        )
    return out


@router.get("/agendamentos/horarios-disponiveis", response_model=HorariosDisponiveisOut)
def horarios_disponiveis(
    user: AuthUser,
    db: DbSession,
    tipo_lavagem_id: str,
    categoria: CategoriaVeiculo,
    subcategoria: str | None = None,
    dias: Annotated[int, Query(ge=1, le=30)] = 7,
    intervalo_entre_horarios_min: Annotated[int, Query(ge=5, le=180)] = 15,
) -> HorariosDisponiveisOut:
    if user.role not in (UserRole.CLIENTE, UserRole.ADMIN, UserRole.FUNCIONARIO):
        raise HTTPException(status_code=403, detail="Sem permissao.")

    dur, fonte = obter_duracao_matriz(
        db, tipo_lavagem_id=tipo_lavagem_id, categoria=categoria, subcategoria=subcategoria
    )
    tipo = db.get(TipoLavagem, tipo_lavagem_id)
    if not tipo or not tipo.ativo:
        raise HTTPException(status_code=400, detail="Tipo de lavagem invalido ou inativo.")

    segs = _segmentos_agendamentos_e_bloqueios(db)
    baias = db.scalars(select(Baia).where(Baia.ativo.is_(True)).order_by(Baia.nome)).all()
    slots_out: list[SlotOut] = []
    today = datetime.now(AGENDA_TZ).date()

    starts = _start_minutos_do_dia(intervalo_entre_horarios_min, dur)
    for d in range(dias):
        day = today + timedelta(days=d)
        for ms in starts:
            ls = _minutos_para_local_na_data(day, ms)
            u0 = ls.astimezone(timezone.utc)
            u1 = u0 + timedelta(minutes=dur)

            if baias:
                b_livre = _primeira_baia_livre(u0, u1, baias, segs)
                if b_livre:
                    slots_out.append(
                        SlotOut(
                            inicio_at=u0,
                            fim_at=u1,
                            duracao_minutos=dur,
                            baia_id=b_livre.id,
                            baia_nome=b_livre.nome,
                        )
                    )
            else:
                if not _conflito_global(u0, u1, segs):
                    slots_out.append(SlotOut(inicio_at=u0, fim_at=u1, duracao_minutos=dur, baia_id=None, baia_nome=None))

    return HorariosDisponiveisOut(
        tipo_lavagem_id=tipo_lavagem_id,
        categoria=categoria,
        subcategoria=subcategoria.strip() if subcategoria else None,
        dias=dias,
        intervalo_entre_horarios_min=intervalo_entre_horarios_min,
        duracao_estimada_minutos=dur,
        fonte_duracao=fonte,
        slots=slots_out,
        total_slots=len(slots_out),
    )


def _ensure_veiculo_do_cliente(db: Session, *, cliente_id: str, veiculo_id: str) -> Veiculo:
    ve = db.get(Veiculo, veiculo_id)
    if not ve or ve.cliente_id != cliente_id:
        raise HTTPException(status_code=400, detail="Veiculo invalido ou nao pertence ao cliente.")
    return ve


@router.post("/agendamentos", response_model=AgendamentoOut, status_code=status.HTTP_201_CREATED)
def criar_agendamento(payload: AgendamentoCreate, user: AuthUser, db: DbSession) -> AgendamentoOut:
    if user.role == UserRole.CLIENTE:
        esperado = cliente_id_escopo(user, db)
        require_cliente_escopo(payload.cliente_id, user, db)
        cliente_alvo = esperado
    elif user.role in (UserRole.ADMIN, UserRole.FUNCIONARIO):
        cliente_alvo = payload.cliente_id
        existe_c = db.get(Cliente, cliente_alvo)
        if not existe_c:
            raise HTTPException(status_code=400, detail="Cliente invalido.")
    else:
        raise HTTPException(status_code=403, detail="Sem permissao.")

    _ensure_veiculo_do_cliente(db, cliente_id=cliente_alvo, veiculo_id=payload.veiculo_id)

    tipo_row = db.get(TipoLavagem, payload.tipo_lavagem_id)
    if not tipo_row or not tipo_row.ativo:
        raise HTTPException(status_code=400, detail="Servico invalido.")

    ve = db.get(Veiculo, payload.veiculo_id)
    assert ve is not None
    dur_expect, _ = obter_duracao_matriz(
        db,
        tipo_lavagem_id=payload.tipo_lavagem_id,
        categoria=ve.categoria,
        subcategoria=ve.subcategoria,
    )
    tol = timedelta(seconds=90)
    dur_real = _as_utc(payload.fim_at) - _as_utc(payload.inicio_at)
    if abs(dur_real - timedelta(minutes=dur_expect)) > tol:
        raise HTTPException(
            status_code=400,
            detail=f"Duracao incompativeis com matriz ({dur_expect} min).",
        )

    u0 = _as_utc(payload.inicio_at)
    u1 = _as_utc(payload.fim_at)

    segs = _segmentos_agendamentos_e_bloqueios(db)
    baias_ativas = db.scalars(select(Baia).where(Baia.ativo.is_(True))).all()
    baia_efetiva: str | None
    if baias_ativas:
        if not payload.baia_id:
            raise HTTPException(status_code=400, detail="Informe baia_id (consulte horarios disponiveis).")
        bchk = db.get(Baia, payload.baia_id)
        if not bchk or not bchk.ativo:
            raise HTTPException(status_code=400, detail="Baia invalida.")
        baia_efetiva = payload.baia_id
        if _conflito_na_baia(u0, u1, baia_efetiva, segs):
            raise HTTPException(status_code=409, detail="Horario ocupado nesta baia; busque disponibilidade novamente.")
    else:
        baia_efetiva = None
        if _conflito_global(u0, u1, segs):
            raise HTTPException(status_code=409, detail="Horario ocupado.")

    ag = Agendamento(
        cliente_id=cliente_alvo,
        veiculo_id=payload.veiculo_id,
        tipo_lavagem_id=payload.tipo_lavagem_id,
        baia_id=baia_efetiva,
        inicio_at=u0,
        fim_at=u1,
        status=payload.status,
        observacoes=payload.observacoes,
    )
    db.add(ag)
    db.flush()

    _notificar_staff_novo_agendamento(db, ag.id)
    db.commit()
    db.refresh(ag)

    return AgendamentoOut.model_validate(ag)


@router.get("/agendamentos", response_model=list[AgendamentoOut])
def listar_ag(user: AuthUser, db: DbSession, cliente_id: str | None = None) -> list[AgendamentoOut]:
    stmt = select(Agendamento)
    if user.role == UserRole.CLIENTE:
        cid = cliente_id_escopo(user, db)
        if cliente_id and cliente_id != cid:
            raise HTTPException(status_code=403, detail="Escopo incorreto.")
        stmt = stmt.where(Agendamento.cliente_id == cid).order_by(Agendamento.inicio_at.desc())
    elif user.role == UserRole.FUNCIONARIO:
        stmt = stmt.where(Agendamento.funcionario_atribuido_id == user.id).order_by(Agendamento.inicio_at.desc())
        if cliente_id:
            stmt = stmt.where(Agendamento.cliente_id == cliente_id)
    else:
        if cliente_id:
            stmt = stmt.where(Agendamento.cliente_id == cliente_id)
        stmt = stmt.order_by(Agendamento.inicio_at.desc())

    rows = db.scalars(stmt).all()
    return [AgendamentoOut.model_validate(r) for r in rows]


class PainelLinha(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    cliente_id: str
    cliente_nome: str
    cliente_telefone: str | None = None
    status: AgendamentoStatus
    servico: str
    placa: str | None
    veiculo_modelo: str | None = None
    veiculo_marca: str | None = None
    inicio_at: datetime
    baia_id: str | None = None
    baia_nome: str | None = None
    funcionario_atribuido_id: str | None = None
    funcionario_email: str | None = None
    funcionario_nome: str | None = None


@router.get("/agendamentos/painel", response_model=list[PainelLinha])
def painel_agendas(
    user: AuthUser,
    db: DbSession,
    cliente_id: Annotated[str | None, Query()] = None,
) -> list[PainelLinha]:
    Fu = aliased(User)
    CliFu = aliased(Cliente)
    stmt_base = (
        select(
            Agendamento,
            Cliente.nome.label("nome_c"),
            Cliente.telefone.label("tel_c"),
            Veiculo.placa.label("plc"),
            Veiculo.modelo.label("vm"),
            Veiculo.marca.label("vma"),
            TipoLavagem.nome.label("tl"),
            Baia.nome.label("bn"),
            Fu.email.label("fu_email"),
            func.coalesce(CliFu.nome, func.split_part(Fu.email, "@", 1)).label("fu_nome"),
        )
        .join(Cliente, Cliente.id == Agendamento.cliente_id)
        .join(Veiculo, Veiculo.id == Agendamento.veiculo_id)
        .join(TipoLavagem, TipoLavagem.id == Agendamento.tipo_lavagem_id)
        .outerjoin(Baia, Baia.id == Agendamento.baia_id)
        .outerjoin(Fu, Fu.id == Agendamento.funcionario_atribuido_id)
        .outerjoin(CliFu, CliFu.user_id == Fu.id)
        .where(Cliente.anonimizado_em.is_(None))
        .order_by(Agendamento.inicio_at.asc())
    )

    if user.role == UserRole.CLIENTE:
        cid_esperado = cliente_id_escopo(user, db)
        if cliente_id and cliente_id != cid_esperado:
            raise HTTPException(status_code=403, detail="Nao pode ver agenda de outros clientes.")
        stmt_final = stmt_base.where(Agendamento.cliente_id == cid_esperado)
    elif user.role == UserRole.FUNCIONARIO:
        stmt_final = stmt_base.where(Agendamento.funcionario_atribuido_id == user.id)
        if cliente_id:
            stmt_final = stmt_final.where(Agendamento.cliente_id == cliente_id)
    else:
        stmt_final = stmt_base
        if cliente_id:
            stmt_final = stmt_final.where(Agendamento.cliente_id == cliente_id)

    out: list[PainelLinha] = []
    for row in db.execute(stmt_final).all():
        ag, nome_c, tel_c, plc, vm, vma, tl, bn, fu_email, fu_nome = row
        out.append(
            PainelLinha(
                id=ag.id,
                cliente_id=ag.cliente_id,
                cliente_nome=nome_c,
                cliente_telefone=tel_c,
                status=ag.status,
                servico=tl,
                placa=plc,
                veiculo_modelo=vm,
                veiculo_marca=vma,
                inicio_at=ag.inicio_at,
                baia_id=ag.baia_id,
                baia_nome=bn,
                funcionario_atribuido_id=ag.funcionario_atribuido_id,
                funcionario_email=fu_email,
                funcionario_nome=fu_nome,
            )
        )
    return out


@router.patch("/agendamentos/{ag_id}/status", response_model=AgendamentoOut)
def patch_status(
    ag_id: str,
    payload: StatusPatch,
    user: StaffUser,
    db: DbSession,
) -> AgendamentoOut:
    ag = db.get(Agendamento, ag_id)
    if not ag:
        raise HTTPException(status_code=404, detail="Agendamento nao encontrado.")
    _validar_transicao_status(ag.status, payload.status)
    if user.role == UserRole.FUNCIONARIO and ag.funcionario_atribuido_id != user.id:
        raise HTTPException(status_code=403, detail="Somente responsavel pela demanda pode alterar.")

    dia_ag = ag.inicio_at.astimezone(AGENDA_TZ).date()
    if (
        user.role == UserRole.ADMIN
        and payload.status == AgendamentoStatus.CONFIRMADO
        and payload.auto_atribuir_funcionario
        and ag.funcionario_atribuido_id is None
    ):
        escolha = _pick_funcionario_menos_carregado_hoje(db, admin_user_id=user.id, day_local=dia_ag)
        if escolha:
            ag.funcionario_atribuido_id = escolha

    ag.status = payload.status
    db.commit()
    db.refresh(ag)
    return AgendamentoOut.model_validate(ag)


@router.patch("/agendamentos/{ag_id}/atribuicao", response_model=AgendamentoOut)
def atribuir_demanda(
    ag_id: str,
    payload: AgendamentoAtribuicaoIn,
    user_admin: AdminUser,
    db: DbSession,
) -> AgendamentoOut:
    """Dono redefine responsável ou pede distribuição automática (mesma regra de carga do dia da reserva)."""
    ag = db.get(Agendamento, ag_id)
    if not ag:
        raise HTTPException(status_code=404, detail="Agendamento nao encontrado.")
    dia_ag = ag.inicio_at.astimezone(AGENDA_TZ).date()
    if payload.automatico:
        cand = _pick_funcionario_menos_carregado_hoje(db, admin_user_id=user_admin.id, day_local=dia_ag)
        ag.funcionario_atribuido_id = cand
    elif payload.funcionario_user_id:
        cand = payload.funcionario_user_id
        alvo = db.get(User, cand)
        if (
            not alvo
            or alvo.role != UserRole.FUNCIONARIO
            or alvo.supervisor_admin_id != user_admin.id
            or not alvo.is_active
        ):
            raise HTTPException(status_code=400, detail="Funcionario invalido ou de outra equipe.")
        ag.funcionario_atribuido_id = cand
    else:
        ag.funcionario_atribuido_id = None
    db.commit()
    db.refresh(ag)
    return AgendamentoOut.model_validate(ag)


@router.post("/agendamentos/{ag_id}/concluir-lavagem", response_model=AgendamentoOut)
def concluir_lavagem(ag_id: str, user: StaffUser, db: DbSession) -> AgendamentoOut:
    """Após trabalho físico: aguardar pagamento final (valor do tipo de lavagem); R$10 era só taxa de reserva."""
    ag = db.get(Agendamento, ag_id)
    if not ag:
        raise HTTPException(status_code=404, detail="Agendamento nao encontrado.")
    if not _usuario_mesmo_time_que_ag(user, ag):
        raise HTTPException(status_code=403, detail="Sem permissao.")
    if ag.status != AgendamentoStatus.EM_ANDAMENTO:
        raise HTTPException(status_code=400, detail="Só em fluxo ate sair de em_andamento.")
    restante = _valor_restante_pagamento_final(db, ag)

    pend = db.scalar(
        select(Pagamento).where(
            Pagamento.agendamento_id == ag.id,
            Pagamento.tipo == PagamentoTipo.PAGAMENTO_FINAL,
            Pagamento.status == PagamentoStatus.PENDENTE,
        )
    )
    if restante <= Decimal("0"):
        ag.status = AgendamentoStatus.FINALIZADO
        db.commit()
        db.refresh(ag)
        return AgendamentoOut.model_validate(ag)
    if pend:
        pend.valor = restante
    else:
        db.add(
            Pagamento(
                agendamento_id=ag.id,
                tipo=PagamentoTipo.PAGAMENTO_FINAL,
                valor=restante,
                status=PagamentoStatus.PENDENTE,
            )
        )
    ag.status = AgendamentoStatus.AGUARDANDO_PAGAMENTO_FINAL
    db.commit()
    db.refresh(ag)
    return AgendamentoOut.model_validate(ag)


class FuncionarioResumo(BaseModel):
    id: str
    email: str
    nome_exibicao: str


@router.get("/admin/equipe/funcionarios", response_model=list[FuncionarioResumo])
def listar_equipe_demonstracao(admin: AdminUser, db: DbSession) -> list[FuncionarioResumo]:
    rows = db.scalars(
        select(User).where(User.supervisor_admin_id == admin.id, User.role == UserRole.FUNCIONARIO, User.is_active.is_(True))
    ).all()
    return [
        FuncionarioResumo(
            id=u.id,
            email=u.email,
            nome_exibicao=_funcionario_label_sessao(db, u.id, u.email),
        )
        for u in rows
    ]


@router.get("/config-loja", response_model=dict[str, Any])
def ler_config_loja(user: StaffUser, db: DbSession) -> dict[str, Any]:
    admin_key = user.id if user.role == UserRole.ADMIN else user.supervisor_admin_id
    if not admin_key:
        raise HTTPException(status_code=400, detail="Funcionario sem vinculo de equipe.")

    cfg = db.get(ConfigOperacionalLoja, admin_key)
    if not cfg:
        return {
            "admin_user_id": admin_key,
            "horizonte_agenda_dias": 14,
            "intervalo_slot_minutos": 15,
            "baias_ativas": db.scalar(select(func.count()).select_from(Baia).where(Baia.ativo.is_(True))) or 0,
        }
    baias = db.scalar(select(func.count()).select_from(Baia).where(Baia.ativo.is_(True))) or 0
    return {
        "admin_user_id": cfg.admin_user_id,
        "horizonte_agenda_dias": cfg.horizonte_agenda_dias,
        "intervalo_slot_minutos": cfg.intervalo_slot_minutos,
        "baias_ativas": baias,
    }


@router.patch("/config-loja", response_model=dict[str, Any])
def salvar_config_loja(admin: AdminUser, db: DbSession, payload: ConfigLojaPatch) -> dict[str, Any]:
    cfg = db.get(ConfigOperacionalLoja, admin.id)
    if not cfg:
        cfg = ConfigOperacionalLoja(admin_user_id=admin.id)
        db.add(cfg)
        db.flush()
    data = payload.model_dump(exclude_unset=True)
    for k, v in data.items():
        setattr(cfg, k, v)
    db.commit()
    db.refresh(cfg)
    baias = db.scalar(select(func.count()).select_from(Baia).where(Baia.ativo.is_(True))) or 0
    return {
        "admin_user_id": cfg.admin_user_id,
        "horizonte_agenda_dias": cfg.horizonte_agenda_dias,
        "intervalo_slot_minutos": cfg.intervalo_slot_minutos,
        "baias_ativas": baias,
    }


def _cards_kanban_dia(db: Session, *, funcionario_id: str | None, day_local: date) -> list[PainelLinha]:
    ts0, ts1 = _dia_bounds_sp(day_local)
    Fu = aliased(User)
    CliFu = aliased(Cliente)
    stmt = (
        select(
            Agendamento,
            Cliente.nome.label("nome_c"),
            Cliente.telefone.label("tel_c"),
            Veiculo.placa.label("plc"),
            Veiculo.modelo.label("vm"),
            Veiculo.marca.label("vma"),
            TipoLavagem.nome.label("tl"),
            Baia.nome.label("bn"),
            Fu.email.label("fu_email"),
            func.coalesce(CliFu.nome, func.split_part(Fu.email, "@", 1)).label("fu_nome"),
        )
        .join(Cliente, Cliente.id == Agendamento.cliente_id)
        .join(Veiculo, Veiculo.id == Agendamento.veiculo_id)
        .join(TipoLavagem, TipoLavagem.id == Agendamento.tipo_lavagem_id)
        .outerjoin(Baia, Baia.id == Agendamento.baia_id)
        .outerjoin(Fu, Fu.id == Agendamento.funcionario_atribuido_id)
        .outerjoin(CliFu, CliFu.user_id == Fu.id)
        .where(Cliente.anonimizado_em.is_(None))
        .where(Agendamento.inicio_at >= ts0)
        .where(Agendamento.inicio_at < ts1)
        .where(Agendamento.status.not_in((AgendamentoStatus.CANCELADO, AgendamentoStatus.FINALIZADO)))
        .order_by(Agendamento.inicio_at.asc())
    )
    if funcionario_id:
        stmt = stmt.where(Agendamento.funcionario_atribuido_id == funcionario_id)
    rows = db.execute(stmt).all()
    out: list[PainelLinha] = []
    for ag, nome_c, tel_c, plc, vm, vma, tl, bn, fu_email, fu_nome in rows:
        out.append(
            PainelLinha(
                id=ag.id,
                cliente_id=ag.cliente_id,
                cliente_nome=nome_c,
                cliente_telefone=tel_c,
                status=ag.status,
                servico=tl,
                placa=plc,
                veiculo_modelo=vm,
                veiculo_marca=vma,
                inicio_at=ag.inicio_at,
                baia_id=ag.baia_id,
                baia_nome=bn,
                funcionario_atribuido_id=ag.funcionario_atribuido_id,
                funcionario_email=fu_email,
                funcionario_nome=fu_nome,
            )
        )
    return out


@router.get("/funcionario/me/kanban")
def kanban_meu_dia(
    user: StaffUser,
    db: DbSession,
    dia_iso: Annotated[str | None, Query(description="AAAA-MM-DD, padrao hoje Sao Paulo")] = None,
    usuario_id_alvo: Annotated[str | None, Query(description="somente admin: ver dia de um funcionario")] = None,
) -> dict[str, Any]:
    if dia_iso:
        try:
            y, m, dd = dia_iso.split("-", 2)
            day_local = date(int(y), int(m), int(dd))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Use dia_iso=YYYY-MM-DD") from exc
    elif KANBAN_DEFAULT_DIA_ISO:
        y, m, dd = KANBAN_DEFAULT_DIA_ISO.split("-", 2)
        day_local = date(int(y), int(m), int(dd))
    else:
        day_local = datetime.now(AGENDA_TZ).date()

    if user.role == UserRole.ADMIN:
        if not usuario_id_alvo:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Administrador deve passar usuario_id_alvo (id do funcionario) ou usar GET /api/admin/kanban-equipe.",
            )
        cand = db.get(User, usuario_id_alvo)
        if not cand or cand.supervisor_admin_id != user.id or cand.role != UserRole.FUNCIONARIO:
            raise HTTPException(status_code=400, detail="Funcionario invalido.")
        fid = usuario_id_alvo
    else:
        if usuario_id_alvo:
            raise HTTPException(status_code=403, detail="Somente administrador pode filtrar outro funcionario.")
        fid = user.id

    cards = _cards_kanban_dia(db, funcionario_id=fid, day_local=day_local)

    agrupamento: dict[str, list[PainelLinha]] = {
        "confirmado_em_fila": [],
        "em_andamento": [],
        "aguardando_pagamento_final": [],
        "outros_em_aberto": [],
    }
    for c in cards:
        if c.status == AgendamentoStatus.CONFIRMADO:
            agrupamento["confirmado_em_fila"].append(c)
        elif c.status == AgendamentoStatus.EM_ANDAMENTO:
            agrupamento["em_andamento"].append(c)
        elif c.status == AgendamentoStatus.AGUARDANDO_PAGAMENTO_FINAL:
            agrupamento["aguardando_pagamento_final"].append(c)
        else:
            agrupamento["outros_em_aberto"].append(c)

    serial = {}
    for k, vlist in agrupamento.items():
        serial[k] = [x.model_dump(mode="json") for x in vlist]
    return {"dia_local": day_local.isoformat(), "usuario_id_funcionario": fid, "colunas": serial}


@router.get("/admin/kanban-equipe")
def kanban_visao_equipe(admin: AdminUser, db: DbSession, dia_iso: Annotated[str | None, Query()] = None) -> dict[str, Any]:
    if dia_iso:
        try:
            y, m, dd = dia_iso.split("-", 2)
            day_local = date(int(y), int(m), int(dd))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="dia_iso YYYY-MM-DD") from exc
    elif KANBAN_DEFAULT_DIA_ISO:
        y, m, dd = KANBAN_DEFAULT_DIA_ISO.split("-", 2)
        day_local = date(int(y), int(m), int(dd))
    else:
        day_local = datetime.now(AGENDA_TZ).date()

    funs = db.scalars(select(User).where(User.supervisor_admin_id == admin.id, User.role == UserRole.FUNCIONARIO)).all()
    profissionais: list[dict[str, Any]] = []
    for fu in funs:
        cards = _cards_kanban_dia(db, funcionario_id=fu.id, day_local=day_local)
        agrup: dict[str, list] = {"confirmado": [], "em_andamento": [], "aguardando_final": [], "demais_abertos": []}
        for c in cards:
            if c.status == AgendamentoStatus.CONFIRMADO:
                agrup["confirmado"].append(c.model_dump(mode="json"))
            elif c.status == AgendamentoStatus.EM_ANDAMENTO:
                agrup["em_andamento"].append(c.model_dump(mode="json"))
            elif c.status == AgendamentoStatus.AGUARDANDO_PAGAMENTO_FINAL:
                agrup["aguardando_final"].append(c.model_dump(mode="json"))
            else:
                agrup["demais_abertos"].append(c.model_dump(mode="json"))
        profissionais.append(
            {
                "funcionario_user_id": fu.id,
                "funcionario_label": _funcionario_label_sessao(db, fu.id, fu.email),
                "funcionario_email": fu.email,
                "colunas": agrup,
            }
        )
    return {"dia_local": day_local.isoformat(), "profissionais": profissionais}


@router.get("/admin/financeiro/resumo")
def financeiro_resumo(
    admin: AdminUser,
    db: DbSession,
    intervalo: Annotated[str, Query()] = "hoje",
    custom_ini: Annotated[str | None, Query(description="AAAA-MM-DD")] = None,
    custom_fim: Annotated[str | None, Query(description="AAAA-MM-DD")] = None,
) -> dict[str, Any]:
    d1 = d2 = None
    if custom_ini:
        try:
            yi, mi, di = custom_ini.split("-", 2)
            d1 = date(int(yi), int(mi), int(di))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="custom_ini invalido (AAAA-MM-DD).") from exc
    if custom_fim:
        try:
            yi, mi, di = custom_fim.split("-", 2)
            d2 = date(int(yi), int(mi), int(di))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="custom_fim invalido (AAAA-MM-DD).") from exc
    ts0, ts1 = _bounds_intervalo_dashboard(intervalo=intervalo, custom_ini=d1, custom_fim=d2)

    pix_confirm = db.scalar(
        select(func.coalesce(func.sum(Pagamento.valor), 0)).where(
            Pagamento.tipo == PagamentoTipo.TAXA_AGENDAMENTO,
            Pagamento.status == PagamentoStatus.CONFIRMADO,
            Pagamento.confirmado_em.is_not(None),
            Pagamento.confirmado_em >= ts0,
            Pagamento.confirmado_em < ts1,
        )
    )
    final_confirm = db.scalar(
        select(func.coalesce(func.sum(Pagamento.valor), 0)).where(
            Pagamento.tipo == PagamentoTipo.PAGAMENTO_FINAL,
            Pagamento.status == PagamentoStatus.CONFIRMADO,
            Pagamento.confirmado_em.is_not(None),
            Pagamento.confirmado_em >= ts0,
            Pagamento.confirmado_em < ts1,
        )
    )
    final_pendente = db.scalar(
        select(func.coalesce(func.sum(Pagamento.valor), 0)).select_from(Pagamento)
        .join(Agendamento, Agendamento.id == Pagamento.agendamento_id)
        .join(User, User.id == Agendamento.funcionario_atribuido_id)
        .where(
            User.supervisor_admin_id == admin.id,
            Pagamento.tipo == PagamentoTipo.PAGAMENTO_FINAL,
            Pagamento.status == PagamentoStatus.PENDENTE,
            Agendamento.inicio_at >= ts0,
            Agendamento.inicio_at < ts1,
        )
    )
    aguard_final = (
        db.scalar(
            select(func.count())
            .select_from(Agendamento)
            .join(User, User.id == Agendamento.funcionario_atribuido_id)
            .where(
                User.supervisor_admin_id == admin.id,
                Agendamento.status == AgendamentoStatus.AGUARDANDO_PAGAMENTO_FINAL,
                Agendamento.inicio_at >= ts0,
                Agendamento.inicio_at < ts1,
            )
        )
        or 0
    )
    return {
        "intervalo": intervalo,
        "inicio_periodo_utc_iso": ts0.isoformat(),
        "fim_periodo_utc_exc_iso": ts1.isoformat(),
        "pix_taxas_confirmadas_reais": str(pix_confirm or Decimal("0")),
        "servicos_confirmados_reais": str(final_confirm or Decimal("0")),
        "servicos_pendentes_periodo_reais": str(final_pendente or Decimal("0")),
        "agendamentos_aguardando_pgto_servico_periodo": int(aguard_final),
        "pix_taxas_confirmadas_mes_reais": str(pix_confirm or Decimal("0")),
        "servicos_confirmados_mes_reais": str(final_confirm or Decimal("0")),
        "servicos_pendentes_total_reais": str(final_pendente or Decimal("0")),
        "agendamentos_aguardando_pgto_servico": int(aguard_final),
    }


@router.get("/admin/analytics/resumo")
def analytics_admin_resumo(
    admin: AdminUser,
    db: DbSession,
    dias: Annotated[int, Query(ge=7, le=120)] = 30,
) -> dict[str, Any]:
    today_sp = datetime.now(AGENDA_TZ).date()
    start_local = today_sp - timedelta(days=dias - 1)
    start_utc = datetime.combine(start_local, time.min, tzinfo=AGENDA_TZ).astimezone(timezone.utc)
    end_utc = datetime.combine(today_sp + timedelta(days=1), time.min, tzinfo=AGENDA_TZ).astimezone(timezone.utc)

    total = (
        db.scalar(
            select(func.count())
            .select_from(Agendamento)
            .join(User, User.id == Agendamento.funcionario_atribuido_id)
            .where(
                User.supervisor_admin_id == admin.id,
                Agendamento.inicio_at >= start_utc,
                Agendamento.inicio_at < end_utc,
            )
        )
        or 0
    )
    finalizadas = (
        db.scalar(
            select(func.count())
            .select_from(Agendamento)
            .join(User, User.id == Agendamento.funcionario_atribuido_id)
            .where(
                User.supervisor_admin_id == admin.id,
                Agendamento.inicio_at >= start_utc,
                Agendamento.inicio_at < end_utc,
                Agendamento.status == AgendamentoStatus.FINALIZADO,
            )
        )
        or 0
    )

    CliFu = aliased(Cliente)
    top_func = db.execute(
        select(
            func.coalesce(func.max(CliFu.nome), func.split_part(User.email, "@", 1)).label("lbl"),
            func.count().label("qt"),
        )
        .join(Agendamento, Agendamento.funcionario_atribuido_id == User.id)
        .outerjoin(CliFu, CliFu.user_id == User.id)
        .where(
            User.supervisor_admin_id == admin.id,
            Agendamento.inicio_at >= start_utc,
            Agendamento.inicio_at < end_utc,
        )
        .group_by(User.id, User.email)
        .order_by(func.count().desc(), User.email.asc())
        .limit(8)
    ).all()

    top_modelos = db.execute(
        select(Veiculo.modelo, func.count().label("qt"))
        .join(Agendamento, Agendamento.veiculo_id == Veiculo.id)
        .join(User, User.id == Agendamento.funcionario_atribuido_id)
        .where(
            User.supervisor_admin_id == admin.id,
            Agendamento.inicio_at >= start_utc,
            Agendamento.inicio_at < end_utc,
        )
        .group_by(Veiculo.modelo)
        .order_by(func.count().desc(), Veiculo.modelo.asc())
        .limit(8)
    ).all()

    top_tipos = db.execute(
        select(TipoLavagem.nome, func.count().label("qt"))
        .join(Agendamento, Agendamento.tipo_lavagem_id == TipoLavagem.id)
        .join(User, User.id == Agendamento.funcionario_atribuido_id)
        .where(
            User.supervisor_admin_id == admin.id,
            Agendamento.inicio_at >= start_utc,
            Agendamento.inicio_at < end_utc,
        )
        .group_by(TipoLavagem.nome)
        .order_by(func.count().desc(), TipoLavagem.nome.asc())
        .limit(8)
    ).all()

    by_day_raw = db.execute(
        select(func.date(Agendamento.inicio_at).label("d"), func.count().label("qt"))
        .join(User, User.id == Agendamento.funcionario_atribuido_id)
        .where(
            User.supervisor_admin_id == admin.id,
            Agendamento.inicio_at >= start_utc,
            Agendamento.inicio_at < end_utc,
        )
        .group_by(func.date(Agendamento.inicio_at))
        .order_by(func.date(Agendamento.inicio_at))
    ).all()

    return {
        "periodo_dias": dias,
        "inicio": start_local.isoformat(),
        "fim": today_sp.isoformat(),
        "totais": {
            "agendamentos": int(total),
            "finalizadas": int(finalizadas),
        },
        "ranking_funcionarios": [{"label": lbl, "valor": int(qt)} for lbl, qt in top_func],
        "ranking_modelos": [{"label": modelo or "Nao informado", "valor": int(qt)} for modelo, qt in top_modelos],
        "ranking_tipos": [{"label": nome, "valor": int(qt)} for nome, qt in top_tipos],
        "serie_diaria_agendamentos": [{"dia": str(d), "valor": int(qt)} for d, qt in by_day_raw],
    }


@router.get("/admin/analytics/mensal")
def analytics_admin_mensal(
    admin: AdminUser,
    db: DbSession,
    mes: Annotated[str, Query(description="AAAA-MM")],
) -> dict[str, Any]:
    try:
        y, mo = mes.split("-", 1)
        yi, mi = int(y), int(mo)
        start = datetime(yi, mi, 1, tzinfo=timezone.utc)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Use mes=YYYY-MM") from exc
    end = datetime(yi + 1, 1, 1, tzinfo=timezone.utc) if mi == 12 else datetime(yi, mi + 1, 1, tzinfo=timezone.utc)

    total = (
        db.scalar(
            select(func.count())
            .select_from(Agendamento)
            .join(User, User.id == Agendamento.funcionario_atribuido_id)
            .where(
                User.supervisor_admin_id == admin.id,
                Agendamento.inicio_at >= start,
                Agendamento.inicio_at < end,
            )
        )
        or 0
    )
    finalizadas = (
        db.scalar(
            select(func.count())
            .select_from(Agendamento)
            .join(User, User.id == Agendamento.funcionario_atribuido_id)
            .where(
                User.supervisor_admin_id == admin.id,
                Agendamento.inicio_at >= start,
                Agendamento.inicio_at < end,
                Agendamento.status == AgendamentoStatus.FINALIZADO,
            )
        )
        or 0
    )
    atrasadas = (
        db.scalar(
            select(func.count())
            .select_from(Agendamento)
            .join(User, User.id == Agendamento.funcionario_atribuido_id)
            .where(
                User.supervisor_admin_id == admin.id,
                Agendamento.inicio_at >= start,
                Agendamento.inicio_at < end,
                Agendamento.fim_at < datetime.now(timezone.utc),
                Agendamento.status.not_in((AgendamentoStatus.FINALIZADO, AgendamentoStatus.CANCELADO)),
            )
        )
        or 0
    )

    tipos = db.execute(
        select(TipoLavagem.nome, func.count())
        .join(Agendamento, Agendamento.tipo_lavagem_id == TipoLavagem.id)
        .join(User, User.id == Agendamento.funcionario_atribuido_id)
        .where(
            User.supervisor_admin_id == admin.id,
            Agendamento.inicio_at >= start,
            Agendamento.inicio_at < end,
        )
        .group_by(TipoLavagem.nome)
        .order_by(func.count().desc(), TipoLavagem.nome.asc())
        .limit(8)
    ).all()
    modelos = db.execute(
        select(Veiculo.modelo, func.count())
        .join(Agendamento, Agendamento.veiculo_id == Veiculo.id)
        .join(User, User.id == Agendamento.funcionario_atribuido_id)
        .where(
            User.supervisor_admin_id == admin.id,
            Agendamento.inicio_at >= start,
            Agendamento.inicio_at < end,
        )
        .group_by(Veiculo.modelo)
        .order_by(func.count().desc(), Veiculo.modelo.asc())
        .limit(8)
    ).all()
    CliFuM = aliased(Cliente)
    funcs = db.execute(
        select(
            func.coalesce(func.max(CliFuM.nome), func.split_part(User.email, "@", 1)).label("lbl"),
            func.count().label("c"),
        )
        .join(Agendamento, Agendamento.funcionario_atribuido_id == User.id)
        .outerjoin(CliFuM, CliFuM.user_id == User.id)
        .where(
            User.supervisor_admin_id == admin.id,
            Agendamento.inicio_at >= start,
            Agendamento.inicio_at < end,
        )
        .group_by(User.id, User.email)
        .order_by(func.count().desc(), User.email.asc())
        .limit(8)
    ).all()

    pix = (
        db.scalar(
            select(func.coalesce(func.sum(Pagamento.valor), 0))
            .join(Agendamento, Agendamento.id == Pagamento.agendamento_id)
            .join(User, User.id == Agendamento.funcionario_atribuido_id)
            .where(
                User.supervisor_admin_id == admin.id,
                Pagamento.tipo == PagamentoTipo.TAXA_AGENDAMENTO,
                Pagamento.status == PagamentoStatus.CONFIRMADO,
                Pagamento.confirmado_em.is_not(None),
                Pagamento.confirmado_em >= start,
                Pagamento.confirmado_em < end,
            )
        )
        or Decimal("0")
    )
    final_val = (
        db.scalar(
            select(func.coalesce(func.sum(Pagamento.valor), 0))
            .join(Agendamento, Agendamento.id == Pagamento.agendamento_id)
            .join(User, User.id == Agendamento.funcionario_atribuido_id)
            .where(
                User.supervisor_admin_id == admin.id,
                Pagamento.tipo == PagamentoTipo.PAGAMENTO_FINAL,
                Pagamento.status == PagamentoStatus.CONFIRMADO,
                Pagamento.confirmado_em.is_not(None),
                Pagamento.confirmado_em >= start,
                Pagamento.confirmado_em < end,
            )
        )
        or Decimal("0")
    )

    return {
        "mes_ref": mes,
        "totais": {"agendamentos": int(total), "finalizadas": int(finalizadas), "atrasadas_abertas": int(atrasadas)},
        "financeiro": {
            "pix_taxas_confirmadas_reais": str(pix),
            "servicos_confirmados_reais": str(final_val),
        },
        "ranking_tipos": [{"label": n, "valor": int(c)} for n, c in tipos],
        "ranking_modelos": [{"label": (m or "Nao informado"), "valor": int(c)} for m, c in modelos],
        "ranking_funcionarios": [{"label": lbl, "valor": int(c)} for lbl, c in funcs],
    }


@router.get("/funcionario/me/metricas")
def metricas_funcionario(
    user: StaffUser,
    db: DbSession,
    dias: Annotated[int, Query(ge=7, le=120)] = 60,
) -> dict[str, Any]:
    funcionario_id = user.id
    if user.role == UserRole.ADMIN:
        raise HTTPException(status_code=400, detail="Use endpoint de admin para visao consolidada.")

    today_sp = datetime.now(AGENDA_TZ).date()
    start_local = today_sp - timedelta(days=dias - 1)
    start_utc = datetime.combine(start_local, time.min, tzinfo=AGENDA_TZ).astimezone(timezone.utc)
    end_utc = datetime.combine(today_sp + timedelta(days=1), time.min, tzinfo=AGENDA_TZ).astimezone(timezone.utc)
    day_start_utc = datetime.combine(today_sp, time.min, tzinfo=AGENDA_TZ).astimezone(timezone.utc)
    day_end_utc = datetime.combine(today_sp + timedelta(days=1), time.min, tzinfo=AGENDA_TZ).astimezone(timezone.utc)

    hoje_feitas = (
        db.scalar(
            select(func.count()).where(
                Agendamento.funcionario_atribuido_id == funcionario_id,
                Agendamento.inicio_at >= day_start_utc,
                Agendamento.inicio_at < day_end_utc,
                Agendamento.status == AgendamentoStatus.FINALIZADO,
            )
        )
        or 0
    )
    hoje_agendadas = (
        db.scalar(
            select(func.count()).where(
                Agendamento.funcionario_atribuido_id == funcionario_id,
                Agendamento.inicio_at >= day_start_utc,
                Agendamento.inicio_at < day_end_utc,
                Agendamento.status.in_(
                    (
                        AgendamentoStatus.CONFIRMADO,
                        AgendamentoStatus.EM_ANDAMENTO,
                        AgendamentoStatus.AGUARDANDO_PAGAMENTO_FINAL,
                    )
                ),
            )
        )
        or 0
    )

    tipos = db.execute(
        select(TipoLavagem.nome, func.count().label("qt"))
        .join(Agendamento, Agendamento.tipo_lavagem_id == TipoLavagem.id)
        .where(
            Agendamento.funcionario_atribuido_id == funcionario_id,
            Agendamento.inicio_at >= start_utc,
            Agendamento.inicio_at < end_utc,
        )
        .group_by(TipoLavagem.nome)
        .order_by(func.count().desc(), TipoLavagem.nome.asc())
        .limit(8)
    ).all()

    modelos = db.execute(
        select(Veiculo.modelo, func.count().label("qt"))
        .join(Agendamento, Agendamento.veiculo_id == Veiculo.id)
        .where(
            Agendamento.funcionario_atribuido_id == funcionario_id,
            Agendamento.inicio_at >= start_utc,
            Agendamento.inicio_at < end_utc,
        )
        .group_by(Veiculo.modelo)
        .order_by(func.count().desc(), Veiculo.modelo.asc())
        .limit(8)
    ).all()

    serie = db.execute(
        select(func.date(Agendamento.inicio_at).label("d"), func.count().label("qt"))
        .where(
            Agendamento.funcionario_atribuido_id == funcionario_id,
            Agendamento.inicio_at >= start_utc,
            Agendamento.inicio_at < end_utc,
        )
        .group_by(func.date(Agendamento.inicio_at))
        .order_by(func.date(Agendamento.inicio_at))
    ).all()

    return {
        "periodo_dias": dias,
        "inicio": start_local.isoformat(),
        "fim": today_sp.isoformat(),
        "hoje": {
            "lavagens_feitas": int(hoje_feitas),
            "lavagens_agendadas": int(hoje_agendadas),
        },
        "tipos_lavagem": [{"label": nome, "valor": int(qt)} for nome, qt in tipos],
        "modelos_lavados": [{"label": (m or "Nao informado"), "valor": int(qt)} for m, qt in modelos],
        "serie_diaria": [{"dia": str(d), "valor": int(qt)} for d, qt in serie],
    }


@router.get("/dashboard/resumo")
def dashboard(
    resumo_staff: StaffUser,
    db: DbSession,
    intervalo: Annotated[str, Query()] = "hoje",
    custom_ini: Annotated[str | None, Query(description="AAAA-MM-DD")] = None,
    custom_fim: Annotated[str | None, Query(description="AAAA-MM-DD")] = None,
) -> dict[str, Any]:  # noqa: ARG001
    d1 = d2 = None
    if custom_ini:
        try:
            yi, mi, di = custom_ini.split("-", 2)
            d1 = date(int(yi), int(mi), int(di))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="custom_ini invalido (AAAA-MM-DD).") from exc
    if custom_fim:
        try:
            yi, mi, di = custom_fim.split("-", 2)
            d2 = date(int(yi), int(mi), int(di))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="custom_fim invalido (AAAA-MM-DD).") from exc
    ts0, ts1 = _bounds_intervalo_dashboard(intervalo=intervalo, custom_ini=d1, custom_fim=d2)

    filtro_agenda = and_(Agendamento.inicio_at >= ts0, Agendamento.inicio_at < ts1)
    total_ag = db.scalar(select(func.count()).select_from(Agendamento).where(filtro_agenda)) or 0
    total_cli = (
        db.scalar(
            select(func.count(func.distinct(Cliente.id)))
            .select_from(Agendamento)
            .join(Cliente, Cliente.id == Agendamento.cliente_id)
            .where(Cliente.anonimizado_em.is_(None), filtro_agenda)
        )
        or 0
    )
    total_pg = (
        db.scalar(
            select(func.count()).where(
                Pagamento.status == PagamentoStatus.CONFIRMADO,
                Pagamento.confirmado_em.is_not(None),
                Pagamento.confirmado_em >= ts0,
                Pagamento.confirmado_em < ts1,
            )
        )
        or 0
    )
    raw_counts = db.execute(
        select(Agendamento.status, func.count()).where(filtro_agenda).group_by(Agendamento.status)
    ).all()
    ag_keys: dict[str, int] = {}
    for st, ct in raw_counts:
        key = st.value if isinstance(st, AgendamentoStatus) else str(st)
        ag_keys[str(key)] = int(ct)

    aguard_pay = (
        db.scalar(
            select(func.count()).where(
                filtro_agenda,
                Agendamento.status == AgendamentoStatus.AGUARDANDO_PAGAMENTO,
            )
        )
        or 0
    )
    em_run = (
        db.scalar(
            select(func.count()).where(
                filtro_agenda,
                Agendamento.status == AgendamentoStatus.EM_ANDAMENTO,
            )
        )
        or 0
    )
    confirm = (
        db.scalar(
            select(func.count()).where(
                filtro_agenda,
                Agendamento.status == AgendamentoStatus.CONFIRMADO,
            )
        )
        or 0
    )

    pix_periodo_cnt = db.scalar(
        select(func.count()).where(
            Pagamento.tipo == PagamentoTipo.TAXA_AGENDAMENTO,
            Pagamento.status == PagamentoStatus.CONFIRMADO,
            Pagamento.confirmado_em.is_not(None),
            Pagamento.confirmado_em >= ts0,
            Pagamento.confirmado_em < ts1,
        )
    )

    valor_pix_periodo = db.scalar(
        select(func.coalesce(func.sum(Pagamento.valor), 0)).where(
            Pagamento.tipo == PagamentoTipo.TAXA_AGENDAMENTO,
            Pagamento.status == PagamentoStatus.CONFIRMADO,
            Pagamento.confirmado_em.is_not(None),
            Pagamento.confirmado_em >= ts0,
            Pagamento.confirmado_em < ts1,
        )
    )
    baias_ativas = db.scalar(select(func.count()).select_from(Baia).where(Baia.ativo.is_(True))) or 0
    notif_nao_lidas = db.scalar(select(func.count()).select_from(Notificacao).where(Notificacao.lida.is_(False)))
    now_utc = datetime.now(timezone.utc)
    atrasadas = (
        db.scalar(
            select(func.count()).where(
                Agendamento.fim_at < now_utc,
                Agendamento.status.not_in((AgendamentoStatus.FINALIZADO, AgendamentoStatus.CANCELADO)),
            )
        )
        or 0
    )

    return {
        "intervalo": intervalo,
        "inicio_periodo_utc_iso": ts0.isoformat(),
        "fim_periodo_utc_exc_iso": ts1.isoformat(),
        "total_agendamentos": total_ag,
        "total_clientes": total_cli,
        "total_pagamentos_confirmados_periodo": total_pg,
        "total_pagamentos": total_pg,
        "por_status": ag_keys,
        "aguardando_pagamento": aguard_pay,
        "confirmados_agenda": confirm,
        "em_andamento": em_run,
        "baias_ativas": baias_ativas,
        "pix_taxa_confirmados_periodo": int(pix_periodo_cnt or 0),
        "pix_taxa_confirmados_hoje": int(pix_periodo_cnt or 0),
        "valor_pix_taxas_confirmadas_periodo_reais": str(valor_pix_periodo or Decimal("0")),
        "valor_pix_taxas_confirmadas_mes_reais": str(valor_pix_periodo or Decimal("0")),
        "notificacoes_nao_lidas_sistema": int(notif_nao_lidas or 0),
        "agendamentos_atrasados_abertos": int(atrasadas),
    }


@router.post("/pagamentos", response_model=PagamentoOut, status_code=status.HTTP_201_CREATED)
def registrar_pagamento(payload: PagamentoCreate, user: AuthUser, db: DbSession) -> PagamentoOut:
    ag = db.get(Agendamento, payload.agendamento_id)
    if not ag:
        raise HTTPException(status_code=404, detail="Agendamento nao encontrado.")

    if user.role == UserRole.CLIENTE:
        cid = cliente_id_escopo(user, db)
        if ag.cliente_id != cid:
            raise HTTPException(status_code=403, detail="Agendamento nao pertence ao cliente.")
    elif user.role not in (UserRole.ADMIN, UserRole.FUNCIONARIO):
        raise HTTPException(status_code=403, detail="Sem permissao.")

    if payload.tipo == PagamentoTipo.TAXA_AGENDAMENTO:
        valor_final = PIX_TAXA_AGENDAMENTO_REAIS
    else:
        valor_final = payload.valor
        if payload.tipo == PagamentoTipo.PAGAMENTO_FINAL:
            valor_final = _valor_restante_pagamento_final(db, ag)
            if valor_final <= Decimal("0"):
                raise HTTPException(status_code=400, detail="Pagamento final ja quitado.")
        if valor_final is None:
            raise HTTPException(status_code=400, detail="Informe o valor.")

    pg = Pagamento(
        agendamento_id=payload.agendamento_id,
        tipo=payload.tipo,
        valor=valor_final,
        status=payload.status,
        qr_code=payload.qr_code,
        copia_cola=payload.copia_cola,
        transacao_externa_id=payload.transacao_externa_id,
        payload_gateway=payload.payload_gateway,
    )
    if payload.status == PagamentoStatus.CONFIRMADO:
        pg.confirmado_em = datetime.now(timezone.utc)

    db.add(pg)
    db.flush()
    if payload.tipo == PagamentoTipo.PAGAMENTO_FINAL and payload.status == PagamentoStatus.CONFIRMADO:
        ag.status = AgendamentoStatus.FINALIZADO

    db.commit()
    db.refresh(pg)
    return PagamentoOut.model_validate(pg)


@router.get("/agendamentos/{ag_id}/resumo-pagamento")
def resumo_pagamento_agendamento(ag_id: str, user: AuthUser, db: DbSession) -> dict[str, Any]:
    ag = db.get(Agendamento, ag_id)
    if not ag:
        raise HTTPException(status_code=404, detail="Agendamento nao encontrado.")
    if user.role == UserRole.CLIENTE:
        cid = cliente_id_escopo(user, db)
        if ag.cliente_id != cid:
            raise HTTPException(status_code=403, detail="Sem acesso.")
    elif user.role not in (UserRole.ADMIN, UserRole.FUNCIONARIO):
        raise HTTPException(status_code=403, detail="Sem permissao.")

    tipo = db.get(TipoLavagem, ag.tipo_lavagem_id)
    if not tipo:
        raise HTTPException(status_code=400, detail="Servico nao encontrado.")

    taxa_confirmada = (
        db.scalar(
            select(func.coalesce(func.sum(Pagamento.valor), 0)).where(
                Pagamento.agendamento_id == ag.id,
                Pagamento.tipo == PagamentoTipo.TAXA_AGENDAMENTO,
                Pagamento.status == PagamentoStatus.CONFIRMADO,
            )
        )
        or Decimal("0")
    )
    restante = Decimal(tipo.preco_base) - Decimal(taxa_confirmada)
    if restante < Decimal("0"):
        restante = Decimal("0")
    return {
        "agendamento_id": ag.id,
        "status_agendamento": ag.status.value if hasattr(ag.status, "value") else str(ag.status),
        "preco_total_servico": str(tipo.preco_base),
        "taxa_confirmada": str(taxa_confirmada),
        "restante_pagamento_final": str(restante),
    }


@router.get("/pagamentos", response_model=list[PagamentoOut])
def list_pagamentos(user: AuthUser, db: DbSession, agendamento_id: str | None = None) -> list[PagamentoOut]:
    stmt = select(Pagamento)
    if user.role == UserRole.CLIENTE:
        cid = cliente_id_escopo(user, db)
        sub_ag = select(Agendamento.id).where(Agendamento.cliente_id == cid)
        stmt = stmt.where(Pagamento.agendamento_id.in_(sub_ag))
    elif user.role not in (UserRole.ADMIN, UserRole.FUNCIONARIO):
        raise HTTPException(status_code=403, detail="Sem permissao.")

    if agendamento_id:
        ag = db.get(Agendamento, agendamento_id)
        if not ag:
            raise HTTPException(status_code=404, detail="Agendamento nao encontrado.")
        if user.role == UserRole.CLIENTE:
            cid = cliente_id_escopo(user, db)
            if ag.cliente_id != cid:
                raise HTTPException(status_code=403, detail="Sem acesso.")
        stmt = stmt.where(Pagamento.agendamento_id == agendamento_id)

    rows = db.scalars(stmt.order_by(Pagamento.created_at.desc())).all()
    return [PagamentoOut.model_validate(r) for r in rows]
