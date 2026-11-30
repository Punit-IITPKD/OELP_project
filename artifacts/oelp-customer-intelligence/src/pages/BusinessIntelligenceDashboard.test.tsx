import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import type { Phase10SavedSectionProjection } from '@workspace/api-client-react';
import BusinessIntelligenceDashboard from './BusinessIntelligenceDashboard';

const observation = {
  start: '2025-01-01T00:00:00Z',
  end_exclusive: '2025-07-01T00:00:00Z',
  coverage: 1,
  left_truncation: 'possible' as const,
};

const statistics: Phase10SavedSectionProjection = {
  business_kpis: {
    status: 'available',
    observation,
    limitations: ['New customers are first observed in the supplied history.'],
    unique_customers: 530,
    completed_purchases: 10424,
    single_purchase_customers: 0,
    repeat_customers: 530,
    repeat_purchase_rate: { value: 1, numerator: 530, denominator: 530 },
  },
  monthly_customer_trends: [{
    month: '2025-06',
    status: 'available',
    coverage_status: 'complete',
    observation_start: '2025-06-01T00:00:00Z',
    observation_end_exclusive: '2025-07-01T00:00:00Z',
    coverage: 1,
    newly_observed_customers: 4,
    returning_customers: 12,
    active_customers: 16,
    completed_purchases: 42,
    unavailable_reason: null,
  }],
  monetary_kpis: {
    status: 'available',
    observation,
    limitations: [],
    by_currency: [
      {
        status: 'available',
        currency: 'GBP',
        gross_purchase_revenue: '6156361',
        average_transaction_value: '590.594877',
        monetary_purchase_count: 10424,
        eligible_purchase_count: 10424,
        monetary_coverage: 1,
        revenue_per_customer: {
          status: 'available',
          observation,
          limitations: [],
          currency: 'GBP',
          gross_purchase_revenue: '6156361',
          eligible_customer_count: 530,
          active_customer_count: 530,
          value: '11615.77547',
          monetary_coverage: 1,
        },
      },
      {
        status: 'available',
        currency: 'USD',
        gross_purchase_revenue: '1000',
        average_transaction_value: '100',
        monetary_purchase_count: 10,
        eligible_purchase_count: 10,
        monetary_coverage: 1,
      },
    ],
  },
  monthly_revenue_trends: [{
    month: '2025-06',
    previous_month: '2025-05',
    status: 'available',
    coverage_status: 'complete',
    observation_start: '2025-06-01T00:00:00Z',
    observation_end_exclusive: '2025-07-01T00:00:00Z',
    coverage: 1,
    eligible_purchase_count: 10,
    known_monetary_purchase_count: 10,
    monetary_coverage: 1,
    unavailable_reason: null,
    by_currency: [
      {
        currency: 'GBP',
        status: 'available',
        gross_purchase_revenue: '1000',
        monetary_purchase_count: 10,
        comparable_previous_month_revenue: '900',
        absolute_change: '100',
        growth_percentage: 11.11,
        growth_unavailable_reason: null,
        unavailable_reason: null,
      },
      {
        currency: 'USD',
        status: 'available',
        gross_purchase_revenue: '500',
        monetary_purchase_count: 5,
        comparable_previous_month_revenue: '450',
        absolute_change: '50',
        growth_percentage: 11.11,
        growth_unavailable_reason: null,
        unavailable_reason: null,
      },
    ],
  }],
  customer_revenue_concentration: {
    status: 'available',
    observation,
    limitations: [],
    by_currency: [
      {
        currency: 'GBP',
        status: 'available',
        eligible_customer_count: 530,
        top_customer_count: 53,
        top_customer_gross_revenue: '1464907',
        total_comparable_gross_revenue: '6156361',
        contribution_percentage: 23.795,
        monetary_coverage: 1,
        unavailable_reason: null,
      },
    ],
  },
  business_observations: [{
    id: 'repeat-purchase-rate',
    statement: 'All observed customers made repeat purchases in this history.',
    metric_references: ['/business_kpis/repeat_purchase_rate'],
    limitations: [],
  }],
};

const segmentation: Phase10SavedSectionProjection = {
  revenue_contribution: {
    status: 'available',
    observation,
    limitations: [],
    currency: 'GBP',
    gross_revenue_denominator: '6156361',
    monetary_purchase_count: 10424,
    eligible_purchase_count: 10424,
    monetary_coverage: 1,
    assigned_customer_count: 530,
    unassigned_customer_count: 0,
    assignment_coverage: 1,
    segments: [{
      segment_id: 'segment-1',
      label: 'High value',
      customer_count: 53,
      monetary_purchase_count: 500,
      eligible_purchase_count: 500,
      monetary_coverage: 1,
      gross_purchase_revenue: '1464907',
      revenue_contribution_percentage: 23.795,
    }],
    unassigned: null,
  },
};

describe('saved business intelligence dashboard', () => {
  it('renders backend KPIs, monthly trends, per-currency revenue, concentration and segment contribution', () => {
    render(<BusinessIntelligenceDashboard statistics={statistics} segmentation={segmentation} />);

    expect(screen.getAllByText('530').length).toBeGreaterThan(0);
    expect(screen.getAllByText('10,424').length).toBeGreaterThan(0);
    expect(screen.getAllByText('Average transaction value').length).toBeGreaterThan(0);
    expect(screen.getByText('£590.59')).toBeTruthy();
    expect(screen.getByText('Revenue per eligible customer (GBP)')).toBeTruthy();
    expect(screen.getByRole('region', { name: 'Monthly customer trend values' })).toBeTruthy();
    expect(screen.getByRole('region', { name: 'GBP monthly revenue' })).toBeTruthy();
    expect(screen.getByRole('region', { name: 'USD monthly revenue' })).toBeTruthy();
    expect(screen.getAllByText('23.8%').length).toBeGreaterThan(0);
    expect(screen.getByRole('rowheader', { name: 'High value' })).toBeTruthy();
    expect(screen.getByText('All observed customers made repeat purchases in this history.')).toBeTruthy();
    expect(screen.getByText(/Left truncation: possible/)).toBeTruthy();
  });

  it('keeps timing-only monetary outputs unavailable with the backend reason and does not create currency totals', () => {
    const timingOnly: Phase10SavedSectionProjection = {
      business_kpis: {
        status: 'available',
        observation,
        limitations: [],
        unique_customers: 72,
        completed_purchases: 3087,
        single_purchase_customers: 0,
        repeat_customers: 72,
        repeat_purchase_rate: { value: 1, numerator: 72, denominator: 72 },
      },
      monthly_customer_trends: [],
      monetary_kpis: {
        status: 'unavailable',
        observation,
        limitations: [],
        unavailable_reason: 'Comparable gross purchase amounts and currency were not approved for this run.',
        by_currency: [],
      },
      monthly_revenue_trends: [],
      customer_revenue_concentration: {
        status: 'unavailable',
        observation,
        limitations: [],
        unavailable_reason: 'Comparable purchase money is not available.',
        by_currency: [],
      },
    };
    const timingSegmentation: Phase10SavedSectionProjection = {
      revenue_contribution: {
        status: 'unavailable',
        observation,
        limitations: [],
        unavailable_reason: 'Comparable monetary data is unavailable.',
        assigned_customer_count: 72,
        unassigned_customer_count: 0,
        assignment_coverage: 1,
        segments: [],
        unassigned: null,
      },
    };
    render(<BusinessIntelligenceDashboard statistics={timingOnly} segmentation={timingSegmentation} />);

    expect(screen.getAllByText('72').length).toBeGreaterThan(0);
    expect(screen.getAllByText('3,087').length).toBeGreaterThan(0);
    expect(screen.getAllByText('Comparable gross purchase amounts and currency were not approved for this run.').length).toBeGreaterThan(0);
    expect(screen.getByText('Comparable purchase money is not available.')).toBeTruthy();
    expect(screen.getByText('Comparable monetary data is unavailable.')).toBeTruthy();
    expect(screen.queryByText(/£|USD|GBP/)).toBeNull();
    expect(screen.queryByText('£0.00')).toBeNull();
  });

  it('treats absent additive fields in older saved results as unavailable, not as zero', () => {
    render(<BusinessIntelligenceDashboard statistics={{}} segmentation={{}} />);

    expect(screen.getByText('Business KPI fields are not present in this saved result.')).toBeTruthy();
    expect(screen.getByText('Monthly customer trends were not included in this saved result.')).toBeTruthy();
    expect(screen.getByText('Monthly revenue trends are not included in this saved result.')).toBeTruthy();
    expect(screen.getByText('Segment revenue fields are not present in this saved result.')).toBeTruthy();
    expect(screen.queryByText('0')).toBeNull();
  });

  it('preserves a legitimate numeric zero while rendering nulls as unavailable', () => {
    const zeroRate: Phase10SavedSectionProjection = {
      business_kpis: {
        status: 'available',
        observation,
        limitations: [],
        unique_customers: 0,
        completed_purchases: 0,
        single_purchase_customers: 0,
        repeat_customers: 0,
        repeat_purchase_rate: { value: 0, numerator: 0, denominator: 0 },
      },
      monthly_customer_trends: [{
        month: '2025-06',
        status: 'available',
        coverage_status: 'partial',
        observation_start: '2025-06-01T00:00:00Z',
        observation_end_exclusive: '2025-07-01T00:00:00Z',
        coverage: null,
        newly_observed_customers: 0,
        returning_customers: 0,
        active_customers: null,
        completed_purchases: 0,
        unavailable_reason: null,
      }],
    };
    render(<BusinessIntelligenceDashboard statistics={zeroRate} />);

    expect(screen.getByText('0%')).toBeTruthy();
    expect(screen.getAllByText('0').length).toBeGreaterThan(0);
    expect(screen.getAllByText('Not available').length).toBeGreaterThan(0);
  });
});
