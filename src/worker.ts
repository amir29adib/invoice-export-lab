import { Worker } from 'bullmq';
import { mkdir, rename, rm, writeFile } from 'node:fs/promises';
import { randomUUID } from 'node:crypto';
import { database } from './database';
import { ExportJob, ExportResult, exportDirectory, exportPath, queueName, redisConnection } from './export-queue';
import { generateReport } from './report';

async function start() {
  await mkdir(exportDirectory, { recursive: true });

  const worker = new Worker<ExportJob, ExportResult, 'export'>(queueName, async (job) => {
    const bytes = await generateReport(job.data.companyId);
    const path = exportPath(job.id!);
    const temporaryPath = `${path}.${randomUUID()}.tmp`;
    try {
      await writeFile(temporaryPath, bytes);
      await rename(temporaryPath, path);
    } finally {
      await rm(temporaryPath, { force: true });
    }
    return { byteLength: bytes.length };
  }, { connection: redisConnection, concurrency: 1 });

  worker.on('error', (error) => console.error('Worker:', error.message));
  worker.on('failed', (job, error) => console.error('Export failed:', job?.id, error.message));

  const shutdown = async () => {
    await worker.close();
    await database.end();
  };
  process.once('SIGTERM', () => void shutdown());
  process.once('SIGINT', () => void shutdown());
}

void start().catch((error) => {
  console.error(error);
  process.exit(1);
});
