import { redirect } from "next/navigation";

// Compatibility route for internal admin links. The session proxy protects this
// page before it renders, and the actual Merchant Center controls stay in the
// existing authenticated cross-listing workflow.
export default function GoogleShoppingAdminRedirect() {
  redirect("/cross-listing");
}
