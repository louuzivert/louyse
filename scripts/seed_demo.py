from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import func, select

from app.db.session import SessionLocal
from app.models.entities import (
    Agendamento,
    Baia,
    Cliente,
    ConfigOperacionalLoja,
    MatrizTempoServico,
    Pagamento,
    TipoLavagem,
    User,
    Veiculo,
)
from app.models.enums import AgendamentoStatus, CategoriaVeiculo, PagamentoStatus, PagamentoTipo, UserRole
from app.security import hash_password
from app.settings import PIX_TAXA_AGENDAMENTO_REAIS

DEMO_PW = "123456"
DEMO_HASH = hash_password(DEMO_PW)
TZ_SP = ZoneInfo("America/Sao_Paulo")
DEMO_SCENE_TAG = "[demo_operacao_seed]"

FUNCS_TEAM = (
    "funcionario@louyse.com.br",
    "func02@louyse.com.br",
    "func03@louyse.com.br",
    "func04@louyse.com.br",
    "func05@louyse.com.br",
)

TIPOS_BASE: list[tuple[str, str, Decimal, int]] = [
    ("Lavagem Completa", "Lavagem completa interna e externa.", Decimal("95.00"), 90),
    ("Lavagem Expressa", "Lavagem rapida para manutencao.", Decimal("54.90"), 60),
    ("Lavagem Americana", "Acabamento premium estilo americano.", Decimal("120.00"), 110),
    ("Lavagem Brasileira", "Padrao nacional com foco em custo-beneficio.", Decimal("79.90"), 75),
    ("Lavagem Detalhada", "Detalhamento interno + cuidados especiais.", Decimal("150.00"), 130),
    ("Lavagem Motor", "Limpeza dedicada do compartimento do motor.", Decimal("89.90"), 70),
]


def ensure_user(db, email: str, role: UserRole) -> User:
    user = db.scalar(select(User).where(func.lower(User.email) == func.lower(email)))
    if user is None:
        user = User(email=email, senha_hash=DEMO_HASH, role=role, is_active=True)
        db.add(user)
        db.flush()
        print(f"Criado usuario {role.value}: {email}")
        return user

    user.email = email
    user.role = role
    user.is_active = True
    user.senha_hash = DEMO_HASH
    print(f"Usuario {role.value} atualizado (senha demo reaplicada): {email}")
    return user


def ensure_baias(db) -> None:
    for nome in ("Baia 1", "Baia 2", "Baia 3"):
        if db.scalar(select(Baia).where(Baia.nome == nome)):
            continue
        db.add(Baia(nome=nome, ativo=True))
        print(f"Criada {nome}")


def _hora_sp_para_utc(dia: date, hh: int, mm: int) -> datetime:
    return datetime.combine(dia, time(hh, mm), tzinfo=TZ_SP).astimezone(timezone.utc)


def ensure_cliente_basico(db, email: str, nome: str, telefone: str) -> tuple[User, Cliente]:
    u = ensure_user(db, email, UserRole.CLIENTE)
    db.flush()
    cli = db.scalar(select(Cliente).where(Cliente.user_id == u.id))
    now = datetime.now(timezone.utc)
    if cli is None:
        cli = Cliente(
            user_id=u.id,
            nome=nome,
            email=email,
            telefone=telefone,
            consentimento_termos=True,
            consentimento_termos_em=now,
            versao_termos="v1.0",
            consentimento_notificacao=True,
            consentimento_notificacao_em=now,
        )
        db.add(cli)
        db.flush()
        print(f"Criado cliente: {email}")
    else:
        if cli.user_id is None:
            cli.user_id = u.id
        cli.nome = nome
        cli.email = email
        cli.telefone = telefone
    return u, cli


def ensure_veiculo(db, cliente: Cliente, placa: str, modelo: str) -> Veiculo:
    v = db.scalar(select(Veiculo).where(Veiculo.cliente_id == cliente.id, Veiculo.placa == placa))
    if v is None:
        v = Veiculo(
            cliente_id=cliente.id,
            placa=placa,
            modelo=modelo,
            marca="Seed",
            categoria=CategoriaVeiculo.HATCH,
            subcategoria=None,
            ativo=True,
        )
        db.add(v)
        db.flush()
        print(f"Veiculo {placa} para {cliente.nome}")
    return v


def _purge_demo_agendamentos(db) -> None:
    ids = list(db.scalars(select(Agendamento.id).where(Agendamento.observacoes == DEMO_SCENE_TAG)))
    if not ids:
        return
    for pid in ids:
        for pg in db.scalars(select(Pagamento).where(Pagamento.agendamento_id == pid)):
            db.delete(pg)
    for aid in ids:
        ag = db.get(Agendamento, aid)
        if ag:
            db.delete(ag)
    print(f"Removidos {len(ids)} agendamento(s) demo OPERACAO (reseed).")


def _ensure_tipos_catalogo(db) -> dict[str, TipoLavagem]:
    out: dict[str, TipoLavagem] = {}
    for nome, descricao, preco, duracao in TIPOS_BASE:
        t = db.scalar(select(TipoLavagem).where(TipoLavagem.nome == nome))
        if t is None:
            t = TipoLavagem(nome=nome, descricao=descricao, preco_base=preco, ativo=True)
            db.add(t)
            db.flush()
            print(f"Criado tipo_lavagem: {nome}")
        else:
            t.descricao = descricao
            t.preco_base = preco
            t.ativo = True
        mt = db.scalar(
            select(MatrizTempoServico).where(
                MatrizTempoServico.tipo_lavagem_id == t.id,
                MatrizTempoServico.categoria_veiculo == CategoriaVeiculo.HATCH,
                MatrizTempoServico.subcategoria.is_(None),
            )
        )
        if mt is None:
            db.add(
                MatrizTempoServico(
                    categoria_veiculo=CategoriaVeiculo.HATCH,
                    subcategoria=None,
                    tipo_lavagem_id=t.id,
                    duracao_minutos=duracao,
                )
            )
        out[nome] = t
    return out


def seed_cenario_operacao(db, admin_id: str) -> None:
    cfg = db.get(ConfigOperacionalLoja, admin_id)
    if cfg is None:
        db.add(ConfigOperacionalLoja(admin_user_id=admin_id, horizonte_agenda_dias=21, intervalo_slot_minutos=20))
        print("Config operacional da loja criada (21 dias · slot 20 min).")
    tipos = _ensure_tipos_catalogo(db)
    tipo_completa = tipos.get("Lavagem Completa")
    tipo_expresso = tipos.get("Lavagem Expressa")

    funcionarios_ord = [
        db.scalar(select(User).where(func.lower(User.email) == func.lower(e))) for e in FUNCS_TEAM
    ]
    if any(f is None for f in funcionarios_ord):
        print("Avise: funcionarios demo incompletos; pulando seed de agendamentos demo.")
        return

    fid_funcionario, fid_f02, fid_f03, fid_f04, fid_f05 = [f.id for f in funcionarios_ord]  # type: ignore[union-attr]

    baias = db.scalars(select(Baia).where(Baia.ativo.is_(True)).order_by(Baia.nome)).all()
    if len(baias) < 3:
        print("Menos de 3 baias ativas; pulando demo de agendamentos.")
        return
    bid = {b.nome: b.id for b in baias}

    _, cliente = ensure_cliente_basico(db, "cliente@louyse.com.br", "Cliente Demo Seed", "11988887777")
    _, cli_maria = ensure_cliente_basico(db, "cliente.maria@louyse.com.br", "Maria Souza", "11977776666")
    _, cli_joao = ensure_cliente_basico(db, "cliente.joao@louyse.com.br", "João Andrade", "11966665555")
    _, cli_ana = ensure_cliente_basico(db, "cliente.ana@louyse.com.br", "Ana Martins", "11955554444")

    if tipo_completa is None:
        print("Tipo Lavagem Completa ausente.")
        return
    tipo_expresso_id = tipo_expresso.id if tipo_expresso else tipo_completa.id

    v_demo = ensure_veiculo(db, cliente, "SEED1111", "Onix LT")
    v_maria = ensure_veiculo(db, cli_maria, "ABC1D91", "Tracker")
    v_joao = ensure_veiculo(db, cli_joao, "RIO8D22", "Civic")
    v_ana = ensure_veiculo(db, cli_ana, "XYZ9F88", "Argo")

    db.flush()

    dia_hoje_sp = datetime.now(TZ_SP).date()
    dia_ontem_sp = dia_hoje_sp - timedelta(days=1)

    pix_val = PIX_TAXA_AGENDAMENTO_REAIS

    def pay_taxa(ag_id: str) -> None:
        pg = Pagamento(
            agendamento_id=ag_id,
            tipo=PagamentoTipo.TAXA_AGENDAMENTO,
            valor=pix_val,
            status=PagamentoStatus.CONFIRMADO,
            confirmado_em=datetime.now(timezone.utc) - timedelta(days=2),
        )
        db.add(pg)

    def pay_taxa_recent(ag_id: str) -> None:
        pg = Pagamento(
            agendamento_id=ag_id,
            tipo=PagamentoTipo.TAXA_AGENDAMENTO,
            valor=pix_val,
            status=PagamentoStatus.CONFIRMADO,
            confirmado_em=datetime.now(timezone.utc) - timedelta(hours=2),
        )
        db.add(pg)

    def pay_final_conf(ag_id: str, valor: Decimal, hours_ago: int = 1) -> None:
        pg = Pagamento(
            agendamento_id=ag_id,
            tipo=PagamentoTipo.PAGAMENTO_FINAL,
            valor=valor,
            status=PagamentoStatus.CONFIRMADO,
            confirmado_em=datetime.now(timezone.utc) - timedelta(hours=hours_ago),
        )
        db.add(pg)

    def pay_final_pendente(ag_id: str, valor: Decimal) -> None:
        db.add(Pagamento(agendamento_id=ag_id, tipo=PagamentoTipo.PAGAMENTO_FINAL, valor=valor, status=PagamentoStatus.PENDENTE))

    _purge_demo_agendamentos(db)

    preco_serv = tipo_completa.preco_base

    # 1) Hoje · confirmado em fila (funcionario principal)
    t1_a = _hora_sp_para_utc(dia_hoje_sp, 9, 0)
    t1_b = t1_a + timedelta(minutes=90)
    ag1 = Agendamento(
        cliente_id=cli_maria.id,
        veiculo_id=v_maria.id,
        tipo_lavagem_id=tipo_completa.id,
        baia_id=bid.get("Baia 1"),
        funcionario_atribuido_id=fid_funcionario,
        inicio_at=t1_a,
        fim_at=t1_b,
        status=AgendamentoStatus.CONFIRMADO,
        observacoes=DEMO_SCENE_TAG,
    )
    db.add(ag1)
    db.flush()
    pay_taxa_recent(ag1.id)

    # 2) Hoje · em andamento · func02
    t2_a = _hora_sp_para_utc(dia_hoje_sp, 11, 0)
    t2_b = t2_a + timedelta(minutes=90)
    ag2 = Agendamento(
        cliente_id=cli_joao.id,
        veiculo_id=v_joao.id,
        tipo_lavagem_id=tipo_completa.id,
        baia_id=bid.get("Baia 2"),
        funcionario_atribuido_id=fid_f02,
        inicio_at=t2_a,
        fim_at=t2_b,
        status=AgendamentoStatus.EM_ANDAMENTO,
        observacoes=DEMO_SCENE_TAG,
    )
    db.add(ag2)
    db.flush()
    pay_taxa_recent(ag2.id)

    # 3) Hoje · aguardando pgto integral · func03
    t3_a = _hora_sp_para_utc(dia_hoje_sp, 13, 30)
    t3_b = t3_a + timedelta(minutes=90)
    ag3 = Agendamento(
        cliente_id=cli_ana.id,
        veiculo_id=v_ana.id,
        tipo_lavagem_id=tipo_completa.id,
        baia_id=bid.get("Baia 3"),
        funcionario_atribuido_id=fid_f03,
        inicio_at=t3_a,
        fim_at=t3_b,
        status=AgendamentoStatus.AGUARDANDO_PAGAMENTO_FINAL,
        observacoes=DEMO_SCENE_TAG,
    )
    db.add(ag3)
    db.flush()
    pay_taxa_recent(ag3.id)
    pay_final_pendente(ag3.id, preco_serv)

    # 4) Hoje · confirmado segunda faixa · func04
    t4_a = _hora_sp_para_utc(dia_hoje_sp, 15, 30)
    t4_b = t4_a + timedelta(minutes=(60 if tipo_expresso else 90))
    ag4 = Agendamento(
        cliente_id=cliente.id,
        veiculo_id=v_demo.id,
        tipo_lavagem_id=tipo_expresso_id,
        baia_id=bid.get("Baia 1"),
        funcionario_atribuido_id=fid_f04,
        inicio_at=t4_a,
        fim_at=t4_b,
        status=AgendamentoStatus.CONFIRMADO,
        observacoes=DEMO_SCENE_TAG,
    )
    db.add(ag4)
    db.flush()
    pay_taxa_recent(ag4.id)

    # 5) Ontem · finalizado (fluxo monetário demonstrado · func05)
    t5_a = _hora_sp_para_utc(dia_ontem_sp, 14, 0)
    t5_b = t5_a + timedelta(minutes=90)
    ag5 = Agendamento(
        cliente_id=cliente.id,
        veiculo_id=v_demo.id,
        tipo_lavagem_id=tipo_completa.id,
        baia_id=bid.get("Baia 2"),
        funcionario_atribuido_id=fid_f05,
        inicio_at=t5_a,
        fim_at=t5_b,
        status=AgendamentoStatus.FINALIZADO,
        observacoes=DEMO_SCENE_TAG,
    )
    db.add(ag5)
    db.flush()
    pay_taxa(ag5.id)
    pay_final_conf(ag5.id, preco_serv, hours_ago=30)

    # 6) Fila nova sem responsável · admin deve liberar + auto-distribuir
    t6_a = _hora_sp_para_utc(dia_hoje_sp, 17, 0)
    t6_b = t6_a + timedelta(minutes=90)
    ag6 = Agendamento(
        cliente_id=cli_maria.id,
        veiculo_id=v_maria.id,
        tipo_lavagem_id=tipo_completa.id,
        baia_id=bid.get("Baia 3"),
        funcionario_atribuido_id=None,
        inicio_at=t6_a,
        fim_at=t6_b,
        status=AgendamentoStatus.AGUARDANDO_PAGAMENTO,
        observacoes=DEMO_SCENE_TAG,
    )
    db.add(ag6)

    # Historico de 2 meses para analytics visuais.
    func_ids = [fid_funcionario, fid_f02, fid_f03, fid_f04, fid_f05]
    veiculos = [v_demo, v_maria, v_joao, v_ana]
    tipo_list = list(tipos.values())
    if not tipo_list:
        print("Sem tipos para popular historico.")
        return

    inicio_hist = dia_hoje_sp - timedelta(days=59)
    for i in range(60):
        d = inicio_hist + timedelta(days=i)
        weekday = d.weekday()
        if weekday == 6:
            continue
        qtd_dia = 4 if weekday in (0, 1, 2, 3, 4) else 3
        for j in range(qtd_dia):
            funcionario = func_ids[(i + j) % len(func_ids)]
            tipo_ref = tipo_list[(i * 2 + j) % len(tipo_list)]
            ve = veiculos[(i + j) % len(veiculos)]
            baia_name = f"Baia {((i + j) % 3) + 1}"
            inicio_local_h = 8 + (j * 2)
            inicio = _hora_sp_para_utc(d, inicio_local_h, 0)
            dur = 60 + (((i + j) % 4) * 10)
            fim = inicio + timedelta(minutes=dur)

            if d == dia_hoje_sp and j == qtd_dia - 1:
                st = AgendamentoStatus.CONFIRMADO
            elif i >= 58 and j == 0:
                st = AgendamentoStatus.EM_ANDAMENTO
            else:
                st = AgendamentoStatus.FINALIZADO

            ag = Agendamento(
                cliente_id=ve.cliente_id,
                veiculo_id=ve.id,
                tipo_lavagem_id=tipo_ref.id,
                baia_id=bid.get(baia_name),
                funcionario_atribuido_id=funcionario,
                inicio_at=inicio,
                fim_at=fim,
                status=st,
                observacoes=DEMO_SCENE_TAG,
            )
            db.add(ag)
            db.flush()
            db.add(
                Pagamento(
                    agendamento_id=ag.id,
                    tipo=PagamentoTipo.TAXA_AGENDAMENTO,
                    valor=pix_val,
                    status=PagamentoStatus.CONFIRMADO,
                    confirmado_em=inicio - timedelta(days=1),
                )
            )
            if st == AgendamentoStatus.FINALIZADO:
                db.add(
                    Pagamento(
                        agendamento_id=ag.id,
                        tipo=PagamentoTipo.PAGAMENTO_FINAL,
                        valor=tipo_ref.preco_base,
                        status=PagamentoStatus.CONFIRMADO,
                        confirmado_em=fim + timedelta(hours=1),
                    )
                )
            elif st == AgendamentoStatus.EM_ANDAMENTO:
                db.add(
                    Pagamento(
                        agendamento_id=ag.id,
                        tipo=PagamentoTipo.PAGAMENTO_FINAL,
                        valor=tipo_ref.preco_base,
                        status=PagamentoStatus.PENDENTE,
                    )
                )

    print("Cenario OPERACAO: base recente + historico de 60 dias para dashboard admin e funcionario.")


def main() -> None:
    with SessionLocal() as db:
        admin_email = "admin@louyse.com.br"
        legacy_email = "admin@louyse.local"

        admin = db.scalar(select(User).where(func.lower(User.email) == admin_email.lower()))
        if admin is None:
            legacy_admin = db.scalar(select(User).where(func.lower(User.email) == legacy_email.lower()))
            if legacy_admin is None:
                admin = User(
                    email=admin_email,
                    senha_hash=DEMO_HASH,
                    role=UserRole.ADMIN,
                    is_active=True,
                    supervisor_admin_id=None,
                )
                db.add(admin)
                print(f"Criado usuario admin: {admin_email}")
            else:
                legacy_admin.email = admin_email
                legacy_admin.senha_hash = DEMO_HASH
                legacy_admin.supervisor_admin_id = None
                admin = legacy_admin
                print(f"Atualizado usuario admin: {legacy_email} -> {admin_email}")
        else:
            admin.email = admin_email
            admin.senha_hash = DEMO_HASH
            admin.supervisor_admin_id = None
            print(f"Usuario admin ja existe (senha demo reaplicada): {admin_email}")

        db.flush()
        admin = db.scalar(select(User).where(func.lower(User.email) == admin_email.lower()))
        assert admin is not None

        for mail in FUNCS_TEAM:
            u = ensure_user(db, mail, UserRole.FUNCIONARIO)
            u.supervisor_admin_id = admin.id

        ensure_user(db, "cliente@louyse.com.br", UserRole.CLIENTE)

        ensure_baias(db)

        u_cliente = db.scalar(select(User).where(func.lower(User.email) == "cliente@louyse.com.br"))
        if u_cliente is not None:
            existe_cli = db.scalar(select(Cliente).where(Cliente.user_id == u_cliente.id))
            if existe_cli is None:
                now = datetime.now(timezone.utc)
                db.add(
                    Cliente(
                        user_id=u_cliente.id,
                        nome="Cliente Demo Seed",
                        email="cliente@louyse.com.br",
                        telefone="11988887777",
                        consentimento_termos=True,
                        consentimento_termos_em=now,
                        versao_termos="v1.0",
                        consentimento_notificacao=True,
                        consentimento_notificacao_em=now,
                    )
                )
                print("Criado registro clientes ligado ao usuario cliente@louyse.com.br")

        _ensure_tipos_catalogo(db)

        seed_cenario_operacao(db, admin.id)

        db.commit()

        print("Seed de demonstracao concluido.")
        print(f"- todos os logins demo usam senha: {DEMO_PW}")
        print(f"  - admin (dono): {admin_email}")
        print("  - equipe (5): " + ", ".join(FUNCS_TEAM))
        print("  - clientes exemplo: cliente@louyse.com.br · cliente.maria@ · cliente.joao@ · cliente.ana@")
        print("  - tipos: " + " · ".join([x[0] for x in TIPOS_BASE]))


if __name__ == "__main__":
    main()
