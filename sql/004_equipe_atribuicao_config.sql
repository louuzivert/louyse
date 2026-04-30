-- Vínculo dono admin -> funcionários, atribuição de trabalho por agendamento, parâmetros da loja.

ALTER TABLE users ADD COLUMN IF NOT EXISTS supervisor_admin_id VARCHAR(36);

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint WHERE conname = 'fk_users_supervisor_admin'
  ) THEN
    ALTER TABLE users
      ADD CONSTRAINT fk_users_supervisor_admin
      FOREIGN KEY (supervisor_admin_id) REFERENCES users(id) ON DELETE SET NULL;
  END IF;
END $$;

CREATE INDEX IF NOT EXISTS ix_users_supervisor_admin ON users(supervisor_admin_id);

ALTER TABLE agendamentos ADD COLUMN IF NOT EXISTS funcionario_atribuido_id VARCHAR(36);

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint WHERE conname = 'fk_agendamentos_funcionario_atribuido'
  ) THEN
    ALTER TABLE agendamentos
      ADD CONSTRAINT fk_agendamentos_funcionario_atribuido
      FOREIGN KEY (funcionario_atribuido_id) REFERENCES users(id) ON DELETE SET NULL;
  END IF;
END $$;

CREATE INDEX IF NOT EXISTS ix_agendamentos_funcionario_atribuido ON agendamentos(funcionario_atribuido_id);

CREATE TABLE IF NOT EXISTS config_operacional_loja (
    admin_user_id VARCHAR(36) PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    horizonte_agenda_dias INTEGER NOT NULL DEFAULT 14,
    intervalo_slot_minutos INTEGER NOT NULL DEFAULT 15,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT ck_config_horizonte CHECK (horizonte_agenda_dias >= 1 AND horizonte_agenda_dias <= 90),
    CONSTRAINT ck_config_intervalo CHECK (intervalo_slot_minutos >= 5 AND intervalo_slot_minutos <= 180)
);
