/** Where to go after signing in. Only same-site paths are honoured, so a crafted router state cannot send the user elsewhere. */
export function safeNext(state: unknown): string {
  const from = (state as { from?: unknown } | null)?.from;
  return typeof from === "string" && from.startsWith("/") && !from.startsWith("//") && !from.startsWith("/\\") && !from.startsWith("/login") ? from : "/";
}
