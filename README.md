# PromoCheck: Merchant Campaign QA Agent

PromoCheck is a lightweight portfolio workflow-automation app that helps a merchant operations team validate promotional campaign submissions before launch.

It pairs **deterministic Python QA rules** (the sole decision-maker for pass/fail labels) with a **single LangGraph tool-using agent** (to explain findings and draft clarification messages), a **FastAPI + SQLite** backend, a **Streamlit** upload and human-review UI, and an **n8n** automation workflow.

> **Disclaimer:** All merchants, menus, URLs, emails, and campaigns in this repository are completely fictional. PromoCheck never sends messages automatically and is not connected to any external merchant or DotPe systems.

---

## Screenshots

### 1. Campaign QA Queue & Demo Mode
Upload a CSV or click **Load Demo Sample Data** and **Process Pending Campaigns** to classify campaigns and draft clarification messages. When `OPENAI_API_KEY` is not set, PromoCheck clearly displays setup instructions while keeping deterministic checks and template drafts working.

![Campaign QA Queue](docs/screenshots/01-campaign-qa-queue.png)

### 2. Deterministic Rule Breakdown & Human-in-the-Loop Review
Inspect every rule check (`required_fields`, `valid_dates`, `discount_policy`, `menu_products_match`, `valid_campaign_url`), review the plain-language explanation and drafted message, and explicitly **Approve**, **Save Edit & Approve**, or **Reject** each draft.

![Campaign Review Panel](docs/screenshots/02-campaign-review-panel.png)

### 3. FastAPI Endpoints (Swagger UI)
All campaign imports, pending processing (triggered by the UI or n8n), and human review audit actions are exposed through FastAPI and persisted to SQLite.

![FastAPI Swagger Docs](docs/screenshots/03-fastapi-swagger-docs.png)

---

## Architecture Overview

```text
  CSV Upload / Demo Data
            │
            ▼
  FastAPI + Python QA Rules (app/rules.py)
   - Required fields present
   - Valid dates & campaign duration
   - Discount within policy limit (data/policy.json)
   - Campaign products exist in merchant menu
   - Valid http(s) campaign URL format
            │  (Assigns qa_status: Ready | Needs Fix | Needs Merchant Confirmation)
            ▼
  SQLite Database (data/promocheck.db)
            │
            ├──────────────────────────────┐
            ▼                              ▼
  n8n Workflow (Manual / Schedule)   Streamlit Review UI
   POST /campaigns/process-pending    - Inspect QA checks
            │                         - Edit / Approve / Reject draft
            ▼                         - View SQLite review history
  Single LangGraph Agent (app/agent.py)
   Tools:
    1. get_campaign_details
    2. get_merchant_policy
    3. create_clarification_draft
```

### Key Guardrails
1. **Python decides pass/fail:** Only `app/rules.py` assigns `Ready`, `Needs Fix`, or `Needs Merchant Confirmation`.
2. **LLM only explains & drafts:** The LangGraph agent uses 3 tools to look up campaign details, inspect merchant policy, and prepare a clarification draft. If `OPENAI_API_KEY` is unset, a deterministic template fallback still produces clear explanations and drafts.
3. **Human approval required:** PromoCheck never sends messages automatically. A reviewer must approve, edit, or reject every draft, and every decision is recorded in SQLite (`review_history`).

---

## Deterministic QA Rules

| Rule | Check | Label on Failure |
| --- | --- | --- |
| `required_fields` | Ensures all required campaign & merchant columns are non-empty | `Needs Fix` |
| `valid_dates` | Validates `YYYY-MM-DD` format and `end_date >= start_date`; checks max duration | `Needs Fix` (format/order) or `Needs Merchant Confirmation` (duration over limit) |
| `discount_policy` | Validates `1%–100%` bounds and checks merchant/global cap in `data/policy.json` | `Needs Fix` (invalid/out-of-bounds) or `Needs Merchant Confirmation` (above policy cap) |
| `menu_products_match` | Confirms every campaign product exists in `merchant_menu` (semicolon-delimited) | `Needs Merchant Confirmation` |
| `valid_campaign_url` | Validates `http://` or `https://` scheme and hostname | `Needs Fix` |

---

## Project Structure

```text
promocheck-merchant-campaign-agent/
├── app/
│   ├── __init__.py
│   ├── agent.py                  # Single LangGraph tool-using agent + template fallback
│   ├── config.py                 # Environment variable settings
│   ├── csv_loader.py             # CSV parsing and structural validation
│   ├── db.py                     # SQLite tables and persistence helpers
│   ├── main.py                   # FastAPI endpoints
│   ├── rules.py                  # Deterministic campaign QA rules
│   └── schemas.py                # Pydantic request/response models
├── data/
│   ├── policy.json               # Global & fictional merchant policy limits
│   └── sample_campaigns.csv      # 6 synthetic sample campaigns
├── docs/
│   └── screenshots/              # UI and API screenshots for README
├── n8n/
│   └── promocheck_workflow.json  # Exported n8n workflow JSON
├── tests/
│   ├── test_agent.py
│   ├── test_api_workflow.py
│   └── test_rules.py
├── ui/
│   └── streamlit_app.py          # Simple upload & human review screen
├── .env.example
├── .gitignore
├── pyproject.toml
├── README.md
└── requirements.txt
```

---

## Setup Instructions

### 1. Create a virtual environment and install dependencies

```bash
git clone https://github.com/gitanshgarg25/promocheck-merchant-campaign-agent.git
cd promocheck-merchant-campaign-agent
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 2. Configure environment variables

```bash
cp .env.example .env
```

Edit `.env` if you want live LangGraph LLM drafting:
- `OPENAI_API_KEY`: Optional. Leave blank to run in deterministic demo/fallback mode. Add your OpenAI API key to enable live LangGraph tool-calling explanations and message drafting.
- `OPENAI_MODEL`: Defaults to `gpt-4o-mini`.
- `DATABASE_PATH`: Defaults to `./data/promocheck.db`.
- `POLICY_PATH`: Defaults to `./data/policy.json`.
- `API_BASE_URL`: Defaults to `http://localhost:8000`.

### 3. Run the FastAPI backend

```bash
uvicorn app.main:app --reload --port 8000
```

### 4. Run the Streamlit UI (in a second terminal)

```bash
source .venv/bin/activate
streamlit run ui/streamlit_app.py --server.port 8501
```

Open `http://localhost:8501` in your browser (or `http://localhost:8000/docs` for the FastAPI Swagger UI).

### 5. Run tests

```bash
pytest -v
```

---

## Demo Walkthrough

1. Start FastAPI (`uvicorn app.main:app --reload --port 8000`) and Streamlit (`streamlit run ui/streamlit_app.py --server.port 8501`).
2. In the Streamlit sidebar, click **Load Demo Sample Data** (or upload `data/sample_campaigns.csv`).
3. Review the deterministic QA results across the 6 synthetic campaigns:
   - `CMP-2001` & `CMP-2002` → `Ready`
   - `CMP-2003` → `Needs Merchant Confirmation` (35% discount exceeds M-103's 20% limit)
   - `CMP-2004` → `Needs Merchant Confirmation` (`Iced Matcha Latte` missing from merchant menu)
   - `CMP-2005` → `Needs Fix` (`end_date` is earlier than `start_date`)
   - `CMP-2006` → `Needs Fix` (missing `campaign_name` and URL missing `http://` or `https://`)
4. Click **Process Pending Campaigns** in the sidebar (or trigger the n8n workflow).
5. Select any flagged campaign, inspect the rule checks and draft, edit if needed, and click **Approve Draft**, **Save Edit & Approve**, or **Reject Draft**.
6. Expand **Review History** to verify the audit entry persisted in SQLite.

---

## API Endpoints

| Method | Endpoint | Description |
| --- | --- | --- |
| `GET` | `/health` | Returns backend health and whether `OPENAI_API_KEY` is configured |
| `POST` | `/demo/load` | Imports `data/sample_campaigns.csv` and runs deterministic QA rules |
| `POST` | `/campaigns/import` | Imports an uploaded `.csv` file and runs deterministic QA rules |
| `GET` | `/campaigns` | Lists campaigns (optional `qa_status` and `review_status` query filters) |
| `GET` | `/campaigns/{campaign_id}` | Returns campaign details, check breakdown, latest draft, and review history |
| `POST` | `/campaigns/process-pending` | Runs the LangGraph agent (or fallback) on pending campaigns without drafts |
| `POST` | `/campaigns/{campaign_id}/draft` | Generates or refreshes a draft for a single campaign |
| `POST` | `/campaigns/{campaign_id}/review` | Records a human `approve`, `edit`, or `reject` decision in SQLite |

---

## n8n Automation Setup

The exported workflow is located at [`n8n/promocheck_workflow.json`](n8n/promocheck_workflow.json).

### How to import and configure
1. Start n8n locally (for example via `npx n8n` or Docker).
2. In the n8n UI, create a new workflow and choose **Import from File** → select `n8n/promocheck_workflow.json`.
3. Open the **Trigger PromoCheck Pending QA** HTTP Request node:
   - If n8n runs directly on your host (`npx n8n`), keep `http://localhost:8000/campaigns/process-pending`.
   - If n8n runs inside Docker, update the URL to `http://host.docker.internal:8000/campaigns/process-pending`.
4. Ensure FastAPI is running and campaigns have been loaded.
5. Click **Test workflow** (via **Manual Trigger**) or enable the **Schedule Trigger (Every 15m)** node.
6. The workflow calls FastAPI, checks whether any campaigns need human review, and formats an ops queue summary pointing to `http://localhost:8501`. It never sends messages to merchants.

---

## Environment Variables

| Variable | Required | Default | Purpose |
| --- | --- | --- | --- |
| `OPENAI_API_KEY` | No | *(empty)* | Enables live LangGraph LLM explanations and drafts; template fallback is used when unset |
| `OPENAI_MODEL` | No | `gpt-4o-mini` | OpenAI chat model used by the LangGraph agent |
| `DATABASE_PATH` | No | `./data/promocheck.db` | SQLite database file location |
| `POLICY_PATH` | No | `./data/policy.json` | JSON file defining global and merchant-specific limits |
| `API_BASE_URL` | No | `http://localhost:8000` | FastAPI base URL used by Streamlit |

---

## Limitations

- Single-CSV import model (`campaign_products` and `merchant_menu` use semicolon-separated `;` lists).
- No authentication, multi-user roles, or outbound email/messaging integrations (by design, to keep human review manual and safe).
- Exact case-insensitive string matching is used for menu product checks (no fuzzy matching or RAG).
- Single-node SQLite storage intended for local/portfolio demos rather than high-concurrency production workloads.
