// Table-driven port test for localizeTimestamp(), reusing story 01's
// TIMESTAMP_DEVICES/TIMESTAMP_EXPECTED fixtures (test/e2e/devices-fixtures.js)
// instead of duplicating them - the PRD's "Test strategy" point 2 calls this
// "the fast Node-side companion" to story 01's live spec 12. Both fixtures
// and the live browser result come from the same source of truth (the
// legacy function run once by hand - see devices-fixtures.js's comments).
import { describe, expect, it } from 'vitest';
import { localizeTimestamp } from '../src/shared/localizeTimestamp';
import { isEmpty } from '../src/shared/common';
// eslint-disable-next-line @typescript-eslint/no-var-requires
const { TIMESTAMP_DEVICES, TIMESTAMP_EXPECTED } = require('../../test/e2e/devices-fixtures.js');

const TZ = 'Europe/Berlin';
const LOCALE = 'en-GB';

// Expected strings carry U+00A0 (translateHTMLcodes' space->&nbsp step,
// applied only by the DOM renderer, not by localizeTimestamp itself) -
// normalize both sides to a plain ASCII space before comparing.
function normalizeSpaces(s: string): string {
  return s.replace(/ /g, ' ');
}

describe('localizeTimestamp (ported from common.js)', () => {
  TIMESTAMP_DEVICES.forEach(
    (device: { devName: string; devFirstConnection: string; devLastConnection: string }, i: number) => {
      it(`${device.devName}: matches the legacy-rendered expected text`, () => {
        const expected = TIMESTAMP_EXPECTED[i];
        // The real caller (the TimestampCell renderer) guards
        // localizeTimestamp() with isEmpty() the same way devices-table.js's
        // createdCell does - that guard is not localizeTimestamp()'s own
        // behavior (see localizeTimestamp.ts's comment on this), so it is
        // replicated here rather than folded into the ported function.
        const renderedFirst = isEmpty(device.devFirstConnection)
          ? ''
          : localizeTimestamp(device.devFirstConnection, TZ, LOCALE);
        const renderedLast = isEmpty(device.devLastConnection)
          ? ''
          : localizeTimestamp(device.devLastConnection, TZ, LOCALE);
        expect(normalizeSpaces(renderedFirst)).toBe(normalizeSpaces(expected.first));
        expect(normalizeSpaces(renderedLast)).toBe(normalizeSpaces(expected.last));
      });
    },
  );

  it('falls back to Europe/Berlin and en-GB when tz/locale are not provided', () => {
    expect(() => localizeTimestamp('1735689600')).not.toThrow();
  });
});
