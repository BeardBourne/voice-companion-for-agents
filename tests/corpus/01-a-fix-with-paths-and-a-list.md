The login bug is fixed and all tests pass. The cause was a stale session cookie that the server kept accepting. Nothing is deployed yet; you decide when to ship.

The fix is in the session file (`src/auth/session.py`). The server compared only the cookie name, not its expiry.

- **Cause:** the session check (`validate_session()`) ignored the expiry (`expires_at`).
- **Fix:** the check now rejects cookies older than 24h.
- **Tests:** 212/212 passed in 48s.

Run `make test` to confirm, then push the branch (`git push origin fix/login-expiry`) when you are ready.
