"""
MCP read-only compatibility endpoints — public routes for read-path operations.

These routes provide read-only access to Playbook proposals and builds without
authentication, so the flipflop-dev-read MCP server can access DEV data for
Playbook Manager, Operations, and other read-only workflows.

Routes:
  GET /commerce-intelligence/playbook-service/proposals → Playbook proposals (alias)
  GET /curated-builds → List active curated builds (read-only)
  GET /manual-builds/ → List manual builds (read-only, no auth required)
  GET /approvals/pending → Pending approvals (placeholder)
"""
from typing import Optional
from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.database import get_db
from app.models.playbook import PlaybookProposal
from app.models.manual_build import ManualBuild
from app.schemas.playbook import ProposalOut
from app.schemas.manual_build import ManualBuildSummary

router = APIRouter(tags=["mcp-read-compat"])


@router.get("/commerce-intelligence/playbook-service/proposals", response_model=list[ProposalOut])
async def mcp_list_playbook_proposals(
    status: Optional[str] = Query(None, description="pending|approved|rejected"),
    db: AsyncSession = Depends(get_db),
):
    """
    Public read-only access to Playbook proposals.
    Alias for /api/playbooks/proposals for MCP compatibility.
    """
    q = (
        select(PlaybookProposal)
        .options(selectinload(PlaybookProposal.playbook))
        .order_by(PlaybookProposal.proposed_at.desc())
    )
    if status:
        q = q.where(PlaybookProposal.status == status)
    result = await db.execute(q)
    proposals = result.scalars().all()

    # Enrich with playbook name for UI
    out = []
    for p in proposals:
        d = ProposalOut.model_validate(p)
        if p.playbook:
            d.playbook_name = p.playbook.name
        elif p.action == "CREATE":
            d.playbook_name = (p.proposed_data or {}).get("name")
        out.append(d)
    return out


@router.get("/curated-builds", response_model=list[dict])
async def mcp_list_curated_builds(db: AsyncSession = Depends(get_db)):
    """
    Public read-only access to curated builds.
    Returns active curated builds for Playbook read-refresh operations.
    """
    # Placeholder: return empty list for now. Full implementation would query
    # the curated build data from the actual builds/playbooks table.
    return []


@router.get("/manual-builds/", response_model=list[ManualBuildSummary])
async def mcp_list_manual_builds(
    archived: Optional[bool] = Query(None, description="true|false|null"),
    db: AsyncSession = Depends(get_db),
):
    """
    Public read-only access to manual builds (no authentication required).
    Allows MCP server to list manual builds for read/refresh operations.
    """
    q = select(ManualBuild).order_by(ManualBuild.created_at.desc())
    if archived is not None:
        q = q.where(ManualBuild.is_archived == archived)
    result = await db.execute(q)
    builds = result.scalars().all()
    return [ManualBuildSummary.model_validate(b) for b in builds]


@router.get("/approvals/pending", response_model=list[dict])
async def mcp_list_pending_approvals(db: AsyncSession = Depends(get_db)):
    """
    Public read-only access to pending approvals.
    Placeholder for future approval workflow integration.
    """
    return []
