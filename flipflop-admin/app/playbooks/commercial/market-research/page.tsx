"use client";

import { useState } from "react";
import { api } from "@/lib/api";

const fields = ["cpu", "gpu", "ram", "storage", "motherboard", "psu", "case", "cooler"] as const;
type Spec = Record<(typeof fields)[number], string>;
type Capture = { source: string; evidence_type: string; title: string; url: string; item_price: number; postage: number | null; currency: string; condition: string; availability: string; specification_match: string; confirmed_sold: boolean; best_offer_accepted: boolean; captured_at?: string; price_basis?: string };
type Result = { specification_hash: string; captured_at: string; search_terms: string[]; sources: { source: string; source_url?: string; retailer_links?: { host: string; url: string }[]; evidence_type: string; status: string; reason: string; items: { title: string; url: string; item_price: number; postage: number | null; captured_at: string; condition: string; availability: string; specification_match: string; price_basis?: string }[] }[]; estimated_selling_price: number | null; suggested_selling_price_estimate: number | null; estimate_basis: string };
const outcomeOptions = ["not_accessed", "no_results", "access_challenge", "sign_in_required", "consent_required", "unsupported_page", "extraction_failed", "source_failed"];
const blank: Spec = { cpu: "", gpu: "", ram: "", storage: "", motherboard: "", psu: "", case: "", cooler: "" };
const newCapture = (): Capture => ({ source: "eBay sold/completed", evidence_type: "confirmed_sold", title: "", url: "", item_price: 0, postage: null, currency: "GBP", condition: "unknown", availability: "unknown", specification_match: "unreviewed", confirmed_sold: false, best_offer_accepted: false });

export default function FullPcMarketResearchPage() {
  const [spec, setSpec] = useState<Spec>(blank);
  const [terms, setTerms] = useState<string[]>([]);
  const [captures, setCaptures] = useState<Capture[]>([]);
  const [draft, setDraft] = useState<Capture>(newCapture());
  const [result, setResult] = useState<Result | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [outcomes, setOutcomes] = useState<Record<string, { status: string; reason: string }>>({});

  function startNewBuild() {
    setSpec(blank); setTerms([]); setCaptures([]); setDraft(newCapture()); setResult(null); setOutcomes({}); setError("");
  }

  async function prepare() {
    if (!result) {
      const completeQuery = fields.map(field => spec[field].trim()).filter(Boolean).join(" ");
      const coreQuery = [spec.cpu, spec.gpu, spec.ram, spec.storage].map(value => value.trim()).filter(Boolean).join(" ");
      setTerms([...new Set([completeQuery, coreQuery].filter(Boolean))]);
      setResult({
        specification_hash: "", captured_at: "", search_terms: [...new Set([completeQuery, coreQuery].filter(Boolean))],
        sources: ["eBay sold/completed", "eBay active", "PC Atlas", "Google Shopping", "PCPartsUK", "AWD-IT, Newegg UK, Bargain Hardware, Scan, Overclockers, eBuyer, Amazon UK, Computer Orbit", "Component retailers"]
          .map((source, index) => ({ source, evidence_type: ["confirmed_sold", "active_asking", "third_party_estimate", "retailer_complete_build", "builder_estimate", "retailer_complete_build", "component_price"][index]!, status: "not_accessed", reason: "Not yet visited in this research session.", items: [],
            ...(source === "PC Atlas" ? { source_url: "https://pcatlas.co.uk/pc-value" } : {}) })),
        estimated_selling_price: null, suggested_selling_price_estimate: null, estimate_basis: "Evidence has not been saved. Complete source reviews and save below.",
      });
      return;
    }
    setBusy(true); setError("");
    try {
      const editedTerms = terms.map(term => term.trim()).filter(Boolean);
      const data = await api.researchFullPcMarket({ ...spec, search_terms: editedTerms, captures,
        source_outcomes: Object.entries(outcomes).filter(([source]) => !captures.some(item => item.source === source)).map(([source, value]) => ({ source, ...value })) });
      setResult(data); setTerms(data.search_terms);
    } catch (e) { setError(e instanceof Error ? e.message : "Research request failed"); }
    finally { setBusy(false); }
  }

  function addCapture() {
    setCaptures([...captures, draft]);
    setDraft({ ...draft, title: "", url: "", item_price: 0, postage: null, condition: "unknown", availability: "unknown", specification_match: "unreviewed", confirmed_sold: false, best_offer_accepted: false });
  }
  function updateDraft(key: keyof Capture, value: string | number | boolean | null) {
    setDraft(current => ({ ...current, [key]: value }));
  }

  return <main className="mx-auto max-w-5xl space-y-6 p-6 text-slate-100">
    <header><h1 className="text-2xl font-bold">Full-PC market research</h1><p className="mt-1 text-sm text-slate-400">Separate operator research. It does not alter Playbook prices, offers, purchases, or publication approvals.</p></header>
    <section className="grid gap-3 sm:grid-cols-2">
      {fields.map(field => <label key={field} className="text-sm capitalize">{field}{["cpu", "gpu", "ram", "storage"].includes(field) && <span className="text-rose-300"> *</span>}<input required={["cpu", "gpu", "ram", "storage"].includes(field)} disabled={!!result} value={spec[field]} onChange={e => setSpec({ ...spec, [field]: e.target.value })} className="mt-1 w-full rounded border border-slate-600 bg-slate-900 p-2 disabled:opacity-60" placeholder={field === "storage" ? "2TB NVMe SSD" : `Enter ${field}`} /></label>)}
    </section>
    <div className="flex flex-wrap gap-2"><button disabled={busy || !spec.cpu || !spec.gpu || !spec.ram || !spec.storage} onClick={prepare} className="rounded bg-cyan-700 px-4 py-2 disabled:opacity-50">{busy ? "Saving…" : result ? "Save research evidence" : "Prepare research"}</button>{result && <button disabled={busy} onClick={startNewBuild} className="rounded border border-slate-600 px-4 py-2">Start a different build</button>}</div>
    {error && <p role="alert" className="text-rose-300">{error}</p>}
    {result && <section className="space-y-4 rounded border border-slate-700 p-4">
      <h2 className="text-lg font-semibold">Evidence and source outcomes</h2>{result.specification_hash && <p className="text-sm">Spec hash: <code>{result.specification_hash}</code> · saved {new Date(result.captured_at).toLocaleString()}</p>}
      <label className="block text-sm">Editable search terms<textarea value={terms.join("\n")} onChange={e => setTerms(e.target.value.split("\n"))} rows={3} className="mt-1 w-full rounded border border-slate-600 bg-slate-900 p-2" /></label>
      {result.suggested_selling_price_estimate != null && <p className="rounded bg-emerald-950 p-3 text-lg">Suggested selling price estimate: <strong>£{result.suggested_selling_price_estimate.toFixed(2)}</strong> · not a confirmed future sale</p>}
      <p className="text-sm">{result.estimate_basis}</p>
      <ul className="space-y-2">{result.sources.map(source => <li key={source.source} className="rounded bg-slate-900 p-3 text-sm"><strong>{source.source}</strong> · {source.evidence_type} · {source.status}<div className="mt-1 flex flex-wrap gap-3">{source.source_url && <a href={source.source_url} target="_blank" rel="noreferrer" className="text-cyan-300 underline">Open {source.source}</a>}{source.retailer_links?.map(link => <a key={link.host} href={link.url} target="_blank" rel="noreferrer" className="text-cyan-300 underline">Search {link.host}</a>)}</div><p className="text-slate-400">{source.reason}</p><div className="my-2 grid gap-2 sm:grid-cols-2"><select value={outcomes[source.source]?.status ?? "not_accessed"} onChange={e => setOutcomes(old => ({ ...old, [source.source]: { status: e.target.value, reason: old[source.source]?.reason ?? "" } }))} className="rounded bg-slate-800 p-2">{outcomeOptions.map(option => <option key={option} value={option}>{option.replaceAll("_", " ")}</option>)}</select><input placeholder="Outcome detail (e.g. challenge shown)" value={outcomes[source.source]?.reason ?? ""} onChange={e => setOutcomes(old => ({ ...old, [source.source]: { status: old[source.source]?.status ?? "not_accessed", reason: e.target.value } }))} className="rounded bg-slate-800 p-2" /></div><ul>{source.items.map((item, i) => <li key={`${item.url}-${i}`}>{item.title} — £{item.item_price.toFixed(2)}{item.postage == null ? "; postage unknown" : ` + £${item.postage.toFixed(2)} postage`}; {item.condition}; {item.availability}; {item.specification_match} match; {item.price_basis ?? (item.postage == null ? "item price; postage unknown" : "item plus postage")}; captured {item.captured_at && new Date(item.captured_at).toLocaleString()}; <a href={item.url} target="_blank" rel="noreferrer" className="underline">source</a></li>)}</ul></li>)}</ul>
      <h3 className="font-semibold">Add operator-captured evidence</h3>
      {captures.length > 0 && <ul className="space-y-1 text-sm">{captures.map((capture, index) => <li key={`${capture.url}-${index}`} className="flex justify-between gap-3">{capture.source}: {capture.title} — £{capture.item_price.toFixed(2)}<button onClick={() => setCaptures(captures.filter((_, i) => i !== index))} className="text-rose-300 underline">Remove</button></li>)}</ul>}
      <div className="grid gap-2 sm:grid-cols-2">
        <select value={draft.source} onChange={e => { const source = e.target.value; updateDraft("source", source); updateDraft("evidence_type", source === "eBay sold/completed" ? "confirmed_sold" : source === "Component retailers" ? "component_price" : source === "PC Atlas" ? "third_party_estimate" : source === "PCPartsUK" ? "builder_estimate" : "retailer_complete_build"); }} className="rounded bg-slate-900 p-2">{result.sources.map(s => <option key={s.source}>{s.source}</option>)}</select>
        <input placeholder="Listing / estimate title" value={draft.title} onChange={e => updateDraft("title", e.target.value)} className="rounded bg-slate-900 p-2" />
        <input placeholder="HTTPS source URL" value={draft.url} onChange={e => updateDraft("url", e.target.value)} className="rounded bg-slate-900 p-2" />
        <input type="number" min="0.01" step="0.01" placeholder="Item price / estimate (£)" value={draft.item_price || ""} onChange={e => updateDraft("item_price", Number(e.target.value))} className="rounded bg-slate-900 p-2" />
        <input type="number" min="0" step="0.01" placeholder="Postage (blank if unknown)" value={draft.postage ?? ""} onChange={e => updateDraft("postage", e.target.value ? Number(e.target.value) : null)} className="rounded bg-slate-900 p-2" />
        <select value={draft.condition} onChange={e => updateDraft("condition", e.target.value)} className="rounded bg-slate-900 p-2"><option value="unknown">Condition unknown</option><option value="new">New</option><option value="used">Used</option><option value="refurbished">Refurbished</option></select>
        <select value={draft.availability} onChange={e => updateDraft("availability", e.target.value)} className="rounded bg-slate-900 p-2"><option value="unknown">Availability unknown</option><option value="available">Available</option><option value="sold">Sold</option><option value="out_of_stock">Out of stock</option></select>
        <select value={draft.specification_match} onChange={e => updateDraft("specification_match", e.target.value)} className="rounded bg-slate-900 p-2"><option value="unreviewed">Match unreviewed</option><option value="exact">Exact</option><option value="close">Close</option><option value="weak">Weak</option><option value="component_only">Component only</option></select>
        <label className="text-sm"><input type="checkbox" checked={draft.confirmed_sold} onChange={e => updateDraft("confirmed_sold", e.target.checked)} /> Confirmed eBay sold marker</label>
        <label className="text-sm"><input type="checkbox" checked={draft.best_offer_accepted} onChange={e => updateDraft("best_offer_accepted", e.target.checked)} /> Accepted offer amount unknown</label>
      </div>
      <div className="flex gap-2"><button onClick={addCapture} disabled={!draft.title || !draft.url || !draft.item_price} className="rounded border border-slate-600 px-3 py-2 disabled:opacity-50">Add capture</button><button onClick={prepare} disabled={busy} className="rounded bg-cyan-700 px-3 py-2">{busy ? "Saving…" : result.specification_hash ? "Update saved research" : "Save research evidence"}</button></div>
      <p className="text-xs text-amber-300">Captures remain pending review. Asking prices and third-party estimates are not sold transactions. Estimates only use at least three exact-match confirmed eBay sales with known postage, same condition and distinct listing URLs; other evidence remains separate.</p>
    </section>}
  </main>;
}
