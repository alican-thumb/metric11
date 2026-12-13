export const SOURCE_COOKIE = "m11_amigo";
export const WINDOW_SECONDS = 48 * 3600;
const campaigns = /^amigo(?:-(?:besiktas|fenerbahce|galatasaray|trabzonspor))?$/;
const placements = /^(?:aciklama|yorum|profil)$/;

export function landing(params: URLSearchParams, now: number) {
  const name = params.get("utm_campaign") ?? "";
  const slot = params.get("utm_content") ?? "";
  if (params.get("utm_source") !== "youtube" || !campaigns.test(name) || !placements.test(slot)) return null;
  return [name, slot, now].join(".");
}

export function sourceAt(value: string | undefined, eventTime: number, now = Date.now()) {
  const [name, slot, raw, ...rest] = (value ?? "").split(".");
  const start = Number(raw);
  if (!campaigns.test(name) || !placements.test(slot) || rest.length || !Number.isSafeInteger(start)) return null;
  if (!Number.isFinite(eventTime) || eventTime < start || eventTime > now || now - start > WINDOW_SECONDS * 1000) return null;
  return name + ":" + slot;
}
