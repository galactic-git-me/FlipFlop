"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";
import { RefreshCw, Star } from "lucide-react";
import { Button } from "@/components/ui/button";
import { api } from "@/lib/api";

export type CaseProductState = "live" | "model_ready" | "needs_model" | "needs_photos";

export interface CaseProduct {
  id: number;
  name: string;
  brand: string;
  form_factor: string;
  catalogue_status: string;
  image_url: string | null;
  rrp_gbp: number | null;
  best_seller: { rank: number; asin: string; rating: number | null; review_count: number | null } | null;
  listing_count: number;
  vendor_count: number;
  cheapest_price_gbp: number | null;
  photos_approved: boolean;
  model_state: CaseProductState;
  model: { asset_id: number; glb_ref: string | null; status: string } | null;
}

type Filter = "all" | "best_sellers" | CaseProductState;
type Scope = "available" | "all";

const STATE_LABEL: Record<CaseProductState, string> = {
  live: "3D model live",
  model_ready: "Model awaiting review",
  needs_model: "Needs a model",
  needs_photos: "Needs photos",
};

const STATE_STYLE: Record<CaseProductState, string> = {
  live: "border-emerald-500/50 bg-emerald-500/10 text-emerald-300",
  model_ready: "border-amber-500/50 bg-amber-500/10 text-amber-200",
  needs_model: "border-purple-500/50 bg-purple-500/10 text-purple-200",
  needs_photos: "border-slate-500/50 bg-slate-500/10 text-slate-300",
};

const FILTERS: { id: Filter; label: string }[] = [
  { id: "all", label: "All" },
  { id: "best_sellers", label: "Best sellers" },
  { id: "needs_photos", label: "Needs photos" },
  { id: "needs_model", label: "Needs a model" },
  { id: "model_ready", label: "Awaiting review" },
  { id: "live", label: "Live" },
];

function matches(product: CaseProduct, filter: Filter, search: string): boolean {
  if (filter === "best_sellers" ? !product.best_seller : filter !== "all" && product.model_state !== filter) return false;
  const text = search.trim().toLowerCase();
  return !text || `${product.name} ${product.brand}`.toLowerCase().includes(text);
}

function actionFor(state: CaseProductState): { href: string; label: string } | null {
  if (state === "live") return null;
  if (state === "model_ready") return { href: "/components-3d-review", label: "Review model" };
  return { href: "/catalogue/3d-assets", label: state === "needs_photos" ? "Approve photos" : "Generate model" };
}

export function CaseProductsTable() {
  const [products, setProducts] = useState<CaseProduct[]>([]);
  const [scope, setScope] = useState<Scope>("available");
  const [filter, setFilter] = useState<Filter>("all");
  const [search, setSearch] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setProducts((await api.catalogue.caseProducts(scope)) as CaseProduct[]);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Could not load case products");
    } finally {
      setLoading(false);
    }
  }, [scope]);

  useEffect(() => { void load(); }, [load]);

  const visible = useMemo(() => products.filter(product => matches(product, filter, search)), [products, filter, search]);
  const count = (state: CaseProductState) => products.filter(product => product.model_state === state).length;

  return (
    <section aria-label="Case products">
      <div className="mb-4 grid grid-cols-2 gap-3 sm:grid-cols-5">
        <Tile label="Case products" value={products.length} />
        <Tile label="Best sellers" value={products.filter(product => product.best_seller).length} />
        <Tile label="3D model live" value={count("live")} tone="text-emerald-300" />
        <Tile label="Awaiting review" value={count("model_ready")} tone="text-amber-300" />
        <Tile label="Still to do" value={count("needs_model") + count("needs_photos")} tone="text-purple-300" />
      </div>

      <div className="mb-3 flex flex-wrap items-center gap-2 text-sm">
        {FILTERS.map(item => (
          <Button key={item.id} size="sm" variant={filter === item.id ? "primary" : "outline"} onClick={() => setFilter(item.id)}>
            {item.label}
          </Button>
        ))}
        <span className="mx-1 text-muted-foreground">|</span>
        <Button size="sm" variant={scope === "available" ? "primary" : "outline"} onClick={() => setScope("available")}>
          In stock range
        </Button>
        <Button size="sm" variant={scope === "all" ? "primary" : "outline"} onClick={() => setScope("all")}>
          Include hidden
        </Button>
        <input
          aria-label="Search case products"
          className="ml-auto min-w-48 rounded border bg-background px-2 py-1.5 text-sm"
          placeholder="Search name or brand"
          value={search}
          onChange={event => setSearch(event.target.value)}
        />
        <Button variant="outline" size="sm" onClick={load} disabled={loading} aria-label="Refresh">
          <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
        </Button>
      </div>

      {error && <p role="alert" className="mb-3 text-sm text-destructive">{error}</p>}

      <div className="overflow-x-auto rounded-lg border">
        <table className="w-full text-sm">
          <thead className="bg-card text-left text-xs uppercase text-muted-foreground">
            <tr>
              <th className="px-3 py-2">Best seller</th>
              <th className="px-3 py-2">Case</th>
              <th className="px-3 py-2">Listings</th>
              <th className="px-3 py-2">From</th>
              <th className="px-3 py-2">Rating</th>
              <th className="px-3 py-2">3D model</th>
              <th className="px-3 py-2"><span className="sr-only">Action</span></th>
            </tr>
          </thead>
          <tbody>
            {visible.map(product => {
              const action = actionFor(product.model_state);
              return (
                <tr key={product.id} className="border-t align-middle">
                  <td className="px-3 py-2">
                    {product.best_seller
                      ? <span className="rounded border border-amber-500/40 bg-amber-500/10 px-2 py-0.5 text-xs text-amber-200">#{product.best_seller.rank}</span>
                      : <span className="text-muted-foreground">—</span>}
                  </td>
                  <td className="px-3 py-2">
                    <div className="flex items-center gap-3">
                      {product.image_url
                        ? <img src={product.image_url} alt="" className="h-12 w-16 rounded bg-white object-contain" />
                        : <div className="h-12 w-16 rounded bg-muted" />}
                      <div className="min-w-0">
                        <p className="max-w-md truncate font-medium" title={product.name}>{product.name}</p>
                        <p className="text-xs text-muted-foreground">
                          {product.brand} · {product.form_factor.toUpperCase()}
                          {product.catalogue_status === "hidden" ? " · hidden" : ""}
                        </p>
                      </div>
                    </div>
                  </td>
                  <td className="px-3 py-2">
                    {product.listing_count} listing{product.listing_count === 1 ? "" : "s"}
                    <span className="block text-xs text-muted-foreground">{product.vendor_count} vendor{product.vendor_count === 1 ? "" : "s"}</span>
                  </td>
                  <td className="px-3 py-2">{product.cheapest_price_gbp == null ? "—" : `£${product.cheapest_price_gbp.toFixed(2)}`}</td>
                  <td className="px-3 py-2">
                    {product.best_seller?.rating
                      ? <span className="inline-flex items-center gap-1"><Star className="h-3 w-3 fill-amber-400 text-amber-400" />{product.best_seller.rating.toFixed(1)}</span>
                      : "—"}
                  </td>
                  <td className="px-3 py-2">
                    <span className={`rounded border px-2 py-0.5 text-xs ${STATE_STYLE[product.model_state]}`}>{STATE_LABEL[product.model_state]}</span>
                  </td>
                  <td className="px-3 py-2 text-right">
                    {action && <Link href={action.href} className="text-xs text-cyan-300 hover:underline">{action.label}</Link>}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>

      {!loading && visible.length === 0 && (
        <p className="py-10 text-center text-sm text-muted-foreground">No case products match.</p>
      )}
    </section>
  );
}

function Tile({ label, value, tone = "" }: { label: string; value: number; tone?: string }) {
  return (
    <div className="rounded-lg border bg-card p-3">
      <p className="text-xs uppercase text-muted-foreground">{label}</p>
      <p className={`text-2xl font-bold ${tone}`}>{value}</p>
    </div>
  );
}
