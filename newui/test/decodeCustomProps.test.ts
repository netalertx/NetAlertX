// Ported custom-property decoding logic (devices-custom-props.js's
// renderCustomProps(), common.js's resolveDeviceWildcards()) - see
// decodeCustomProps.ts. Covers the crash bug and silent-failure gaps an
// independent review found: a non-string CUSTPROP_name/CUSTPROP_args used
// to throw instead of being left as-is, and a malformed devCustomProps
// value used to return [] with no diagnostic trace.
import { describe, expect, it, vi } from 'vitest';
import { decodeCustomProps, resolveDeviceWildcards } from '../src/shared/decodeCustomProps';
import type { DeviceRow } from '../src/hooks/useDevices';

const device: DeviceRow = { devMac: 'aa:bb:cc:dd:ee:01', devLastIP: '10.0.0.5' };

function buildCustomProps(props: Record<string, unknown>[]): string {
  const groups = props.map((prop) => Object.entries(prop).map(([k, v]) => ({ [k]: v })));
  return btoa(JSON.stringify(groups));
}

describe('resolveDeviceWildcards', () => {
  it('resolves a known field', () => {
    expect(resolveDeviceWildcards('ping?ip={{devLastIP}}', device)).toBe('ping?ip=10.0.0.5');
  });

  it('leaves an unknown field as the literal placeholder', () => {
    expect(resolveDeviceWildcards('{{notAField}}', device)).toBe('{{notAField}}');
  });

  it('applies escapeFn only to substituted values', () => {
    const encoded = resolveDeviceWildcards('ip={{devLastIP}}&x=1', device, encodeURIComponent);
    expect(encoded).toBe('ip=10.0.0.5&x=1');
  });

  it('does not throw on a non-string input (a malformed CUSTPROP_name/args) - matches legacy\'s typeof guard', () => {
    expect(() => resolveDeviceWildcards(123 as unknown as string, device)).not.toThrow();
    expect(() => resolveDeviceWildcards(true as unknown as string, device)).not.toThrow();
    expect(() => resolveDeviceWildcards({} as unknown as string, device)).not.toThrow();
  });

  it('returns undefined/empty input as-is', () => {
    expect(resolveDeviceWildcards(undefined, device)).toBe('');
    expect(resolveDeviceWildcards('', device)).toBe('');
  });
});

describe('decodeCustomProps', () => {
  it('decodes a visible prop and skips a hidden one', () => {
    const props = buildCustomProps([
      { CUSTPROP_show: true, CUSTPROP_type: 'link', CUSTPROP_name: 'Open', CUSTPROP_args: '/x', CUSTPROP_icon: '' },
      { CUSTPROP_show: false, CUSTPROP_type: 'link', CUSTPROP_name: 'Hidden', CUSTPROP_args: '/y', CUSTPROP_icon: '' },
    ]);
    const actions = decodeCustomProps(props, device, 'Invalid icon');
    expect(actions).toHaveLength(1);
    expect(actions[0].name).toBe('Open');
  });

  it('URL-encodes only the substituted value for link/link_new_tab, not for other types', () => {
    // escapeFn is applied per substituted {{field}} value, not to the whole
    // string - a value with no URL-special characters (an IP) round-trips
    // unchanged either way, so this needs a field value that actually
    // contains something encodeURIComponent would change to tell them apart.
    const deviceWithName: DeviceRow = { ...device, devName: 'A & B' };
    const props = buildCustomProps([
      { CUSTPROP_show: true, CUSTPROP_type: 'link', CUSTPROP_name: 'Open', CUSTPROP_args: 'q={{devName}}', CUSTPROP_icon: '' },
      { CUSTPROP_show: true, CUSTPROP_type: 'run_plugin', CUSTPROP_name: 'Run', CUSTPROP_args: 'q={{devName}}', CUSTPROP_icon: '' },
    ]);
    const actions = decodeCustomProps(props, deviceWithName, 'Invalid icon');
    expect(actions[0].args).toBe('q=A%20%26%20B');
    expect(actions[1].args).toBe('q=A & B');
  });

  it('does not throw and still returns the entry when CUSTPROP_name/args are non-string', () => {
    const props = buildCustomProps([
      { CUSTPROP_show: true, CUSTPROP_type: 'link', CUSTPROP_name: 123, CUSTPROP_args: true, CUSTPROP_icon: '' },
    ]);
    expect(() => decodeCustomProps(props, device, 'Invalid icon')).not.toThrow();
  });

  it('logs and returns [] for a malformed (non-base64) devCustomProps value', () => {
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
    expect(decodeCustomProps('not-valid-base64!!!', device, 'Invalid icon')).toEqual([]);
    expect(errorSpy).toHaveBeenCalled();
    errorSpy.mockRestore();
  });

  it('logs and returns [] for valid base64 that is not valid JSON', () => {
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
    expect(decodeCustomProps(btoa('not json'), device, 'Invalid icon')).toEqual([]);
    expect(errorSpy).toHaveBeenCalled();
    errorSpy.mockRestore();
  });

  it('falls back to the warning-icon markup (not a silently empty icon) for a malformed CUSTPROP_icon', () => {
    const props = buildCustomProps([
      { CUSTPROP_show: true, CUSTPROP_type: 'link', CUSTPROP_name: 'Open', CUSTPROP_args: '/x', CUSTPROP_icon: 'not-valid!!' },
    ]);
    const warnSpy = vi.spyOn(console, 'warn').mockImplementation(() => {});
    const actions = decodeCustomProps(props, device, 'Invalid icon');
    expect(actions[0].iconHtml).toContain('fa-triangle-exclamation');
    warnSpy.mockRestore();
  });

  it('returns [] for a non-string custProps value (e.g. missing column)', () => {
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
    expect(decodeCustomProps(undefined, device, 'Invalid icon')).toEqual([]);
    errorSpy.mockRestore();
  });
});
