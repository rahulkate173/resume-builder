import os
from dotenv import load_dotenv

load_dotenv()

if os.environ.get("LANGSMITH_TRACING", "").strip().lower() in ("true", "1", "yes"):
    os.environ.setdefault("LANGCHAIN_TRACING_V2", "true")
    os.environ.setdefault("LANGSMITH_PROJECT", "resume-builder")
