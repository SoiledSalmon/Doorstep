import { defineConfig } from 'vite';
import { fileURLToPath, URL } from 'node:url';

const here = fileURLToPath(new URL('.', import.meta.url));

// Two surfaces, two entries. Each HTML file links only its own CSS bundle, so
// the public site keeps its light paper theme and the operations console gets
// its dark charcoal theme — no cross-contamination, no runtime CSS guessing.
export default defineConfig({
  build: {
    rollupOptions: {
      input: {
        site: `${here}index.html`,
        console: `${here}console.html`,
      },
    },
  },
});
