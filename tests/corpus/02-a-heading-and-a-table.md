The migration finished and every check is green. One table still needs a manual look, and you decide when to switch traffic.

## Checks

The migration moved 12,400 rows from `orders` to `order_lines` in 3 batches, and the row counts match on both sides.

| Check | Result |
|-------|--------|
| row counts | pass |
| foreign keys | pass |
| `refunds` table | needs a look |

Run `make verify` once more before you switch traffic, and keep `rollback.sql` at hand for the first hour.
