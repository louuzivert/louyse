CREATE TYPE user_role AS ENUM ('admin', 'funcionario', 'cliente');
CREATE TYPE categoria_veiculo AS ENUM ('hatch', 'sedan', 'suv', 'picape', 'moto', 'van', 'utilitario', 'outro');
CREATE TYPE pagamento_tipo AS ENUM ('taxa_agendamento', 'pagamento_final');
CREATE TYPE pagamento_status AS ENUM ('pendente', 'confirmado', 'expirado', 'cancelado', 'falha');
CREATE TYPE agendamento_status AS ENUM ('aguardando_pagamento', 'confirmado', 'em_andamento', 'aguardando_pagamento_final', 'finalizado', 'cancelado');

CREATE TABLE users (
    id VARCHAR(36) PRIMARY KEY,
    email VARCHAR(255) NOT NULL UNIQUE,
    senha_hash VARCHAR(255) NOT NULL,
    role user_role NOT NULL,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE clientes (
    id VARCHAR(36) PRIMARY KEY,
    user_id VARCHAR(36) REFERENCES users(id) ON DELETE SET NULL,
    nome VARCHAR(200) NOT NULL,
    cpf_cnpj VARCHAR(32) UNIQUE,
    telefone VARCHAR(32),
    email VARCHAR(255),
    consentimento_termos BOOLEAN NOT NULL DEFAULT FALSE,
    consentimento_termos_em TIMESTAMPTZ,
    versao_termos VARCHAR(32),
    consentimento_notificacao BOOLEAN NOT NULL DEFAULT FALSE,
    consentimento_notificacao_em TIMESTAMPTZ,
    anonimizado_em TIMESTAMPTZ,
    motivo_anonimizacao VARCHAR(255),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT ck_clientes_nome_anonimizado
        CHECK ((anonimizado_em IS NULL) OR (nome = 'Cliente Deletado')),
    CONSTRAINT ck_clientes_termos_timestamp
        CHECK ((consentimento_termos = FALSE) OR (consentimento_termos_em IS NOT NULL)),
    CONSTRAINT ck_clientes_notificacao_timestamp
        CHECK ((consentimento_notificacao = FALSE) OR (consentimento_notificacao_em IS NOT NULL))
);

CREATE INDEX ix_clientes_email ON clientes(email);
CREATE INDEX ix_clientes_anonimizado_em ON clientes(anonimizado_em);

CREATE TABLE veiculos (
    id VARCHAR(36) PRIMARY KEY,
    cliente_id VARCHAR(36) NOT NULL REFERENCES clientes(id) ON DELETE CASCADE,
    placa VARCHAR(16),
    modelo VARCHAR(120) NOT NULL,
    marca VARCHAR(80),
    categoria categoria_veiculo NOT NULL,
    subcategoria VARCHAR(80),
    ano INTEGER,
    ativo BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_veiculos_cliente_placa UNIQUE (cliente_id, placa)
);

CREATE TABLE tipos_lavagem (
    id VARCHAR(36) PRIMARY KEY,
    nome VARCHAR(120) NOT NULL UNIQUE,
    descricao TEXT,
    preco_base NUMERIC(10, 2) NOT NULL,
    ativo BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE matriz_tempo_servico (
    id VARCHAR(36) PRIMARY KEY,
    categoria_veiculo categoria_veiculo NOT NULL,
    subcategoria VARCHAR(80),
    tipo_lavagem_id VARCHAR(36) NOT NULL REFERENCES tipos_lavagem(id) ON DELETE CASCADE,
    duracao_minutos INTEGER NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_matriz_tempo_dimensao_servico UNIQUE (categoria_veiculo, subcategoria, tipo_lavagem_id),
    CONSTRAINT ck_matriz_duracao_positiva CHECK (duracao_minutos > 0)
);

CREATE TABLE agendamentos (
    id VARCHAR(36) PRIMARY KEY,
    cliente_id VARCHAR(36) NOT NULL REFERENCES clientes(id),
    veiculo_id VARCHAR(36) NOT NULL REFERENCES veiculos(id),
    tipo_lavagem_id VARCHAR(36) NOT NULL REFERENCES tipos_lavagem(id),
    inicio_at TIMESTAMPTZ NOT NULL,
    fim_at TIMESTAMPTZ NOT NULL,
    status agendamento_status NOT NULL DEFAULT 'aguardando_pagamento',
    observacoes TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT ck_agendamentos_janela_valida CHECK (fim_at > inicio_at)
);

CREATE INDEX ix_agendamentos_cliente_id ON agendamentos(cliente_id);
CREATE INDEX ix_agendamentos_janela_horario ON agendamentos(inicio_at, fim_at);

CREATE TABLE pagamentos (
    id VARCHAR(36) PRIMARY KEY,
    agendamento_id VARCHAR(36) NOT NULL REFERENCES agendamentos(id),
    tipo pagamento_tipo NOT NULL,
    valor NUMERIC(10, 2) NOT NULL,
    status pagamento_status NOT NULL DEFAULT 'pendente',
    transacao_externa_id VARCHAR(120),
    qr_code TEXT,
    copia_cola TEXT,
    confirmado_em TIMESTAMPTZ,
    payload_gateway JSONB,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT ck_pagamentos_valor_positivo CHECK (valor > 0)
);

CREATE INDEX ix_pagamentos_agendamento_id ON pagamentos(agendamento_id);
CREATE INDEX ix_pagamentos_transacao_externa_id ON pagamentos(transacao_externa_id);
CREATE INDEX ix_pagamentos_status_tipo ON pagamentos(status, tipo);

CREATE TABLE auditoria_eventos (
    id VARCHAR(36) PRIMARY KEY,
    recurso_tipo VARCHAR(120) NOT NULL,
    recurso_id VARCHAR(36) NOT NULL,
    acao VARCHAR(120) NOT NULL,
    ator_user_id VARCHAR(36) REFERENCES users(id) ON DELETE SET NULL,
    ip VARCHAR(64),
    payload JSONB,
    criado_em TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX ix_auditoria_eventos_recurso ON auditoria_eventos(recurso_tipo, recurso_id);
CREATE INDEX ix_auditoria_eventos_criado_em ON auditoria_eventos(criado_em);

