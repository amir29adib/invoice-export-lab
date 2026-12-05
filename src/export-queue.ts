import { Queue } from 'bullmq';
import { join } from 'node:path';

export interface ExportJob {
  companyId: number;
}

export interface ExportResult {
  byteLength: number;
}

export const queueName = 'invoice-exports';
export const redisConnection = {
  host: process.env.REDIS_HOST ?? '127.0.0.1',
  port: Number(process.env.REDIS_PORT ?? 6379),
};
export const exportDirectory = process.env.EXPORT_DIRECTORY ?? 'exports';

export function createExportQueue() {
  const queue = new Queue<ExportJob, ExportResult, 'export'>(queueName, {
    connection: { ...redisConnection, enableOfflineQueue: false, maxRetriesPerRequest: 1 },
  });
  queue.on('error', (error) => console.error('Export queue:', error.message));
  return queue;
}

export function exportPath(jobId: string): string {
  return join(exportDirectory, `${jobId}.xlsx`);
}
