import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

const caseProducts = vi.fn();
vi.mock("@/lib/api", () => ({ api: { catalogue: { caseProducts: (...args: unknown[]) => caseProducts(...args) } } }));

import { CaseProductsTable, type CaseProduct } from "../../../components/catalogue/CaseProductsTable.tsx";

function product(overrides: Partial<CaseProduct> & { id: number; name: string }): CaseProduct {
  return {
    brand: "Brand", form_factor: "atx", catalogue_status: "active", image_url: null, rrp_gbp: null,
    best_seller: null, listing_count: 1, vendor_count: 1, cheapest_price_gbp: 50, photos_approved: true,
    model_state: "needs_model", model: null, ...overrides,
  };
}

const products: CaseProduct[] = [
  product({ id: 1, name: "Rank one case", best_seller: { rank: 1, asin: "A", rating: 4.6, review_count: 10 }, model_state: "live" }),
  product({ id: 2, name: "Plain case", model_state: "needs_photos", photos_approved: false }),
  product({ id: 3, name: "Draft case", model_state: "model_ready" }),
];

beforeEach(() => caseProducts.mockResolvedValue(products));
afterEach(() => { cleanup(); caseProducts.mockReset(); });

it("lists case products with their 3D state and best-seller rank", async () => {
  render(<CaseProductsTable />);

  expect(await screen.findByText("Rank one case")).toBeInTheDocument();
  const table = within(screen.getByRole("table"));
  expect(table.getByText("#1")).toBeInTheDocument();
  expect(table.getByText("3D model live")).toBeInTheDocument();
  expect(table.getByText("Needs photos")).toBeInTheDocument();
  expect(table.getByText("Model awaiting review")).toBeInTheDocument();
});

it("filters to best sellers only", async () => {
  render(<CaseProductsTable />);
  await screen.findByText("Plain case");

  fireEvent.click(screen.getByRole("button", { name: "Best sellers" }));

  expect(screen.getByText("Rank one case")).toBeInTheDocument();
  expect(screen.queryByText("Plain case")).not.toBeInTheDocument();
});

it("searches by name", async () => {
  render(<CaseProductsTable />);
  await screen.findByText("Plain case");

  fireEvent.change(screen.getByLabelText("Search case products"), { target: { value: "draft" } });

  expect(screen.getByText("Draft case")).toBeInTheDocument();
  expect(screen.queryByText("Rank one case")).not.toBeInTheDocument();
});

it("asks the API for hidden cases too when the scope changes", async () => {
  render(<CaseProductsTable />);
  await screen.findByText("Plain case");

  fireEvent.click(screen.getByRole("button", { name: "Include hidden" }));

  await waitFor(() => expect(caseProducts).toHaveBeenLastCalledWith("all"));
});

it("shows the failure instead of an empty list", async () => {
  caseProducts.mockRejectedValue(new Error("Backend returned 500"));
  render(<CaseProductsTable />);

  expect(await screen.findByRole("alert")).toHaveTextContent("Backend returned 500");
});
