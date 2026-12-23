// Ported from front/js/common.js's localizeTimestamp()/formatSafe() - see
// the PRD's "Cells": "localizeTimestamp handles four input formats (unix,
// DD/MM/YYYY, MM/DD/YYYY, ISO-ish) ... ported with a table-driven test whose
// cases are taken from running the legacy function in Node on the same
// inputs." Kept behavior-identical, including the "Failed conversion"
// fallback string and the UTC-when-no-offset assumption (DB timestamps have
// no timezone marker).

const DEFAULT_OPTIONS: Intl.DateTimeFormatOptions = {
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
  second: '2-digit',
  hour12: false,
};

/**
 * Formats an ISO-ish string in the given timezone/locale, assuming UTC when
 * the string carries no offset marker (ported from common.js's formatSafe()
 * closure, lifted out so it does not need `LOCALE`/`options` captured from
 * an enclosing closure).
 * @param str - an ISO-shaped date/time string, with or without a UTC offset.
 * @param tz - IANA timezone name.
 * @param locale - Intl locale, e.g. "en-GB".
 * @param options - Intl.DateTimeFormat options (defaults to full date+time).
 * @returns The localized string, or "Failed conversion" if `str` does not parse.
 */
function formatSafe(
  str: string,
  tz: string,
  locale: string,
  options: Intl.DateTimeFormatOptions,
): string {
  const trimmed = str.trim();
  const hasOffset = /Z$/i.test(trimmed)
    || /GMT[+-]\d{2,4}/.test(str)
    || /[+-]\d{2}:?\d{2}$/.test(trimmed)
    || /\([^)]+\)$/.test(trimmed);

  let isoStr = trimmed;
  if (!hasOffset) {
    isoStr = isoStr.replace(/^(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2}:\d{2})$/, '$1T$2') + 'Z';
  }

  const date = new Date(isoStr);
  if (!Number.isFinite(date.getTime())) {
    return 'Failed conversion';
  }

  return new Intl.DateTimeFormat(locale, { timeZone: tz, ...options }).format(date);
}

/**
 * Localizes a device timestamp exactly as common.js's localizeTimestamp()
 * does: tries unix (10/13-digit), DD/MM/YYYY, MM/DD/YYYY, ISO YYYY-MM-DD,
 * RFC2822-ish, DD-MM-YYYY and YYYY-DD-MM forms in that order, falling back
 * to formatSafe() on the raw input (which returns "Failed conversion" for an
 * unparseable value).
 * @param input - the raw cell value (any of the formats above, or empty).
 * @param tz - TIMEZONE setting value (falls back to 'Europe/Berlin').
 * @param locale - UI_LOCALE setting value (falls back to 'en-GB').
 * @param dtfOptions - optional Intl.DateTimeFormat options override.
 * @returns the localized timestamp string, or empty/"Failed conversion" as legacy does.
 */
export function localizeTimestamp(
  input: unknown,
  tz?: string,
  locale?: string,
  dtfOptions?: Intl.DateTimeFormatOptions,
): string {
  const resolvedTz = tz || 'Europe/Berlin';
  const resolvedLocale = locale || 'en-GB';
  const options = dtfOptions || DEFAULT_OPTIONS;

  const str = String(input ?? '').trim();

  // Note: unlike a naive port, this deliberately does NOT special-case an
  // empty string here - legacy's localizeTimestamp() doesn't either; the
  // empty-stays-empty behavior lives in the *caller* (devices-table.js's
  // createdCell does `isEmpty(cellData) ? '' : localizeTimestamp(cellData)`).
  // Callers in this codebase must do the same isEmpty() guard before
  // calling, so this port matches what an empty input actually does when
  // passed straight through (formatSafe('') -> "Failed conversion"), not an
  // invented early return.

  // 1. Unix timestamps (10 or 13 digits)
  if (/^\d+$/.test(str)) {
    const ms = str.length === 10 ? parseInt(str, 10) * 1000 : parseInt(str, 10);
    return new Intl.DateTimeFormat('default', { timeZone: resolvedTz, ...options }).format(new Date(ms));
  }

  // 2. European DD/MM/YYYY
  let match = str.match(/^(\d{1,2})\/(\d{1,2})\/(\d{4})(?:[ ,]+(\d{1,2}:\d{2}(?::\d{2})?))?$/);
  if (match) {
    const [, d, m, y, t = '00:00:00'] = match;
    const dNum = parseInt(d, 10);
    const mNum = parseInt(m, 10);
    if (!(dNum <= 12 && mNum > 12)) {
      const iso = `${y}-${m.padStart(2, '0')}-${d.padStart(2, '0')}T${t.length === 5 ? `${t}:00` : t}`;
      return formatSafe(iso, resolvedTz, resolvedLocale, options);
    }
  }

  // 3. US MM/DD/YYYY
  match = str.match(/^(\d{1,2})\/(\d{1,2})\/(\d{4})(?:[ ,]+(\d{1,2}:\d{2}(?::\d{2})?))?(.*)$/);
  if (match) {
    const [, m, d, y, t = '00:00:00', tzPart = ''] = match;
    const iso = `${y}-${m.padStart(2, '0')}-${d.padStart(2, '0')}T${t.length === 5 ? `${t}:00` : t}${tzPart}`;
    return formatSafe(iso, resolvedTz, resolvedLocale, options);
  }

  // 4. ISO YYYY-MM-DD with optional Z/+offset
  match = str.match(/^(\d{4})-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])[ T](\d{1,2}:\d{2}(?::\d{2})?)(Z|[+-]\d{2}:?\d{2})?$/);
  if (match) {
    const [, y, m, d, time, offset = ''] = match;
    const iso = `${y}-${m}-${d}T${time.length === 5 ? `${time}:00` : time}${offset}`;
    return formatSafe(iso, resolvedTz, resolvedLocale, options);
  }

  // 5. RFC2822 / "25 Aug 2025 13:45:22 +0200"
  if (/^\d{1,2} [A-Za-z]{3,} \d{4}/.test(str)) {
    return formatSafe(str, resolvedTz, resolvedLocale, options);
  }

  // 6. DD-MM-YYYY with optional time
  match = str.match(/^(\d{1,2})-(\d{1,2})-(\d{4})(?:[ T](\d{1,2}:\d{2}(?::\d{2})?))?$/);
  if (match) {
    const [, d, m, y, time = '00:00:00'] = match;
    const iso = `${y}-${m.padStart(2, '0')}-${d.padStart(2, '0')}T${time.length === 5 ? `${time}:00` : time}`;
    return formatSafe(iso, resolvedTz, resolvedLocale, options);
  }

  // 7. Strict YYYY-DD-MM with optional time
  match = str.match(/^(\d{4})-(0[1-9]|[12]\d|3[01])-(0[1-9]|1[0-2])(?:[ T](\d{1,2}:\d{2}(?::\d{2})?))?$/);
  if (match) {
    const [, y, d, m, time = '00:00:00'] = match;
    const iso = `${y}-${m}-${d}T${time.length === 5 ? `${time}:00` : time}`;
    return formatSafe(iso, resolvedTz, resolvedLocale, options);
  }

  // 8. Fallback
  return formatSafe(str, resolvedTz, resolvedLocale, options);
}
