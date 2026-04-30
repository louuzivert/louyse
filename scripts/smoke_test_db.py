from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import psycopg

from app.db.session import get_database_url


def _db_url() -> str:
    return get_database_url().replace("postgresql+psycopg://", "postgresql://")


def run_smoke_test() -> None:
    user_id = str(uuid.uuid4())
    cliente_id = str(uuid.uuid4())
    veiculo_id = str(uuid.uuid4())
    tipo_lavagem_id = str(uuid.uuid4())
    matriz_id = str(uuid.uuid4())
    agendamento_id = str(uuid.uuid4())
    pagamento_id = str(uuid.uuid4())
    auditoria_id = str(uuid.uuid4())

    now = datetime.now(timezone.utc)
    inicio = now + timedelta(days=1)
    fim = inicio + timedelta(minutes=90)

    with psycopg.connect(_db_url(), autocommit=False) as conn:
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO users (id, email, senha_hash, role, is_active)
                    VALUES (%s, %s, %s, %s, %s)
                    """,
                    (user_id, f"smoke.{user_id[:8]}@teste.com", "hash_fake_seguro", "cliente", True),
                )

                cur.execute(
                    """
                    INSERT INTO clientes (
                        id, user_id, nome, cpf_cnpj, telefone, email,
                        consentimento_termos, consentimento_termos_em, versao_termos,
                        consentimento_notificacao, consentimento_notificacao_em
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        cliente_id,
                        user_id,
                        "Cliente Smoke Test",
                        f"{uuid.uuid4().int % 10**11:011d}",
                        "11999990000",
                        f"cliente.{cliente_id[:8]}@teste.com",
                        True,
                        now,
                        "v1.0",
                        True,
                        now,
                    ),
                )

                cur.execute(
                    """
                    INSERT INTO veiculos (
                        id, cliente_id, placa, modelo, marca, categoria, subcategoria, ano, ativo
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (veiculo_id, cliente_id, "ABC1D23", "Onix", "Chevrolet", "hatch", "compacto", 2022, True),
                )

                cur.execute(
                    """
                    INSERT INTO tipos_lavagem (id, nome, descricao, preco_base, ativo)
                    VALUES (%s, %s, %s, %s, %s)
                    """,
                    (
                        tipo_lavagem_id,
                        f"Lavagem Completa Smoke {tipo_lavagem_id[:8]}",
                        "Servico de validacao automatica",
                        Decimal("89.90"),
                        True,
                    ),
                )

                cur.execute(
                    """
                    INSERT INTO matriz_tempo_servico (
                        id, categoria_veiculo, subcategoria, tipo_lavagem_id, duracao_minutos
                    ) VALUES (%s, %s, %s, %s, %s)
                    """,
                    (matriz_id, "hatch", "compacto", tipo_lavagem_id, 90),
                )

                cur.execute(
                    """
                    INSERT INTO agendamentos (
                        id, cliente_id, veiculo_id, tipo_lavagem_id, inicio_at, fim_at, status, observacoes
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        agendamento_id,
                        cliente_id,
                        veiculo_id,
                        tipo_lavagem_id,
                        inicio,
                        fim,
                        "confirmado",
                        "Agendamento criado via smoke test",
                    ),
                )

                cur.execute(
                    """
                    INSERT INTO pagamentos (
                        id, agendamento_id, tipo, valor, status, transacao_externa_id, qr_code, copia_cola, confirmado_em, payload_gateway
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb)
                    """,
                    (
                        pagamento_id,
                        agendamento_id,
                        "taxa_agendamento",
                        Decimal("20.00"),
                        "confirmado",
                        f"txn_{pagamento_id[:8]}",
                        "qr_code_exemplo",
                        "pix-copia-cola-exemplo",
                        now,
                        '{"provedor":"smoke","status":"ok"}',
                    ),
                )

                cur.execute(
                    """
                    INSERT INTO auditoria_eventos (id, recurso_tipo, recurso_id, acao, ator_user_id, ip, payload)
                    VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb)
                    """,
                    (
                        auditoria_id,
                        "agendamento",
                        agendamento_id,
                        "criado",
                        user_id,
                        "127.0.0.1",
                        '{"origem":"smoke_test_db"}',
                    ),
                )

                cur.execute(
                    """
                    SELECT nome, cpf_cnpj_mascarado, telefone_mascarado
                    FROM vw_clientes_mascarados
                    WHERE id = %s
                    """,
                    (cliente_id,),
                )
                masked_row = cur.fetchone()

                cur.execute("SELECT lgpd_anonimizar_cliente(%s, %s)", (cliente_id, "smoke test"))
                cur.execute("SELECT nome, cpf_cnpj, telefone, email, anonimizado_em FROM clientes WHERE id = %s", (cliente_id,))
                anon_row = cur.fetchone()

            conn.commit()
        except Exception:
            conn.rollback()
            raise

    if not masked_row:
        raise RuntimeError("Falha ao consultar view mascarada.")
    if not anon_row or anon_row[0] != "Cliente Deletado" or anon_row[1] is not None:
        raise RuntimeError("Falha na anonimização LGPD.")

    print("Smoke test concluido com sucesso.")
    print(f"- user_id: {user_id}")
    print(f"- cliente_id: {cliente_id}")
    print(f"- agendamento_id: {agendamento_id}")
    print(f"- pagamento_id: {pagamento_id}")
    print(f"- mascara cpf: {masked_row[1]}")
    print(f"- cliente anonimizado_em: {anon_row[4]}")


if __name__ == "__main__":
    run_smoke_test()

