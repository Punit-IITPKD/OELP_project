import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import BusinessSectionsPanel, { type BusinessSectionsPanelProps } from './BusinessSectionsPanel';

const labels = [
  'Executive overview',
  'Data quality and readiness',
  'Adaptive RF/RFM segmentation',
  'Customer directory',
  'Stochastic retention',
  'Personalized Purchase Clock',
  'Purchase forecasting',
  'Purchase value',
  'Behavioral change',
  'Prediction reliability',
  'Explainable predictions',
  'Revenue exposure',
  'Retention planning',
  'Customer trajectories',
  'Functional Data Analysis',
  'Trajectory clustering',
  'Customer lifecycle',
  'Cohort retention',
  'Dataset comparison and drift',
];

const sections: BusinessSectionsPanelProps['sections'] = labels.map((label, index) => ({
  id: `section-${index}`,
  label,
  module: index === 2 ? 'segmentation' : 'not-requested',
  state: index === 2 ? 'AVAILABLE' : null,
  reasons: [],
  limitation: index === 3 ? 'Customer profiles are not available in this build.' : '',
}));

describe('BusinessSectionsPanel', () => {
  it('shows all 19 sections and distinguishes implementation gaps from missing results', () => {
    render(<BusinessSectionsPanel sections={sections} activeSectionId="section-3" onSelectSection={vi.fn()} />);

    for (const label of labels) expect(screen.getByRole('button', { name: new RegExp(label) })).toBeTruthy();
    expect(screen.getByText('Implementation gap')).toBeTruthy();
    expect(screen.getByText('Customer profiles are not available in this build.')).toBeTruthy();
    expect(screen.getByText('No saved result selected')).toBeTruthy();
  });

  it('selects a section and presents only supplied segmentation counts', () => {
    const onSelectSection = vi.fn();
    render(
      <BusinessSectionsPanel
        sections={sections}
        activeSectionId="section-2"
        onSelectSection={onSelectSection}
        segmentation={{ population: 4, assigned: 0, unassigned: 4, coverage: 0, sizes: [] }}
      />,
    );

    fireEvent.click(screen.getByRole('button', { name: /Customer directory/ }));
    expect(onSelectSection).toHaveBeenCalledWith('section-3');
    expect(screen.getAllByText('0')).toHaveLength(2);
    expect(screen.getByText('No segment sizes supplied.')).toBeTruthy();
  });
});
