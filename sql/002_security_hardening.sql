CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE OR REPLACE FUNCTION touch_updated_at()
RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = now();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_users_touch_updated_at ON users;
CREATE TRIGGER trg_users_touch_updated_at
BEFORE UPDATE ON users
FOR EACH ROW
EXECUTE FUNCTION touch_updated_at();

DROP TRIGGER IF EXISTS trg_clientes_touch_updated_at ON clientes;
CREATE TRIGGER trg_clientes_touch_updated_at
BEFORE UPDATE ON clientes
FOR EACH ROW
EXECUTE FUNCTION touch_updated_at();

DROP TRIGGER IF EXISTS trg_veiculos_touch_updated_at ON veiculos;
CREATE TRIGGER trg_veiculos_touch_updated_at
BEFORE UPDATE ON veiculos
FOR EACH ROW
EXECUTE FUNCTION touch_updated_at();

DROP TRIGGER IF EXISTS trg_tipos_lavagem_touch_updated_at ON tipos_lavagem;
CREATE TRIGGER trg_tipos_lavagem_touch_updated_at
BEFORE UPDATE ON tipos_lavagem
FOR EACH ROW
EXECUTE FUNCTION touch_updated_at();

DROP TRIGGER IF EXISTS trg_matriz_tempo_servico_touch_updated_at ON matriz_tempo_servico;
CREATE TRIGGER trg_matriz_tempo_servico_touch_updated_at
BEFORE UPDATE ON matriz_tempo_servico
FOR EACH ROW
EXECUTE FUNCTION touch_updated_at();

DROP TRIGGER IF EXISTS trg_agendamentos_touch_updated_at ON agendamentos;
CREATE TRIGGER trg_agendamentos_touch_updated_at
BEFORE UPDATE ON agendamentos
FOR EACH ROW
EXECUTE FUNCTION touch_updated_at();

DROP TRIGGER IF EXISTS trg_pagamentos_touch_updated_at ON pagamentos;
CREATE TRIGGER trg_pagamentos_touch_updated_at
BEFORE UPDATE ON pagamentos
FOR EACH ROW
EXECUTE FUNCTION touch_updated_at();

CREATE OR REPLACE FUNCTION mask_document(value TEXT)
RETURNS TEXT AS $$
BEGIN
    IF value IS NULL THEN
        RETURN NULL;
    END IF;
    IF length(value) <= 4 THEN
        RETURN repeat('*', length(value));
    END IF;
    RETURN repeat('*', greatest(length(value) - 4, 0)) || right(value, 4);
END;
$$ LANGUAGE plpgsql IMMUTABLE;

CREATE OR REPLACE VIEW vw_clientes_mascarados AS
SELECT
    id,
    nome,
    mask_document(cpf_cnpj) AS cpf_cnpj_mascarado,
    CASE
        WHEN telefone IS NULL THEN NULL
        WHEN length(telefone) <= 4 THEN repeat('*', length(telefone))
        ELSE repeat('*', length(telefone) - 4) || right(telefone, 4)
    END AS telefone_mascarado,
    consentimento_termos,
    consentimento_termos_em,
    versao_termos,
    consentimento_notificacao,
    consentimento_notificacao_em,
    anonimizado_em,
    created_at
FROM clientes;

CREATE OR REPLACE FUNCTION lgpd_anonimizar_cliente(p_cliente_id VARCHAR(36), p_motivo VARCHAR(255))
RETURNS VOID AS $$
BEGIN
    UPDATE clientes
    SET
        nome = 'Cliente Deletado',
        cpf_cnpj = NULL,
        telefone = NULL,
        email = NULL,
        consentimento_notificacao = FALSE,
        anonimizado_em = now(),
        motivo_anonimizacao = p_motivo
    WHERE id = p_cliente_id;
END;
$$ LANGUAGE plpgsql;

