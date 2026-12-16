import os
import sys
from pathlib import Path

# Resolve the repository independently of the checkout location and platform.
PROJECT_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(PROJECT_ROOT))

try:
    print("Testing imports...")
    import config

    print("Config imported.")
    from core.actions import Actions

    print("Actions imported.")
    from backend.app import analyze_sentiment

    print("Server functions imported.")

    print("\nTesting Config Values:")
    print(f"Schedule Keys: {list(config.SCHEDULE.keys())}")
    print(f"Social Media: {list(config.SOCIAL_MEDIA_URLS.keys())}")

    print("\nImports and Config verified successfully.")

except Exception as e:
    print(f"VERIFICATION FAILED: {e}")
    raise SystemExit(1) from e
