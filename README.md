# send-e-mails

Microservico responsavel pelos e-mails da **Formacao Python: Primeiros Passos**.
Nao e um servidor web: roda por GitHub Actions (`repository_dispatch`, `schedule` e
`workflow_dispatch`) e envia pela API HTTP do Resend.

## Como funciona

1. O backend principal cadastra o aluno em `public.students` e dispara um
   `repository_dispatch` (`welcome_email`).
2. Este servico envia o **welcome** imediatamente.
3. Um cron diario envia **day_1** (D+1) e **day_2** (D+2) por aluno.
4. O agendamento e ancorado em `automation.email_deliveries.scheduled_for` da linha
   `welcome` (sem alterar `public.students`).
5. No primeiro cron, alunos sem welcome recebem o welcome no dia e entram na
   sequencia normal.

Todas as escritas ficam no schema `automation`; `public.students` e somente leitura.

### Idempotencia

`automation.email_deliveries` tem `UNIQUE (student_id, template_key, scheduled_for)`.
O envio usa `INSERT ... ON CONFLICT DO NOTHING` antes de chamar o provedor, entao rodar
o mesmo job duas vezes nao duplica e-mails.

## Modo restrito sem dominio proprio (importante)

O servico foi **projetado para enviar para todos os alunos**, em lote, com D+1/D+2 e
idempotencia. Porem, no deploy atual ele opera em **modo restrito** e envia apenas para
**um aluno**: aquele cujo e-mail e o dono da conta Resend.

Motivo: **nao ha dominio proprio verificado** e **nao ha verba para comprar um dominio**.
Sem dominio verificado, o Resend em modo de teste (`onboarding@resend.dev`) so entrega
para o e-mail dono da conta. Por isso aplicamos uma allowlist no codigo via
`ALLOWED_RECIPIENTS`: alunos fora da allowlist sao filtrados antes do claim, sem gerar
linha no banco e sem envio.

### Como liberar para todos os alunos

1. Verificar um dominio no provedor e configurar **SPF, DKIM e DMARC**.
2. Trocar `EMAIL_FROM` para um remetente do dominio verificado.
3. Esvaziar `ALLOWED_RECIPIENTS` (vazio = todos os alunos elegiveis).
4. Rodar `workflow_dispatch` com `dry_run=true`.
5. Liberar envio real (`DRY_RUN=false` / `ENABLE_SCHEDULE=true`).

Nenhuma mudanca de codigo e necessaria; a limitacao e apenas configuracao.

## Estrutura

```text
app/
  config.py          # env vars
  db.py              # repositorio Postgres (psycopg)
  templates.py       # loader dos templates
  email_templates/   # conteudo editavel dos e-mails
  email_provider.py  # Resend via httpx (retry/backoff/idempotency)
  deliveries.py      # claim, send, mark, retry, opt-out
  migrate.py         # DDL do schema automation
  main.py            # CLI (welcome / scheduled)
tests/
.github/workflows/emails.yml
```

## Templates dos e-mails (onde escrever o conteudo)

Todo o conteudo fica em `app/email_templates/`. Existem 9 arquivos, 3 por e-mail:

```text
app/email_templates/
  welcome.subject.txt   welcome.body.html   welcome.body.txt
  day_1.subject.txt     day_1.body.html     day_1.body.txt
  day_2.subject.txt     day_2.body.html     day_2.body.txt
```

Para cada e-mail, basta substituir o conteudo destes arquivos:

- `*.subject.txt`: uma unica linha, so o assunto (sem HTML).
- `*.body.html`: corpo em HTML (links absolutos, sem `<script>`).
- `*.body.txt`: mesma mensagem em texto puro (fallback/entregabilidade).

Regras:

- Use `{{ nome }}` onde deve aparecer o nome do aluno (unico placeholder). Pode repetir
  quantas vezes quiser em assunto, HTML e texto.
- No `.html` o nome e escapado automaticamente; no `.txt` vai como texto puro.
- Nome vazio vira `aluno(a)`.
- Os arquivos atuais sao **placeholders provisorios**: troque o texto mantendo os
  arquivos com os mesmos nomes.
- Se algum arquivo ficar vazio, o envio falha com erro claro (`Template vazio: ...`),
  evitando mandar e-mail em branco.

Exemplo de `day_1.body.html`:

```html
<p>Ola, {{ nome }}!</p>
<p>Hoje vamos dar o primeiro passo da Formacao Python.</p>
<p><a href="https://exemplo.com/aula-1">Acessar a aula 1</a></p>
```

## Variaveis de ambiente

| Variavel | Obrigatoria | Descricao |
|---|---|---|
| `DATABASE_URL` | sim | URL pooled (`-pooler`) da role `email_worker` |
| `DIRECT_DATABASE_URL` | sim | URL direct (DDL/migrations) |
| `DB_SCHEMA_OWNER` | nao | Role dona do schema `automation` (default `email_worker`) |
| `EMAIL_API_KEY` | sim (envio real) | chave Resend `re_...` |
| `EMAIL_FROM` | sim (envio real) | remetente autorizado |
| `EMAIL_REPLY_TO` | nao | endereco de resposta |
| `EMAIL_API_BASE_URL` | nao | default `https://api.resend.com` |
| `ALLOWED_RECIPIENTS` | nao | allowlist (virgula). Vazio = todos |
| `TEST_EMAIL` | nao | redireciona todo envio real para este endereco |
| `DRY_RUN` | nao | default `true` (nao envia, nao escreve) |
| `TIME_ZONE` / `TZ` | nao | default `America/Sao_Paulo` |
| `MAX_ATTEMPTS` | nao | default `5` |
| `SEND_CONCURRENCY` | nao | default `5` |
| `LOG_LEVEL` | nao | default `INFO` |
| `ENABLE_SCHEDULE` | nao | usado pelo workflow para habilitar o cron |

## Banco de dados

Grants iniciais (uma vez):

```sql
-- como neondb_owner (dono do database)
GRANT CREATE ON DATABASE landing_page TO email_worker;
GRANT USAGE ON SCHEMA public TO email_worker;

-- como landing_app (dona de public.students)
GRANT SELECT, REFERENCES ON public.students TO email_worker;
```

`REFERENCES` e necessario porque `email_deliveries` tem FK para `public.students`.
Depois, rodando como `email_worker`:

```bash
python -m app.migrate
```

O `migrate.py` e idempotente e cria `automation` (dona: `email_worker`),
`automation.email_deliveries` e `automation.email_optouts`. Nao e necessario
`CREATE SCHEMA ... AUTHORIZATION` manual: o `email_worker`, com `CREATE` no database,
cria o schema como ele mesmo.

## GitHub Actions (secrets e variables)

Secrets: `DATABASE_URL`, `DIRECT_DATABASE_URL`, `EMAIL_API_KEY`, `EMAIL_FROM`,
`EMAIL_REPLY_TO` (opcional), `ALLOWED_RECIPIENTS`.

Variables: `ENABLE_SCHEDULE`, `DRY_RUN`, `MAX_ATTEMPTS`, `SEND_CONCURRENCY`,
`DB_SCHEMA_OWNER`.

O workflow tem `permissions: contents: read`, `concurrency: email-sender`,
`timeout-minutes: 15`, e o cron so roda quando `ENABLE_SCHEDULE=true`.

## Integracao no backend principal

Depois do commit do aluno, o backend (Render, servico `formacao-python-api`) chama:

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

`GITHUB_DISPATCH_TOKEN` e um PAT fine-grained com **Contents: Read and write** apenas
neste repositorio. A chamada deve ser nao-bloqueante: se falhar, o cadastro continua e o
cron reenvia welcomes pendentes.

## Comandos

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt

cp .env.example .env

python -m app.migrate
python -m app.main --mode scheduled --dry-run
python -m app.main --mode scheduled
python -m app.main --mode welcome --student-id 123
python -m app.main --mode scheduled --template day_1 --student-id 123 --force

pytest
ruff check .
```

## Testes

`pytest` cobre templates, idempotencia (rodar duas vezes = um envio), sequencia D+1/D+2,
falha transitoria/permanente com `attempts`, allowlist, opt-out, `DRY_RUN`, `TEST_EMAIL`
e o cliente Resend (429/5xx/4xx). Nenhum teste envia e-mail real.

## Seguranca e LGPD

- `.env` fora do Git (ver `.gitignore`); secrets apenas em `.env` local e GitHub Actions.
- Role `email_worker` com privilegio minimo; nao usar `landing_app`/`neondb_owner` no runtime.
- Logs usam `student_id`, sem e-mail completo.
- Descadastro em `automation.email_optouts` (quem estiver la nao recebe).
