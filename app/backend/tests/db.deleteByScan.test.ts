/**
 * Contract: delete-by-attribute methods must find matches on every Scan page.
 * DynamoDB applies FilterExpression after reading <=1MB per page, so matches
 * can sit behind pages with zero hits and a LastEvaluatedKey.
 */

import { DynamoDBService } from '../src/db/dynamodb';
import { ScanCommand, DeleteItemCommand } from '@aws-sdk/client-dynamodb';

jest.mock('@aws-sdk/client-dynamodb');
jest.mock('@aws-sdk/util-dynamodb', () => ({
  marshall: jest.fn((obj) => obj),
  unmarshall: jest.fn((obj) => obj),
}));

type Row = { PK: { S: string }; SK: { S: string } };
const row = (pk: string, id: string): Row => ({ PK: { S: pk }, SK: { S: id } });

/** Fake client: the Nth ScanCommand gets pages[N]; deletes recorded or failed on demand. */
function fakeClient(pages: Array<{ Items: Row[]; LastEvaluatedKey?: object }>, failSk: string[] = []) {
  let scans = 0;
  const send = jest.fn(async (cmd: unknown) => {
    if (cmd instanceof ScanCommand) {
      const page = pages[Math.min(scans, pages.length - 1)];
      scans += 1;
      return page;
    }
    if (cmd instanceof DeleteItemCommand) {
      const key = (DeleteItemCommand as unknown as jest.Mock).mock.calls.slice(-1)[0][0].Key;
      if (failSk.includes(key.SK.S)) throw new Error('boom');
      return {};
    }
    throw new Error('unexpected command');
  });
  return send;
}

const deletedKeys = () =>
  (DeleteItemCommand as unknown as jest.Mock).mock.calls.map((c) => `${c[0].Key.PK.S}|${c[0].Key.SK.S}`).sort();

describe('deleteByScan pagination', () => {
  let db: DynamoDBService;
  beforeEach(() => {
    jest.clearAllMocks();
    jest.spyOn(console, 'log').mockImplementation(() => {});
    jest.spyOn(console, 'error').mockImplementation(() => {});
    db = new DynamoDBService({ tableName: 'test-table' });
  });
  afterEach(() => jest.restoreAllMocks());

  it('deletes matches that only appear on later pages (first pages empty)', async () => {
    const send = fakeClient([
      { Items: [], LastEvaluatedKey: { PK: { S: 'k1' }, SK: { S: 'k1' } } },
      { Items: [], LastEvaluatedKey: { PK: { S: 'k2' }, SK: { S: 'k2' } } },
      { Items: [row('PRODUCT#MOTOR', 'PRODUCT#a')], LastEvaluatedKey: { PK: { S: 'k3' }, SK: { S: 'k3' } } },
      { Items: [row('PRODUCT#DRIVE', 'PRODUCT#b'), row('PRODUCT#MOTOR', 'PRODUCT#c')] },
    ]);
    (db as any).client = { send };

    const res = await db.deleteByPartNumber('PN-1');

    expect(res).toEqual({ deleted: 3, failed: 0 });
    expect(deletedKeys()).toEqual([
      'PRODUCT#DRIVE|PRODUCT#b',
      'PRODUCT#MOTOR|PRODUCT#a',
      'PRODUCT#MOTOR|PRODUCT#c',
    ]);
  });

  it('passes the previous LastEvaluatedKey as ExclusiveStartKey on the next scan', async () => {
    const lek1 = { PK: { S: 'k1' }, SK: { S: 'k1' } };
    const send = fakeClient([
      { Items: [], LastEvaluatedKey: lek1 },
      { Items: [row('PRODUCT#MOTOR', 'PRODUCT#a')] },
    ]);
    (db as any).client = { send };

    await db.deleteByPartNumber('PN-1');

    const scanArgs = (ScanCommand as unknown as jest.Mock).mock.calls.map((c) => c[0]);
    expect(scanArgs).toHaveLength(2);
    expect(scanArgs[1].ExclusiveStartKey).toEqual(lek1);
  });

  it('keeps the PK-prefix restriction on later pages', async () => {
    const send = fakeClient([
      { Items: [], LastEvaluatedKey: { PK: { S: 'k1' }, SK: { S: 'k1' } } },
      { Items: [row('DATASHEET#MOTOR', 'DATASHEET#x'), row('PRODUCT#MOTOR', 'PRODUCT#a')] },
    ]);
    (db as any).client = { send };

    const res = await db.deleteByPartNumber('PN-1');

    expect(res).toEqual({ deleted: 1, failed: 0 });
    expect(deletedKeys()).toEqual(['PRODUCT#MOTOR|PRODUCT#a']);
  });

  it('returns {0,0} when no page has a match', async () => {
    const send = fakeClient([
      { Items: [], LastEvaluatedKey: { PK: { S: 'k1' }, SK: { S: 'k1' } } },
      { Items: [row('DATASHEET#MOTOR', 'DATASHEET#x')] },
    ]);
    (db as any).client = { send };

    expect(await db.deleteByPartNumber('PN-1')).toEqual({ deleted: 0, failed: 0 });
    expect(deletedKeys()).toEqual([]);
  });

  it('counts a failed delete without stopping others, across pages', async () => {
    const send = fakeClient(
      [
        { Items: [row('PRODUCT#MOTOR', 'PRODUCT#a')], LastEvaluatedKey: { PK: { S: 'k1' }, SK: { S: 'k1' } } },
        { Items: [row('PRODUCT#MOTOR', 'PRODUCT#b'), row('PRODUCT#MOTOR', 'PRODUCT#c')] },
      ],
      ['PRODUCT#b'],
    );
    (db as any).client = { send };

    const res = await db.deleteByPartNumber('PN-1');

    expect(res).toEqual({ deleted: 2, failed: 1 });
    expect(deletedKeys()).toHaveLength(3);
  });

  it('paginates for deleteByManufacturer and deleteByProductName too', async () => {
    const pages = () => [
      { Items: [], LastEvaluatedKey: { PK: { S: 'k1' }, SK: { S: 'k1' } } },
      { Items: [row('PRODUCT#MOTOR', 'PRODUCT#a')] },
    ];
    (db as any).client = { send: fakeClient(pages()) };
    expect(await db.deleteByManufacturer('ACME')).toEqual({ deleted: 1, failed: 0 });
    jest.clearAllMocks();
    (db as any).client = { send: fakeClient(pages()) };
    expect(await db.deleteByProductName('Widget')).toEqual({ deleted: 1, failed: 0 });
  });
});
