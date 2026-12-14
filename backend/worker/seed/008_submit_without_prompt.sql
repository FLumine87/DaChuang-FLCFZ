-- Existing opt-outs do not authorize direct uploads.
ALTER TABLE users ADD COLUMN submit_without_prompt INTEGER NOT NULL DEFAULT 0;
