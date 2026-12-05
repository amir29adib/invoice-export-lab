import 'reflect-metadata';
import {
  BadRequestException, ConflictException, Controller, Get, HttpCode, Injectable,
  Module, NotFoundException, OnApplicationShutdown, Param, ParseIntPipe, ParseUUIDPipe,
  Post, ServiceUnavailableException, StreamableFile,
} from '@nestjs/common';
import { NestFactory } from '@nestjs/core';
import { createReadStream } from 'node:fs';
import { stat } from 'node:fs/promises';
import { randomUUID } from 'node:crypto';
import { database, findInvoices } from './database';
import { createExportQueue, exportPath } from './export-queue';
import { companyCount, generateReport, spreadsheetType } from './report';

@Injectable()
class Resources implements OnApplicationShutdown {
  readonly queue = createExportQueue();

  async onApplicationShutdown() {
    await Promise.all([this.queue.close(), database.end()]);
  }
}

function validateCompany(companyId: number) {
  if (companyId < 1 || companyId > companyCount) {
    throw new BadRequestException(`companyId must be between 1 and ${companyCount}`);
  }
}

@Controller()
class InvoiceController {
  constructor(private readonly resources: Resources) {}

  @Get('health')
  async health() {
    await database.query('SELECT 1');
    await this.resources.queue.getJobCounts();
    return { status: 'ok' };
  }

  @Get('companies/:companyId/invoices')
  async list(@Param('companyId', ParseIntPipe) companyId: number) {
    validateCompany(companyId);
    return findInvoices(companyId, 20);
  }

  @Get('companies/:companyId/invoices/export')
  async exportDirect(@Param('companyId', ParseIntPipe) companyId: number) {
    validateCompany(companyId);
    const bytes = await generateReport(companyId);
    return new StreamableFile(bytes, {
      type: spreadsheetType,
      disposition: `attachment; filename="invoices-${companyId}.xlsx"`,
    });
  }

  @Post('companies/:companyId/invoice-exports')
  @HttpCode(202)
  async enqueue(@Param('companyId', ParseIntPipe) companyId: number) {
    validateCompany(companyId);
    const jobId = randomUUID();
    try {
      await this.resources.queue.add('export', { companyId }, { jobId });
    } catch {
      throw new ServiceUnavailableException('Export queue is unavailable');
    }
    return { jobId, statusUrl: `/invoice-exports/${jobId}` };
  }

  @Get('invoice-exports/:jobId')
  async status(@Param('jobId', ParseUUIDPipe) jobId: string) {
    const state = await this.resources.queue.getJobState(jobId);
    const job = await this.resources.queue.getJob(jobId);
    if (!job) throw new NotFoundException('Export job not found');

    // Load timestamps after the state so a newly completed job includes its finish time.
    const finishedAt = state === 'completed' || state === 'failed' ? job.finishedOn ?? null : null;
    return {
      jobId,
      state,
      finishedAt,
      queueWaitMs: job.processedOn === undefined ? null : job.processedOn - job.timestamp,
      readyMs: state === 'completed' && finishedAt !== null
        ? finishedAt - job.timestamp
        : null,
      downloadUrl: state === 'completed' ? `/invoice-exports/${jobId}/file` : null,
    };
  }

  @Get('invoice-exports/:jobId/file')
  async download(@Param('jobId', ParseUUIDPipe) jobId: string) {
    const job = await this.resources.queue.getJob(jobId);
    if (!job) throw new NotFoundException('Export job not found');
    if (!(await job.isCompleted())) throw new ConflictException('Export file is unavailable');

    const path = exportPath(jobId);
    const { size } = await stat(path);
    return new StreamableFile(createReadStream(path), {
      type: spreadsheetType,
      disposition: `attachment; filename="invoices-${job.data.companyId}.xlsx"`,
      length: size,
    });
  }
}

@Module({ controllers: [InvoiceController], providers: [Resources] })
class AppModule {}

async function start() {
  const app = await NestFactory.create(AppModule);
  app.enableShutdownHooks();
  await app.listen(3000, '0.0.0.0');
}

void start().catch((error) => {
  console.error(error);
  process.exit(1);
});
