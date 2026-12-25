"""Starts a real Mail Agent server for the browser check: real FastAPI/DB/LangGraph/threads, with the Google OAuth
and mailbox replaced by in-memory doubles (see tests/test_api.py). Usage: python -m tests.e2e.server PORT DBFILE"""
import sys

import uvicorn
from sqlalchemy import select

from app.config import Settings
from app.main import create_app
from app.models import User, UserSettings
from tests.test_api import FakeFactory, FakeGoogle


def main(port: int, db_file: str) -> None:
    settings = Settings(secret_key="e2e-secret-key-0123456789", database_url=f"sqlite:///{db_file}",
                        google_client_id="cid", google_client_secret="sec", public_base_url=f"http://127.0.0.1:{port}")
    factory = FakeFactory()
    app = create_app(settings, service_factory=factory, google=FakeGoogle())
    factory.crypto, factory.settings = app.state.crypto, settings
    with app.state.session_factory() as s:
        user = User(email="me@example.com", name="Me", timezone="UTC",
                    encrypted_credentials=app.state.crypto.encrypt_json({"refresh_token": "rt", "scopes": []}))
        s.add(user)
        s.flush()
        s.add(UserSettings(user_id=user.id, provider="claude",
                           encrypted_api_keys=app.state.crypto.encrypt_json({"claude": "sk-e2e"})))
        s.commit()
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")


if __name__ == "__main__":
    main(int(sys.argv[1]), sys.argv[2])
