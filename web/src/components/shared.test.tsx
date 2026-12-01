import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, test, vi } from "vitest";
import { ApiError } from "../api/errors";
import { ConfirmByName } from "./ConfirmByName";
import { EmptyState } from "./EmptyState";
import { ErrorNotice } from "./ErrorNotice";
import { StatusBadge } from "./StatusBadge";

describe("ErrorNotice", () => {
  test("shows the server message, its code and the request ID", () => {
    const error = new ApiError({
      status: 404,
      code: "collection_not_found",
      message: "Collection 'x' does not exist.",
      requestId: "req-42",
    });
    render(<ErrorNotice error={error} />);
    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent("Collection 'x' does not exist.");
    expect(alert).toHaveTextContent("collection_not_found");
    expect(alert).toHaveTextContent("req-42");
  });

  test("uses plain titles for network and rate-limit errors", () => {
    const offline = new ApiError({
      status: 0,
      code: "network_error",
      message: "Can't reach the server.",
      requestId: null,
    });
    const { unmount } = render(<ErrorNotice error={offline} />);
    expect(screen.getByRole("alert")).toHaveTextContent("Can't reach the server");
    unmount();
    const limited = new ApiError({
      status: 429,
      code: "rate_limited",
      message: "rate limit exceeded; retry later",
      requestId: "r",
    });
    render(<ErrorNotice error={limited} />);
    expect(screen.getByRole("alert")).toHaveTextContent("Rate limited, retry in a moment");
  });

  test("offers a retry button when given one", async () => {
    const retry = vi.fn();
    render(<ErrorNotice error={new Error("boom")} onRetry={retry} />);
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(retry).toHaveBeenCalledOnce();
  });
});

test("EmptyState renders a titled region with an action", () => {
  render(
    <EmptyState title="Create your first collection" action={<button>Go</button>}>
      Collections hold documents.
    </EmptyState>,
  );
  expect(screen.getByRole("region", { name: "Create your first collection" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Go" })).toBeInTheDocument();
});

test("StatusBadge exposes its tone as a class", () => {
  render(<StatusBadge tone="danger">Rejected</StatusBadge>);
  expect(screen.getByText("Rejected")).toHaveClass("badge", "badge-danger");
});

describe("ConfirmByName", () => {
  test("confirms only after the exact name is typed", async () => {
    const confirm = vi.fn();
    render(
      <ConfirmByName
        name="handbook"
        action="Delete collection"
        consequence="This removes all of its documents, chunks and vectors."
        onConfirm={confirm}
        onCancel={() => {}}
      />,
    );
    const button = screen.getByRole("button", { name: "Delete collection" });
    expect(button).toBeDisabled();
    await userEvent.type(screen.getByLabelText("Type handbook to confirm"), "handboo");
    expect(button).toBeDisabled();
    await userEvent.type(screen.getByLabelText("Type handbook to confirm"), "k");
    await userEvent.click(button);
    expect(confirm).toHaveBeenCalledOnce();
  });

  test("cancel calls onCancel", async () => {
    const cancel = vi.fn();
    render(
      <ConfirmByName
        name="handbook"
        action="Delete collection"
        consequence="x"
        onConfirm={() => {}}
        onCancel={cancel}
      />,
    );
    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(cancel).toHaveBeenCalledOnce();
  });
});
