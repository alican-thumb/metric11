// Keep the canonical name for vote storage and lookups.
export function teamLabel(name: string) {
  return name.replace(/(?:\s+FUTBOL KULÜBÜ)?(?:\s+A\.Ş\.)?$/u, "").trim();
}
