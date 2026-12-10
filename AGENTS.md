# AGENTS.md — Microserviço de e-mails

## Project

Microserviço Python responsável pelos e-mails da **Formação Python: Primeiros Passos**.

- Repositório/local: `/home/felipe/Documentos/send_e-mails`
- Projeto principal: `/home/felipe/Documentos/landing_page/landing-page`
- Stack: Python 3.13+, `httpx`, `psycopg`, Resend (API HTTP), GitHub Actions e Neon PostgreSQL.
- Não é um servidor web. A execução acontece por workflows do GitHub Actions.

## Mission

1. Quando um aluno se cadastrar, enviar um e-mail de boas-vindas imediatamente.
2. Nos dias seguintes, enviar um e-mail por dia durante 2 dias.
3. Cada disparo diário deve ser para todos os alunos ao mesmo tempo.
4. O texto é padronizado; apenas o nome do aluno é personalizado, usando o nome do banco.
5. Tudo deve ser idempotente, observável e seguro.

## System context

```text
Frontend (Render Static)
        │ POST /api/students
        ▼
FastAPI (Render) ───────────► Neon PostgreSQL
        │                        │
        │ repository_dispatch    │ SELECT public.students
        ▼                        │ INSERT/UPDATE automation.email_deliveries
GitHub Actions ──────────────────┘
        │ HTTPS
        ▼
Resend API ──► aluno
```

- O cadastro é persistido pelo backend principal em `public.students`.
- O microserviço lê `public.students` e escreve apenas no schema `automation`.
- O backend principal dispara o welcome via `repository_dispatch`.
- Um cron diário envia os e-mails de acompanhamento e também reenvia welcomes pendentes caso o dispatch falhe.

## Decisions already made

- Microserviço em repositório separado.
- GitHub Actions como executor:
  - `repository_dispatch` para o welcome imediato.
  - `schedule` para os envios diários.
  - `workflow_dispatch` para testes manuais e dry-run.
- Banco: Neon Free, com role `email_worker`.
- Provedor de e-mail: Resend via API HTTP. Não usar SMTP.
- Fuso de referência: `America/Sao_Paulo`. O cron do GitHub Actions é em UTC.
- O backend principal continua responsável pelo cadastro; o microserviço não altera `public.students`.

## Open decisions

Confirmar antes de implementar algo que dependa delas:

1. **Agendamento dos 2 e-mails:** datas fixas para toda a turma (premissa atual) ou D+1/D+2 após o cadastro de cada aluno.
   - Se for por aluno, será necessário adicionar `created_at`/`signup_date` em `public.students` e coordenar a alteração com o projeto principal.
2. **Welcome imediato:** via `repository_dispatch` (premissa atual) ou envio direto pelo backend/provedor.
3. **Provedor:** Resend é o exemplo; se mudar, isolar o cliente em `email_provider.py`.
4. **Domínio remetente:** verificar domínio no provedor e configurar SPF/DKIM/DMARC antes de enviar para alunos reais.

## Database

### Leitura

`public.students`:

| Coluna | Uso |
|---|---|
| `id` | chave para o delivery log |
| `nome` | personalização do e-mail |
| `email` | destinatário |

- A role `email_worker` deve ter `SELECT` em `public.students`.
- A tabela pertence a `landing_app`.
- No Neon, `neondb_owner` não é dono da tabela e não pode conceder privilégio diretamente. Para grants, use `SET ROLE landing_app;` ou conecte como `landing_app`.
- Não alterar `public.students` neste projeto.

### Escrita

Criar e administrar o schema `automation`:

```sql
CREATE SCHEMA IF NOT EXISTS automation AUTHORIZATION email_worker;

CREATE TABLE IF NOT EXISTS automation.email_deliveries (
  id BIGSERIAL PRIMARY KEY,
  student_id BIGINT NOT NULL REFERENCES public.students(id) ON DELETE CASCADE,
  template_key TEXT NOT NULL,
  scheduled_for DATE NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending',
  attempts INTEGER NOT NULL DEFAULT 0,
  provider_message_id TEXT,
  last_error TEXT,
  sent_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (student_id, template_key, scheduled_for)
);
```

- `template_key`: `welcome`, `day_1`, `day_2`.
- A constraint UNIQUE é a garantia de idempotência.
- Antes de enviar: `INSERT ... ON CONFLICT DO NOTHING`. Só envie se o registro foi criado.
- Depois do envio: atualizar `status`, `provider_message_id`, `sent_at`.
- Em falha: `status='failed'`, `attempts += 1`, `last_error`, com limite de tentativas.
- Usar `public.students` explicitamente nas queries; não depender de `search_path` com PgBouncer.

### Conexões

- `DATABASE_URL`: URL pooled (`-pooler`) para a aplicação.
- `DIRECT_DATABASE_URL`: URL direct para migrations/DDL, se necessário.
- Com `psycopg`, usar `postgresql://...`; com SQLAlchemy, `postgresql+psycopg://...`.
- Manter `sslmode=require` e `channel_binding=require`.
- Senhas do Neon contêm caracteres URL-encoded (`%40`, `%24`). Não decodificar.

## Environment variables

```env
DATABASE_URL=postgresql://email_worker:SENHA@ep-xxxx-pooler.../landing_page?sslmode=require&channel_binding=require
DIRECT_DATABASE_URL=postgresql://email_worker:SENHA@ep-xxxx.../landing_page?sslmode=require&channel_binding=require
EMAIL_API_KEY=re_...
EMAIL_FROM="Formação Python <onboarding@resend.dev>"
EMAIL_REPLY_TO=contato@seudominio.com
TEST_EMAIL=seu-email@exemplo.com
DRY_RUN=true
TZ=America/Sao_Paulo
```

- `DATABASE_URL` usa a role `email_worker`, nunca `landing_app` ou `neondb_owner`.
- `EMAIL_API_KEY` é secret e nunca vai para o repositório.
- `EMAIL_FROM` precisa ser um remetente autorizado pelo provedor. Para testes no Resend, use `onboarding@resend.dev` e envie apenas para o e-mail dono da conta.
- `DRY_RUN=true` simula o envio e não chama o provedor.
- `TEST_EMAIL` restringe testes a um destinatário seguro.
- No GitHub Actions, os secrets devem ter os mesmos nomes.

## Welcome imediato

O backend principal, após o commit do aluno, chama:

```http
POST https://api.github.com/repos/<owner>/<repo>/dispatches
Authorization: Bearer <GITHUB_DISPATCH_TOKEN>
Content-Type: application/json

{
  "event_type": "welcome_email",
  "client_payload": {
    "student_id": 123,
    "nome": "Maria Silva",
    "email": "maria@exemplo.com"
  }
}
```

- O token fica no Render como `GITHUB_DISPATCH_TOKEN`, com permissão mínima de `contents: write` no repositório do microserviço.
- O workflow escuta `repository_dispatch` com `types: [welcome_email]`.
- Validar o payload; se faltar `student_id`/`email`, logar e encerrar sem enviar.
- Se o dispatch falhar, o backend não deve quebrar o cadastro; o cron diário deve enviar welcomes pendentes.

## Workflow do GitHub Actions

Um único workflow pode ter os três gatilhos:

```yaml
on:
  repository_dispatch:
    types: [welcome_email]
  schedule:
    - cron: "0 12 * * *"   # 09:00 America/Sao_Paulo
  workflow_dispatch:
    inputs:
      template:
        type: choice
        options: [welcome, day_1, day_2]
      dry_run:
        type: boolean
        default: true
```

Regras:

- `permissions: contents: read`.
- `concurrency: { group: email-sender, cancel-in-progress: false }`.
- `timeout-minutes: 15`.
- Rodar apenas na branch default para `schedule`.
- Usar `workflow_dispatch` + `DRY_RUN=true` antes de habilitar o schedule.
- O cron é UTC; o script decide o template/data com `zoneinfo.ZoneInfo("America/Sao_Paulo")`.
- O GitHub pode atrasar o schedule; não usar para horário exato.
- Em repositório público, workflows agendados podem ser desativados após 60 dias sem atividade.

## Email provider

- Usar API HTTP do Resend (ou provedor equivalente) com `httpx`.
- Não usar SMTP.
- Tratar `429` e `5xx` com retry/backoff.
- Limitar concorrência (ex.: 5 envios simultâneos).
- Usar `Idempotency-Key` quando o provedor suportar.
- Personalizar o nome com segurança:

```python
import html
nome = html.escape(student["nome"].strip()) or "aluno(a)"
```

- Para 40 alunos, envio em lote com concorrência limitada é suficiente.
- Não enviar para e-mail vazio/inválido; o backend já valida, mas o microserviço deve ignorar registros inválidos e logar.

## Estrutura sugerida

```text
send_e-mails/
├── app/
│   ├── __init__.py
│   ├── config.py          # env vars
│   ├── db.py              # conexão e queries
│   ├── templates.py       # welcome, day_1, day_2
│   ├── email_provider.py  # Resend/httpx
│   ├── deliveries.py      # claim, send, mark, retry
│   ├── migrate.py         # schema automation
│   └── main.py            # entrypoint do job
├── tests/
├── .github/workflows/emails.yml
├── requirements.txt
├── requirements-dev.txt
├── .env.example
└── README.md
```

## Commands

```bash
cd /home/felipe/Documentos/send_e-mails

python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt

cp .env.example .env
# preencher .env com os secrets

python -m app.migrate
python -m app.main --dry-run
pytest
ruff check .
```

## Testing

- Testar templates: `welcome`, `day_1`, `day_2`, com nome normal, vazio e com caracteres especiais.
- Testar idempotência: executar o mesmo job duas vezes e garantir um único envio.
- Testar falha do provedor: status `failed`, `attempts` incrementado.
- Testar datas/fuso: UTC do GitHub × `America/Sao_Paulo`.
- Testar `DRY_RUN=true` e `TEST_EMAIL`.
- Nunca enviar e-mails reais em testes automatizados.
- Fazer um teste manual real apenas para o seu próprio e-mail antes de liberar para alunos.

## Security and privacy

- Usar a role `email_worker`, com privilégio mínimo.
- Não usar `landing_app`/`neondb_owner` como credencial da aplicação.
- Secrets apenas em `.env` local, GitHub Actions Secrets e Render Secrets.
- Não logar e-mail completo; usar `student_id` ou mascarar.
- Não commitar `.env`, `DATABASE STRINGS.txt` ou chaves.
- LGPD: consentimento, opt-out, retenção de logs e cuidado com alunos menores de idade.
- O domínio remetente deve ter SPF/DKIM/DMARC.
- Se o aluno pedir descadastro, registrar e não enviar novamente.

## Gotchas

- `public.students` pertence a `landing_app`; `neondb_owner` não pode conceder privilégio diretamente. Use `SET ROLE landing_app;` ou conecte como `landing_app` para o `GRANT`.
- `email_worker` precisa de `USAGE` em `public` e `SELECT` em `public.students`.
- A senha do Neon contém `%40`/`%24`; não decodifique.
- Se usar Alembic, escape `%` como `%%` ao definir a URL no config.
- Use `public.students` explicitamente por causa do PgBouncer.
- A tabela `students` não tem `created_at`; o agendamento por aluno exigiria mudança de schema.
- O cron do GitHub Actions é UTC.
- O Render free hiberna; o welcome via `repository_dispatch` pode ter latência.
- Resend em modo de teste só envia para o dono da conta até o domínio ser verificado.

## Out of scope

- Não alterar o frontend nem o backend principal, exceto documentar/integrar o `repository_dispatch`.
- Não alterar o schema `public.students` sem coordenação.
- Não criar endpoints HTTP públicos neste microserviço.
- Não usar SMTP.
- Não implementar a plataforma de alunos ou pagamentos aqui.

## Definition of done

- [ ] `.env.example` documentado e `.env` fora do Git.
- [ ] Schema `automation.email_deliveries` criado.
- [ ] Leitura de `public.students` funcionando com `email_worker`.
- [ ] Welcome personalizado enviado após `repository_dispatch`.
- [ ] `day_1` e `day_2` enviados em lote para todos os alunos.
- [ ] Idempotência comprovada por teste.
- [ ] `DRY_RUN` e `TEST_EMAIL` funcionando.
- [ ] Workflow com `repository_dispatch`, `schedule` e `workflow_dispatch`.
- [ ] Logs sem PII.
- [ ] README com configuração de secrets e execução.
