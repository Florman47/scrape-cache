# Explicit cache decisions

Original fictional data and a controlled local clock. No service requests occurred.

| Case | Lookup | Outcome | Stored |
|---|---|---|---|
| cold | miss | collected | True |
| reuse | hit | hit | False |
| different-settings | miss | collected | True |
| different-namespace | miss | collected | True |
| expired | expired | collected | True |
| failed-page | miss | not_cached | False |
| clock-backwards | future_entry | blocked_clock | False |

The SQLite file is an inspectable state fixture, not evidence that the source page remains current.
