"""Garantir que pagamento final use preço do serviço menos taxa de agendamento confirmada."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

from fastapi.testclient import TestClient

from app.api.deps import get_db
from app.api.routes import _valor_restante_pagamento_final
from app.main import app
from app.models.entities import Agendamento, Cliente, Pagamento, TipoLavagem, User, Veiculo
from app.models.enums import (
    AgendamentoStatus,
    CategoriaVeiculo,
    PagamentoStatus,
    PagamentoTipo,
    UserRole,
)
from app.security import hash_password


def _seed_ag_basico_sqla(db, *, só_taxa_pendente: bool = False) -> tuple[str, str, str]:
    """Retorna (agendamento_id, email_admin, user_id_do_cliente)."""
    now = datetime.now(timezone.utc)
    suf = uuid4().hex[:8]
    admin_id = str(uuid4())
    cli_user_id = str(uuid4())
    cliente_id = str(uuid4())
    tipo_id = str(uuid4())
    veic_id = str(uuid4())
    ag_id = str(uuid4())

    admin_email = f"adm.pay.{suf}@teste.dev"
    admin = User(
        id=admin_id,
        email=admin_email,
        senha_hash=hash_password("senha-teste-pay"),
        role=UserRole.ADMIN,
        is_active=True,
        supervisor_admin_id=None,
    )
    cliente_user = User(
        id=cli_user_id,
        email=f"cli.pay.{suf}@teste.dev",
        senha_hash=hash_password("unused"),
        role=UserRole.CLIENTE,
        is_active=True,
        supervisor_admin_id=None,
    )
    cliente = Cliente(
        id=cliente_id,
        user_id=cli_user_id,
        nome="Cliente PIX Teste",
        consentimento_termos=True,
        consentimento_termos_em=now,
        consentimento_notificacao=False,
    )
    tipo = TipoLavagem(
        id=tipo_id,
        nome=f"Lavagem teste única {suf}",
        descricao=None,
        preco_base=Decimal("95.00"),
        ativo=True,
    )
    veic = Veiculo(
        id=veic_id,
        cliente_id=cliente_id,
        placa=f"T{suf[-3:]}99",
        modelo="Teste modelo",
        marca="Teste",
        categoria=CategoriaVeiculo.HATCH,
        ativo=True,
    )
    t0 = now.replace(microsecond=0)
    ag = Agendamento(
        id=ag_id,
        cliente_id=cliente_id,
        veiculo_id=veic_id,
        tipo_lavagem_id=tipo_id,
        baia_id=None,
        funcionario_atribuido_id=None,
        inicio_at=t0,
        fim_at=t0 + timedelta(hours=1),
        status=AgendamentoStatus.AGUARDANDO_PAGAMENTO_FINAL,
    )
    pg_status = PagamentoStatus.PENDENTE if só_taxa_pendente else PagamentoStatus.CONFIRMADO
    taxa_pg = Pagamento(
        id=str(uuid4()),
        agendamento_id=ag_id,
        tipo=PagamentoTipo.TAXA_AGENDAMENTO,
        valor=Decimal("10.00"),
        status=pg_status,
        confirmado_em=now if pg_status == PagamentoStatus.CONFIRMADO else None,
    )
    db.add_all([admin, cliente_user, cliente, tipo, veic, ag, taxa_pg])
    db.commit()
    db.expire_all()
    return ag_id, admin_email, cli_user_id


def test_valor_restante_desconta_apenas_taxa_confirmada(conn, sqla_session) -> None:
    ag_ok, _, _ = _seed_ag_basico_sqla(sqla_session, só_taxa_pendente=False)
    ag = sqla_session.get(Agendamento, ag_ok)
    assert ag is not None
    assert _valor_restante_pagamento_final(sqla_session, ag) == Decimal("85.00")


def test_valor_restante_sem_taxa_confirmada_nao_desconta(conn, sqla_session) -> None:
    ag_ok, _, _ = _seed_ag_basico_sqla(sqla_session, só_taxa_pendente=True)
    ag = sqla_session.get(Agendamento, ag_ok)
    assert ag is not None
    assert _valor_restante_pagamento_final(sqla_session, ag) == Decimal("95.00")


def test_registrar_pagamento_final_ignora_valor_enviado_e_usa_restante(conn, sqla_session) -> None:
    ag_id, admin_email, _ = _seed_ag_basico_sqla(sqla_session)

    def _override_get_db():
        try:
            yield sqla_session
        finally:
            pass

    app.dependency_overrides[get_db] = _override_get_db
    try:
        client = TestClient(app)
        r_login = client.post(
            "/api/auth/login",
            json={"email": admin_email, "senha": "senha-teste-pay"},
        )
        assert r_login.status_code == 200, r_login.text
        token = r_login.json()["access_token"]

        r_pay = client.post(
            "/api/pagamentos",
            headers={"Authorization": f"Bearer {token}"},
            json={
                "agendamento_id": ag_id,
                "tipo": "pagamento_final",
                "valor": "9999.99",
                "status": "confirmado",
            },
        )
        assert r_pay.status_code == 201, r_pay.text
        body = r_pay.json()
        assert Decimal(str(body["valor"])) == Decimal("85.00")

        sqla_session.expire_all()
        ag = sqla_session.get(Agendamento, ag_id)
        assert ag is not None
        assert ag.status == AgendamentoStatus.FINALIZADO
    finally:
        app.dependency_overrides.pop(get_db, None)


def test_resumo_pagamento_cliente_mostra_restante_correto(conn, sqla_session) -> None:
    ag_id, _, cli_uid = _seed_ag_basico_sqla(sqla_session)

    from app.security import create_access_token

    token_cli = create_access_token(
        subject=cli_uid,
        claims={"role": UserRole.CLIENTE.value, "email": "cli@teste.dev"},
    )

    def _override_get_db():
        try:
            yield sqla_session
        finally:
            pass

    app.dependency_overrides[get_db] = _override_get_db
    try:
        client = TestClient(app)
        r_sum = client.get(
            f"/api/agendamentos/{ag_id}/resumo-pagamento",
            headers={"Authorization": f"Bearer {token_cli}"},
        )
        assert r_sum.status_code == 200, r_sum.text
        data = r_sum.json()
        assert data["preco_total_servico"] == "95.00"
        assert data["taxa_confirmada"] == "10.00"
        assert data["restante_pagamento_final"] == "85.00"
    finally:
        app.dependency_overrides.pop(get_db, None)
