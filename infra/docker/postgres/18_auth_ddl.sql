-- ============================================================
-- Auth DDL — add password_hash to users + seed test passwords
-- Passwords: <username>123  (e.g. yash → yash123)
-- bcrypt work factor 10 (fast enough for dev, still secure)
-- ============================================================

ALTER TABLE users ADD COLUMN IF NOT EXISTS password_hash TEXT;

UPDATE users SET password_hash = '$2b$10$j6sjXdMu.riMuY6Bta7eWuwZuTmiUkLDOAMpT2xp.NoWeX9veJPX2' WHERE username = 'yash';
UPDATE users SET password_hash = '$2b$10$U1UcNkpVsZxSDtcWlNCIf.MP7H9c.vbiwXOTogg2mrFB58rqNgu0.' WHERE username = 'shiva';
UPDATE users SET password_hash = '$2b$10$g/AEKhNd0phAg4QBM4c0EuJtUtJ66kofPpXCNxntYmwk6a7SraNbS' WHERE username = 'krishnan';
UPDATE users SET password_hash = '$2b$10$LlpLPrpeE37xWgART.bCFe.lbLICvZ3qeGvlItHi4ioOY5NYzrWn2' WHERE username = 'parul';
UPDATE users SET password_hash = '$2b$10$0MZd1A/m39ODopQpMvTGHenGdA8twNwy5bAKgcwpyw7Xy443eWJjm' WHERE username = 'navneet';
