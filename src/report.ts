import { Workbook } from 'exceljs';
import { findInvoices } from './database';

export const companyCount = 20;
export const invoiceCount = 10_000;
export const spreadsheetType = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet';

export async function generateReport(companyId: number): Promise<Buffer> {
  const invoices = await findInvoices(companyId, invoiceCount);
  const workbook = new Workbook();
  const sheet = workbook.addWorksheet('فاکتورها', { views: [{ rightToLeft: true }] });
  sheet.columns = [
    { key: 'invoiceNo', header: 'شماره فاکتور', width: 18 },
    { key: 'issuedOn', header: 'تاریخ صدور', width: 16 },
    { key: 'customerName', header: 'نام خریدار', width: 30 },
    { key: 'amount', header: 'مبلغ (ریال)', width: 22, style: { numFmt: '#,##0' } },
  ];
  sheet.getRow(1).font = { bold: true };
  for (const invoice of invoices) {
    sheet.addRow({
      invoiceNo: invoice.invoiceNo,
      issuedOn: invoice.issuedOn,
      customerName: invoice.customerName,
      amount: invoice.amount,
    });
  }
  return Buffer.from(await workbook.xlsx.writeBuffer());
}
