# Insight Copilot Frontend

This frontend is kept separate from the Python backend.

## Folder structure

frontend/
  index.html
  static/
    css/styles.css
    js/app.js

## FastAPI integration

Add these imports to `main.py` if they are not already present:

```python
from pathlib import Path
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
```

After `app = FastAPI(...)` is created, add:

```python
# Find the frontend folder relative to this main.py file.
BASE_DIR = Path(__file__).resolve().parent
FRONTEND_DIR = BASE_DIR / "frontend"

# Serve CSS and JavaScript files from the frontend's static folder.
app.mount(
    "/static",
    StaticFiles(directory=FRONTEND_DIR / "static"),
    name="static"
)
```

Find your existing `GET /` endpoint and replace only that endpoint with:

```python
# Serve the frontend home page when the user opens the root URL.
@app.get("/")
def home():
    return FileResponse(FRONTEND_DIR / "index.html")
```

Do not add a second `GET /` route. Keep all your other API endpoints unchanged.

## Expected API contract

- Chat: `POST /chat` with JSON fields `question`, `source`, and optional `thread_id`.
- PDF upload: `POST /upload-pdf` with multipart form field named `file`.

The JavaScript expects the existing backend response fields:
- `thread_id`
- `status`
- `answer`
- `business_data`
- `pdf_data`
- `sources`

If your actual `/upload-pdf` field name differs from `file`, update the `formData.append("file", file)` line in `static/js/app.js` to match your endpoint.

## Run

From the project root:

```powershell
.\.venv\Scripts\python.exe -m uvicorn main:app --reload
```

Open `http://127.0.0.1:8000`.
