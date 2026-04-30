# Louyse — Plataforma operacional para lava-jato

Sistema web integrado (**portal + API**) para **agendamento com pagamento em duas etapas**, **dashboard do dono**, **rotina dos funcionários** e **portal do cliente**, com dados em **PostgreSQL** e regras de negócio no servidor (**FastAPI**).

Este repositório contém código-fonte, scripts de migração, instruções de **uso local**, **implantação em nuvem** e uma **orientação objetiva para demonstração ao solicitante do software**.

---

## Resumo para quem vai avaliar ou receber o produto

- **Um único endereço** na internet (`https://…onrender.com` após implantação) abre **a mesma tela de login** para todos os perfis; o que muda é o menu e as permissões **depois** do login conforme **administrador**, **funcionário** ou **cliente**.
- **Segurança por perfil (JWT)** no backend: cada perfil só consulta ou altera dados permitidos pela regra do negócio.
- Fluxo típico: cliente agenda e paga uma **taxa simbólica de reserva**; a equipe executa na ordem da agenda/Kanban; ao final há **liquidação do valor restante** do serviço (valores vindos das tabelas, não apenas do texto da tela).
- Demonstração técnica detalhada da infraestrutura: **[DEPLOY.md](DEPLOY.md)**.

---

## Como acessar a versão publicada na internet

1. Confirme que o serviço foi implantado (**Render**, ou servidor equivalente) e que o painel indica execução ativa (**Live**).
2. Utilize o endereço público contratado, no formato **`https://<nome-do-servico>.onrender.com`** (o domínio exato aparece **no próprio painel do Render**, em **Web Service**).
3. Teste rápido de disponibilidade: abra **`/health`** nesse mesmo host (por exemplo `https://…onrender.com/health`). Resposta esperada indica API no ar.
4. A **página inicial** (`/`) é o **portal único**. O **Swagger** da API está em **`/docs`** (útil para suporte técnico).
5. Planos gratuitos frequentemente **suspendem instâncias** após período sem acesso — o primeiro acesso após a pausa pode levar alguns segundos para “aquecer”; isso não indica erro de projeto, e sim comportamento da hospedagem.

Detalhes de **Neon (banco Postgres)** + **Render (aplicação)** + variáveis de ambiente ficam centralizadas em **[DEPLOY.md](DEPLOY.md)**.

---

## Perfis do sistema — o que cada um faz após login

| Perfil | Para quem é | O que a pessoa faz no sistema |
|--------|---------------|-------------------------------|
| **Administrador** | Dono / gestão da lava-jato | Visão consolidada: **financeiro**, **relatórios analíticos** (período configurável no dashboard), **Kanban da equipe no dia**, **configuração da loja** (horizonte da agenda e intervalo de slot), cadastro ou ajuste de **tipos de lavagem**, **baias**. Pode também acompanhar a **agenda geral**, atribuir serviços a funcionários e avançar o fluxo operacional dentro das regras de status (**sem regressão**: o pedido não volta de etapa). |
| **Funcionário** | Quem opera os carros na prática | **Kanban próprio** com trabalhos do período e **métricas** (lavagens realizadas e agendadas, tipos e modelos mais frequentes sobre janelas passadas configuráveis), **agenda** com filtros e busca, alteração de estado dos trabalhos até conclusão e **PIX final** tratado quando o cliente paga pelo portal. |
| **Cliente** | Motorista utilizador do lava-jato | **Agendar** pela matriz de durações e ocupação das baias, gerenciar veículos, acompanhar **lista de agendamentos** com filtros, usar **PIX** para **taxa de agendamento** e posteriormente para o **valor restante** do serviço (resumo sempre alinhado ao backend). Também há **cadastro** na própria tela inicial. |

Complemento técnico (rotas REST): todas as chamadas ficam sob o prefixo **`/api`**, conforme **`/docs`**.

---

## Credenciais de demonstração *(ambiente já preparado no banco)*

Após **`python scripts/seed_demo.py`** contra o mesmo banco que a aplicação usa (uso local típico, ou comando equivalente contra o Postgres da hospedagem, **uma vez**, para popular dados fictícios), podem-se usar estas contas apenas para **aula/showcase** — **não são contas corporativas reais**:

| Função típica de teste | E-mail exemplo | Senha |
|------------------------|----------------|--------|
| **Administrador / dono** | `admin@louyse.com.br` | `123456` |
| **Funcionário líder de equipe** | `funcionario@louyse.com.br` | `123456` |
| **Outros funcionários demo** | `func02@louyse.com.br` … `func05@louyse.com.br` | `123456` |
| **Cliente demo** | `cliente@louyse.com.br` e também `cliente.maria@…`, `cliente.joao@…`, `cliente.ana@…` (domínio `louyse.com.br`) | `123456` |

Para **troca integral de usuários fictícios** ou produção estrita sem seed, usar **cadastro do cliente** pela tela e fluxos administrativos adequados aos seus próprios processos internos — o seed é opcional para **cenário pré-preenchido**.

---

## Atualização do projeto no Git e envio à nuvem

Para quem mantém ou evolui o código e precisa disponibilizar versão atualizada aos demais intervenientes ou à hospedagem conectada ao **GitHub**:

```text
git clone https://github.com/<sua-org>/louyse.git   # na primeira cópia (troque pela URL real do fork/repositório)
cd louyse
# … alterações no código …
git add .
git commit -m "descrição curta das mudanças"
git push                                             # atualiza GitHub → Render costuma redesplegar só
```

Credenciais e host do Git (GitHub/GitLab/etc.) ficam aos cuidados de cada organização. O arquivo **`.env` local não deve ir para o Git** (use `.env.example` como modelo apenas com campos esperados).

---

## Publicar ou reproduzir online (infraestrutura)

Guia ponta-a-ponta: **[DEPLOY.md](DEPLOY.md)** — **Postgres Neon** + **Render** (`Dockerfile`, `render.yaml`), variáveis `DATABASE_URL`, `JWT_SECRET` e observação importante: **`JWT_EXPIRE_MINUTES` deve ser um número inteiro (ex.: `720`), nunca um segredo alfanumérico**.

---

## Início rápido (equipe desenvolvimento — ambiente local)

| Passo | Ação |
|--------|------|
| 1 | Copie `.env.example` para `.env` e informe `DATABASE_URL`, `JWT_SECRET` (longo em produção) e opcionais. |
| 2 | Postgres local: por exemplo **`docker compose up -d`** (se houver compose no projeto) ou Postgres instalado manualmente. |
| 3 | `python -m pip install -e .` |
| 4 | `python scripts/bootstrap_db.py` |
| 5 | (Opcional cenário demo) `python scripts/seed_demo.py` — senhas demo indicadas na tabela deste README para `louyse.com.br`. |
| 6 | Servidor recomendado: `python -m uvicorn app.main:app --host 127.0.0.1 --port 8010 --reload --reload-dir app` ou **`scripts/run_api.bat`** / **`powershell -File scripts/run_api.ps1`** — portal `http://127.0.0.1:8010/` · Swagger `/docs`. |

**Evitar dois Uvicorns** em portas diferentes: antes de novo start, opcional **`powershell -File scripts/stop_uvicorn_louyse.ps1`**.

---

## Portal web *(comportamento resumido após login)*

- **Administrador**: dashboard único (**financeiro + relatórios + Kanban da equipe hoje**), tipos de lavagem, configuração e baias, agenda ampla com filtros.
- **Funcionário**: Kanban individual, métricas, agenda com filtros/pesquisa.
- **Cliente**: agendar (tipo de serviço, dados do veículo, dia/slots), PIX conforme estado do agendamento, lista consolidada na área inicial do cliente.

---

## API *(visão rápida)*

Todas as rotas sob `/api` utilizam header **Bearer** nos pontos protegidos, salvo **`POST /api/auth/login`** e **`POST /api/auth/cadastro`**.
Referência sempre atualizada: **`/docs`**.

---

## Banco de dados e migrações

| Arquivo | Conteúdo |
|---------|-----------|
| `sql/001_initial_schema.sql` | Modelagem principal |
| `sql/002_security_hardening.sql` | LGPD, anonimização, triggers |
| `sql/003_baias_bloqueios_notificacoes.sql` | Baias, bloqueios, notificações |
| `sql/004_equipe_atribuicao_config.sql` | Equipe atribuída e loja configurável |

`scripts/bootstrap_db.py` aplica de forma **idempotente**.

---

## Qualidade e validação

Testes sob `tests/` executam **`TRUNCATE`**; em banco **remoto** reconhecido eles são **ignorados** salvo `ALLOW_REMOTE_DB_TESTS=1`.

```text
python -m pytest tests/
python scripts/smoke_test_db.py          # servidor e DB já disponíveis
python scripts/smoke_test_api.py         # API esperada em 127.0.0.1:8010 após seed demo
pip install pytest httpx                 # onde se usa TestClient nos testes
```

---

## Variáveis de ambiente *(referência)*

`DATABASE_URL`, `JWT_SECRET`, `JWT_EXPIRE_MINUTES` (inteiro), `PIX_TAXA_AGENDAMENTO` — ver `.env.example`.

---

Para **uso comercial com dados sensíveis reais**: substituir credenciais, HTTPS gerenciado, políticas de LGPD próprias e integração de PIX real conforme o provedor de pagamentos escolhido.
