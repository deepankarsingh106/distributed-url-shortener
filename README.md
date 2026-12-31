# Shortly — Distributed URL Shortener — Stage 7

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

### Stage 6 (Validation, Security and Reliability)
- Tightened Pydantic input validation (`backend/app/schemas.py`):
  - Enforced `MAX_URL_LENGTH = 2048` on `original_url`
  - Enforced `MAX_EXPIRES_IN_HOURS = 8760` (1 year) to prevent `timedelta` overflow (`500`)
  - Explicitly rejected boolean, string, and float values (e.g., `true`, `"24"`, `1.5`) for `expires_in_hours`
  - Set `extra="forbid"` on `URLCreateRequest` and `URLUpdateRequest` to reject unexpected fields with `422`
- Hardened SQLAlchemy engine pooling and session rollback (`backend/app/database.py`):
  - Configured explicit pool parameters (`pool_size=10`, `max_overflow=20`, `pool_timeout=30`, `pool_recycle=1800`, `pool_pre_ping=True`)
  - Added `except Exception: db.rollback(); raise` in `get_db()` before `finally: db.close()`
- Hardened error handling and logging (`backend/app/main.py`):
  - Removed raw database error text from `GET /health/db` (returns safe `"Database connection failed."`)
  - Added server-side logging via Python's `logging` module
  - Added global `SQLAlchemyError` (`503`) and `Exception` (`500`) JSON safety-net handlers
  - Added `_is_valid_lookup_code()` rejecting non-ASCII and >32-character short codes before querying MySQL
- Standard-library Stage 6 verification suite (`backend/scripts/test_stage6.py`) including rollback, DB failure sanitization, and 10-thread concurrency/race-condition tests

### Stage 6.1 (Rate Limiting)
- Thread-safe, in-memory **Sliding Window Log** IP rate limiter using `collections.deque`, `time.monotonic()`, and `threading.Lock` (`backend/app/security/rate_limiter.py`)
- Applied exclusively to `POST /api/urls` via FastAPI dependency injection (`enforce_create_url_rate_limit`) before database operations
- Configurable via `RATE_LIMIT_REQUESTS` (default `10`) and `RATE_LIMIT_WINDOW_SECONDS` (default `60`) in `backend/app/config.py` and `.env.example`
- Returns HTTP `429 Too Many Requests` with a JSON `detail` message and `Retry-After` header
- Uses the actual ASGI client IP (`request.client.host`) without trusting `X-Forwarded-For` (start Uvicorn with `--no-proxy-headers` locally so Uvicorn does not rewrite client IPs from loopback proxy headers)
- Standard-library Stage 6.1 verification suite (`backend/scripts/test_stage6_1.py`)

### Stage 6.1.2 (Stronger URL Validation)
- Pre-normalization URL security validator using Python standard library `urllib.parse`, `ipaddress`, and minimal regexes (`backend/app/security/url_validator.py`)
- Rejects control characters, whitespace-only/padded URLs, malformed percent-encoding, malformed hostnames/authorities, invalid ports (including `0`), invalid numeric dotted hosts, and URLs over `2048` characters before Pydantic strips or encodes characters
- Allows public IPv4/IPv6 URLs, query parameters, fragments, and valid percent encoding
- Configurable destination policy via `BLOCK_PRIVATE_URLS` (default `false` in `backend/app/config.py` and `.env.example`) to optionally block `localhost`, loopback, private, link-local, reserved, and IPv4-mapped IPv6 targets
- Standard-library Stage 6.1.2 verification suite (`backend/scripts/test_stage6_1_2.py`)

### Stage 7.2 (Redis Connection Integration)
- Reusable `redis.Redis` client configured with `decode_responses=True` and lazy connection pooling (`backend/app/redis_client.py`)
- Environment-based Redis settings (`REDIS_HOST=127.0.0.1`, `REDIS_PORT=6379`, `REDIS_DB=0`) in `backend/app/config.py` and `.env.example`
- `GET /health/redis` connectivity check endpoint returning `200` when connected or safe `503` without exposing internal details when Redis is unavailable (`backend/app/main.py`)
- FastAPI startup remains non-blocking even if Redis is offline; caching is reserved for Stage 7.3
- Stage 7.2 verification suite (`backend/scripts/test_stage7_2.py`)

### Stage 7 (Complete Redis Caching, Invalidation, Observability & Benchmarking)
- Cache-aside URL lookup and caching (`backend/app/cache.py`) integrated into `GET /{short_code}` (`backend/app/main.py`)
- Case-sensitive key format `url:<short_code>` storing `original_url` and `expires_at` JSON
- Bounded Redis TTL via `REDIS_CACHE_TTL_SECONDS` (default `3600`s) capped at remaining URL lifetime for expiring links
- Automatic cache invalidation on `PATCH /api/urls/{short_code}` (deactivation and reactivation) without failing MySQL updates if Redis is down
- Graceful MySQL fallback on Redis outages across redirects, creation, and management
- Thread-safe cache metrics (`cache_hits`, `cache_misses`, `redis_errors`, `mysql_fallbacks`, `hit_rate_percent`) exposed at `GET /metrics/cache`
- Stage 7 verification suite (`backend/scripts/test_stage7.py`) and benchmark script (`backend/scripts/benchmark_stage7.py`)

## Project Structure

```text
distributed-url-shortener/
├── backend/
│   ├── app/
│   │   ├── security/
│   │   │   ├── __init__.py
│   │   │   ├── rate_limiter.py
│   │   │   └── url_validator.py
│   │   ├── utils/
│   │   │   ├── __init__.py
│   │   │   └── short_code.py
│   │   ├── __init__.py
│   │   ├── cache.py
│   │   ├── config.py
│   │   ├── crud.py
│   │   ├── database.py
│   │   ├── main.py
│   │   ├── models.py
│   │   ├── redis_client.py
│   │   └── schemas.py
│   ├── scripts/
│   │   ├── init_db.py
│   │   ├── benchmark_stage7.py
│   │   ├── migrate_stage5.py
│   │   ├── test_db.py
│   │   ├── test_redirect.py
│   │   ├── test_stage5.py
│   │   ├── test_stage6.py
│   │   ├── test_stage6_1.py
│   │   ├── test_stage6_1_2.py
│   │   ├── test_stage7.py
│   │   └── test_stage7_2.py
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

### `GET /health/redis`
Verifies connectivity to Redis (running via WSL2 Ubuntu on `127.0.0.1:6379` by default) using a lightweight `PING` command.

**Response (`200 OK`):**
```json
{
    "status": "ok",
    "redis": "connected"
}
```

**Response (`503 Service Unavailable` when Redis is down):**
```json
{
    "detail": "Redis connection failed."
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

## Stage 6: Security, Reliability & Architecture Notes

- **Error handling:** All database failures are logged server-side with Python's `logging` module and return consistent JSON responses (`503` / `500`) without leaking credentials, usernames, hosts, or SQL text — including `GET /health/db`. Global handlers for `SQLAlchemyError` and unexpected `Exception` act as a safety net.
- **Transaction handling:** `create_url()` and `update_url_status()` commit only on success and call `db.rollback()` on `SQLAlchemyError`. `get_db()` guarantees one independent session per request, rolls back on any unhandled exception, and always closes the session in `finally`.
- **Race-condition protection:** Custom aliases and random Base62 codes rely on the MySQL `UNIQUE` index on `short_code` (`ascii` / `ascii_bin` case-sensitive collation) as the final source of truth rather than a racy check-then-insert query. Concurrent inserts for the same alias result in one `201 Created` and `409 Conflict` for all conflicting requests.
- **Connection pooling:** `create_engine()` explicitly configures `pool_size=10`, `max_overflow=20`, `pool_timeout=30`, `pool_recycle=1800`, and `pool_pre_ping=True`.
- **SQL injection & secrets:** All queries use SQLAlchemy ORM / parameterized queries. Credentials remain in `backend/.env`, which is ignored by `.gitignore` and not tracked by Git.

## Stage 6 Testing

With the server running (`python -m uvicorn app.main:app --reload` from `backend`), run:

```powershell
python scripts\test_db.py
python scripts\test_redirect.py
python scripts\test_stage5.py
python scripts\test_stage6.py
```

## Stage 6.1: Rate Limiting (Sliding Window Log)

- **Scope:** Only `POST /api/urls` is rate-limited; health, listing, details, update, and redirect endpoints are unaffected.
- **Algorithm:** For each client IP, a `collections.deque` stores `time.monotonic()` timestamps of allowed requests. On every request, timestamps older than `RATE_LIMIT_WINDOW_SECONDS` are popped from the left. If fewer than `RATE_LIMIT_REQUESTS` remain, the new timestamp is appended and the request proceeds; otherwise the request is rejected without recording its timestamp. Stale inactive client entries are pruned periodically to prevent unbounded memory growth.
- **Client IP tracking:** Reads `request.client.host` directly and ignores spoofable `X-Forwarded-For` headers. Start Uvicorn with `--no-proxy-headers` for local development because Uvicorn enables proxy-header rewriting from `127.0.0.1` by default.
- **Configuration (`.env` / environment variables):**
  ```dotenv
  RATE_LIMIT_REQUESTS=10
  RATE_LIMIT_WINDOW_SECONDS=60
  ```
- **HTTP `429` & `Retry-After`:** When the limit is exceeded, returns `429 Too Many Requests` with JSON `{"detail": "Rate limit exceeded. ..."}` and a `Retry-After: <seconds>` header calculated from when the oldest timestamp in the window expires.
- **Concurrency protection:** A `threading.Lock` guards all reads, evictions, appends, and inactive-client cleanups on the shared timestamp dictionary so simultaneous requests cannot bypass the limit.
- **Known in-memory limitations:**
  - Counters reset whenever the application restarts.
  - Multiple Uvicorn workers maintain separate counters.
  - Multiple application instances do not share counters.
  - This is intentionally **not** distributed rate limiting; Redis-based rate limiting is reserved for a later stage.

## Stage 6.1 Testing

Start the server with default limits (`10` requests per `60` seconds) and proxy header rewriting disabled:

```powershell
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-proxy-headers
```

Run the Stage 6.1 test suite in a second terminal:

```powershell
python scripts\test_stage6_1.py
```

When running the older multi-request regression scripts (`test_stage6.py`, `test_stage5.py`, `test_redirect.py`) back-to-back from `127.0.0.1`, start the test server with a higher temporary limit:

```powershell
$env:RATE_LIMIT_REQUESTS = "200"
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-proxy-headers
```

## Stage 6.1.2: Stronger URL Validation

- **Why a pre-validator is needed:** Pydantic's `HttpUrl` silently strips `\r`, `\n`, and `\t`, encodes `\x00` to `%00`, accepts malformed percent encoding (`%ZZ`), accepts port `0`, and accepts malformed hostnames (`example..com`, `-bad.com`). Running `validate_raw_url()` in `mode="before"` catches these issues before Pydantic normalizes the string.
- **Validation rules (`POST /api/urls`):**
  - Only `http` and `https` schemes allowed (rejects missing schemes, `ftp`, `file`, `javascript`, `data`, etc.).
  - Rejects empty, whitespace-only, or leading/trailing whitespace.
  - Rejects ASCII control characters (`0x00–0x1F`, `0x7F`).
  - Maximum URL length: `2048` characters.
  - Rejects malformed percent encoding (any `%` not followed by two hex digits).
  - Requires valid hostname/authority (no backslashes or spaces in netloc, valid RFC 1035/1123 labels, valid numeric IPv4/IPv6, rejects all-numeric obfuscated hosts like `2130706433`).
  - Port must be between `1` and `65535`.
  - Preserves valid paths, query parameters, fragments, valid percent encoding (e.g., `%20`), and public IPv4/IPv6 URLs.
- **Accepted vs. rejected examples:**
  - Accepted: `http://example.com`, `https://example.com/search?q=url+shortener#top`, `https://example.com/a%20b.pdf`, `http://93.184.216.34/page`, `http://[2606:2800:220:1:248:1893:25c8:1946]/page`
  - Rejected (`422`): `ftp://example.com`, `javascript:alert(1)`, `http://example..com/`, `http://example.com:0/`, `http://example.com/bad%ZZ`, `http://example.com/\x00evil`, `http://example.com/\r\nHeader:x`
- **Private-IP policy (`BLOCK_PRIVATE_URLS`):**
  - Default is `false` for local development. Setting `BLOCK_PRIVATE_URLS=true` rejects `localhost`, `*.localhost`, loopback (`127.0.0.1`, `::1`), private (`10.x`, `172.16.x`, `192.168.x`, `fc00::/7`), link-local (`169.254.x`, `fe80::/10`), multicast/reserved/unspecified IPs, and IPv4-mapped IPv6 addresses (`::ffff:127.0.0.1`).
  - **Important context:** Our redirect endpoint returns HTTP `302` and does **not** fetch destination URLs server-side, so blocking private IPs is not strictly required for basic redirection. It becomes critical if server-side fetching (URL previews, health probes, metadata scraping) is added later.
- **Security limitations:**
  - Does **not** prevent phishing, malware, spam, or malicious redirects.
  - Does **not** perform DNS resolution at creation time (so a public domain resolving to a private IP — DNS rebinding — is not blocked).
  - Does **not** block hex/octal IP encodings or embedded `user:pass@` URL credentials.
  - Not production-grade security on its own.

## Stage 6.1.2 Testing

```powershell
# Default server (BLOCK_PRIVATE_URLS=false, RATE_LIMIT_REQUESTS=10)
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-proxy-headers
python scripts\test_stage6_1_2.py
```

## Stage 7.2: Redis Connection Integration

- **Configuration (`.env` / environment variables):**
  ```dotenv
  REDIS_HOST=127.0.0.1
  REDIS_PORT=6379
  REDIS_DB=0
  ```
- **Lazy connection pool:** `backend/app/redis_client.py` configures a shared `redis.Redis(..., decode_responses=True, socket_connect_timeout=2, socket_timeout=2)` client. Creating the client does not open a socket until a command runs, so FastAPI starts normally even if Redis is offline.
- **No caching yet:** Stage 7.2 establishes and verifies Redis connectivity only; URL caching belongs to Stage 7.3.

## Stage 7.2 Testing

```powershell
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-proxy-headers
python scripts\test_stage7_2.py
```

## Stage 7: Complete Redis Caching & Performance Optimization

- **Architecture & Cache-Aside Flow (`GET /{short_code}`):**
  1. Reject non-ASCII or >32-character short codes (`404`).
  2. Check Redis using key `url:<short_code>` (exact case preserved).
  3. On cache **HIT** (and not expired), return HTTP `302` immediately without querying MySQL.
  4. On cache **MISS** (or Redis error fallback), query MySQL (`urls` table).
  5. Verify the row exists (`404`), `is_active` is `True` (`410`), and `expires_at` is not past (`410`).
  6. Store valid URLs in Redis with bounded TTL (`SETEX`), then return HTTP `302`.
  - Invalid, missing, deactivated, and expired URLs are **never** cached.
- **Key Format & Configuration:**
  - Key: `url:<short_code>` (e.g., `url:aB12xY9` is distinct from `url:ab12xy9`).
  - Default TTL env var in `.env` / `.env.example`: `REDIS_CACHE_TTL_SECONDS=3600`.
- **TTL & Expiration Strategy:**
  - Non-expiring URLs (`expires_at=NULL`) use `REDIS_CACHE_TTL_SECONDS`.
  - Expiring URLs use `min(REDIS_CACHE_TTL_SECONDS, remaining_seconds)` so Redis keys never outlive MySQL expiration. Cache HITs also re-check `expires_at` against UTC now as a safeguard.
- **Cache Invalidation (`PATCH /api/urls/{short_code}`):**
  - Any activation or deactivation deletes `url:<short_code>` from Redis after MySQL commits, preventing stale inactive or active entries from persisting.
  - Redis deletion errors are logged safely and never fail an already-committed MySQL update.
- **Graceful Redis Failure Fallback:**
  - If Redis is down during `GET`, `SETEX`, or `DELETE`, errors are caught and logged without exposing host, port, or credentials; redirects fall back to MySQL, and `POST`/`PATCH` continue working normally.
- **Cache Observability (`GET /metrics/cache`):**
  ```json
  {
      "cache_hits": 100,
      "cache_misses": 12,
      "redis_errors": 0,
      "mysql_fallbacks": 0,
      "hit_rate_percent": 89.29
  }
  ```
- **Stage 7 Testing & Benchmarking:**
  ```powershell
  # Start server (use higher rate limit for full automated test/benchmark batch)
  $env:RATE_LIMIT_REQUESTS = "200"
  python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-proxy-headers

  # Run Stage 7 tests and benchmark
  python scripts\test_stage7.py
  python scripts\benchmark_stage7.py
  ```
- **Known Limitations:**
  - Cache metrics (`CacheMetrics`) are in-memory per worker process and reset on restart.
  - Under extreme concurrent `GET` + `PATCH` interleaving, a classic cache-aside stale-write window exists where an in-flight miss could re-cache a concurrently deactivated URL until the next invalidation or TTL expiry.
  - Direct manual SQL updates bypassing the API do not trigger Redis invalidation automatically.
  - Negative caching (caching `404`s) is intentionally omitted in this stage.
