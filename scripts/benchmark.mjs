import { performance } from 'node:perf_hooks';
import { setTimeout as delay } from 'node:timers/promises';

const [mode, exportsArg = '5', listsArg = '20', secondsArg = '15'] = process.argv.slice(2);
const [exportsPerSecond, listsPerSecond, seconds] = [exportsArg, listsArg, secondsArg].map(Number);
if (!['direct', 'queued'].includes(mode) ||
    ![exportsPerSecond, listsPerSecond, seconds].every((value) => Number.isInteger(value) && value > 0)) {
  console.error('Usage: node scripts/benchmark.mjs <direct|queued> [exports/sec] [lists/sec] [seconds]');
  process.exit(1);
}

const base = 'http://127.0.0.1:3000';
const timeoutMs = 180_000;
const samples = { list: [], accepted: [], queueWait: [], ready: [], downloaded: [] };
const errors = { list: {}, export: {} };

async function request(path, method = 'GET') {
  const response = await fetch(base + path, { method, signal: AbortSignal.timeout(timeoutMs) });
  if (!response.ok) {
    await response.text();
    throw new Error(`HTTP ${response.status}`);
  }
  return response;
}

async function download(path) {
  const response = await request(path);
  const bytes = new Uint8Array(await response.arrayBuffer());
  if (bytes[0] !== 0x50 || bytes[1] !== 0x4b) throw new Error('Invalid XLSX response');
}

async function listInvoices(companyId) {
  const start = performance.now();
  const response = await request(`/companies/${companyId}/invoices`);
  await response.json();
  samples.list.push(performance.now() - start);
}

async function exportInvoices(companyId) {
  const start = performance.now();
  if (mode === 'direct') {
    await download(`/companies/${companyId}/invoices/export`);
  } else {
    const submission = await request(`/companies/${companyId}/invoice-exports`, 'POST');
    const { statusUrl } = await submission.json();
    samples.accepted.push(performance.now() - start);

    while (true) {
      if (performance.now() - start >= timeoutMs) throw new Error('Export wait timed out');
      await delay(1000);
      const status = await (await request(statusUrl)).json();
      if (status.state === 'failed' || status.state === 'unknown') {
        throw new Error(`Job state: ${status.state}`);
      }
      if (status.state === 'completed') {
        samples.queueWait.push(status.queueWaitMs);
        samples.ready.push(status.readyMs);
        await download(status.downloadUrl);
        break;
      }
    }
  }
  samples.downloaded.push(performance.now() - start);
}

const startedAt = performance.now();
async function sendAtRate(rate, kind, action) {
  const requests = [];
  for (let index = 0; index < rate * seconds; index++) {
    await delay(Math.max(0, startedAt + index * 1000 / rate - performance.now()));
    requests.push(action(index % 20 + 1).catch((error) => {
      const reason = error.message;
      errors[kind][reason] = (errors[kind][reason] ?? 0) + 1;
    }));
  }
  await Promise.all(requests);
}

function summarize(values) {
  const sorted = values.filter(Number.isFinite).sort((left, right) => left - right);
  if (!sorted.length) return { count: 0, p50Ms: null, p95Ms: null };
  const percentile = (fraction) => Math.round(sorted[Math.ceil(fraction * sorted.length) - 1]);
  return { count: sorted.length, p50Ms: percentile(0.5), p95Ms: percentile(0.95) };
}

await Promise.all([
  sendAtRate(exportsPerSecond, 'export', exportInvoices),
  sendAtRate(listsPerSecond, 'list', listInvoices),
]);
console.log(JSON.stringify({
  mode, exportsPerSecond, listsPerSecond, seconds,
  timings: Object.fromEntries(Object.entries(samples).map(([key, values]) => [key, summarize(values)])),
  errors,
}, null, 2));
