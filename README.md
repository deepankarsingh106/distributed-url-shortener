# Distributed URL Shortener — Stage 2

FastAPI + MySQL (SQLAlchemy + PyMySQL) backend foundation for the **Distributed URL Shortener** project.

## Implemented Stages

### Stage 1 (Preserved)
- Python + FastAPI + Uvicorn setup (`backend/app/main.py`)
- `GET /` — Service status metadata
- `GET /health` — Basic application liveness check
- Interactive Swagger documentation at `/docs`

### Stage 2 (MySQL Database Integration)
- Environment-based database configuration (`backend/app/config.py`, `backend/.env.example`)
- SQLAlchemy Engine, `SessionLocal`, `Base`, and `get_db()` dependency (`backend/app/database.py`)
- `URL` ORM model mapped to the `urls` table (`backend/app/models.py`)
- Basic `INSERT` and `SELECT` CRUD helpers (`backend/app/crud.py`)
- Database health check endpoint: `GET /health/db`
- Database initialization and CRUD verification scripts (`backend/scripts/init_db.py`, `backend/scripts/test_db.py`)
- Reference SQL schema (`backend/sql/schema.sql`)

## Project Structure

```text
distributed-url-shortener/
├── backend/
│   ├── app/
│   │   ├── __init__.py
│   │   ├── config.py
│   │   ├── crud.py
│   │   ├── database.py
│   │   ├── main.py
│   │   └── models.py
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

4. Configure MySQL environment variables:

   ```powershell
   Copy-Item .env.example .env
   ```

   Open `backend/.env` and set your actual `DB_PASSWORD` (and adjust `DB_HOST`, `DB_PORT`, `DB_USER`, `DB_NAME` if needed).

5. Create the `url_shortener` MySQL database and `urls` table:

   ```powershell
   python scripts\init_db.py
   ```

   *(Or run `backend/sql/schema.sql` directly in MySQL.)*

## Testing Database Connection and CRUD Operations

Run the verification script from `backend`:

```powershell
python scripts\test_db.py
```

## Running the Application

From the `backend` directory (with `.venv` activated):

```powershell
uvicorn app.main:app --reload
```

## Endpoints

- `GET http://127.0.0.1:8000/`

  ```json
  {
      "message": "Distributed URL Shortener API",
      "status": "running"
  }
  ```

- `GET http://127.0.0.1:8000/health`

  ```json
  {
      "status": "ok"
  }
  ```

- `GET http://127.0.0.1:8000/health/db`

  ```json
  {
      "status": "ok",
      "database": "connected"
  }
  ```

- Interactive API docs: `http://127.0.0.1:8000/docs`
