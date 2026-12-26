"""
Vexadoc — FastAPI Entry Point
Start with: uvicorn api.main:app --reload
"""
import logging

from dotenv import load_dotenv

# Modules below read settings when imported, so .env must be loaded first.
load_dotenv()

from fastapi import FastAPI  # noqa: E402
from fastapi.middleware.cors import CORSMiddleware  # noqa: E402

from api.routes import VERSION, router  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")


app = FastAPI(
    title="Vexadoc",
    description="Ask anything. Know everything. — Enterprise RAG Platform",
    version=VERSION,
    docs_url="/docs",
    redoc_url="/redoc",
)

# Any origin may call the API. It uses no cookies, so credentials stay off;
# browsers do not allow combining them with a wildcard origin.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(router)


@app.get("/")
def root():
    return {
        "name":    "Vexadoc",
        "tagline": "Ask anything. Know everything.",
        "version": VERSION,
        "status":  "running",
        "docs":    "/docs",
    }