-- Lets the background verifier rotate through all open deposits and time out unknown hashes.
ALTER TABLE deposits ADD COLUMN IF NOT EXISTS submitted_at TIMESTAMPTZ;
ALTER TABLE deposits ADD COLUMN IF NOT EXISTS checked_at TIMESTAMPTZ;
