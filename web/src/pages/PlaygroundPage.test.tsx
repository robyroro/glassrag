import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, test } from "vitest";
import { expectNoAxeViolations } from "../test/axe";
import { jsonResponse, mockApi } from "../test/fetch";
import { HANDBOOK, page, QUESTION, RETRIEVAL, STREAM } from "../test/fixtures";
import { renderApp } from "../test/render";
import { sseResponse } from "../test/sse";

const PATH = "/playground?collection=handbook";

type QueryHandler = Parameters<typeof mockApi>[0][number][2];

function api(query: QueryHandler = () => sseResponse(STREAM)) {
  return mockApi([
    ["GET", /^\/collections\?/, () => jsonResponse(page([HANDBOOK], null, 500))],
    ["POST", /^\/retrieval$/, () => jsonResponse(RETRIEVAL)],
    ["POST", /^\/query$/, query],
  ]);
}

async function ask(question = QUESTION) {
  await userEvent.type(await screen.findByLabelText("Question"), question);
  await userEvent.click(screen.getByRole("button", { name: "Run" }));
}

describe("PlaygroundPage", () => {
  test("starts from a linked query without running it", async () => {
    const { requests } = api();
    renderApp(
      "/playground?collection=handbook&question=What+does+ECONNRESET+mean%3F&kind=retrieval&mode=sparse&top_k=10&rerank=false&candidate_k=30",
    );
    expect(await screen.findByLabelText("Question")).toHaveValue("What does ECONNRESET mean?");
    expect(screen.getByLabelText("Retrieval", { exact: true })).toBeChecked();
    expect(screen.getByLabelText("Retrieval mode")).toHaveValue("sparse");
    expect(screen.getByLabelText("Results")).toHaveValue(10);
    expect(screen.getByLabelText("Rerank")).toHaveValue("off");
    expect(screen.getByLabelText("Candidates per retriever")).toHaveValue(30);
    expect(requests.filter((r) => r.method === "POST")).toEqual([]);
  });

  test("asks for a collection first", async () => {
    api();
    renderApp("/playground");
    expect(await screen.findByRole("region", { name: "Choose a collection" })).toBeInTheDocument();
  });

  test("streams an answer and follows a citation to its highlighted passage", async () => {
    api();
    renderApp(PATH);
    await ask();
    const answer = await screen.findByRole("region", { name: "Answer" });
    expect(await within(answer).findByText("Answered")).toBeInTheDocument();
    await userEvent.click(within(answer).getByRole("button", { name: "Citation 2" }));
    const evidence = screen.getByRole("region", { name: "Evidence" });
    expect(evidence.querySelector("mark")).toHaveTextContent(
      "ETIMEDOUT means the peer did not answer in time.",
    );
    expect(screen.getByRole("region", { name: "Trace" })).toHaveTextContent("Duplicate");
  });

  test("runs a retrieval query and shows the selected hit", async () => {
    api();
    renderApp(PATH);
    await userEvent.click(await screen.findByLabelText("Retrieval"));
    await ask();
    const list = await screen.findByRole("list", { name: "Retrieved chunks" });
    await userEvent.click(within(list).getAllByRole("button")[1] as HTMLElement);
    expect(screen.getByRole("region", { name: "Evidence" })).toHaveTextContent(
      "ETIMEDOUT means the peer did not answer in time.",
    );
  });

  test("keeps partial text when the stream reports an error", async () => {
    api(() =>
      sseResponse([
        ["retrieval", RETRIEVAL],
        ["delta", "The peer reset"],
        ["error", { code: "generation_error", message: "the model stopped responding" }],
      ]),
    );
    renderApp(PATH);
    await ask();
    const answer = await screen.findByRole("region", { name: "Answer" });
    expect(await within(answer).findByText("Incomplete")).toBeInTheDocument();
    expect(answer).toHaveTextContent("The peer reset");
    expect(screen.getByRole("alert")).toHaveTextContent("the model stopped responding");
  });

  test("offers retrieval when no generation model is configured", async () => {
    api(() =>
      jsonResponse(
        {
          error: {
            code: "configuration_error",
            message: "no generation provider is configured",
            request_id: "r1",
          },
        },
        503,
      ),
    );
    renderApp(PATH);
    await ask();
    const notice = await screen.findByRole("alert");
    expect(notice).toHaveTextContent("No generation model is configured");
    await userEvent.click(within(notice).getByRole("button", { name: "Run as retrieval" }));
    expect(await screen.findByRole("list", { name: "Retrieved chunks" })).toBeInTheDocument();
  });

  test("Stop ends a running answer and keeps what arrived", async () => {
    api((request) => sseResponse([["delta", "The peer"]], { hold: true, signal: request.signal }));
    renderApp(PATH);
    await ask();
    const answer = await screen.findByRole("region", { name: "Answer" });
    await within(answer).findByText("The peer");
    await userEvent.click(screen.getByRole("button", { name: "Stop" }));
    expect(await within(answer).findByText("Stopped")).toBeInTheDocument();
    expect(answer).toHaveTextContent("The peer");
  });

  test("remembers queries and runs one again", async () => {
    const { requests } = api();
    renderApp(PATH);
    await ask();
    await screen.findByText("Answered");
    const again = await screen.findByRole("button", { name: `Run again: ${QUESTION}` });
    expect(localStorage.getItem("rag-engine.query-history")).not.toContain("The peer reset");
    await userEvent.click(again);
    await waitFor(() => expect(requests.filter((r) => r.url.endsWith("/query"))).toHaveLength(2));
  });

  test("keyboard: / focuses the question and ] moves to the next citation", async () => {
    api();
    renderApp(PATH);
    await ask();
    await screen.findByText("Answered");
    screen.getByRole("button", { name: "Run" }).focus();
    await userEvent.keyboard("]");
    expect(screen.getByRole("button", { name: "Citation 2" })).toHaveAttribute("aria-pressed", "true");
    await userEvent.keyboard("/");
    expect(screen.getByLabelText("Question")).toHaveFocus();
  });

  test("has no accessibility violations after an answer", async () => {
    api();
    const { container } = renderApp(PATH);
    await ask();
    await screen.findByText("Answered");
    await expectNoAxeViolations(container);
  });
});
