import { createPool, RowDataPacket } from 'mysql2/promise';

export const database = createPool({
  host: process.env.DB_HOST ?? '127.0.0.1',
  user: process.env.DB_USER ?? 'lab',
  password: process.env.DB_PASSWORD ?? 'local-lab',
  database: process.env.DB_NAME ?? 'invoice_lab',
  connectionLimit: 4,
  queueLimit: 64,
  decimalNumbers: true,
});

export interface Invoice extends RowDataPacket {
  invoiceNo: number;
  issuedOn: string;
  customerName: string;
  amount: number;
}

export async function findInvoices(companyId: number, limit: number): Promise<Invoice[]> {
  const [rows] = await database.query<Invoice[]>(
    `SELECT invoiceNo, DATE_FORMAT(issuedOn, '%Y-%m-%d') AS issuedOn, customerName, amount
       FROM invoices
      WHERE companyId = ?
      ORDER BY invoiceNo
      LIMIT ?`,
    [companyId, limit],
  );
  return rows;
}
