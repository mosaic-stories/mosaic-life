import { readFileSync } from 'node:fs';
import { expect, test } from 'vitest';

test('every nginx policy supports recordings with same-origin microphone access', () => {
  const nginx = readFileSync('nginx.conf', 'utf8');
  const policies = [...nginx.matchAll(/add_header Content-Security-Policy "([^"]+)" always;/g)];
  expect(policies).toHaveLength(3);
  expect(new Set(policies.map(match => match[1])).size).toBe(1);
  expect(policies[0][1]).toContain("media-src 'self' blob: https://*.amazonaws.com;");
  expect(nginx.match(/add_header Permissions-Policy "microphone=\(self\)" always;/g)).toHaveLength(3);
  expect(readFileSync('vite.config.ts', 'utf8')).toContain("media-src 'self' blob: https:");
});
