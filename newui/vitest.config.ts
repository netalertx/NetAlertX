import { defineConfig } from 'vitest/config';

// Separate from vite.config.ts so the production build config doesn't need
// to know about the `test` block (which would require vitest's config
// types there too). Node environment only - no jsdom/@testing-library
// dependency (not in the PRD's allowed library list, "Final check"); any
// test that needs a real DOM runs as a Playwright test against the live
// page instead (PRD Test 17/20/21 explicitly allow "Vitest/Playwright").
export default defineConfig({
  test: {
    environment: 'node',
    include: ['test/**/*.test.ts'],
  },
});
