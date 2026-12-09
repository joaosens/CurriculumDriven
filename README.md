# CurriculumDriven

Automação diária para busca de vagas no Google Jobs (SerpAPI), deduplicação persistente em PostgreSQL (Neon), classificação determinística, personalização controlada via LLM (Gemini primário + Groq fallback), validação factual/caracteres em Python e renderização de currículos em PDF A4 para revisão manual.

## Arquitetura e Stack

- **API & Orquestração**: Python 3.12, FastAPI, Pydantic v2, pydantic-settings
- **Banco de Dados**: PostgreSQL (Neon serverless em produção / Docker local opcional), SQLAlchemy 2.0, Alembic
- **Busca de Vagas**: SerpAPI (`google_jobs`)
- **LLM**: Google Gemini (`google-genai`, padrão `gemini-4-hydrogen`) com fallback automático para Groq (`groq`, padrão `openai/gpt-oss-120b`)
- **Renderização PDF**: HTML/CSS + Jinja2 + Playwright (Chromium headless) sobre `assets/background/1.png` e `assets/photo/1.png`
- **CI/CD & Agendamento**: GitHub Actions CI (`ci.yml`), Deploy Render Free (`Dockerfile` + `render.yaml`), Cron diário às `08:00 America/Sao_Paulo` via APScheduler e workflow `daily-pipeline.yml` (garante execução mesmo se o Render Free estiver dormindo)

## Execução Local

```bash
cp .env.example .env
# Preencha SERPAPI_API_KEY, GEMINI_API_KEY, GROQ_API_KEY e DATABASE_URL (Neon ou local)

python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
playwright install chromium

alembic upgrade head
uvicorn curriculum_driven.main:app --reload
```

Ou via Docker Compose (com Postgres local opcional):

```bash
docker compose up --build
```

Execução única via CLI:

```bash
python -m curriculum_driven.main run-once
```

## Deploy (Render Free + Neon PostgreSQL)

1. Crie um banco no **Neon** e copie a connection string (`?sslmode=require`).
2. No **Render**, crie um Web Service via Blueprint (`render.yaml`) ou Docker apontando para o repositório.
3. Configure as variáveis secretas no Render: `DATABASE_URL`, `SERPAPI_API_KEY`, `GEMINI_API_KEY`, `GROQ_API_KEY` e `PIPELINE_TRIGGER_TOKEN`.
4. Nos **GitHub Actions Secrets**, configure `RENDER_PIPELINE_URL` (URL do serviço no Render) e `PIPELINE_TRIGGER_TOKEN` (mesmo token do Render) para o workflow `.github/workflows/daily-pipeline.yml` disparar o pipeline diariamente às `08:00 America/Sao_Paulo` (`11:00 UTC`).

## Endpoints de Revisão

- `GET /health` — status da API, conexão com PostgreSQL e próximo agendamento
- `POST /pipeline/run` — disparo manual (protegido por `Authorization: Bearer <PIPELINE_TRIGGER_TOKEN>` se configurado)
- `GET /reviews` — lista currículos gerados e status de validação/revisão
- `GET /reviews/{resume_id}/pdf` — baixa/abre o PDF (regenera do banco se o disco efêmero reiniciar)
- `PATCH /reviews/{resume_id}` — aprova ou descarta um currículo após revisão manual
