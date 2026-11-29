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
  state: 'NOT_IN_SAVED_RESULT',
  reasons: [],
  limitation: index === 3 ? 'Customer profiles are not available in this build.' : '',
}));

describe('BusinessSectionsPanel', () => {
  it('shows all 19 sections and presents the selected module as absent without a saved record', () => {
    render(<BusinessSectionsPanel sections={sections} activeSectionId="section-3" onSelectSection={vi.fn()} sectionModule="segmentation" modulePresent={false} onRetrySection={vi.fn()} />);

    for (const label of labels) expect(screen.getByRole('button', { name: new RegExp(label) })).toBeTruthy();
    expect(screen.getByText('Section limitation')).toBeTruthy();
    expect(screen.getByText('Customer profiles are not available in this build.')).toBeTruthy();
    expect(screen.getByText('Module absent from saved result')).toBeTruthy();
  });

  it('selects a section without inventing segmentation values when no module payload exists', () => {
    const onSelectSection = vi.fn();
    render(
      <BusinessSectionsPanel
        sections={sections}
        activeSectionId="section-2"
        onSelectSection={onSelectSection}
        sectionModule="segmentation"
        modulePresent={false}
        onRetrySection={vi.fn()}
      />,
    );

    fireEvent.click(screen.getByRole('button', { name: /Customer directory/ }));
    expect(onSelectSection).toHaveBeenCalledWith('section-3');
    expect(screen.getByText('Module absent from saved result')).toBeTruthy();
    expect(screen.queryByText('0')).toBeNull();
  });
});
