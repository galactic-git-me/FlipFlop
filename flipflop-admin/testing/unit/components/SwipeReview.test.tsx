import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import SwipeReview from "../../../components/swipe-review/SwipeReview.tsx";

type Item = { id: number; name: string };
const items: Item[] = [{ id: 1, name: "Alpha" }, { id: 2, name: "Beta" }, { id: 3, name: "Gamma" }];

function deck(onDecide = vi.fn(), onClose = vi.fn(), undoMs = 4000) {
  render(<SwipeReview<Item> title="Review" items={items} keyOf={i => i.id} renderCard={i => <span>card:{i.name}</span>}
    caption={i => <span>caption:{i.name}</span>} onDecide={onDecide} onClose={onClose} undoMs={undoMs} />);
  return { onDecide, onClose };
}

beforeEach(() => { vi.useFakeTimers(); });
afterEach(() => { cleanup(); vi.useRealTimers(); });

it("shows the first item and approves with the right arrow after the undo window", () => {
  const { onDecide } = deck();
  expect(screen.getByText("card:Alpha")).toBeTruthy();
  fireEvent.keyDown(window, { key: "ArrowRight" });
  expect(screen.getByText("card:Beta")).toBeTruthy();
  expect(onDecide).not.toHaveBeenCalled();
  act(() => { vi.advanceTimersByTime(4000); });
  expect(onDecide).toHaveBeenCalledWith(items[0], "approve");
});

it("rejects with the left arrow", () => {
  const { onDecide } = deck();
  fireEvent.keyDown(window, { key: "ArrowLeft" });
  act(() => { vi.advanceTimersByTime(4000); });
  expect(onDecide).toHaveBeenCalledWith(items[0], "reject");
});

it("undo inside the window cancels the decision and brings the item back", () => {
  const { onDecide } = deck();
  fireEvent.keyDown(window, { key: "ArrowRight" });
  fireEvent.keyDown(window, { key: "z" });
  expect(screen.getByText("card:Alpha")).toBeTruthy();
  act(() => { vi.advanceTimersByTime(10000); });
  expect(onDecide).not.toHaveBeenCalled();
});

it("skip moves the item to the back without deciding", () => {
  const { onDecide } = deck();
  fireEvent.keyDown(window, { key: "ArrowDown" });
  expect(screen.getByText("card:Beta")).toBeTruthy();
  fireEvent.keyDown(window, { key: "ArrowDown" });
  fireEvent.keyDown(window, { key: "ArrowDown" });
  expect(screen.getByText("card:Alpha")).toBeTruthy();
  act(() => { vi.advanceTimersByTime(10000); });
  expect(onDecide).not.toHaveBeenCalled();
});

it("closing saves decisions that are still inside their undo window", () => {
  const { onDecide, onClose } = deck();
  fireEvent.keyDown(window, { key: "ArrowRight" });
  fireEvent.keyDown(window, { key: "ArrowLeft" });
  fireEvent.click(screen.getByRole("button", { name: "Done" }));
  expect(onDecide).toHaveBeenCalledTimes(2);
  expect(onDecide).toHaveBeenCalledWith(items[0], "approve");
  expect(onDecide).toHaveBeenCalledWith(items[1], "reject");
  expect(onClose).toHaveBeenCalled();
});

it("buttons decide like the keyboard and an empty deck says so", () => {
  deck();
  fireEvent.click(screen.getByRole("button", { name: /Approve \(right arrow\)/ }));
  fireEvent.click(screen.getByRole("button", { name: /Reject \(left arrow\)/ }));
  fireEvent.click(screen.getByRole("button", { name: /Approve \(right arrow\)/ }));
  expect(screen.getByText(/Saving your last decisions/)).toBeTruthy();
  act(() => { vi.advanceTimersByTime(4000); });
  expect(screen.getByText("All reviewed.")).toBeTruthy();
});

it("surfaces a decision that failed to save", async () => {
  vi.useRealTimers();
  const onDecide = vi.fn().mockRejectedValue(new Error("Server said no"));
  deck(onDecide, vi.fn(), 5);
  fireEvent.keyDown(window, { key: "ArrowRight" });
  expect(await screen.findByRole("alert", {}, { timeout: 1000 })).toHaveProperty("textContent", expect.stringContaining("Server said no"));
});

it("ignores arrow keys typed into form fields", () => {
  const { onDecide } = deck();
  const input = document.createElement("input");
  document.body.appendChild(input);
  fireEvent.keyDown(input, { key: "ArrowRight" });
  expect(screen.getByText("card:Alpha")).toBeTruthy();
  act(() => { vi.advanceTimersByTime(5000); });
  expect(onDecide).not.toHaveBeenCalled();
  input.remove();
});
