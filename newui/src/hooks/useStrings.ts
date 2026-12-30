import { useQuery } from '@tanstack/react-query';
import { LANGUAGE_DIR_URL } from '../shared/api';

const RTL_LOCALES = new Set(['ar_ar', 'he_il', 'fa_fa']);

export interface Strings {
  /** Looks up a single en_us.json/locale string by key, falling back to the key itself if missing. */
  str: (key: string) => string;
  langCode: string;
  isRtl: boolean;
}

/**
 * Parses the locale code out of a UI_LANG setting value (e.g.
 * "English (en_us)" -> "en_us"), replicating cache.js's getLangCode().
 * @param uiLang - the raw UI_LANG setting value, or absent.
 * @returns the lowercased locale code, or "en_us" if `uiLang` doesn't match.
 */
export function parseLangCode(uiLang: string | undefined | null): string {
  const match = (uiLang || '').match(/\(([a-z]{2}_[a-z]{2})\)\s*$/i);
  return match ? match[1].toLowerCase() : 'en_us';
}

/**
 * Loads front/php/templates/language/en_us.json and, if `uiLang` selects a
 * different locale, that locale's file merged over English (same resulting
 * shape as legacy's cacheStrings()/getString() fallback chain, cache.js:320-385).
 * This is the only place in the app that loads a locale JSON file
 * (structural test, test/dry.test.ts). Held only in the query cache
 * (memory), never in the legacy pia_lang_* keys.
 *
 * Always enabled, even when `uiLang` is `undefined` - `parseLangCode()`
 * already defaults to `en_us` for that case, and the locale files are
 * static JSON served directly by nginx with no session requirement, so
 * this resolves on a signed-out page (before `useSettings()` has anything
 * to offer) just as well as a fully-settled one.
 * @param uiLang - the raw UI_LANG setting value (from useSettings()), or undefined.
 * @returns the TanStack Query result for the resolved `Strings`.
 */
export function useStrings(uiLang: string | undefined) {
  const langCode = parseLangCode(uiLang);

  return useQuery<Strings>({
    queryKey: ['strings', langCode],
    queryFn: async () => {
      const enRes = await fetch(`${LANGUAGE_DIR_URL}/en_us.json?nocache=${Date.now()}`, {
        credentials: 'same-origin',
      });
      const en = await enRes.json();

      let merged: Record<string, string> = en;
      if (langCode !== 'en_us') {
        try {
          const localeRes = await fetch(`${LANGUAGE_DIR_URL}/${langCode}.json?nocache=${Date.now()}`, {
            credentials: 'same-origin',
          });
          const locale: Record<string, string> = await localeRes.json();
          // merge_translations.py propagates every en_us.json key into each
          // locale file with an empty placeholder value for a key that
          // hasn't been translated yet (CLAUDE.md's merge_translations.py
          // convention) - a plain {...en, ...locale} spread would overwrite
          // the English text with that empty string instead of falling back
          // to it, unlike legacy's getString() (cache.js:450-452's
          // isEmpty(result) check). Only let a non-empty locale value win.
          merged = { ...en };
          for (const [key, value] of Object.entries(locale)) {
            if (value !== '') {
              merged[key] = value;
            }
          }
        } catch {
          merged = en;
        }
      }

      return {
        str: (key: string) => merged[key] ?? key,
        langCode,
        isRtl: RTL_LOCALES.has(langCode),
      };
    },
    staleTime: Infinity,
  });
}
