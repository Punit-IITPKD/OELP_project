import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import BusinessSectionsPanel, { type BusinessSectionsPanelProps } from './BusinessSectionsPanel';

const labels = [
  'Business performance summary',
  'Data quality',
  'Customer segments',
  'Dataset changes',
  'Customer trajectory groups',
  'Retention estimates',
  'Purchase timing',
  'Changes in customer behavior',
  'Retention planning scenarios',
  'Lifecycle movement',
  'Repeat purchasing by cohort',
  'Purchase likelihood',
  'Customer purchase value',
  'Revenue exposure summary',
  'Forecast reliability',
  'Customer profiles',
  'Forecast explanations',
  'Purchase patterns over time',
  'Customer pattern analysis',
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

    fireEvent.click(screen.getByRole('button', { name: /Dataset changes/ }));
    expect(onSelectSection).toHaveBeenCalledWith('section-3');
    expect(screen.getByText('Module absent from saved result')).toBeTruthy();
    expect(screen.queryByText('0')).toBeNull();
  });

  it.each([['RF', null, [12, 6]], ['RFM', 'GBP', [12, 6, 42]]] as const)(
    'shows the saved %s profiles in their original units',
    (mode, currency, center) => {
      render(<BusinessSectionsPanel
        sections={[{ id: 'segmentation', label: labels[2], module: 'segmentation', state: 'AVAILABLE', payloadAvailable: true, reasons: [], limitation: '' }]}
        activeSectionId="segmentation" onSelectSection={vi.fn()} sectionModule="segmentation" modulePresent
        onRetrySection={vi.fn()} sectionData={{ mode, currency, profiles: [{ segment: 's1', customers: 18, center }] }}
      />);
      expect(screen.getByRole('region', { name: 'Saved segment profiles' })).toBeTruthy();
      expect(screen.getByRole('cell', { name: '18' })).toBeTruthy();
      expect(screen.getByRole('cell', { name: '12' })).toBeTruthy();
      expect(Boolean(screen.queryByRole('columnheader', { name: 'Gross purchase value (GBP)' }))).toBe(mode === 'RFM');
      expect(screen.getByText('No saved segment-size records were returned. This missing evidence is not a zero count.')).toBeTruthy();
      expect(screen.queryByText('0')).toBeNull();
    },
  );

  it('keeps saved chart axes readable and exposes the plotted values as a table', () => {
    const { container } = render(<BusinessSectionsPanel
      sections={[{ id: 'executive-overview', label: 'Business performance summary', module: 'statistics', state: 'AVAILABLE', payloadAvailable: true, reasons: [], limitation: '' }]}
      activeSectionId="executive-overview"
      onSelectSection={vi.fn()}
      sectionModule="statistics"
      modulePresent
      onRetrySection={vi.fn()}
      sectionData={{ statistics: { periods: [{ interval: { start: '2024-01-01' }, purchases_observed: 3, active_customers: 2, covered: true }] } }}
    />);

    expect(container.querySelector('.oelp-chart')).toBeTruthy();
    expect(screen.getByRole('region', { name: 'Saved activity and period coverage' })).toBeTruthy();
    const styles = container.querySelector('style')?.textContent ?? '';
    expect(styles).toContain('.oelp-chart .recharts-cartesian-axis-tick-value');
    expect(styles).toContain('height:250px');
  });

  it('labels loading, unavailable, and retry states without substituting a zero', () => {
    const onRetrySection = vi.fn();
    const props = {
      sections: [{ id: 'executive-overview', label: 'Business performance summary', module: 'statistics', state: 'AVAILABLE', payloadAvailable: true, reasons: [], limitation: '' }],
      activeSectionId: 'executive-overview',
      onSelectSection: vi.fn(),
      sectionModule: 'statistics',
      modulePresent: true,
      onRetrySection,
      sectionLoading: true,
    } satisfies BusinessSectionsPanelProps;
    const view = render(<BusinessSectionsPanel {...props} />);

    expect(screen.getByText('Loading saved fields for Business performance summary…')).toBeTruthy();
    expect(screen.queryByText('0')).toBeNull();

    view.rerender(<BusinessSectionsPanel {...props} sectionLoading={false} sectionError />);
    expect(screen.getByRole('alert')).toHaveTextContent('Saved module unavailable');
    fireEvent.click(screen.getByRole('button', { name: 'Retry module details' }));
    expect(onRetrySection).toHaveBeenCalledOnce();
    expect(screen.queryByText('0')).toBeNull();
  });
});
