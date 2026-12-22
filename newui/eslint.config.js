// Enforces this repo's JS/TS docstring convention (CLAUDE.md: "Every ...
// function/method gets a succinct docstring ... a JSDoc /** ... */ block")
// mechanically, including per-parameter @param coverage (the gap a human
// review caught once in preferences.ts/useSettings.ts/useStrings.ts - see
// STATUS.md's changelog). Also wires up eslint-plugin-react-hooks and
// `eqeqeq`, which the source already anticipated via inline
// eslint-disable comments (DevicesPage.tsx, cells.tsx, statusBadge.ts)
// before any ESLint config existed to define those rules. Run with
// `npm run lint`.
import js from '@eslint/js';
import tseslint from 'typescript-eslint';
import jsdoc from 'eslint-plugin-jsdoc';
import reactHooks from 'eslint-plugin-react-hooks';

export default tseslint.config(
  { ignores: ['dist/**', 'node_modules/**', 'coverage/**'] },
  js.configs.recommended,
  tseslint.configs.recommended,
  {
    files: ['src/**/*.{ts,tsx}'],
    plugins: { jsdoc, 'react-hooks': reactHooks },
    rules: {
      // Only the two classic hook rules the source's own eslint-disable
      // comments anticipated (DevicesPage.tsx). The installed plugin's
      // "recommended" preset (v7) bundles newer React-Compiler-targeted
      // rules (set-state-in-effect, refs, immutability, ...) this codebase
      // doesn't target and that are out of scope for the docstring check
      // this config exists for - deliberately not enabled here.
      'react-hooks/rules-of-hooks': 'error',
      'react-hooks/exhaustive-deps': 'warn',
      eqeqeq: 'error',
      // Every exported function needs a JSDoc block (CLAUDE.md's rule).
      'jsdoc/require-jsdoc': ['error', {
        publicOnly: true,
        require: { FunctionDeclaration: true, FunctionExpression: true, ArrowFunctionExpression: true },
        contexts: ['TSExportAssignment', 'ExportNamedDeclaration > FunctionDeclaration'],
      }],
      // Every plain (non-destructured) parameter needs its own @param with
      // a description - the exact gap this rule exists to catch. A
      // destructured object parameter (React props, `{ value, mac }`) only
      // needs one @param for the whole object, not one per field: the TS
      // type on the signature already documents each field on hover, and
      // enumerating them in JSDoc too would just be duplicated maintenance.
      'jsdoc/require-param': ['error', { checkDestructuredRoots: false }],
      'jsdoc/require-param-description': 'error',
      'jsdoc/require-param-type': 'off', // TS types are authoritative; don't duplicate them in JSDoc.
      'jsdoc/require-returns-description': 'error',
      'jsdoc/require-returns-type': 'off',
    },
  },
  {
    // Plain logic modules (not React components): a non-obvious return
    // value should be documented. Components (.tsx) are exempt - every
    // reviewed one so far returns JSX and describes that in prose already
    // ("MAC cell: plain text"), and forcing a literal "@returns JSX" on
    // every render function is noise the existing, already-reviewed style
    // deliberately doesn't carry.
    files: ['src/**/*.ts'],
    ignores: ['src/**/*.d.ts'],
    plugins: { jsdoc },
    rules: {
      'jsdoc/require-returns': ['error', { checkConstructors: false }],
    },
  },
);
