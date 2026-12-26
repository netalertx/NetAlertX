// Ported from front/js/common.js's checkMacOrInternet()/isValidMac()
// (common.js:800-816), with one correction: legacy's regex
// (/^([0-9A-Fa-f]{2}[:-]){5}([0-9A-Fa-f]{2})$/) validates each byte-pair's
// separator independently, so it wrongly accepts a mixed-separator string
// like "aa:bb-cc:dd-ee:ff" - the exact bug class CLAUDE.md's "regex
// literals for a commonly-validated shape" convention names (the one
// correct existing copy, plugin_helper.py's is_mac(), uses a backreference
// in Python for the same reason). There's no existing JS/TS port to
// literally reuse here, so this one is written correctly from the start
// via a capturing group + backreference (\2) instead of re-deriving the
// known-flawed pattern. The "internet" sentinel is kept: legacy accepts it
// as a pseudo-MAC for the WAN/gateway node, and devParentMAC can
// legitimately be "Internet".
const MAC_PATTERN = /^([0-9A-Fa-f]{2})([:-])(?:[0-9A-Fa-f]{2}\2){4}[0-9A-Fa-f]{2}$/;

/**
 * Returns true if `value` is a valid MAC address (either separator, but
 * not mixed) or the literal "internet" sentinel (case-insensitive).
 * @param value - the candidate MAC string, or absent.
 * @returns whether the value is a valid MAC or the "internet" sentinel.
 */
export function isValidMac(value: string | null | undefined): boolean {
  if (!value) return false;
  if (value.toLowerCase() === 'internet') return true;
  return MAC_PATTERN.test(value);
}
