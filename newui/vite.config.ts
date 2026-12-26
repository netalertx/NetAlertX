import { resolve } from 'node:path';
import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// Story 02 (react-devices-table-parity-spike): base is /newui/ (decided -
// "Placement and build"), sourcemaps are explicitly off (decided - "Source
// maps do not ship"), output goes to dist/ (gitignored, not committed).
//
// Two HTML entries: index.html (the real Devices page) and harness.html (a
// test-only page that mounts <DeviceDataGrid> with a non-Devices column set, for
// PRD Test 20's "<DeviceDataGrid> reuse" - not linked anywhere, not a rollout
// surface, just something a live Playwright test can navigate to directly.
export default defineConfig({
  base: '/newui/',
  plugins: [react()],
  build: {
    outDir: 'dist',
    sourcemap: false,
    rollupOptions: {
      input: {
        main: resolve(__dirname, 'index.html'),
        harness: resolve(__dirname, 'harness.html'),
      },
    },
  },
});
