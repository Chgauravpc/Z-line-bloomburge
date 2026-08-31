// Human-readable labels for the `basis` string server/yf_client.py's fetch_world_quotes stamps
// on every World Markets row (D5) -- one basis per asset class, disclosed so a crypto move and a
// commodity move are never read as computed the same way an equity/index/FX move is.
export const BASIS_LABEL: Record<string, string> = {
  "session-close": "session close",
  "futures-continuation": "front-month continuation, unadjusted for rolls",
  "rolling-24h": "rolling 24h",
};
