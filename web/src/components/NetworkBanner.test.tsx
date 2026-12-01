import { screen, waitFor } from "@testing-library/react";
import { expect, test } from "vitest";
import { page } from "../test/fixtures";
import { jsonResponse, mockFetch } from "../test/fetch";
import { renderApp } from "../test/render";

test("shows a banner while the server is unreachable and hides it once a request succeeds", async () => {
  let online = false;
  mockFetch(() => {
    if (!online) {
      throw new TypeError("Failed to fetch");
    }
    return jsonResponse(page([]));
  });
  const { client } = renderApp("/collections");
  expect(await screen.findByText("Can't reach the server. Retrying…")).toBeInTheDocument();
  online = true;
  await client.refetchQueries();
  await waitFor(() =>
    expect(screen.queryByText("Can't reach the server. Retrying…")).not.toBeInTheDocument(),
  );
});
