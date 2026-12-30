# Distributed URL Shortener — Stage 3

FastAPI + MySQL (SQLAlchemy + PyMySQL + Pydantic) backend for the **Distributed URL Shortener** project.

## Implemented Stages

### Stage 1 (Preserved)
- Python + FastAPI + Uvicorn setup (`backend/app/main.py`)
- `GET /` — Service status metadata
- `GET /health` — Basic application liveness check
- Interactive Swagger documentation at `/docs`

### Stage 2 (Preserved)
- Environment-based database configuration (`backend/app/config.py`, `backend/.env.example`)
- SQLAlchemy Engine, `SessionLocal`, `Base`, and `get_db()` dependency (`backend/app/database.py`)
- `URL` ORM model mapped to the `urls` table (`backend/app/models.py`)
- Basic `INSERT` and `SELECT` CRUD helpers (`backend/app/crud.py`)
- Database health check endpoint: `GET /health/db`
- Database initialization and CRUD verification scripts (`backend/scripts/init_db.py`, `backend/scripts/test_db.py`)
- Reference SQL schema (`backend/sql/schema.sql`)

### Stage 3 (Create Short URLs)
- Pydantic request and response schemas with HTTP/HTTPS URL validation (`backend/app/schemas.py`)
- Cryptographically secure Base62 short-code generator producing 7-character alphanumeric codes (`backend/app/utils/short_code.py`)
- `POST /api/urls` endpoint creating and persisting shortened URLs in MySQL with collision retry handling on the database uniqueness constraint (`backend/app/main.py`)
- Automatic session rollback on database errors in `create_url()` (`backend/app/crud.py`)
- Configurable `BASE_URL` setting defaulting to `http://localhost:8000` (`backend/app/config.py`)

> URL redirection (`GET /{short_code}`) is intentionally not implemented yet (belongs to Stage 4).

## Project Structure

```text
distributed-url-shortener/
├── backend/
│   ├── app/
│   │   ├── utils/
│   │   │   ├── __init__.py
│   │   │   └── short_code.py
│   │   ├── __init__.py
│   │   ├── config.py
│   │   ├── crud.py
│   │   ├── database.py
│   │   ├── main.py
│   │   ├── models.py
│   │   └── schemas.py
│   ├── scripts/
│   │   ├── init_db.py
│   │   └── test_db.py
│   ├── sql/
│   │   └── schema.sql
│   ├── .env.example
│   └── requirements.txt
├── .gitignore
└── README.md
```

## Setup (Windows PowerShell)

1. Navigate to the `backend` directory:

   ```powershell
   cd backend
   ```

2. Create and activate the Python virtual environment (if not already created):

   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   ```

3. Install dependencies:

   ```powershell
   pip install -r requirements.txt
   ```

4. Configure environment variables:

   ```powershell
   Copy-Item .env.example .env
   ```

   Open `backend/.env` and set your actual `DB_PASSWORD` (and adjust `DB_HOST`, `DB_PORT`, `DB_USER`, `DB_NAME`, or optional `BASE_URL` if needed).

5. Create the `url_shortener` MySQL database and `urls` table:

   ```powershell
   python scripts\init_db.py
   ```

   *(Or run `backend/sql/schema.sql` directly in MySQL.)*

## Running the Application

From the `backend` directory (with `.venv` activated):

```powershell
uvicorn app.main:app --reload
```

Interactive Swagger docs: `http://127.0.0.1:8000/docs`

## API Endpoints

### `GET /`
```json
{
    "message": "Distributed URL Shortener API",
    "status": "running"
}
```

### `GET /health`
```json
{
    "status": "ok"
}
```

### `GET /health/db`
```json
{
    "status": "ok",
    "database": "connected"
}
```

### `POST /api/urls`

Creates a new shortened URL and stores it in MySQL. Only `http` and `https` URLs are accepted.

**Request:**
```json
{
    "original_url": "https://www.example.com/very/long/url"
}
```

**Response (`201 Created`):**
```json
{
    "original_url": "https://www.example.com/very/long/url",
    "short_code": "aB12xY9",
    "short_url": "http://localhost:8000/aB12xY9"
}
```

**PowerShell example:**
```powershell
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/api/urls" `
    -ContentType "application/json" `
    -Body '{"original_url": "https://www.example.com/very/long/url"}'
```

**Error responses:**
- `422 Unprocessable Entity` — Missing field, empty string, malformed JSON, or invalid/non-HTTP(S) URL.
- `503 Service Unavailable` — Database error while saving the URL (safe generic message; credentials are never exposed).
- `500 Internal Server Error` — Short-code collision retry limit reached or non-collision integrity error.
