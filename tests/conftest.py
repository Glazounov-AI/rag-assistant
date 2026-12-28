"""Explicit compatibility catalogue for legacy unit/API tests; no production files."""
import json
import os
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "assistant_api"))
_TEST_ROOT = tempfile.TemporaryDirectory(prefix="f12-regression-", ignore_cleanup_errors=True)
root = Path(_TEST_ROOT.name)
# Never inherit credentials or data paths from the operator's environment.
for key in list(os.environ):
    if key.startswith(("RAG_", "OPENAI_", "GIGACHAT_")):
        os.environ.pop(key)
os.environ.update(RAG_DB_DIR=str(root / "db"), RAG_ADMIN_ROOT=str(root / "rag"),
                  ANONYMIZED_TELEMETRY="False")
from universal import default_config, commit

catalogue = default_config()
legacy = REPO / "deployment" / "legacy"
for mode, profile in json.loads((legacy / "profiles.json").read_text(encoding="utf-8")).items():
    profile["data_dir"] = str((legacy / profile["data_dir"]).resolve())
    catalogue["retrieval"][mode] = profile
catalogue["default_mode"] = "support"
(root / "rag" / "documents" / "default").mkdir(parents=True)
commit(catalogue)
