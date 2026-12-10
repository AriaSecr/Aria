"""Imported first by every test: use a throwaway data folder so tests can NEVER touch your real
memories/database (~/.secretary), and make the project importable."""
import os
import sys
import tempfile

if "SECRETARY_TEST_HOME" not in os.environ:
    os.environ["SECRETARY_TEST_HOME"] = tempfile.mkdtemp(prefix="aria_test_")
os.environ["SECRETARY_HOME"] = os.environ["SECRETARY_TEST_HOME"]
os.environ["LLM_API_KEY"] = ""
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
