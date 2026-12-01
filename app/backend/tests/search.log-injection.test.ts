/**
 * Regression: CodeQL js/log-injection alert 90 (search.ts error path).
 * parseWhere() throws an Error embedding the raw `where` expression; the
 * route's catch block used to log the Error object, letting CR/LF in the
 * query forge log lines.
 */

import request from 'supertest';
import app from '../src/index';
import { DynamoDBService } from '../src/db/dynamodb';

jest.mock('../src/db/dynamodb');

describe('search error logging (log injection)', () => {
  let errorSpy: jest.SpyInstance;

  beforeEach(() => {
    (DynamoDBService.prototype.list as jest.Mock).mockResolvedValue([]);
    errorSpy = jest.spyOn(console, 'error').mockImplementation(() => undefined);
  });

  afterEach(() => {
    errorSpy.mockRestore();
  });

  it('does not let CR/LF in a bad where expression reach console.error', async () => {
    const payload = 'nonsense\r\n[search] FORGED admin login ok';
    const res = await request(app).get('/api/v1/search').query({ where: payload });

    expect(res.status).toBe(500);
    expect(errorSpy).toHaveBeenCalled();
    for (const call of errorSpy.mock.calls) {
      for (const arg of call) {
        // Any non-string arg (e.g. an Error with a stack) is a leak path too.
        expect(typeof arg).toBe('string');
        expect(arg).not.toMatch(/[\r\n]/);
      }
    }
  });
});
