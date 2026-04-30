from pathlib import Path
from time import perf_counter

from dotenv import load_dotenv

from app.db.session import get_database_url

load_dotenv()

ROOT = Path(__file__).resolve().parents[1]
SQL_FILES = [
    ROOT / "sql" / "001_initial_schema.sql",
    ROOT / "sql" / "002_security_hardening.sql",
    ROOT / "sql" / "003_baias_bloqueios_notificacoes.sql",
    ROOT / "sql" / "004_equipe_atribuicao_config.sql",
]


def ensure_migrations_table(cur) -> None:
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            filename TEXT PRIMARY KEY,
            applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )


def is_applied(cur, filename: str) -> bool:
    cur.execute("SELECT 1 FROM schema_migrations WHERE filename = %s", (filename,))
    return cur.fetchone() is not None


def mark_applied(cur, filename: str) -> None:
    cur.execute("INSERT INTO schema_migrations (filename) VALUES (%s)", (filename,))


def sentinel_exists(cur, filename: str) -> bool:
    if filename == "001_initial_schema.sql":
        cur.execute(
            """
            SELECT EXISTS (
                SELECT 1
                FROM pg_type t
                WHERE t.typname = 'user_role'
            )
            AND EXISTS (
                SELECT 1
                FROM information_schema.tables
                WHERE table_schema = 'public' AND table_name = 'users'
            )
            """
        )
        return bool(cur.fetchone()[0])

    if filename == "002_security_hardening.sql":
        cur.execute(
            """
            SELECT EXISTS (
                SELECT 1
                FROM pg_proc p
                WHERE p.proname = 'lgpd_anonimizar_cliente'
            )
            """
        )
        return bool(cur.fetchone()[0])

    if filename == "003_baias_bloqueios_notificacoes.sql":
        cur.execute(
            """
            SELECT EXISTS (
                SELECT 1
                FROM information_schema.tables
                WHERE table_schema = 'public' AND table_name = 'baias'
            )
            """
        )
        return bool(cur.fetchone()[0])

    if filename == "004_equipe_atribuicao_config.sql":
        cur.execute(
            """
            SELECT EXISTS (
                SELECT 1
                FROM information_schema.tables
                WHERE table_schema = 'public' AND table_name = 'config_operacional_loja'
            )
            """
        )
        return bool(cur.fetchone()[0])

    return False


def main() -> None:
    try:
        import psycopg
    except ModuleNotFoundError as exc:
        raise SystemExit(
            "Dependencia ausente: psycopg. Rode 'python -m pip install -e .' no mesmo Python usado para executar este script."
        ) from exc

    db_url = get_database_url().replace("postgresql+psycopg://", "postgresql://")
    with psycopg.connect(db_url, autocommit=False) as conn:
        with conn.cursor() as cur:
            ensure_migrations_table(cur)
            conn.commit()

        for sql_file in SQL_FILES:
            with conn.cursor() as cur:
                if is_applied(cur, sql_file.name):
                    print(f"Skipped: {sql_file.name} (already applied)")
                    continue
                if sentinel_exists(cur, sql_file.name):
                    mark_applied(cur, sql_file.name)
                    conn.commit()
                    print(f"Adopted: {sql_file.name} (already present in database)")
                    continue

                started_at = perf_counter()
                try:
                    sql = sql_file.read_text(encoding="utf-8")
                    cur.execute(sql)
                    mark_applied(cur, sql_file.name)
                    conn.commit()
                except Exception:
                    conn.rollback()
                    raise

                elapsed_ms = (perf_counter() - started_at) * 1000
                print(f"Applied: {sql_file.name} ({elapsed_ms:.1f} ms)")


if __name__ == "__main__":
    main()

