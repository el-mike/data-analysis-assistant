import os

os.environ.setdefault("GOOGLE_API_KEY", "test")
os.environ.setdefault("GCP_PROJECT_ID", "test")
# The fake models are found by name, so the names must differ, whatever .env says.
os.environ |= {"SMALL_MODEL": "small", "LARGE_MODEL": "large", "FALLBACK_MODEL": "fallback"}
