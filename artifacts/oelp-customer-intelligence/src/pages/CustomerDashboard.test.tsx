import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import CustomerDashboard from './CustomerDashboard';

const api = vi.hoisted(() => ({
  section: vi.fn(),
}));

vi.mock('@workspace/api-client-react', () => ({
  useListPhase10Results: () => ({
    data: {
      results: [{
        id: 'private-result-id',
        result_id: 'signed-digest-not-rendered',
        created_at: '2025-01-10T12:00:00Z',
        dataset_version: 'dataset-v4',
        cutoff: '2024-12-31',
        contract_version: '1.4.0',
        model_id: 'approved-model',
        status: 'AVAILABLE',
        sections: [],
        availability: [],
        section_artifact_counts: {},
      }],
    },
    isLoading: false,
    isError: false,
    refetch: vi.fn(),
  }),
  useGetPhase10Result: () => ({
    data: {
      result_id: 'signed-digest-not-rendered',
      dataset_version: 'dataset-v4',
      cutoff: '2024-12-31',
      contract_version: '1.4.0',
      model_id: 'approved-model',
      status: 'AVAILABLE',
       sections: [{ module: 'forecasts' }, { module: 'segmentation' }],
      availability: [],
      section_artifact_counts: {},
    },
    isLoading: false,
    isError: false,
    refetch: vi.fn(),
  }),
  useGetPhase10Section: api.section,
  useGetPhase10CustomerResults: () => ({
    mutate: vi.fn(),
    reset: vi.fn(),
    data: undefined,
    isPending: false,
    isError: false,
  }),
}));

describe('CustomerDashboard Phase 10 sections', () => {
  beforeEach(() => {
    api.section.mockReset();
    api.section.mockImplementation(() => ({
      data: undefined,
      isLoading: true,
      isError: false,
      refetch: vi.fn(),
    }));
  });

  it('renders selectable module identifiers and loads the selected module result', async () => {
    render(<CustomerDashboard />);

    const selector = screen.getByLabelText('Select a result section');
    expect(screen.getByRole('option', { name: 'forecasts' })).toBeTruthy();
    expect(screen.getByRole('option', { name: 'segmentation' })).toBeTruthy();
    await waitFor(() => expect(api.section).toHaveBeenCalledWith('private-result-id', 'forecasts', { enabled: true }));
    expect(screen.getByLabelText('Loading selected section')).toBeTruthy();

    fireEvent.change(selector, { target: { value: 'segmentation' } });
    await waitFor(() => expect(api.section).toHaveBeenLastCalledWith('private-result-id', 'segmentation', { enabled: true }));
    expect(screen.getByLabelText('Loading selected section')).toBeTruthy();
  });
});
