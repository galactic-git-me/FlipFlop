/** Turns the backend's model-queue refusals into plain next steps for the operator. */
export function friendlyQueueFailure(detail: string): string {
  if (detail.includes("shared model already exists")) {
    return "Already has a shared model, so there is nothing to generate. Use Reload model approval to see it.";
  }
  if (detail.includes("Approve the shared hardware family photo first")) {
    return "No hardware family yet. Approve its family photo in Photos to approve; if it has no family, it needs classifying first.";
  }
  return detail;
}
