The new check is below. It rejects a cookie once its expiry has passed.

```python
if cookie.expires_at < now:
    reject(cookie)
```

The code stays on the screen and is not read. The sentence before it says what it does, so nothing is lost by ear.
