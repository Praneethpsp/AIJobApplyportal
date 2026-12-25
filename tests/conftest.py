import os
import sys

os.environ["JOB_AGENT_DB"] = "/tmp/job_agent_test.db"
os.environ.setdefault("LLM_PROVIDER", "disabled")
os.environ["LLM_PROVIDER"] = "disabled"
os.environ["OLLAMA_FALLBACK_ENABLED"] = "false"

PROJECT_ROOT = os.path.dirname(os.path.dirname(__file__))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import pytest
from app.database import init_db
from app.linkedin_guard import reset_linkedin_cooldown


@pytest.fixture(autouse=True)
def setup_test_db():
    reset_linkedin_cooldown()
    try:
        os.remove("/tmp/job_agent_test.db")
    except FileNotFoundError:
        pass
    init_db()
