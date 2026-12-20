import os

os.environ["DATABASE_URL"] = "sqlite:///./test.db"
os.environ["CAPTCHA_ENABLED"] = "false"
os.environ["YOUNG_TOKEN_SECONDS"] = "0"

import pytest  # noqa: E402

from app.db import Base, SessionLocal, engine  # noqa: E402
from app.models import Person  # noqa: E402


@pytest.fixture(autouse=True)
def fresh_db():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    with SessionLocal() as db:
        for i, n in enumerate(["Alice Alpha", "Bob Beta", "Carol Gamma", "Dmitry Delta", "Eve Epsilon", "Frank Zeta", "Gina Eta"], 1):
            db.add(Person(wikidata_id=f"Q{i}", display_name=n, description="test", aliases=[]))
        db.commit()
    from app import search
    search.reset()
    yield
