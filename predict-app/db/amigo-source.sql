BEGIN;
SET LOCAL lock_timeout = '3s';
ALTER TABLE users ADD COLUMN IF NOT EXISTS signup_source text;
ALTER TABLE fan_picks ADD COLUMN IF NOT EXISTS first_vote_source text;
COMMIT;
