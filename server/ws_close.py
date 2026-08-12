"""WebSocket close codes, in one place because the frontend has to agree with them.

The 4000-4999 range is reserved for application use. Both sockets use the same four, and the
distinction between the first two is the whole reason this module exists: before AUTH12 the
frontend's `onclose` handlers ignored the code entirely and reconnected on a timer, so every
refusal -- a cross-origin handshake, a dead credential -- presented identically as an empty grid
and an endless reconnect loop (docs/CLAUDE.md records that symptom from a misconfigured
`ZLCG_WS_ALLOWED_ORIGINS`). A code the client can act on is what turns "the terminal is broken"
into either a silent refresh or an explicit message.

Mirrored in `zentinel-ai/src/lib/ws-close.ts`. Two constants in two languages is the price of a
protocol boundary; changing one without the other breaks the reconnect logic silently, so both
files name each other.
"""

# The credential is gone or was never valid: no cookie, a forged or unparseable token, a
# suspended account, or a token revoked by `tokens_valid_after`. The client may try ONE refresh
# and must then stop and show the login screen -- retrying cannot help.
WS_UNAUTHENTICATED = 4401

# The token was valid at the handshake and has now reached its own `exp` (AUTH12). Distinct from
# 4401 on purpose: this one is expected, routine, and recoverable without any user action --
# refresh the cookie, reconnect, carry on.
WS_TOKEN_EXPIRED = 4402

# AC11: the `Origin` header did not match. A deployment fault (or an actual cross-site attempt),
# never something a retry fixes -- the client must stop reconnecting and say so.
WS_FORBIDDEN_ORIGIN = 4403

# O1/O2: this process is already at `STREAM_MAX_CLIENTS`. Genuinely retryable, so this is the one
# code that keeps the existing backoff.
WS_TOO_MANY_CLIENTS = 4429
