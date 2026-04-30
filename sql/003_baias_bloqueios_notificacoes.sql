CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE TABLE IF NOT EXISTS baias (
    id VARCHAR(36) PRIMARY KEY,
    nome VARCHAR(120) NOT NULL,
    ativo BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

DROP TRIGGER IF EXISTS trg_baias_touch_updated_at ON baias;
CREATE TRIGGER trg_baias_touch_updated_at
BEFORE UPDATE ON baias
FOR EACH ROW
EXECUTE FUNCTION touch_updated_at();

CREATE TABLE IF NOT EXISTS agenda_bloqueios (
    id VARCHAR(36) PRIMARY KEY,
    funcionario_user_id VARCHAR(36) NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    baia_id VARCHAR(36) REFERENCES baias(id) ON DELETE SET NULL,
    inicio_at TIMESTAMPTZ NOT NULL,
    fim_at TIMESTAMPTZ NOT NULL,
    observacao VARCHAR(255),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT ck_agenda_bloqueios_janela CHECK (fim_at > inicio_at)
);

CREATE INDEX IF NOT EXISTS ix_agenda_bloqueios_janela ON agenda_bloqueios(inicio_at, fim_at);
CREATE INDEX IF NOT EXISTS ix_agenda_bloqueios_funcionario ON agenda_bloqueios(funcionario_user_id);

ALTER TABLE agendamentos ADD COLUMN IF NOT EXISTS baia_id VARCHAR(36);
DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM information_schema.table_constraints
    WHERE constraint_schema = 'public'
      AND table_name = 'agendamentos'
      AND constraint_name = 'fk_agendamentos_baia'
  ) THEN
    ALTER TABLE agendamentos
      ADD CONSTRAINT fk_agendamentos_baia
      FOREIGN KEY (baia_id) REFERENCES baias(id) ON DELETE SET NULL;
  END IF;
END $$;

CREATE INDEX IF NOT EXISTS ix_agendamentos_baia_id ON agendamentos(baia_id);

CREATE TABLE IF NOT EXISTS notificacoes (
    id VARCHAR(36) PRIMARY KEY,
    user_id VARCHAR(36) NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    titulo VARCHAR(160) NOT NULL,
    mensagem TEXT,
    lida BOOLEAN NOT NULL DEFAULT FALSE,
    criado_em TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS ix_notificacoes_user ON notificacoes(user_id, lida, criado_em);
