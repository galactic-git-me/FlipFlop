import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import CuratedBuildsPage from '../../../../app/pc-builder/page.tsx';

vi.mock('@/components/catalogue/Shared3DAssetGrid', () => ({ default: () => null }));
vi.mock('@/components/playbooks/PlaybookBook', () => ({default: () => <h2>The Playbook</h2>}));
vi.mock('@/lib/api', () => ({ api: { dispatch: { softwareCatalogue: async () => ({ items: [] }) } } }));
afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });

it('keeps distinct listings for one product without duplicate React keys', async () => {
  const common = {
    category: 'case', cpk: '9bc00f3573dd170d', rank: 9,
    title: 'Same case model', url: 'https://www.amazon.co.uk/dp/example',
    image_url: 'https://images.example.test/reference.jpg', price: 80,
    marketplace_source: 'Vendor', marketplace_title: 'Same case model',
    marketplace_url: 'https://vendor.example.test/case',
    marketplace_image_url: 'https://images.example.test/vendor.jpg',
    marketplace_image_is_reference: false, marketplace_is_self_capture: false,
    marketplace_price: 75, marketplace_condition: 'new', marketplace_seen_at: '2026-10-14', active_marketplace_listing_id: 'vendor-a',
    review_status: 'pending',
  };
  const items = [
    { ...common, asin: 'ASIN-A', marketplace_listing_id: 'vendor-a' },
    { ...common, asin: 'ASIN-A', marketplace_listing_id: 'vendor-b', active_marketplace_listing_id: 'vendor-b' },
    { ...common, asin: 'ASIN-B', marketplace_listing_id: 'ASIN-B', active_marketplace_listing_id: 'ASIN-B', marketplace_source: 'amazon', marketplace_title: 'Amazon only capture', marketplace_is_self_capture: true },
  ];
  vi.stubGlobal('fetch', vi.fn(async (input: string) => new Response(JSON.stringify(
    input.includes('bestseller-catalogue') ? { items } :
    input.includes('assets-3d') ? [] : input.includes('draft-playbook') ? { playbooks: [] } : { segments: [], components: [] }
  ))));
  const errors = vi.spyOn(console, 'error').mockImplementation(() => {});
  const { container } = render(<CuratedBuildsPage />);
  fireEvent.click(screen.getByRole('button', { name: /^Listing Images$/ }));
  await screen.findByText('3 current products');
  expect(container.querySelectorAll('article')).toHaveLength(3);
  expect(screen.getByText('Amazon only capture')).toBeInTheDocument();
  expect(errors.mock.calls.some(args => args.some(value => String(value).includes('Encountered two children with the same key')))).toBe(false);
  // Approval is product-scoped, even though the visible listing cards are distinct.
  fireEvent.click(screen.getByRole('checkbox', { name: 'Select all (3)' }));
  await waitFor(() => expect(screen.getByRole('button', { name: 'Approve matched products (1)' })).toBeEnabled());
});


it('explains plain-text server failures without claiming there are no segments', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => new Response('Internal Server Error', { status: 500 })));
  render(<CuratedBuildsPage />);
  expect(await screen.findByText('Server error (500): Internal Server Error')).toBeInTheDocument();
  expect(screen.queryByText('No customer segments yet')).not.toBeInTheDocument();
  expect(screen.queryByText('No customer segments yet')).not.toBeInTheDocument();
  vi.mocked(fetch).mockImplementation(async () => new Response(JSON.stringify({ segments: [], components: [] })));
  fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));
  await waitFor(() => expect(screen.queryByText('Server error (500): Internal Server Error')).not.toBeInTheDocument());
  expect(screen.queryByText('Customer segments could not be loaded')).not.toBeInTheDocument();
});
