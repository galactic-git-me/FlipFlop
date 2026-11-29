import CommercialReviewWorkspace from '@/components/playbooks/CommercialReviewWorkspace';
import Link from 'next/link';

const reviewAreas = ['builds', 'suppliers', 'compatibility', 'software', 'audit', 'configurations'] as const;

export default async function CommercialReadinessPage({
  searchParams,
}: {
  searchParams?: Promise<{ area?: string | string[] }>;
}) {
  const params: { area?: string | string[] } = searchParams ? await searchParams : {};
  const { area } = params;
  const requestedArea = Array.isArray(area) ? area[0] : area;
  const initialArea = reviewAreas.find(candidate => candidate === requestedArea) ?? 'builds';
  return <><div className="mx-auto max-w-7xl px-6 pt-5"><Link href="/playbooks/commercial/market-research" className="text-sm text-cyan-300 underline">Full-PC market research (separate from Playbook pricing)</Link></div><CommercialReviewWorkspace initialArea={initialArea} /></>;
}
