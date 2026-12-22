// DRY enforcement (epic decision 10, PRD Test 22): asserts that
// app_config.php is fetched only from useAuthToken.ts, query_json.php?file=
// table_settings.json only from useSettings.ts, and the locale JSON only
// from useStrings.ts. Grep-based (walks every .ts/.tsx under src/) rather
// than a full AST, since the thing being guarded against is a second fetch
// call site, which always has to mention the endpoint string literal (via
// the api.ts constant or, if someone bypasses it, a hardcoded literal) -
// either way it is textually present in the file.
import { describe, expect, it } from 'vitest';
import fs from 'node:fs';
import path from 'node:path';

const SRC_DIR = path.join(__dirname, '..', 'src');

function listSourceFiles(dir: string): string[] {
  const out: string[] = [];
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      out.push(...listSourceFiles(full));
    } else if (/\.(ts|tsx)$/.test(entry.name)) {
      out.push(full);
    }
  }
  return out;
}

/**
 * Returns the set of source files (relative to src/) whose text contains
 * `needle` - used both to find the identifier's definition (api.ts) and
 * every usage site.
 */
function filesContaining(needle: string): string[] {
  return listSourceFiles(SRC_DIR)
    .filter((f) => fs.readFileSync(f, 'utf8').includes(needle))
    .map((f) => path.relative(SRC_DIR, f));
}

describe('DRY: each bridge endpoint has exactly one call site', () => {
  it('app_config.php is referenced only by api.ts (definition) and useAuthToken.ts (the only caller)', () => {
    const files = filesContaining('app_config.php').sort();
    expect(files).toEqual(['shared/api.ts', 'hooks/useAuthToken.ts'].sort());
  });

  it('query_json.php is referenced only by api.ts (definition) and useSettings.ts (the only caller)', () => {
    const files = filesContaining('query_json.php').sort();
    expect(files).toEqual(['shared/api.ts', 'hooks/useSettings.ts'].sort());
  });

  it('table_settings.json is referenced only inside useSettings.ts', () => {
    const files = filesContaining('table_settings.json').sort();
    expect(files).toEqual(['hooks/useSettings.ts']);
  });

  it('the language-file directory constant is referenced only by api.ts (definition) and useStrings.ts (the only caller)', () => {
    const files = filesContaining('templates/language').sort();
    expect(files).toEqual(['shared/api.ts', 'hooks/useStrings.ts'].sort());
  });
});
