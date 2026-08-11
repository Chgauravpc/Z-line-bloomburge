/**
 * The password rules, in one place so the login screen and the reset screen cannot drift.
 *
 * These two numbers are the server's ACTUAL rules (`server/routers/auth.py` checks exactly
 * them, on both `/api/auth/password` and `/api/auth/reset-password`). Everything the meter
 * says above the minimum is advice, never a gate -- an interface that refuses a password the
 * backend would accept is asserting a rule that does not exist.
 */
export const MIN_PASSWORD_CHARS = 8;
export const MAX_PASSWORD_BYTES = 72;

export function passwordBytes(pw: string): number {
  return new TextEncoder().encode(pw).length;
}

export type Strength = { score: 0 | 1 | 2 | 3; label: string; tone: string };

export function strengthOf(pw: string): Strength {
  if (pw.length < MIN_PASSWORD_CHARS) return { score: 0, label: "too short", tone: "bg-down" };
  const variety =
    Number(/[a-z]/.test(pw)) +
    Number(/[A-Z]/.test(pw)) +
    Number(/[0-9]/.test(pw)) +
    Number(/[^A-Za-z0-9]/.test(pw));
  if (pw.length >= 16 || (pw.length >= 12 && variety >= 3))
    return { score: 3, label: "strong", tone: "bg-up" };
  if (pw.length >= 12 || variety >= 3) return { score: 2, label: "fair", tone: "bg-primary" };
  return { score: 1, label: "weak", tone: "bg-down" };
}

/** The advisory line under the meter. Reports the server's rules as facts. */
export function passwordHint(pw: string): string {
  if (pw.length < MIN_PASSWORD_CHARS)
    return `The terminal requires at least ${MIN_PASSWORD_CHARS} characters.`;
  const bytes = passwordBytes(pw);
  if (bytes > MAX_PASSWORD_BYTES)
    return `Too long — the terminal accepts at most ${MAX_PASSWORD_BYTES} bytes (this is ${bytes}).`;
  return "Long enough. Length beyond this is a suggestion, not a requirement.";
}
