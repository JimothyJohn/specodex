/**
 * Search route — public API for text search, spec filtering, and sorting.
 * GET /api/v1/search
 */

import { Router, Request, Response } from 'express';
import { z } from 'zod';
import { DynamoDBService } from '../db/dynamodb';
import { ProductType } from '../types/models';
import { searchProducts } from '../services/search';
import { VALID_PRODUCT_TYPES } from '../config/productTypes';
import config from '../config';

const router = Router();
const db = new DynamoDBService({ tableName: config.dynamodb.tableName });

const SearchQuerySchema = z.object({
  q: z.string().optional(),
  // Derived from specodex/config.py:SCHEMA_CHOICES via generated_constants.ts;
  // adding a new product type requires only a model file + ./Quickstart gen-types.
  type: z.enum(VALID_PRODUCT_TYPES).optional(),
  manufacturer: z.string().optional(),
  where: z.union([z.string(), z.array(z.string())]).optional(),
  sort: z.union([z.string(), z.array(z.string())]).optional(),
  limit: z.coerce.number().int().min(1).max(100).default(20),
});

/** Normalize string | string[] to string[] */
function toArray(val: string | string[] | undefined): string[] | undefined {
  if (val === undefined) return undefined;
  return Array.isArray(val) ? val : [val];
}

/**
 * GET /api/v1/search
 * Search products with text matching, spec filtering, and sorting.
 */
router.get('/', async (req: Request, res: Response): Promise<void> => {
  try {
    const parsed = SearchQuerySchema.safeParse(req.query);
    if (!parsed.success) {
      console.log('[search] Invalid query params:', parsed.error.issues);
      res.status(400).json({
        success: false,
        error: 'Invalid query parameters',
        details: parsed.error.issues.map(i => `${i.path.join('.')}: ${i.message}`),
      });
      return;
    }

    const { q, type, manufacturer, limit } = parsed.data;
    const where = toArray(parsed.data.where);
    const sort = toArray(parsed.data.sort);

    // CR/LF strip inline on each user-controlled value (CodeQL
    // js/log-injection barrier; see util/log.ts). `type` is a zod-validated
    // enum and `limit` is a number — neither needs sanitization.
    const safeQ = (q || '').replace(/\r|\n/g, '');
    const safeMfg = (manufacturer || '').replace(/\r|\n/g, '');
    const safeWhere = where?.map(s => s.replace(/\r|\n/g, '')).join(',') || '';
    const safeSort = sort?.map(s => s.replace(/\r|\n/g, '')).join(',') || '';
    console.log(`[search] q=${safeQ} type=${type || 'all'} manufacturer=${safeMfg} where=${safeWhere} sort=${safeSort} limit=${limit}`);

    // Fetch products from database
    const productType = (type || 'all') as ProductType;
    const products = await db.list(productType);

    const result = searchProducts({
      products,
      query: q,
      manufacturer,
      where,
      sort,
      limit,
    });

    res.json({
      success: true,
      data: result.products,
      count: result.count,
    });
  } catch (error) {
    // parseWhere/parseSort embed the raw user expression in their Error
    // message; strip CR/LF inline (CodeQL js/log-injection barrier) so a
    // crafted `where` can't forge log lines. Stack is intentionally dropped.
    const safeErr = String(error instanceof Error ? error.message : error).replace(/\r|\n/g, '');
    console.error(`[search] Error: ${safeErr}`);
    res.status(500).json({
      success: false,
      error: 'Search failed',
    });
  }
});

export default router;
