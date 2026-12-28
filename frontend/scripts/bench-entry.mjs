// Run from frontend/ with node scripts/bench-entry.mjs path/to/old/dist dist
// Fresh Chromium contexts. No shared HTTP cache or external requests.
import { chromium } from '@playwright/test';
import { preview } from 'vite';
import { resolve } from 'node:path';
import { readFileSync } from 'node:fs';
import { gzipSync } from 'node:zlib';

const dirs = process.argv.slice(2);
if (!dirs.length) dirs.push('dist');
const runs = 20;
const samples = dirs.map(() => []);
const browser = await chromium.launch({ executablePath: process.env.AGENT_TEST_CHROME || undefined });
const servers = [];
try {
  for (const dir of dirs) {
    servers.push(await preview({
      configFile: false, publicDir: false, logLevel: 'error',
      build: { outDir: resolve(dir) }, preview: { host: '127.0.0.1', port: 0 },
    }));
  }
  for (let run = -1; run < runs; run++) {
    // Alternate build order. Discard one warm-up from each.
    for (let j = 0; j < dirs.length; j++) {
      const i = run % 2 === 0 ? j : dirs.length - 1 - j;
      const origin = new URL(servers[i].resolvedUrls.local[0]).origin;
      const context = await browser.newContext({ viewport: { width: 1280, height: 720 }, serviceWorkers: 'block' });
      try {
        const page = await context.newPage();
        await page.addInitScript(() => {
          const observer = new MutationObserver(() => {
            if (document.getElementById('top')) {
              window.heroMounted = performance.now();
              observer.disconnect();
            }
          });
          observer.observe(document, { childList: true, subtree: true });
        });
        const errors = [];
        page.on('pageerror', err => errors.push(err.message));
        await page.route('**/*', route => new URL(route.request().url()).origin === origin
          ? route.continue() : route.abort());
        await page.goto(origin + '/?client=desktop#/');
        await page.locator('#top').waitFor({ state: 'visible' });
        await page.waitForFunction(() => window.heroMounted > 0);
        if (errors.length) throw new Error(errors.join(', '));
        const data = await page.evaluate(() => ({
          hero: window.heroMounted,
          dcl: performance.getEntriesByType('navigation')[0].domContentLoadedEventEnd,
          js: performance.getEntriesByType('resource').map(r => new URL(r.name).pathname)
            .filter(path => path.startsWith('/assets/') && path.endsWith('.js')),
        }));
        if (!data.js.length) throw new Error('Missing app bundle');
        if (run >= 0) samples[i].push(data);
      } finally {
        await context.close();
      }
    }
  }
  samples.forEach((measurements, i) => {
    const percentile = (field, p) => measurements.map(m => m[field]).sort((a,b) => a-b)[Math.ceil(p * runs)-1];
    const scripts = measurements[0].js.map(url => readFileSync(resolve(dirs[i], '.' + url)));
    console.log(JSON.stringify({
      dir: dirs[i], chromium: browser.version(), runs,
      js_bytes: scripts.reduce((sum, buf) => sum + buf.length, 0),
      js_gzip_bytes: scripts.reduce((sum, buf) => sum + gzipSync(buf).length, 0),
      hero_ms: [percentile('hero', .5), percentile('hero', .95)],
      dcl_ms: [percentile('dcl', .5), percentile('dcl', .95)],
    }));
  });
} finally {
  await browser.close();
  await Promise.all(servers.map(s => s.close()));
}
