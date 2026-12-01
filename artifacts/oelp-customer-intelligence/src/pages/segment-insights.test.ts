
import { expect, it } from 'vitest';
import { describeSegment, summarizeSegmentRisk } from './segment-insights';

it('uses scored repeat customers for risk bands and expected returns', () => {
  const group = [1, 2, 3, 4, 5, 6, 7, 8].map((n) => ({ id: String(n), segment: 'a', frequency: n === 1 ? 1 : 2 }));
  const scores = [1, 0, .2, .4, .6, .8, 1].map((p, i) => ({
    customer_id: String(i + 1), historical_purchase_count: i ? 2 : 1, probability_no_purchase: p,
  }));
  const result = summarizeSegmentRisk(group, scores);
  expect(result.eligible).toBe(7);
  expect(result.scored).toBe(6);
  expect(result.average).toBeCloseTo(.5);
  expect(result.expected).toBeCloseTo(3);
  expect(result.high).toBe(2);
  expect(result.bands[0]).toBeCloseTo(100 / 6);
  expect(result.bands[4]).toBeCloseTo(100 / 3);
  expect(result.bands.reduce<number>((sum, value) => sum + (value ?? 0), 0)).toBeCloseTo(100);
});

it('names segments from relative customer behaviour and measured revenue', () => {
  const active = [
    { id: 'A', segment: 'any', recency: 2, frequency: 5 },
    { id: 'B', segment: 'any', recency: 10, frequency: 9 },
  ];
  const inactive = [{ id: 'C', segment: 'separate', recency: 80, frequency: 1 }];
  const all = [...active, ...inactive];
  expect(describeSegment(active, all, 150, 100)).toMatchObject({
    name: 'Recently Active High-Value Buyers', meanRecency: 6, medianRecency: 6, medianFrequency: 7, repeatRate: 1,
  });
  expect(describeSegment(inactive, all, 20, 100)).toMatchObject({ name: 'Less Recent Infrequent Buyers', repeatRate: 0 });
});
