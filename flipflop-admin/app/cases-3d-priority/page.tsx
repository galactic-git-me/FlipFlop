import { redirect } from "next/navigation";

// The case product list now lives on the Case Catalogue page: one record per
// case with its best-seller rank, listings and shared 3D model.
export default function CasesThreeDPriorityRedirect() {
  redirect("/catalogue/cases");
}
