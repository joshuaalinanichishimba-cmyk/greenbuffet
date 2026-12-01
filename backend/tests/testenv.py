"""Where the integration tests send their requests, and as whom.

Both come from the environment, never from the code: the API must be the
isolated test server (checked by safety.validate_test_target before any test
runs), and the owner password is the one prepare_test_db.py gave the
synthetic database. Nothing here can reach a real restaurant's data.
"""
import os

BASE = os.environ.get("GB_BASE", "http://127.0.0.1:18000/api/v1")
OWNER = {"email": os.environ.get("GB_EMAIL", "owner@greenbuffet.zm"), "password": os.environ.get("GB_PASSWORD", "")}
OWNER2 = {"email": os.environ.get("GB_EMAIL2", "owner2@greenbuffet.zm"), "password": os.environ.get("GB_PASSWORD", "")}
