import uuid
from datetime import datetime, timezone

import pytest


def test_cliente_consentimento_exige_timestamp(conn) -> None:
    with conn.cursor() as cur:
        with pytest.raises(psycopg.errors.CheckViolation):
            cur.execute(
                """
                INSERT INTO clientes (
                    id, nome, consentimento_termos, consentimento_notificacao
                ) VALUES (%s, %s, %s, %s)
                """,
                (str(uuid.uuid4()), "Cliente Teste", True, False),
            )


def test_anonimizacao_lgpd_preserva_registro(conn) -> None:
    cliente_id = str(uuid.uuid4())
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO clientes (
                id, nome, cpf_cnpj, telefone, email,
                consentimento_termos, consentimento_termos_em,
                consentimento_notificacao, consentimento_notificacao_em
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                cliente_id,
                "Maria",
                "12345678901",
                "11999999999",
                "maria@teste.com",
                True,
                datetime.now(timezone.utc),
                True,
                datetime.now(timezone.utc),
            ),
        )
        cur.execute("SELECT lgpd_anonimizar_cliente(%s, %s)", (cliente_id, "solicitacao titular"))
        cur.execute(
            "SELECT nome, cpf_cnpj, telefone, email, anonimizado_em FROM clientes WHERE id = %s",
            (cliente_id,),
        )
        row = cur.fetchone()

    assert row is not None
    assert row[0] == "Cliente Deletado"
    assert row[1] is None
    assert row[2] is None
    assert row[3] is None
    assert row[4] is not None


def test_view_clientes_mascarados(conn) -> None:
    cliente_id = str(uuid.uuid4())
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO clientes (
                id, nome, cpf_cnpj, telefone,
                consentimento_termos, consentimento_termos_em,
                consentimento_notificacao, consentimento_notificacao_em
            ) VALUES (%s, %s, %s, %s, %s, now(), %s, now())
            """,
            (cliente_id, "Joao", "12345678901", "21988887777", True, False),
        )
        cur.execute("SELECT cpf_cnpj_mascarado, telefone_mascarado FROM vw_clientes_mascarados WHERE id = %s", (cliente_id,))
        masked = cur.fetchone()

    assert masked is not None
    assert masked[0].endswith("8901")
    assert "*" in masked[0]
    assert masked[1].endswith("7777")

