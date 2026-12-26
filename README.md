# Distributed URL Shortener — Stage 1

Minimal FastAPI backend foundation for the **Distributed URL Shortener** project.

## Stage 1 Scope

- Python + FastAPI + Uvicorn only
- Basic application setup (`backend/app/main.py`)
- Two health/info endpoints:
  - `GET /`
  - `GET /health`
- Interactive Swagger documentation at `/docs`

## Project Structure

```text
distributed-url-shortener/
├── backend/
│   ├── app/
│   │   ├── __init__.py
│   │   └── main.py
│   └── requirements.txt
├── .gitignore
└── README.md
```

## Setup (Windows PowerShell)

1. Navigate to the `backend` directory:

   ```powershell
   cd backend
   ```

2. Create a Python virtual environment:

   ```powershell
   python -m venv .venv
   ```

3. Activate the virtual environment:

   ```powershell
   .\.venv\Scripts\Activate.ps1
   ```

4. Install dependencies:

   ```powershell
   pip install -r requirements.txt
   ```

## Running the Application

From the `backend` directory (with the virtual environment activated):

```powershell
uvicorn app.main:app --reload
```

The API will be available at `http://127.0.0.1:8000`.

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

- Interactive API docs: `http://127.0.0.1:8000/docs`
