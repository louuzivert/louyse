# Louyse — Plataforma Lava Jato LM

Solução de referência que une **banco PostgreSQL** (domínio + LGPD) e **API FastAPI** com **portal web** integrado: operação da equipe, agendamento pelo cliente e fluxo de **PIX** com regras definidas no servidor.

---

## Por que usar

- **Operação em um só lugar**: dashboard, agenda com liberação de horários e visão do cliente.
- **Agendamento inteligente**: duração pela **matriz de tempo** (serviço × categoria do veículo), janela comercial em **America/Sao_Paulo** (8h–18h), respeitando **ocupação e bloqueios por baia**.
- **Segurança de demonstração evoluída**: **JWT**, senha com **bcrypt**, rotas com **perfil** (admin, funcionário, cliente) e **dados filtrados no backend** por sessão.
- **PIX de taxa de agendamento**: valor **fixo configurável** (padrão **R$ 10,00**), aplicado no servidor independentemente do que o front enviar.
- **Base alinhada à LGPD**: consentimento com carimbo de tempo, anonimização referencial, view mascarada e rotinas SQL de hardening.

---

## Publicar online (link estável)

Guia passo a passo: **[DEPLOY.md](DEPLOY.md)** — Postgres na **Neon**, app na **Render** (`Dockerfile` + `render.yaml`). A URL pública fica no painel do Render (`https://…onrender.com`).

---

## Início rápido (ambiente local)

| Passo | Ação |
|--------|------|
| 1 | Copie `.env.example` para `.env` e informe `DATABASE_URL` e `JWT_SECRET` (em produção, use segredo longo e exclusivo). |
| 2 | Suba o PostgreSQL: `docker compose up -d` |
| 3 | Instale o projeto: `python -m pip install -e .` |
| 4 | Aplique o schema: `python scripts/bootstrap_db.py` |
| 5 | (Opcional) Dados demo: `python scripts/seed_demo.py` → senha **123456** para todos os usuários demo. Se aparecer *Credenciais inválidas* no login, rode o seed de novo (ele reaplica o hash bcrypt). |
| 6 | Suba a API na **porta 8010** (padrão do projeto e do `scripts/smoke_test_api.py`; evita ficar com duas instâncias em 8000 e 8010): `python -m uvicorn app.main:app --host 127.0.0.1 --port 8010 --reload --reload-dir app`, ou **`scripts/run_api.bat`** / **`powershell -File scripts/run_api.ps1`** → [Swagger](http://127.0.0.1:8010/docs) · [Portal](http://127.0.0.1:8010/) |

**Servidor único**: antes de subir de novo, encerre instâncias antigas — no PowerShell: `powershell -File scripts/stop_uvicorn_louyse.ps1` (fecha só processos `uvicorn` … `app.main:app`).

**Login “credenciais inválidas”**: use o e-mail **`admin@louyse.com.br`** (ou `funcionario@` / `cliente@` no mesmo domínio) com senha **`123456`**. Depois de puxar alterações no código, rode de novo **`python -m pip install -e .`** e **`python scripts/seed_demo.py`** até o seed terminar sem traceback (ele grava os hashes bcrypt no Postgres).

---

## Portal web (demo)

Após login, a experiência muda pelo perfil:

- **Administrador / Funcionário**: dashboard operacional com agenda em tempo real.  
  - **Admin (dono)**: dashboard unificado com kanban da equipe, financeiro e relatorios graficos (60 dias), atraso em aberto, cadastro de tipos e ajuste de baias/config da loja.
  - **Funcionario**: kanban proprio com troca de status, metricas visuais (feitas hoje, agendadas hoje, modelos e tipos mais frequentes) e agenda com filtros/pesquisa.
- **Cliente**: início, novo agendamento (horários sugeridos com **baia** quando existirem no banco), **PIX** (taxa exibida como fixa **R$ 10,00**) e lista de agendamentos.

Os atalhos *Admin*, *Funcionário* e *Cliente* na tela de login preenchem os e-mails demo após rodar `seed_demo.py`.

---

## API em resumo

Todas as rotas sob `/api` exigem **Bearer token** nos endpoints protegidos, exceto **`POST /api/auth/login`** e **`POST /api/auth/cadastro`**.

**Autenticação e cliente**

- `POST /api/auth/login` · `POST /api/auth/cadastro`
- `GET /api/clientes/me` (cliente autenticado)
- `GET` / `POST /api/clientes` (equipe)

**Cadastros auxiliares**

- `GET` / `POST /api/veiculos` · `GET /api/tipos-lavagem` · `POST` / `PATCH /api/tipos-lavagem` e `.../{id}` (somente **admin**)
- `GET /api/baias` (equipe) · `POST /api/baias` (somente **admin**)
- `GET` / `PATCH /api/config-loja` (**horizonte da agenda** e intervalo de slots por loja)

**Agenda e operação**

- `GET /api/agendamentos/horarios-disponiveis`
- `POST /api/agendamentos` (cliente: só si; admin/funcionário: também em nome do cliente)
- `GET /api/agendamentos` · `GET /api/agendamentos/painel` · `PATCH /api/agendamentos/{id}/status`
- `GET` / `POST /api/agenda/bloqueios`

**Pagamentos e visão gerencial**

- `POST /api/pagamentos` · `GET /api/pagamentos`
- `GET /api/dashboard/resumo` · `GET /api/relatorios/servicos` · `GET /api/caixa/fila`
- `GET /api/admin/financeiro/resumo` · `GET /api/admin/analytics/resumo?dias=60`
- `GET /api/funcionario/me/kanban` · `GET /api/funcionario/me/metricas?dias=60`

**Notificações**

- `GET /api/notificacoes` · `PATCH /api/notificacoes/{id}`

**Sistema**

- `GET /health` (fora do prefixo `/api`)

A documentação interativa em `/docs` reflete sempre o estado atual das rotas e modelos.

---

## Banco de dados e migrações

| Arquivo | Conteúdo |
|---------|-----------|
| `sql/001_initial_schema.sql` | Modelo principal (usuários, clientes, veículos, agenda, pagamentos, etc.) |
| `sql/002_security_hardening.sql` | LGPD, triggers de `updated_at`, funções de anonimização |
| `sql/003_baias_bloqueios_notificacoes.sql` | Baias, bloqueios de agenda e notificações |

O script `scripts/bootstrap_db.py` aplica migrações de forma **idempotente** (`Applied` · `Adopted` · `Skipped` conforme `schema_migrations`).

---

## Qualidade e validação

**Atenção:** os testes sob `tests/` (incluem `test_database_security.py` e **`test_payment_restante_taxa.py`**) fazem **`TRUNCATE`** nas mesmas tabelas antes de cada caso. Neon e outros hosts remotos são **ignorados automaticamente**, salvo `ALLOW_REMOTE_DB_TESTS=1`. Para desenvolvimento com Neon, não use o mesmo banco do portal; prefira Postgres local ou rode só `seed_demo.py` depois.

```text
python -m pytest tests/
python scripts/smoke_test_db.py
python scripts/smoke_test_api.py
```

O smoke da API espera servidor em **`127.0.0.1:8010`** e usuário admin demo com bcrypt (após `seed_demo.py`). Ajuste a URL em `scripts/smoke_test_api.py` se usar outra porta.

**Venv no Windows**: `python -m venv venv` → `.\venv\Scripts\Activate.ps1` → `pip install -e .` e deps de teste: `pip install pytest httpx` (o `TestClient` do FastAPI exige `httpx`).

---

## Estrutura útil para o time

```text
app/
  api/routes.py    # Contrato HTTP e regras de negócio expostas
  main.py          # FastAPI + frontend estático
  models/          # Entidades e enums
  security.py      # JWT e hash de senha
sql/               # Migrações versionadas
scripts/           # Bootstrap, seed e smokes
tests/             # Postgres (truncate): segurança LGPD + pagamento final menos taxa
```

---

## Variáveis de ambiente (referência)

Definidas em `.env` a partir do exemplo do repositório: `DATABASE_URL`, `JWT_SECRET`, `JWT_EXPIRE_MINUTES` e `PIX_TAXA_AGENDAMENTO` (padrão **10.00**).

Para **demonstração comercial**, mantenha o Swagger e o portal em rede confiável; em **produção**, troque segredos, HTTPS e integrações reais de pagamento.
