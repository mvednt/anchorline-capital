-- ---------------------------------------------------------------------------
-- 003: a failed job must not keep holding its idempotency key.
--
-- job_runs.idempotency_key was UNIQUE outright, so the first attempt at, say,
-- 'decide:2026-12-18' owned that key whatever became of it. A cycle that died
-- on a timeout, a rate limit or a bad gateway therefore blocked every retry of
-- itself for the rest of the day. R2 is the problem: the window runs while
-- nobody is awake, so an automatic retry is the only thing that was ever going
-- to rescue that day -- and the guard meant to prevent a double run was
-- quietly preventing the recovery instead.
--
-- A partial unique index keeps the guarantee that matters -- one live run per
-- key, so cron firing twice still cannot decide twice -- while letting a
-- failed attempt be made again. The failed row is left in place, so the record
-- of what went wrong survives the retry that replaces it.
-- ---------------------------------------------------------------------------

ALTER TABLE job_runs DROP CONSTRAINT IF EXISTS job_runs_idempotency_key_key;

CREATE UNIQUE INDEX IF NOT EXISTS job_runs_live_key_idx
    ON job_runs (idempotency_key)
 WHERE status <> 'failed';
