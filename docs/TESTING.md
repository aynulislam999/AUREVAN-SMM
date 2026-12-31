# Testing
Tests **wipe the database** they are given. Use a disposable one.

    cd backend
    python -m venv .venv && . .venv/bin/activate
    pip install -r requirements.txt pytest
    TEST_DATABASE_URL=postgresql://user:pass@localhost/aurevan_test python -m pytest -q

External services are simulated. Android: `./gradlew assembleDebug`, then test on a device.
Before launch, make one small real deposit and one small real order. Results so far: `TEST_REPORT.md`.
