# Shortly — Distributed URL Shortener — Stage 5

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

### Stage 4 (URL Redirection)
- `GET /{short_code}` dynamic redirect endpoint registered after static routes so `/`, `/health`, `/health/db`, `/docs`, `/openapi.json`, `/redoc`, and `/api/urls` remain unaffected (`backend/app/main.py`)
- Looks up the short code in MySQL using the existing `get_url_by_short_code()` CRUD function (`backend/app/crud.py`) and `get_db()` session dependency (`backend/app/database.py`)
- Redirects matching codes using FastAPI's `RedirectResponse` with HTTP `302 Found`
- Returns HTTP `404 Not Found` for unknown or invalid/non-ASCII short codes and HTTP `503 Service Unavailable` on database errors (without exposing credentials)
- Standard-library Stage 4 verification script (`backend/scripts/test_redirect.py`)

### Stage 5 (URL Management)
- `GET /api/urls` — Paginated URL listing with `limit` (default `20`, max `100`) and `offset` (default `0`), returning `items`, `total`, `limit`, and `offset`
- `GET /api/urls/{short_code}` — Retrieve full metadata for a specific URL (`404` if missing)
- `PATCH /api/urls/{short_code}` — Deactivate or reactivate a URL via `is_active` without deleting its database record
- Extended `POST /api/urls` with optional `custom_alias` (3–32 chars: letters, numbers, hyphens; `409 Conflict` on duplicate) and optional `expires_in_hours` (positive integer calculated from UTC now)
- Updated `GET /{short_code}` to block deactivated and expired URLs with HTTP `410 Gone`
- Safe, idempotent migration script (`backend/scripts/migrate_stage5.py`) adding `is_active` and `expires_at` without deleting existing records
- Standard-library Stage 5 verification suite (`backend/scripts/test_stage5.py`)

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
│   │   ├── migrate_stage5.py
│   │   ├── test_db.py
│   │   ├── test_redirect.py
│   │   └── test_stage5.py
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

6. For existing databases created before Stage 5, apply the safe migration (preserves existing rows and `ascii_bin` uniqueness on `short_code`):

   ```powershell
   python scripts\migrate_stage5.py
   ```

## Database Changes (Stage 5)

Added two columns to the `urls` table while preserving `short_code VARCHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL` and its `UNIQUE` index:

- `is_active BOOLEAN NOT NULL DEFAULT TRUE` — tracks whether a link can redirect (soft deactivation).
- `expires_at DATETIME NULL` — optional UTC expiration timestamp (`NULL` means never expires).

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

Creates a new shortened URL and stores it in MySQL. Only `http` and `https` URLs are accepted. Both `custom_alias` and `expires_in_hours` are optional.

**Request (basic):**
```json
{
    "original_url": "https://www.example.com/very/long/url"
}
```

**Request (with custom alias and expiration):**
```json
{
    "original_url": "https://example.com",
    "custom_alias": "my-portfolio",
    "expires_in_hours": 24
}
```

**Response (`201 Created`):**
```json
{
    "original_url": "https://example.com/",
    "short_code": "my-portfolio",
    "short_url": "http://localhost:8000/my-portfolio",
    "is_active": true,
    "expires_at": "2026-12-31T16:00:00"
}
```

**PowerShell example:**
```powershell
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/api/urls" `
    -ContentType "application/json" `
    -Body '{"original_url": "https://example.com", "custom_alias": "my-portfolio", "expires_in_hours": 24}'
```

**Error responses:**
- `409 Conflict` — Provided `custom_alias` already exists (case-sensitive).
- `422 Unprocessable Entity` — Missing field, invalid/non-HTTP(S) URL, invalid or reserved `custom_alias`, or non-positive/invalid `expires_in_hours`.
- `503 Service Unavailable` — Database error while saving the URL (safe generic message; credentials are never exposed).
- `500 Internal Server Error` — Short-code collision retry limit reached or non-collision integrity error.

### `GET /api/urls`

Returns a paginated list of stored URLs ordered by `id`. Query parameters: `limit` (default `20`, range `1–100`) and `offset` (default `0`, `>= 0`).

**Response (`200 OK`):**
```json
{
    "items": [
        {
            "original_url": "https://example.com/",
            "short_code": "my-portfolio",
            "created_at": "2026-12-30T16:00:00",
            "is_active": true,
            "expires_at": "2026-12-31T16:00:00"
        }
    ],
    "total": 1,
    "limit": 20,
    "offset": 0
}
```

### `GET /api/urls/{short_code}`

Returns full details for a specific shortened URL, or `404 Not Found` if it does not exist.

**Response (`200 OK`):**
```json
{
    "original_url": "https://example.com/",
    "short_code": "my-portfolio",
    "created_at": "2026-12-30T16:00:00",
    "is_active": true,
    "expires_at": "2026-12-31T16:00:00"
}
```

### `PATCH /api/urls/{short_code}`

Deactivates (or reactivates) a shortened URL without deleting its database record.

**Request:**
```json
{
    "is_active": false
}
```

**Response (`200 OK`):**
```json
{
    "original_url": "https://example.com/",
    "short_code": "my-portfolio",
    "created_at": "2026-12-30T16:00:00",
    "is_active": false,
    "expires_at": "2026-12-31T16:00:00"
}
```

**Error responses:**
- `404 Not Found` — Short code does not exist (or is non-ASCII).
- `422 Unprocessable Entity` — Missing or non-boolean `is_active`.
- `503 Service Unavailable` — Database error while retrieving or updating the URL.

### `GET /{short_code}`

Looks up `short_code` in MySQL using the existing `get_url_by_short_code()` CRUD function and redirects the client to the stored original URL. Registered last in `backend/app/main.py` so existing static and `/api/urls` routes take precedence.

**Responses:**
- `302 Found` — Temporary redirect with `Location: <original_url>` header when the short code exists, is active, and has not expired.
- `404 Not Found` — Short code does not exist or contains non-ASCII characters (returns `{"detail": "Short code '<short_code>' not found."}`).
- `410 Gone` — Short code has been deactivated or has expired.
- `503 Service Unavailable` — Database error while retrieving the URL (returns a safe generic message without exposing credentials).

**PowerShell example (inspect headers without following redirect):**
```powershell
Invoke-WebRequest -Uri "http://127.0.0.1:8000/aB12xY9" -MaximumRedirection 0 -ErrorAction SilentlyContinue
```

## Stage 5 Testing

With the server running (`uvicorn app.main:app --reload` from `backend`), run:

```powershell
python scripts\migrate_stage5.py
python scripts\test_db.py
python scripts\test_redirect.py
python scripts\test_stage5.py
```
