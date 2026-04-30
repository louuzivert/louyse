# Publicar Louyse (Render + Neon)

Este projeto entrega **API + página web** num único domínio. O frontend chama `/api/...` com URLs relativas, então você sobe **um** serviço web e já funciona para visitantes externos.

---

## 1. Repositório Git

1. Suba o código para GitHub/GitLab Bitbucket (`git push`).
2. Você vai conectar esse repositório ao Render na etapa abaixo.

---

## 2. Banco PostgreSQL na Neon

1. Crie um projeto em [https://neon.tech](https://neon.tech).
2. Crie um banco (ex.: `neondb`) e copie a **connection string** (formato `postgresql://...@...neon.tech/neondb?sslmode=require`).
3. Guarde esse valor como `DATABASE_URL`.

A aplicação aceita URL `postgresql://` ou `postgresql+psycopg://`; a Neon recomenda **`sslmode=require`** na própria string.

---

## 3. Deploy no Render

1. Acesse [https://render.com](https://render.com) e crie conta (GitHub SSO é comum).
2. **New** → **Blueprint** → conecte o repositório e selecione o arquivo `render.yaml` **ou**
3. **New** → **Web Service** → conecte o repositório e configure manualmente:

| Campo | Valor |
|--------|--------|
| **Language** | **Docker** (recomendado) |
| **Dockerfile Path** | `Dockerfile` |
| **Instance type** | Free (se disponível para Docker no seu plano) ou Starter |

Variáveis de ambiente obrigatórias:

| Nome | Exemplo |
|------|---------|
| `DATABASE_URL` | string completa copiada da Neon |
| `JWT_SECRET` | string longa e aleatória (mínimo ~32 caracteres em produção) |
| `JWT_EXPIRE_MINUTES` | **número inteiro** (ex.: `720`). Não coloque o segredo JWT aqui — senão a app cai com `ValueError` ao subir. |

Opcional:

| Nome | Padrão |
|------|--------|
| `JWT_EXPIRE_MINUTES` | `720` |
| `PIX_TAXA_AGENDAMENTO` | `10.00` |

**Start:** O `Dockerfile` já executa `python scripts/bootstrap_db.py` antes do Uvicorn, aplicando migrações SQL de forma idempotente. Não rode `seed_demo.py` automaticamente em produção (apenas se quiser dados de demo **com consciência** de que vai popular contas fictícias).

Após o primeiro deploy bem-sucedido, o Render mostra a URL:

- **`https://<nome-do-servico>.onrender.com`** — use como link público principal.
- Portal: **`/`** · Swagger: **`/docs`** · Saúde: **`/health`**

---

## 4. Criar dono/admin e dados iniciais (produção)

Depois que o sistema estiver no ar:

1. **Cadastro pelo portal** (/): use **Cadastro cliente** para um usuário de teste, ou
2. **Shell do Render**: **Manual Deploy** não é obrigatório; use **Shell** (quando disponível no plano) ou rode localmente contra o Neon:

   ```bash
   # Na sua máquina, com mesmo DATABASE_URL da Neon no .env:
   python scripts/seed_demo.py
   ```

   Use só se aceitar dados demo (vários usuários senha demo). Para produção real, prefira criar usuários via fluxo próprio ou script administrativo sob medida.

---

## 5. Cold start no plano Free

No free tier o serviço **hiberna** sem tráfego. O primeiro acesso pode levar ~30–60 s para “acordar”. Combine isso ao mostrar ao cliente.

Para URL sempre estável, o link oficial é sempre o mesmo `*.onrender.com`; o que pode demorar é a **primeira resposta** após inatividade.

---

## 6. Checklist rápido

- [ ] `DATABASE_URL` da Neon configurada no Render  
- [ ] `JWT_SECRET` forte definido  
- [ ] Deploy concluído e `/health` retorna OK  
- [ ] Login `/` funcionando ou seed/conta criada conforme política sua  

---

## 7. Deploy falhou — log com traceback no Uvicorn

Mensagens do tipo **“while loading `app.main` → `routes.py` linha 14 → `from app.api.deps import …`”** significam: o Python **travou ao carregar o módulo** `app.api.deps` (ou algo que ele importa logo em seguida: `session`, `models`, `security`). A causa real está na **última linha do traceback** nos logs (por exemplo `ModuleNotFoundError`, `ImportError`, `ValueError`, `sqlalchemy.exc.ArgumentError`).

Confira:

1. No GitHub existe o arquivo **`app/api/deps.py`**? Abra: `https://github.com/SEU_USUARIO/louyse/tree/main/app/api`.
2. **`DATABASE_URL`** no Render está preenchida e **completa**. Se a senha do Neon tiver caracteres como `@`, `#`, `:` ou espaços, pode ser preciso **codificar a senha na URL** ([Neon: connection string](https://neon.tech/docs/connect/connection-errors)) ou regenerar senha mais simples só para teste.
3. Após alterar o código (ex.: `Dockerfile`), faça **commit + push** para o GitHub e espere o Render **rebuildar**.

---

## Alternativa rápida (só demo, não é “deploy estável enterprise”)

Túnel a partir da sua máquina (ngrok/cloudflared) apontando para `8010`: serve para vídeo/demo imediato, não substitui hosting em nuvem.
