# Testing
Tests **wipe the database** they are given. Use a disposable one.

    cd backend
    python -m venv .venv && . .venv/bin/activate
    pip install -r requirements.txt pytest
    TEST_DATABASE_URL=postgresql://user:pass@localhost/aurevan_test python -m pytest -q

    node --check ../web/app.js

Provider, blockchain, email and Telegram are simulated in tests. Results: [TEST_REPORT.md](TEST_REPORT.md).
