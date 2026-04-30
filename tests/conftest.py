"""Fixtures compartilhadas: schema, Postgres local truncado antes de cada teste."""

from __future__ import annotations

import os

import psycopg
import pytest

from scripts.bootstrap_db import main as bootstrap_db

_REMOTE_DB_MARKERS = (
    "neon.tech",
    "supabase.co",
    "amazonaws.com",
    "azure.com",
    "planetscale",
    "mongodb.net",
)


def _db_url() -> str:
    from app.db.session import get_database_url

    return get_database_url().replace("postgresql+psycopg://", "postgresql://")


def _refuse_remote_test_db() -> None:
    raw = _db_url()
    if os.environ.get("ALLOW_REMOTE_DB_TESTS", "").strip() == "1":
        return
    lower = raw.lower()
    if any(m in lower for m in _REMOTE_DB_MARKERS):
        pytest.skip(
            "DATABASE_URL aponta para banco remoto. Estes testes fazem TRUNCATE e apagam "
            "usuarios, lavagens e dados de demo. Use Postgres local (.env com localhost) ou um "
            "branch descartavel no Neon; se aceitar o risco explicitamente, use ALLOW_REMOTE_DB_TESTS=1."
        )


@pytest.fixture(scope="session", autouse=True)
def ensure_schema() -> None:
    bootstrap_db()


@pytest.fixture()
def conn():
    """Conexão autocommit; TRUNCATE antes do teste (mesmo conjunto de tabelas que segurança)."""
    _refuse_remote_test_db()
    with psycopg.connect(_db_url(), autocommit=True) as connection:
        with connection.cursor() as cur:
            cur.execute(
                """TRUNCATE TABLE
                config_operacional_loja, pagamentos, agendamentos,
                matriz_tempo_servico, tipos_lavagem, veiculos, clientes,
                auditoria_eventos, notificacoes, agenda_bloqueios, baias, users
                RESTART IDENTITY CASCADE"""
            )
        yield connection


@pytest.fixture()
def sqla_session(conn):
    """Mesma sessão SQLAlchemy para várias operações dentro de um teste."""
    from app.db.session import SessionLocal

    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
