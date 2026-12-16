import { expect, it, vi } from "vitest";

const redirect = vi.fn();
vi.mock("next/navigation", () => ({ redirect: (...args: unknown[]) => redirect(...args) }));

import Cases3DPriorityRedirect from "../../../../app/cases-3d-priority/page.tsx";

it("sends the retired case 3D page to the Case Catalogue", () => {
  Cases3DPriorityRedirect();

  expect(redirect).toHaveBeenCalledWith("/catalogue/cases");
});
