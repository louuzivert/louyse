from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.api.routes import router as api_router

app = FastAPI(
    title="Louyse API",
    version="0.1.0",
    description="API backend para operacao da Lava Jato LM.",
)

app.include_router(api_router, prefix="/api")

FRONTEND_DIR = Path(__file__).parent / "frontend"
app.mount("/static", StaticFiles(directory=FRONTEND_DIR), name="static")


@app.get("/health")
def healthcheck() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/")
def web_home() -> FileResponse:
    return FileResponse(FRONTEND_DIR / "index.html")
