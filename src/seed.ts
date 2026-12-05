import { database } from './database';
import { companyCount, invoiceCount } from './report';

async function seed() {
  await database.query(`CREATE TABLE IF NOT EXISTS invoices (
    companyId INT NOT NULL,
    invoiceNo INT NOT NULL,
    issuedOn DATE NOT NULL,
    customerName VARCHAR(100) NOT NULL,
    amount INT NOT NULL,
    PRIMARY KEY (companyId, invoiceNo)
  ) CHARACTER SET utf8mb4`);

  const connection = await database.getConnection();
  try {
    await connection.beginTransaction();
    for (let companyId = 1; companyId <= companyCount; companyId++) {
      for (let offset = 0; offset < invoiceCount; offset += 500) {
        const rows = Array.from({ length: Math.min(500, invoiceCount - offset) }, (_, index) => {
          const invoiceNo = offset + index + 1;
          const day = String(1 + (invoiceNo % 28)).padStart(2, '0');
          return [companyId, invoiceNo, `2026-10-${day}`, `خریدار ${companyId}-${invoiceNo}`, 100_000 + invoiceNo * 50];
        });
        await connection.query('INSERT IGNORE INTO invoices VALUES ?', [rows]);
      }
    }
    await connection.commit();
    console.log(`Seeded ${companyCount * invoiceCount} synthetic invoices`);
  } catch (error) {
    await connection.rollback();
    throw error;
  } finally {
    connection.release();
  }
}

void seed().catch((error) => {
  console.error(error);
  process.exitCode = 1;
}).finally(() => database.end());
