import { useId, useState, type FormEvent } from "react";
import { useStartEvalRun } from "../api/evaluation";
import { useModels } from "../api/queries";
import type { ModelInfo, RetrievalModeValue } from "../api/types";
import { optionalNumber, parseKValues, toRunBody } from "../lib/evaluation";
import { parseFilters } from "../lib/playgroundParams";
import { RunStartError } from "./RunStartError";

function answersHint(generation: ModelInfo["generation"] | undefined, loaded: boolean): string {
  if (!loaded) {
    return "Checking the generation model…";
  }
  if (!generation) {
    return "Unavailable: the server has no generation model configured.";
  }
  const model = `${generation.provider}:${generation.model}`;
  return generation.remote
    ? `Generates one answer per question with ${model}, a remote API, so a run costs money.`
    : `Generates one answer per question with ${model}.`;
}

export function RunForm({ collection, setId }: { collection: string; setId: string }) {
  const id = useId();
  const models = useModels();
  const start = useStartEvalRun(collection, setId);
  const [mode, setMode] = useState("default");
  const [rerank, setRerank] = useState("default");
  const [candidateK, setCandidateK] = useState("");
  const [filtersText, setFiltersText] = useState("");
  const [kText, setKText] = useState("1, 5, 10");
  const [answers, setAnswers] = useState(false);
  const [topK, setTopK] = useState("");
  const [budget, setBudget] = useState("");
  const [temperature, setTemperature] = useState("");
  const [maxTokens, setMaxTokens] = useState("");
  const [error, setError] = useState<string | null>(null);
  const generation = models.data?.generation;
  const unavailable = models.isSuccess && !generation;

  function submit(event: FormEvent) {
    event.preventDefault();
    const k = parseKValues(kText);
    if (!k.values) {
      setError(k.error);
      return;
    }
    const parsed = parseFilters(filtersText);
    if (parsed.error) {
      setError(parsed.error);
      return;
    }
    setError(null);
    start.mutate(
      toRunBody({
        mode: mode === "default" ? null : (mode as RetrievalModeValue),
        rerank: rerank === "default" ? null : rerank === "on",
        candidateK: optionalNumber(candidateK),
        filters: parsed.filters,
        kValues: k.values,
        answers: answers && !unavailable,
        topK: optionalNumber(topK),
        budgetTokens: optionalNumber(budget),
        temperature: optionalNumber(temperature),
        maxTokens: optionalNumber(maxTokens),
      }),
    );
  }

  const field = (name: string) => `${id}-${name}`;
  return (
    <section aria-labelledby={field("title")}>
      <h2 id={field("title")}>Run evaluation</h2>
      <form className="form-grid" onSubmit={submit} noValidate>
        {/* Explicit htmlFor/id: a label wrapping a <select> would include the option texts in its
            accessible name. */}
        <label htmlFor={field("mode")}>Retrieval mode</label>
        <select id={field("mode")} value={mode} onChange={(event) => setMode(event.target.value)}>
          <option value="default">Server default</option>
          <option value="hybrid">Hybrid</option>
          <option value="dense">Dense</option>
          <option value="sparse">Sparse (BM25)</option>
          <option value="auto">Auto (routed per query)</option>
        </select>
        <label htmlFor={field("rerank")}>Rerank</label>
        <select id={field("rerank")} value={rerank} onChange={(event) => setRerank(event.target.value)}>
          <option value="default">Server default</option>
          <option value="on">On</option>
          <option value="off">Off</option>
        </select>
        <label htmlFor={field("candidate-k")}>Candidates per retriever</label>
        <input
          id={field("candidate-k")}
          type="number"
          min={1}
          max={1000}
          placeholder="auto"
          value={candidateK}
          onChange={(event) => setCandidateK(event.target.value)}
        />
        <label htmlFor={field("k")}>Cut-offs (k)</label>
        <input
          id={field("k")}
          value={kText}
          aria-describedby={field("k-hint")}
          spellCheck={false}
          onChange={(event) => setKText(event.target.value)}
        />
        <p id={field("k-hint")} className="hint form-wide">
          1 to 6 whole numbers from 1 to 100, separated by commas. Metrics are computed at each.
        </p>
        <label htmlFor={field("filters")}>Metadata filters (JSON)</label>
        <textarea
          id={field("filters")}
          value={filtersText}
          placeholder='{"team": "net"}'
          spellCheck={false}
          onChange={(event) => setFiltersText(event.target.value)}
        />
        <div className="form-wide check-row">
          <input
            id={field("answers")}
            type="checkbox"
            checked={answers && !unavailable}
            disabled={unavailable || !models.isSuccess}
            aria-describedby={field("answers-hint")}
            onChange={(event) => setAnswers(event.target.checked)}
          />
          <label htmlFor={field("answers")}>Evaluate answers</label>
          <span id={field("answers-hint")} className="muted">
            {answersHint(generation, models.isSuccess)}
          </span>
        </div>
        {answers && !unavailable && (
          <fieldset>
            <legend>Answer options</legend>
            <label htmlFor={field("top-k")}>Chunks for the answer</label>
            <input
              id={field("top-k")}
              type="number"
              min={1}
              max={200}
              placeholder="auto"
              value={topK}
              onChange={(event) => setTopK(event.target.value)}
            />
            <label htmlFor={field("budget")}>Context budget (tokens)</label>
            <input
              id={field("budget")}
              type="number"
              min={64}
              max={200000}
              placeholder="auto"
              value={budget}
              onChange={(event) => setBudget(event.target.value)}
            />
            <label htmlFor={field("temperature")}>Temperature</label>
            <input
              id={field("temperature")}
              type="number"
              min={0}
              max={2}
              step={0.1}
              placeholder="auto"
              value={temperature}
              onChange={(event) => setTemperature(event.target.value)}
            />
            <label htmlFor={field("max-tokens")}>Answer token limit</label>
            <input
              id={field("max-tokens")}
              type="number"
              min={1}
              max={32768}
              placeholder="auto"
              value={maxTokens}
              onChange={(event) => setMaxTokens(event.target.value)}
            />
          </fieldset>
        )}
        <div className="form-wide">
          <button type="submit" className="primary" disabled={start.isPending}>
            Run evaluation
          </button>
        </div>
      </form>
      {error && (
        <p role="alert" className="field-error">
          {error}
        </p>
      )}
      {start.isError && <RunStartError error={start.error} />}
    </section>
  );
}
